# Architecture

Status: current summary. Reasoning, sources and alternatives live in
`docs/superpowers/specs/2026-08-31-controller-architecture-design.md`; this file is the
orientation document CLAUDE.md sends you to first. Where the two disagree, the spec wins
and this file is stale. The papers behind science-facing choices, and which choice each
supports, are in `docs/references/` (ADR-0010).

Contracts here are proposals until frozen at milestone M0.

## Principles

1. Two planes per rig, joined by messages and by hardware TTLs — never by shared code or
   shared clocks.
2. **The sync box defines session time.** `wl-sync` owns session identity, the barcode
   codec, the log format and event-code routing. We consume them; we do not mint them.
3. Anything scientifically meaningful becomes an edge or word in a recorded stream
   [@hwang2019nimh; @rubel2022neurodata]. Software timestamps are for control flow; hardware
   timestamps are for analysis [@plant2004selfvalidating; @siegle2021survey; @karsh2026sync].
4. Hardware sits behind small interfaces; every interface has a simulator.
5. The hot loop does bounded work: no allocation, no disk I/O, no unbounded queues, and
   it never renders a plot, serves a request, or holds a UI.
6. **Declare once, derive many.** Parameters, trial outcomes, plots, stimuli and gaze
   mappings are versioned data with provenance, not code. One declaration drives
   validation, the console UI, the saved record and the downstream contracts.

## Per-rig topology

```
   OpenIris PC (Windows)          Task PC (Linux)              Acquisition PC (Windows)
   OpenIris + OpenIrisDPI         taskd + console              SpikeGLX <- Neuropixels
   500 Hz binocular dDPI          NI PCIe-6353                 NI PXIe-6353 (nidq)
        |         \                    |                             ^
        | UDP:9003 \ ACCES DAC         | MDR68 x2                    |
        | (control) \ (recorded copy)  |                             |
        v            v                 v                             |
   +--------------- wl-sync breakout board (2U) ----------------------+
   |  conditioning, level shifting, isolation, mux, comparators        |
   +---+--------------------+---------------------+------------------+
       |                    |                     |
       v                    v                     v
   sync box (Pi/CM5)    Intan RHS            wl-juicer / wl-xtilt / 
   barcode, session     record + stimulate   cameras / speakers / mic
   identity, log
```

**Three rigs in v1** (PI, 2026-12-23): two recording rigs and a training rig, bought after rig 1 passes its
checks and before the second recording rig. The training rig has no neural recording at first, but may gain it
later. Otherwise it is the same: both NI cards, and an acquisition PC to save the signal card's data. The breakout
spec budgets cabling for two rigs, and five boards are fabbed. One config file per rig.

**The live-analysis PC** (`wl-xlivefeed`, wl-xonline until 2026-12-25; its design and plan of
2026-12-06, approved by the PI):
one more lab host beside each rig, reading the task PC's **trial stream** over the lab network
(Message contracts below), running each task's declared live analyses on the trials seen so far,
and serving the results read-only, for the console's Live analysis pane (wl-xlivefeed's plan, Task
8, on wl-xcon's `live-pane` branch; not built) and for wl.works (asked, its W1). It reads only: it never reaches the console link, its command (REP) socket or its mark socket, and sends
the rig nothing. Only a reader the rig's key file lists can read the stream, and the rig's host
firewall lets only the live PC's address reach its port.

## The task PC's interface

Fixed in copper by `wl-sync`'s breakout board. See that repo's `hardware/README.md` and
breakout spec §3 and §9.2.

- **Digital out (19):** 16 event-code bits on **P0.8–P0.23** (not zero-based), event
  strobe, reward commanded, stim trigger.
- **Digital in (4):** task-patch photodiode comparator, flip-patch photodiode comparator
  (a frame clock), chair-motion trigger from `wl-xtilt`, RHS stim output.
- **Analog in (9):** eye X/Y both eyes (from the ACCES DAC), joystick X/Y, 3 misc BNC.
- **Not in copper:** touchscreen and audio output. Both are host-side, and touch events
  reach the recording clock only as strobed event codes.

The two photodiode comparators returning to us turn two offline checks into online
guarantees: state progression can be gated on physical stimulus onset, and dropped frames
are detected at the display surface.

## Components

| Component | Runs on | Language | Job | Simulator |
|---|---|---|---|---|
| `taskd` | Task PC (Linux) | Python | Trial execution, the display's client (`display.py`, `shm.py`: it decides each screen and hands it to `wlx-display`, below; since build E), gaze logic, DIO, session record, and since the lab-time build (2026-11-29) its word log and clock log (`codelog.py`, `hostclock.py`; Data outputs below); since P4d-2b b3a also `wlx taskd`, the rig service that holds one animal's session across runs, opened, run and ended from a console (`service.py`); and since engine build B, what a session is for and its warnings list: the imperfections it runs with, each acceptable in some session kinds, accepted once a session and recorded in `warnings.jsonl` (`warnlist.py`); since the rig readings build (2026-11-21; REC-29) each animal's two names (`animals.py`): its **animal ID**, at most 8 lowercase letters or digits, its folder's name lowercased, which is what leaves the rig, and its **Nickname**, up to 64 characters in `nickname.txt` beside its `bounds.py`, kept on the rig and shown beside the ID, the folder keeping its name in every record row; a folder that gives no ID, two that give one, and a Nickname file not used are warnings its first run asks (`SessionSpec.setup_warnings`), never for a demo or the test monkey; and since demo mode (2026-11-14) its demo sessions, the mouse on a page as the eye (`pointer.py`): `wlx taskd --demo DIR`, a demo service, makes `DIR` new holding the test monkey `testmonk` alone (the checkout's eight-hour file and reference settings; `service.TEST_MONKEY`, its folder its animal ID, so a demo's `subject` is one and its session can land in wl-xpreproc; `REFERENCE`, nine capitals, until XC-639, 2026-12-09) and its sessions' folder, refuses `--subjects`, `--root` and `--demo-root` beside it, needs `--link`'s fourth endpoint (the pointer reports' PULL socket, loopback only) and prints its four bound endpoints on one line, and makes every open a demo on the simulated card and pump, which it refuses anything but; a rig service opens a demo only with `--demo-root DIR`, a demo folder of its own, never inside `--root` nor holding it (the PI, 2026-11-14), where the demo is written and where a crashed one is found at start, offered only *end*, holding up another demo and never a real animal's open, its End taken against the demo folder by the stranded rule's own code and refused, ending nothing, while a session under `--root` has its id. A demo session's spec carries `taskd.Demo`, which `config.json` writes as `demo` (no other session has the key) and every frame says; it takes `geometry.stand_in_housings` in direct view where the rig's are unmeasured; its worlds are made for each run (`Session.run_world`), the mouse's noise from the run's seed, paced to the wall clock and publishing the screen it shows; its pre-flight names the mouse as its gaze and fails a task waiting on more than nine inputs; it is never resumed, only ended. **A demo run's trial waits for its page's pointer** (demo mode's Task 10; every trial since the whole-build review's I3, 2026-11-16; `pointer.Worlds.waiting`): before the first screen a page has nothing to point at and an eye nobody steers is tracker loss, so while no page steers (`pointer.Source.steered`: no report yet, or the last past `LIVE_S`) the run holds at the boundary before the next trial, each pass the boundary's own (commands drained, a frame published, `_ends` asked) with the field published blank for the page (`pointer.Drawing.field`); the trial under way when the reports stop (Escape, a tab closed) ends as tracker lost, and the next waits. **`wlx demo TASK`** (`demo.py`, demo mode §5) checks the task as `wlx check` does against the demo's field, then runs `wlx taskd --demo` and `wlx serve` as its children on loopback ports they bind and print, opens a session for `testmonk` and starts a run as the page would, accepting the open's warnings and the pre-flight's unknowns, each printed, and opens the browser at `/#demo`; Ctrl-C ends the session with its return now, stops both children and deletes its temporary folder (`--keep DIR` copying the session's first), and a child that dies ends the other, said; each child stops itself when `wlx demo` goes. **The rig lock** (`service.RIG_LOCK`, in the temporary folder): every `wlx taskd` without `--demo` holds it shared for its life, and while a demo holds it says so and waits; `wlx demo` takes it exclusive without waiting, refused beside a rig service, and its children hold it with it. **It opens only through `Service._open`'s demo path** (`Service._session_for` refuses any other): `_open` refuses a demo for any animal but `testmonk` before anything is written, and builds a demo on the simulated card and pump, and on an unmeasured rig the stand-in field, whatever the service was built with (the PI's two approved changes, 2026-11-07; the welfare section below). **Since the kiosk plan's Task 4 (2026-12-06), a session can be one animal's lane of a kiosk session** (the kiosk design §5.2; its Calls 1-4): `SessionSpec.lane` names the animal, which is its subject, and the lane writes under `<sid>/<animal>/xcon/`, its `config.json` holding the animal's assignment as it stood (`SessionSpec.assignment`, under `assignment.CONFIG_KEY`); it is given the kiosk's word log, anchored clock and trial counter (`Session(words=, anchored=, next_index=)`, all three, and only a lane), writes neither `words.jsonl` nor `clock.jsonl`, and takes each trial's number from the counter as it starts. **The trial loop is a generator**, `Session.trials`, which yields at the top of each pass, before its drain, the index of the trial that pass runs, is resumed with `Turn.RUN`, and returns the run's census; `Session.run` drives it to the end and plays as before (`tests/test_taskd_lane.py`'s fixture, from `main`'s `a5f1b819`), and a Ctrl-C arriving between two passes is thrown into the loop at its boundary. A kiosk resumes only the lane of the animal at the screen; a parked lane keeps its values, scheduler, staircase and staged edits. **`Session.each_frame_also`** is called in each frame after the mark check; raising a prebuilt `run.Interrupted(outcome)` there ends the trial on that frame, nothing drawn and no guard judged, as a display's `run.Fault` does, with `Outcome.ANIMAL_CHANGED` (`Family.RIG`) or `Outcome.LEFT` (no engagement), each strobing `TRIAL_ABORT` and owed (`task.REPEATED`). **Since the kiosk plan's Task 7 (2026-12-06; the PI's welfare approval of that day, items 1 and 7), `Service` holds a kiosk session beside its one-animal session** (`Service.kiosk`, a `kiosk.Kiosk`; `wl_xcon/kiosk.py`): an open carrying a kiosk block (`link.KioskOpen`: the cage, the group, its enrolled animals and roster, the threshold, the grace, the unknown-face frame bounds, and since XC-643 the doses a manual press gives, `manual_doses`) is the whole kiosk's. **On the wire `cage_side` decodes only with a kiosk block, and a kiosk block only with `cage_side`** (`link._command_from`, not welfare-listed), and a kiosk open names no animal, departure, fluid or answer. `Service._open` refuses it while a session or a kiosk is open or an animal is stranded, and every open while a kiosk is open; then, before the box is asked and with nothing written, as a demo, with a typed number, while the allocation numbers no `RESPONSE_TOUCH` (`service.KIOSK_CODES`, naming the ask), on a service given no camera or no touch panel (`Service(identity=, panel=)`; a rig's has neither), with a group or settings that cannot be, and with its warnings not accepted; then its number is the box's, asked as a rig open asks, and only then is `<sid>/kiosk/` made with its session log `session.jsonl` (`kiosk.SessionLog`, rows of `kiosk.KINDS`) starting `opened`; a folder that cannot be made refuses the open and releases the number. `Service._end` ends it, an End naming another session ending nothing: `closed` is written and the box told, as for any session (`Service._ended`); a kiosk has no return, so a return time sent is not recorded, said on the idle feed. While it is open the service publishes idle frames naming it (`Idle.kiosk`, telemetry schema 28), refuses every command of one session's run, and takes one kiosk boundary per pass (`Kiosk.step`: the display refreshes once and identity is read once, a `seen` row each time who is at the kiosk changes, then at most one trial, below), a pass that will run a trial draining the link without waiting (`Kiosk.ready`; closes XC-687); `Kiosk.next_index` is the session's one trial counter; `kiosk.Settings` holds the threshold (0.90), grace (2.0 s), frames (200; 64 MiB) and heartbeat (0.25 s; timeout 1.0 s), each an engineering default, unmeasured, and the doses a manual reward gives (`manual_doses`, three to start, the PI's; since the plan's Task 11, and since XC-643 set at the kiosk's open from its block, as the others are: a console setting, the PI's of 2026-12-07); `kiosk.lab_day` is the date in `Europe/Brussels` (`kiosk.LAB_ZONE`, the plan's Call 7; `welfare`'s since Task 11, whose daily figures reset on it). **Since its Task 8 (the PI's welfare approval of 2026-12-06, item 2), each animal's first confirmation opens its lane** (`Kiosk.open_lane`; `kiosk.Lane`): its bounds (`bounds.subject == animal`; a kiosk reward a whole number of doses, `kiosk.DOSES`, the PI's item 12), a cage-side `Welfare`, and its approved assignment, whose acknowledged items `preflight.gate` asks of the pre-flight taken then (`Service._preflight`, through `kiosk.LaneParts`, which the service gives the kiosk as it opens); the lane's session (`Service._lane_session`: direct view, the kiosk's pump, word log over the shared card, wall and counter, and an `kiosk.Inbox` for a link) opens and its run starts, parked at its first boundary, where the animal's last kiosk session under the same assignment left it (`assignment.carried`, `Session.carried_on`) or from the assignment as it stands, a record that cannot be read warned by name (a torn last line is read past with a warning naming it, and the lane goes on from the record: the Task 8 ruling as revised, 2026-12-08); a `lane_opened` row says which. An animal refused a lane gets a `lane_refused` row and one warning by name for each reason, its arrivals still `seen` rows, and asks again at each arrival; a console's start or check is refused, naming the assignment. **Since its Task 10 (the PI's welfare approval of 2026-12-06, items 10 and 11), each boundary binds at most one trial** (`kiosk.bind`, `kiosk.Binding`): exactly one animal confirmed, by the camera or a staff assertion, that may work, with a running lane; that lane is turned, its `kiosk.Watch` (the session's `each_frame_also`, built at the lane's open and armed each turn) ending the trial `animal_changed` (a `swap` row) or `left` after the grace, and its line carrying `identity_source` and `asserted_by` (`Session.trial_identity`, `record.trial(identity_source=, asserted_by=)` since Task 14); its reward goes only through `Kiosk.charge`. An unknown face between trials is an `unknown_face` row with its camera frame in `<sid>/kiosk/faces/`, bounded per session (`Settings.frames`, `Settings.frame_bytes`), warned once past them; a staff assertion's changes are `assertion` rows. **A lane plays the kiosk's touch panel**, whose world is not built (XC-640): a lane session with no world is refused (`kiosk.NO_WORLD`), never played by the simulated animal. **The lanes share one display client**: each lane's run begins it once with its setup, at the lane's open, so the client holds the last-opened lane's setup; every lane's is built alike today (`Service._lane_session`), and the display's reports are read at each lane's own boundaries, so each trial's counts are its own (XC-641). No trial reaches an animal yet: `wlx taskd --kiosk` still refuses before anything is loaded, naming its lanes, its camera and its bridge (`service.KIOSK_WAITS_FOR`). **Since its Task 13 (2026-12-07), the demo-mode kiosk**: `wlx demo --kiosk ab01 cd02 TASK` runs `wlx taskd --demo DIR --demo-kiosk ab01 cd02 --demo-kiosk-task TASK` (refused beside anything but `--demo`) beside `wlx serve`, as `wlx demo` runs a demo; each animal is a demo subject in the demo's own folder (`service.demo_kiosk_animals`: placeholder cage-side bounds in doses and an approved assignment naming TASK, by `wlx demo`), with a placeholder dose calibration record; the page's pointer reports are one `pointer.Source` (`service.demo_kiosk_parts`) read as the kiosk's camera, the number keys confirming the `k`th animal (`pointer.Keyed`, which reads the keys between trials too, `Source.look`, and `0`, `u` and `s` still only through `identity.Keys.press`, XC-653), and as its touch panel, the pointer's own position forward through `D · tan` to a pixel and the button the finger (`pointer.Panel`); each lane plays the mouse through the kiosk's own touch world (`pointer.KioskWorlds`: `touch.World` over the mouse, each trial's windows at its values, its inner world `pointer.KioskScreen`, paced, drawing for the page, with no eye), its touches strobing nothing while no allocation numbers `RESPONSE_TOUCH` (`service.DEMO_UNSTROBED`, said as it opens). It opens by its own path (`Service._open_demo_kiosk`, never `_open`): on a demo service, on the simulated card and pump, numbered by the demo (`demo-YYYYMMDD-HHMMSS`), never asking a box, its `opened` row carrying `demo`; it ends as a kiosk ends. Its lanes start only once a key confirms an animal, so a lane's world has no `waiting`. **Since its Task 9 (the PI's welfare approval of 2026-12-06, items 4, 5 and 6), each animal's controls** (`Kiosk.route`, `Kiosk.turn`; the welfare section below): a command for one animal's run comes inside `link.ToLane`, the one kiosk command with a wire form (`kind` `lane`, its inner command whole); `Pause`, `Resume` and `Stop` are the lane's, each a `lane_paused`, `lane_resumed` or `lane_stopped` row, an `EditAssignment` an `assignment_edit` row saying whether it applies from the lane's next trial or its next session; `Kiosk.turn` runs one pass of a running lane, which `Kiosk.step` calls for the animal bound. The other kiosk commands (`Enroll`, `AssertAnimal`, `EndAssertion`, `EditAssignment`, `ApproveAssignment`) still have no wire form of their own (XC-686). **Since its Task 12, a kiosk found open as `wlx taskd` starts is resumed with its number** (`kiosk.open_kiosks`, `Kiosk.resume`; the welfare section below), each lane rebuilt from its own record as its animal next arrives. **Since its Task 14 (2026-12-07), each animal's record says what came between its trials** (the design §5.7; the PI, 2026-12-06: "split record per animal, but ensure there is information on what was done between trials"): before a lane's trial that follows a break -- other animals' trials, a spell with nobody confirmed, a fault, a pause of its own, a restart, a lab day entered -- its `trials.jsonl` gets one `{"kind": "gap"}` row (`record.Gap`, `SessionRecord.gap`, written by `Session.trials` at the trial's start boundary from `Session.trial_gap`, which `Kiosk.turn` sets), naming when it began and ended, the trials it lay between, each other animal's count, the idle seconds, the faults, the lane's pauses, the restarts and the lab days; back-to-back trials of one animal get none, and a pass that runs no trial writes none. Each lane line carries `trial_in_animal` (the animal's own count, null for `animal_changed`, which counts for neither) beside `identity_source` and `asserted_by` (`record.trial(trial_in_animal=, identity_source=, asserted_by=)`, and since Task 15 `lab_day=`: all four or none). On the card a kiosk's runs and blocks take session-wide numbers, one counter each across its lanes and a restart, which skips one at each level (`Kiosk._wire_number`, `Session.wire_number`; XC-685, the ledger's Task 4 ruling), each lane's record keeping its own and a `numbered` row of `session.jsonl` mapping the two, written at a boundary. A lane's trial files are read by one rule wherever they are read (`resume.lane_rows`: its resume, the next session's carry, the kiosk's counts): a torn line a resumed lane passed over is read past, the resume ending it on disk at once so it never stays the last line (the re-review's R1), and a torn last line no resume ended -- an animal that never came back after a restart -- is read past by the carry with a warning naming it (the Task 8 ruling as revised, 2026-12-08); each line read past is on the `lane_opened` row (`passed`), and one no crash explains is a warning in plain words (its R2). The kiosk writes its word log and clock log into `<sid>/kiosk/` (`words.jsonl` at each boundary, `clock.jsonl` `open`, `pair` and `close` rows), and an animal enrolled as `kiosk`, its shared folder's name, is refused a lane (XC-683). **Since its Task 15 (2026-12-08), each animal's water is filed per lab day, each dose counted once** (the design §5.5 and §5.7; no welfare-listed code changed): `<sid>/<animal>/xcon/doses.jsonl` (`record.DOSE_ROWS`, `SessionRecord.dose`) holds a `charged` row in the earner's record, written at the end of the trial that earned it as the session log's is (the PI, 2026-12-07), and an `attributed` row in the earner's and, when another animal drank it, the drinker's (a drinker with no lane gets a folder holding that file alone), each with its mL, doses and the lab day it was charged on; earned is read from `charged` rows and received from `attributed` rows naming the file's own animal, so a dose two records hold counts once. The rows are kept and written at boundaries (`Kiosk._flush_doses`), a failed write keeping them for the next; **a file that cannot be written stops nothing** (the PI, 2026-12-09: "Warn loudly, keep going"; WEL-26): every animal's trials and water go on, staff are warned once by name with a `fault` row (`fault_cleared` once it writes again), other animals' rows are written past it, and neither a restart nor the End is held or refused over it, while a failed write of `session.jsonl` still stops trials; a restart writes from the session log any the stopped process never wrote (`Kiosk._mend_doses`); **a dose the ledger charged keeps its `charged` row whatever the pump does** (the Task 15 review, I1): a pump that raises after the charge, or a manual press whose log write fails, still has it written, at the trial's end or the next boundary, with its `manual_reward` row; an animal named `kiosk`, or a name that is no ID, gets none, warned once (the Task 14 review's M6). **Since its Task 15b (2026-12-09), a lane's own record that cannot be written stops nothing either** (the PI, 2026-12-09, asked in the UI: "Keep going, rebuild later"; WEL-27; the design §5.7; no welfare-listed code changed): every row a lane writes to `<sid>/<animal>/xcon/` but `doses.jsonl` (`record.LANE_FILES`) goes through `SessionRecord._row`, and a lane's `SessionRecord.keeper` and `taskd.Session.keeper` (`kiosk._LaneFiles`, one per animal; a rig's is `None`, so its run still ends on a refused write) writes it or, the file refusing it, keeps it and every later row of that file in order and carries each on `session.jsonl` as a `lane_row` row at the boundary, warned once by name, the animal and that it goes on first, with a `fault` row; the file gets them back, each once, a half-written row cut first (`record.catch_up`, `record.unwritten`), at the first boundary it takes them, with a `fault_cleared` row (`Kiosk._catch_up`), or at a restart before the lane is rebuilt (`record.behind`, `record.mend`, `Kiosk._mend_lane`); a file that still refuses is read with its carried rows (`resume.read(extra=)`, `Kiosk._record_rows`); an End lists the files left behind in a warning and the `closed` row's `behind`, and the animal's next kiosk lane makes that closed record whole from its session's log as it reads its carry (`assignment._mended`), a `mended` row in the new session's log saying which session, files and rows (`Kiosk._said_mended`); a trial's start and gap rows are carried to the log at once, before its first strobe, so a kill in the trial never lets the restart give its number out again; and a reader takes a file's rows by `record.whole_lines`. A carried trial adds about 2.8 kB to the session log on the reference touch task (`docs/measurements/dev-machine/2026-12-09-lane-row-size.md`). A `charged` row's instant is the charge's (`Welfare.last_delivery_wall_at`), so its lab day is the ledger's however long the pump takes. Each lane line carries `lab_day`, the day its trial started on; the session log gets a `lab_day` row (`day`, `was`, `entered`) at the first boundary past Brussels midnight, a restart's down days included; `Kiosk.day_figures(animal, lab_day)` is the ledger's `welfare.DayFigures` for that day; and `Kiosk.reconciliation(lab_day)` reconciles the shared reservoir's water for the session as a whole per lab day by `Welfare.report`'s rule, every dose charged that day against the delivered line's figure `Kiosk.reconcile` takes (read from nowhere yet, XC-384; the reservoir's own reading waits on XC-389). wl-xpreproc reads none of this yet: a gap row would be one of its problem notes (`events/rigtrials.py`), and the kiosk layout is the plan's Task 20 ask. **Since its Task 16 (2026-12-09), a fault pauses the whole kiosk, which resumes by itself when the fault clears** (the design §5.6; no welfare-listed code changed). The faults are identity refusing to answer, the camera stopping, the touch panel stopping, a pump fault and the reservoir reading empty (`kiosk.FAULT_SOURCES`, read by `kiosk._Faults`). Each is read at every boundary (`Kiosk._sense`) and in every frame of a trial by the lane's `Watch`, which ends the trial `fault`, unpaid, on the first frame one shows. While any is open, `Kiosk.paused_for` says why, `Kiosk.turn` runs no trial, `Kiosk.ready` is false, and each boundary still refreshes the display between trials and logs arrivals and staff assertions. Each pause is a `fault` row by the source's own system actor (`kiosk.PAUSED_BY`) with `source` and `pauses`, and each end of one is a `fault_cleared` row; both are also console warnings, and the rows never carry the `animal` and `file` of an animal's own record's fault rows. A pump that raises giving a charged dose, a trial's or a manual press's, now pauses the kiosk rather than stopping that animal's lane, and the dose keeps its `charged` row, marked `pump_raised`; **since Task 19 it is never received water** (the PI, 2026-12-11, asked in the UI: "Don't count it"; decisions WEL-30; welfare.py changed with that approval): `Ledger.pump_raised` marks it and `Ledger.day` lists it apart as `DayFigures.pump_raised_ml`, in neither received figure, as the console's row and the listing do. A pump with no `fault()` reading cannot say it is clear, so its pause holds for the console's wait, `Settings.pump_retry_s` (ten minutes to start, set at the kiosk's open; the PI, 2026-12-10, decisions WEL-28), and the next dose then tests it. A pump is otherwise read through its optional `fault()`; the reservoir through the service's `reservoir` (`Service(reservoir=)`, none yet: XC-389). A pause the process left open is restored at a restart, with no second row. A lane a person paused stays paused after a pause ends. **Since its Task 19 (2026-12-11), a kiosk host tells wl.works of its animals, faults and restarts** (its field draft, which wl.works accepted as a whole that day; the `labhost` row below): a restart is published until a person acknowledges it from the kiosk page (`link.AcknowledgeRestart`, the thirteenth command only `wlx taskd` acts on; `Kiosk.acknowledge_restart`, a `restart_acknowledged` row); the kiosk frame carries `restarted_at`, the count of pauses the log holds (`pauses`), why the log cannot be written (`log_refused`), and each lane row whether a fault stopped it (`faulted`, from a `lane_stopped` row's `fault`) and its pump-raised water; and a lane's `trial_starts.jsonl` rows carry their instant and lab day (`record.trial_start(started=)`; a rig's are unchanged). Every kiosk test runs on the simulated cage, `tests/_cage.py`: scripted arrivals, departures, swaps, unsure spells, unknown faces, staff assertions, shared drinking, a camera or panel stopping, identity gone, a pump faulting and the reservoir reading empty, on one clock the cage's display moves, with a panel touching for whoever is at the screen at its accuracy | Full headless run against replayed/synthetic inputs |
| `wlx-display` | Task PC (Linux) | Rust (Vulkan through `ash`; WGSL compiled by `naga` at build time) | **The display process, its own program since build E** (design `docs/superpowers/specs/2026-11-20-build-e-display-design.md`; `display/`, a cargo workspace: `shm`, `scene`, `gpu`, `wlx-display`, the test peer `wlx-peer`): owns the animal's screen and draws, every refresh, exactly the screen `taskd` decides, held to `exact` within one 10-bit level on every pixel by the match tests (`tests/test_display_match.py`, on wh-dws0's NVIDIA card and on lavapipe); no task logic and no randomness in Rust. It takes the layout on change and the live numbers per frame through one shared-memory region (ADR-0013), writes the output's mode there, posts a tick per refresh and reports each refresh back. Modes: `direct` (an output through `VK_KHR_display`, the only timing-valid one), `window` (development, labeled), `offscreen` (the match tests; `--paced` for headless pacing), `list`. A crash or stall ends the trial as `FAULT` and pauses the session as the rig (the display section below). On the rig a boot unit starts it (XC-585); on the desktop it is started by hand. **On a screen since 2026-11-24**: its 120 Hz desktop proof passed on the PI's G8 at wh-dws0 with the clocks locked (the display section below); its fallback without present timing does not run yet | `wlx-display offscreen --paced` (headless) and `wlx-peer`; `display.NoOp` in Python for every simulated session |
| `console` | The control box, in a browser on the LAN | Python server + web client | Experimenter UI, live plots, parameter writes, preflight, test screens. **The box authenticates and records the actor** — anybody attached has full access, with visibility rather than a lock (S9a §8); `wl-works` lists devices and links to them, and carries no welfare-affecting action (ADR-0008). **The link exists** (`wl_xcon/link.py`, P4d-1, 2026-09-19): `taskd` holds a `Link` port, drained and published once per trial boundary and never per frame (but for a demo's world, which publishes its screen inside a trial, below, and since the eye-calibration block's Task 12, 2026-12-13, `link.GazeNow`, where the eyes are now, sent from a trial's frames at most every 0.05 s as a copy into a packet made once, never recorded, which `wlx serve` keeps the newest of and sends as its own event, `gaze`: S9a §4.1), whose live implementation (`ZmqLink`) binds a ZMQ PUB socket for `Telemetry`, a REP socket for its commands — `SetParameter` and `Stop`, and since P4d-2b b2a `Pause`, `Resume`, `Mark` (a mark's note), `ScheduleStop`, `CancelScheduledStop` and `ManualReward` (a manual reward: while paused and, in a `wlx taskd` session, between runs and while the return is awaited; since link schema 31 naming one of the sizes the session uses, or none for `reward_correct`), and since P4d-2b b3a `OpenSession`, `CheckRun`, `StartRun` and `EndSession`, and since XC-026 (2026-10-01) `ResumeSession` (wire kind `resume_session`: a stranded session resumed from its record), which `wlx taskd` acts on and a `wlx run` session refuses — which the page sends since b3a-2 — from its forms, and since XC-026 from the stranded banner's *resume session* button, and since engine build C2a, from its Still-needed pane, `ClearOwed` (`clear`: one trial, or the rest, cleared from a condition's count), `Drum` (`drum`: drumming switched for a block or a run) and `Training` (`training`: the training aid *clear*, or the setting that judges only each drummed trial's first answer for a percentage, switched on or off), and since engine build C2b `NextBlock` (`next_block`) and `BackBlock` (`back_block`: the run moved on a block, or back one, by hand), and since engine build C3 `HandBack` (`hand_back`: a setting a person holds handed back to what gives it in the open block), `SetRange` (`range`: new numbers for the draw the open block uses) and `Revert` (`revert`: the run's task settings and drawn ranges taken back to an earlier change of the run, or to its start), and since the pop-out search build (2026-11-07) `Decline` (`decline`: the trainer's hold of the rig's suggestion under a confirmed progression, named by its row's id) and a `NextBlock` or `BackBlock` naming the suggestion it confirms, and since the console settings build (2026-11-17) `SetForm` (`form`: a timing setting switched to drawn on its card, a person's draw of one of five shapes, `task.SHAPES`, staged to the next trial, or a size setting scaled by eccentricity, shape `scaled` with its `factor`) and `SetColor` (`color`: a color setting's hue picked by its set on its card, the one declared choice it names set through `Session.set`), and since its Task 10 `Shaping` (`shaping`: the training switch, on, frozen or the plan's full task, staged to the next trial), and since the console interface rework's Task 4 `ApplyMany` (`apply_many`: 1 to `link.APPLY_LIMIT` values, ranges, draws and color picks, `link.APPLY_KINDS`, each by its own kind's fields with no `by` or `cid` of its own, judged and staged together under the command's required `cid`, or refused whole, a reward size among them refusing it; `Session._apply_many`) and `Withdraw` (`withdraw`: the act of a `cid` taken back while it waits, a `withdrawn` change row for each setting it covered, refused "already in force from trial N" once applied and for a reward size; `Session._withdraw`), and since the pop-out revision's Task 5b `SetChoice` (`choice`: one of a setting's declared choices picked among its box's segments by its words, `link.choice_words`, the one declared choice they name set through `Session.set`; a look's shape among them), and beside them since the setting drawings build's Task 3 `Judge` (`judge`: **not a command** -- an unsent draft's changes, as an `apply_many`'s are, each value through `link._setting` unchanged, with the page's asker id (`link.ASKER`) and its count of drafts and no `by` or `cid`, refused if it carries one; never recorded, staged, fed or written to `warnings.jsonl`; `Session._command` keeps it (`_asked`, the newest per asker, at most `taskd.JUDGE_ASKERS`) right after its listed pass-through, which is unchanged, and `Session._publish` judges one a frame, the oldest-asked asker's, by `Session._judge`, at the next boundary or paused pass after that drain's commands, never inside a trial, and never delaying a command; a running rig answers `paused-only` while `Session.JUDGE_WHILE_RUNNING` is false, as measured; `Service._route` hands one to the open session, and drops one with none open, refusing nothing) — through `POST /commands`, built by the wire's own rules (`link._command_from`), and whose closed session's summary `wlx taskd`'s idle frame carries until the next session opens (telemetry schema 33, `link.SCHEMA`; the summary since 11; since 33 the eye maps and the calibration block, `Telemetry.eye`; since 32 (the paradigms build's Task 7, 2026-12-03; 27 on its branch, and 32 at its merge after the reward structure's 31; the kiosk's 28 and 29 being `Idle.kiosk`, `Idle.kiosk_frame` and `Idle.kiosk_host`) a start's config (`StartRun.config`), the pre-flight's offered configs, each with what the page shows its settings by, and those left out (`Preflight.configs`, each a `link.ConfigRow`, and `Preflight.configs_unread`), the config a run going on from a stopped one would preselect (`Preflight.continues_config`), and the offered task files' declared names and titles (`Telemetry.offered_titles`, `Idle.offered_titles`); since 27 (the setting drawings build, 2026-11-24, 24 on its branch, then 26, and 27 at its merge after the sync box client's 26) each asker's latest answer to an unsent draft on every frame (`Telemetry.judged`, each a `link.Judged`: its asker and count, the trial it was judged before, its state, `judged`, `no-run` or `paused-only`, the warnings applying it would give and clear, and the sentence it would be refused with), at most `taskd.JUDGE_ASKERS`, the oldest answered dropped, and the run's description for the setting drawings (`Telemetry.drawings`, below the Components table); since 26 (the sync box client, XC-460, 2026-12-03) the idle frame says which sync box the rig's sessions take their number from (`Idle.sync_box`: `none`, `simulated` or `HOST:PORT`); since 25 (build E's Task 6, 2026-11-21, 24 on its branch) a session's frames carry what the display showed (`Telemetry.display`, a `DisplayRow`: the refresh and format the run began on, the late refreshes, the reports lost and the frames never taken, in the last trial and the session, and whether the display is alive); since 24 (the rig readings build, 2026-11-21) a session's frames carry its departure's instant (`Telemetry.left_cage_at`) and the animal's Nickname, and an idle frame the offered animals' Nicknames and whether each stranded session is a demo's (`Stranded.demo`); since 23 (the console interface rework, 2026-11-19) each row says what its box needs -- whether it is whole, its step (`task.step_of`), its choices as words (at most `link.CHOICES_LIMIT`, else none), its start, its plain name and sentence, the group whose box holds it, whether it shows as a percent, on the pool's setting its pairings as data (`ParamRow.members`, each a `link.PoolMember`: bit, the odd and distractor colors by name with their sRGB swatches, and whether the value holds it; `taskd.pool_members`), and the change in force on it, the trial it took effect at and who made it, with the warnings it carried (`ParamRow.applied`, a `link.Applied`, and `ParamRow.warned`) -- and every verdict names the command id the page made for the press it answers: a box's command (`set`, `hand_back`, `range`, `form`, `color`; `link.CID_KINDS`) carries a `cid` beside its fields, printable text of 1 to 64 characters decoded by `link._cid`, never by `link._setting`, and `Staged.cid` and `Refused.cid` echo it (`Session._answering_for`, `_answered`, beside `_command`'s listed lines), a staged change carrying the warnings judging it gave (`Staged.warnings`) and a refusal the value refused (`Refused.value`), and the page draws each setting as a **box** (the console interface rework's Task 5, `web._box`; the PI, 2026-11-19, "Small boxes"): `div.box[data-card]` of a head (the plain name with the code name small, or the code name alone; the value in force, and what waits for the next trial after an arrow), an editor (the field between − and + with its unit beside it, every field's unit shown, the drawn side's too, a weighted list's weights `relative`; or the fixed/drawn or fixed/scaled switch and its sides; or a color's set and swatches; or, since the pop-out revision's Task 5b, a setting's declared choices as segments by their words, `ParamRow.choices`, a look's among them, pressed as a draft as a swatch is and sent as `choice`), one status line (what waits and who, the last refusal's value and gist, the change in force from trial N, with a warning, or at rest the limits in short), with Apply and Discard at its right hidden by `visibility` until the script marks a draft, and a `<details class="more">` opened in place, kept open across frames, holding the sentence, the limits with their reasons, where the value comes from, *hand back* and a draw's live numbers, the staged change, the warnings and the whole refusal, and a draw's profile; a box shows a number at its step's decimals or more where the value holds more, a whole setting's with none, and no text passes a box's edge at 1024, 1280 or 1440 wide in Chromium or WebKit (`test_no_text_passes_its_box_at_three_widths`); and since the rework's Task 6 (the PI, 2026-11-19: "i prefer an apply button in each box for making a change") **a box sends nothing until its Apply**: typing, −/+ (Shift ten steps), a switch's segment and a swatch each make a draft the box says is *not sent*, Enter in a field is Apply and Esc Discard, a whole setting's field takes no decimal point, nor the digits after one refused ("12.5" stays "12", *cannot send · whole numbers only* until the field is edited otherwise or left), and a fraction pasted is *cannot send · whole numbers only*; Apply sends the box's one change, or several as `apply_many`, under a command id the page makes, and the box says *sending…*, then the rig's *waiting · you* (its title *waiting for the next trial · you*; another console's *waiting · NAME*), *in force from trial N*, *in force, with a warning*, or *refused <value> · <reason>* with the draft back (an act refused whole by any refusal carrying its id) -- or, an act answered *sent* that three frames (`ANSWER_FRAMES`) pass without the rig's word, *not confirmed by the rig · check the value in force*, the edit a draft again, Discard and Esc letting an answered act go once a frame has come since without the rig's word (never before: Enter then Esc to leave the field keeps the change on its way) -- a refusal cleared once a later change of the setting is accepted; a draft equal to what the box is headed to is none; a draft under someone else's change keeps its value and says who (`data-under`); a bar at the window's foot says "N edits not sent: names · Discard all · Apply all", Apply all one `apply_many` of at most `web.APPLY_ALL_LIMIT` (50, the frame's refusal history) changes, a reward size left out and said to be sent alone; a waiting act offers *withdraw* on each of its boxes, "withdraw all N" where it holds more, its box saying *withdrawing…* until the rig answers, *withdrawn · it never applied* only on a frame that lists the act (`Telemetry.withdrawals`), a refused withdrawal said on them, and a waiting box's head gives what waits its room ("0.30 → 0.50 s", the unit once, after the new value); drafts are kept across frames and tab switches, dropped at the run's end (`data-run`) and on a reload, closing the page with drafts asking once; *hand back*, the training switch, *revert to this* and *lock at* still act at once; since the rework's Task 7 the pool's setting is a **grid** of its pairs (`web._pairings`: the odd one's color down, the distractors' across, each with the rig's swatch, the diagonal empty, a tick per pair carrying its `PoolMember.bit`), its ticks a draft its Apply sends as one `set` of the pool's number, the bits summed, a pair added or taken away live, the box two columns wide and its head saying how many pairs it holds; a task's **group** (`Telemetry.groups`) is one box, `data-card` its title, standing where its first setting would, its editor the group's sentence with each setting's field in place (a percent's `%` beside it, other units left to the sentence) or each field under its plain name, its one Apply always one `apply_many` under one command id, so its *withdraw* takes back the whole group ("withdraw all N"), its draft named by the title in the drafts bar and its section counting each of its settings (`web._group_box`), and since the pop-out revision's Task 7 a group holding special trials' shares (settings in `task.SPECIAL_UNIT`) saying after its sentence the trials it leaves normal, "N normal search", "none normal search" at 100 and the `specials-over-100` warning's words past it (`web._rest`, from the values in force, and while a draft is open from its own fields, `restOf`); a **percent** setting's box (`ParamRow.percent`) shows its value, step and limits ×100 with `%` and the rig's sentences about it in percent (`web._hundred`, a float's noise taken off at twelve significant digits, and `web._in_percent`), its field sending the fraction, the typed decimal's point moved two places (`80` is `80e-2`, 0.8); and each section holding a color card has one **New color…** panel after its boxes, keyed by the section (`web._new_colors`), no color card its own; since the rework's Task 8 the page's top is **one bar that stays in view** (`#bar`, sticky: the state, the trial, the session's right answers, the fluid today and the cage time, `web._bar_nums`, each the strip's own figure, the run's buttons as they were, the last command's answer, the stop's confirm and the mark's note), the session's details -- who, the strip, the signed-in member or the box's name, the next run's task, plan and pre-flight, a scheduled stop -- behind its *session* button, hidden on the Task parameters and Training tabs and shown on the others; the find box, on both settings tabs (`#pfind`, `#tfind`), finds a box by its plain name, its code name, a group's settings' names or a section it stands in; each section's header and each settings tab's label say how many edits are not sent ("· 2 not sent", the page's own, after the rig's counts); every box's *more* opens from a ⋯ in its head's corner, the head says the value in force only while it differs from the field (`data-echo`, `web._echoes`) and a plain name wraps rather than being cut, so a box at rest is three lines and keeps its height as its status changes (`test_a_box_keeps_its_height_as_its_status_changes`); *pin to Runtime*, first in a box's *more*, puts a working copy of it in Runtime's Pinned strip, kept per task in `localStorage` (`wlx.pins.<task>`, every access guarded, nothing pinned until a person pins), the copy `data-pin`, outside every box lookup, a mirror of its box that passes each press and key to it, so a setting keeps one box, one draft and one act; and the demo screen's keys and limits fold to one line, *keys and demo limits*, open the first time this browser shows a demo (`wlx.demo-keys-seen`, every visit a first where the store throws); since the summary and editor rework's Task 1 (the PI, 2026-11-19: "go A") each settings tab is a **summary** of every setting above one **editor**: one line per box (`web._summary`; a group's one, its settings' values joined, but a group of special trials' shares saying only those on in short words, "none" at rest, or "N kinds · M% of trials" where those would not fit, never cut, `web._shares_said`; the PI, 2026-11-20), its plain name and the rig's value as its box shows it (`web._summary_value`: "1.00 s", a whole number's "4", "80%", a draw's "0.5–1.25 s", a pool's "2 of 12", a color's hue or "from pairings", and since the pop-out revision's Task 7 a choice among segments as its segment says it, "Ring" (a look by its kind in people's words, `task.kind_words`; the PI, 2026-11-20), in force and waiting alike, its words whole in the line's title), what waits after an arrow, the marks the rig knows (◆ drawn each trial, ◷ waiting, ! refused, ⚠ a warning; `changed`, `ceiling`) and every state in its title, in its sections in columns, Ceilings last, the sections no longer folding (`wlx.sections.<task>` retired), a section holding a color card ending in a *New color…* line, then a legend; the editor holds every box and each New color… panel, `hidden` but the one a line opens (`openSetting`), with "click a setting above to change it" while none is, the opened setting kept per task and tab in `localStorage` (`wlx.opened.<task>`, `wlx.training-opened.<task>`, every access guarded, dropped once the setting is gone), nothing above the editor moving as a setting opens, a frame patching each line in place, the find box dimming the lines it does not find, the first line within 260 px of the top and every pop-out line above 800 px at 1280 × 800; since its Task 2 the page adds to each line what it alone knows (`markLine`, from the rig's line as the frame drew it, its `data-now`, `data-said` and `data-unit`): ● a draft, the value "in force → draft" read from the box's own fields (`draftText`: a number as typed with its unit once, a draw's two ends, a pool's "N of 12", else "edited"), … sending or withdrawing, ? not confirmed by the rig, ! a draft that cannot send or an act refused together, the rig's ! dropped once a later change clears it, at most two marks in precedence (! ● … ? ◷ ⚠) and then ◆, every state in its title; the columns as wide as the longest plain name a task may declare with a value beside it (two at 1280 beside the demo screen, three at 1440; no pop-out name cut), the lines saying degrees and cd/m² short ("°", "cd/m²"; the box keeps the setting's unit); the find box highlights what it finds, Enter in it opens the first found and "no setting matches" is said where nothing is; ↑ and ↓ step the lines, Enter opens one with its first field focused, and a second Esc returns from a field to its line; the editor area is `div.editing`; since its Task 3 the columns are as wide as the tab's own longest line, its plain name and value in force (`web._line_width`, an estimate in `ch` of its characters' measured widths, never under `web.SUMMARY_FLOOR_CH`), so the pop-out's own settings take three columns at 1280 and the longest plain names two, a section holding subsections breaking between them; where the find box hides the setting opened the editor says "the opened setting is hidden by find · clear find to see it"; and Runtime's Pinned strip is a summary of the pinned settings' lines (`#pinned`, each its tab's line's mirror, marks and draft included) above an editor of its own (`#pinned-editing`), a click opening the setting's mirror box there, one at a time, kept per task (`wlx.pinned-opened.<task>`); and the page patches box by box (`patchCards`), a box with a draft, its act out or a field focused keeping its editor's nodes, its untouched controls following the frame, its head, status line and *more* taking the news, and a frame waiting whole only while a pointer is down (the 600 ms sends of a field and the arrows, *change the range*, a drawn side's *apply* and a swatch's send on its click are gone; `test_a_press_during_frames_acts_once`, in Chromium and WebKit); since 22 each card says whether it offers the timing switch, *fixed* or *drawn*, on a live setting in seconds (`ParamRow.switch`), and since the drawings' try-out revision's Task 2 (2026-11-28; its plan's Ruling 4) on a live setting of numbers the task or a block of any of its plans draws, whatever its unit, and on a ring's turn (`task.turn_settings`, an array's `phase`) whatever gives it, a fixed start included (the PI's answer 1 of 2026-11-28) (`Session._drawable`), so "Array layouts" (`array_rotation`) holds a list of ring turns a person sets, its drawn side offering every shape but non-aging, a wait's shape, which only a setting in seconds is offered and accepted (`web._drawn_side`, `Session._form_new`), a person's draw keeping on a repeat the repeat of the draw it replaces, the open block's or the task's (`Session._replaced_repeat`), a ring's turn no draw gives kept, a timing setting's fresh whatever its task declares, and a direction's written, judged and said from 0 to 360 as a declared draw of one is, and the shape in force for its drawn side, a person's draw or the open block's (`ParamRow.shape`), a person's draw is a card's source `form`, and a staged row may be of kind `form`, and a card whose shape is in force carries its draw's profile, the density as bars and the hazard against flat (`ParamRow.profile`, `variation.profile`: arithmetic of the declared distribution, not a measurement, cached by distribution and built between trials; drawn on the card as inline SVG, `web._profile`) (the console settings design's §3), and each card says why each limit its setting declares stands, in one line beside its range, a fraction's "a fraction is at most 1", or *no limit* (`ParamRow.why`, `task.limit_reason`; the design's §4), and a size's card offers *fixed* or *scaled* (`ParamRow.switch` `scaled`, a factor field sending `form`) and a scaled size's or an object window ratio's card what it gives each object in degrees, made by the rig (`ParamRow.gives`; the design's §5), and a color setting's card its set, its hues as named swatches on the sRGB standard, approximate and saying so, and its saturation and luminance levels, each by its setting with the light's cd/m² (`ParamRow.color`; the design's §6), and a value that is a look or a color travels as the rig's words for it, `value` null, on its card and a staged row (`ParamRow.words`, `review.appearance_words`; XC-420), and each card its section and whether it differs from the task's start (`ParamRow.section`, `task.section_of`, `ParamRow.changed`), which the page lays out in sections with a find box on top, since the summary and editor rework the sections of each settings tab's summary, which no longer fold (`web._sections`; the design's §7; TSK-76), and the training switch (`Telemetry.shaping`, `""` for a run with none, and `Telemetry.full_task`, whether the plan declares a full task; a card the switch holds says `frozen at` or `full task at` its value, source `frozen` or `full`) on a **Training** tab of its own, holding the switch, *on · frozen · full task* (*full task* grayed saying why where the plan declares none), the trainer's panel and the cards of every section under `Training` (`task.TRAINING_SECTION`), which the Task parameters tab no longer holds, the Runtime tab keeping one line, `training frozen · stage Crowd · Training tab` (`web._shaping`, `_training_params`, `_runtime_shaping`; the design's §8; TSK-77); since 21 every frame, idle or running, says whether it is a demo's (`Telemetry.demo`; `Idle.demo`, a demo service's), an idle frame whether a demo can be opened there (`Idle.gaze`), and a third kind of message, `Drawn` (phase `drawn`), carries a demo session's screen whole, published by its world inside a trial on the trial's first frame, on a change and at least once a second, and blank at its end: the `screen.Screen` in its wire form (`screen.to_wire`, each block by its class name from a closed list), the windows as the trial placed them with an array's target's flagged, what could not be drawn outlined saying why, the setup's viewports, housings and field edge, each eye's share of the vergence offset, and the keys (demo mode §3.7-§3.9); `wlx console` skips a `Drawn`, counting it alive, and says DEMO on a demo's frame; since 20 the rig's suggestion under a confirmed progression (`Telemetry.suggestion`: its `suggested` row's id, which an answer names, the move, the stage it was judged in and the one it suggests, and the bar's numbers as they read now), and beside it its suggestion to widen the task's pool of pairings (`Telemetry.widen`, a suggestion of move `"widen"` with no stage to go to), and, for the trainer, the open block's staircase at its level and whether a person holds its setting (`Telemetry.staircase`), the stage's last answers, in a window only a stage change starts afresh (no hold and no change of the pool clears it; the build's final fixes), the wrong ones and the trials left out of them by outcome, and the bar to move up as it reads (`Telemetry.bars`), and the pool's pairings in its declared order with its value (`Telemetry.pool`), all shown since the pop-out search build's Task 7 on the *Training* panel, the Runtime tab's until the console settings build's Task 10 moved it to the Training tab, whose *Move up* and *Move back* send `next_block` and `back_block` naming the suggestion they confirm and *Hold* a `decline` naming it, *lock at* holds the staircase's setting with a person's `set` (*hand back* resumes it) and *add* widens the pool with a `set` of its value plus the pairings ticked, and whose pre-flight check sends the stage picked, as the start does; since 19 each setting's card says where its value comes from in the open block (the task, the run, its conditions, a draw, in the rig's words with the numbers a person may change live, or a person) and names the conditions of the run's plan that set or draw it, each staged change, a hand-back, a live range and a revert's among them, says its kind and names the conditions it will override, or a range the blocks it reaches, before it applies, the frame lists the moments of the run a revert can go back to, the run's start always among them, each with what a revert to it changes, and it says which settings a person's change keeps trials out of moving up by (engine build C3's spec §6; XC-418); since 18 a setting whose value is a whole position, a `task.Polar`, or an (x, y) pair where the setting's choices declare one, travels as the rig's words for it, eccentricity and direction first with its (x, y) beside them, `27.236° at 45° · (x, y) (20, 20)`, the review report's (`review.position_words`; since 2026-10-30 every direction from 0° to 360° and none at eccentricity 0, `0° · (x, y) (0, 0)`, the PI's "0 to 360 everywhere" and "Empty at center", in the same words and schema; a setting whose value is a number is shown as the number it holds, even one a task uses as a direction, which the load check warns of outside 0 to 360, `direction-outside-0-360`), on its parameter card with no input, on a staged change and on the changes feed (any other value that is neither a number nor a word is shown as written with no input, so the page and its controls always render), and on the parameter and staged lines `wlx console` already had, which still shows none of schema 16's, 17's and 19's additions (XC-387); the PI, 2026-10-19, "Polar first, x-y allowed", STE-30; each stimulus's and window's position is XC-401, after XC-399) — each checked where it is decoded — and, given a third endpoint, a PULL socket for an operator's mark signal, which the trial loop checks once per frame (ADR-0003's transport, untouched: a third socket on the same link), and, given a fourth (demo mode §3.8), a PULL socket for a demo's pointer reports, bound on loopback whatever `--link-allow-remote` says and keeping only the newest waiting (ZeroMQ's `CONFLATE`, at both ends, since the demo build's review, M1), which a demo's world reads up to `pointer.DRAIN` a frame into one buffer (`ZmqLink.gaze_into`; `ZmqGaze`, its PUSH sender, never blocks). `ZmqConsole` is the other end. Reached today by `wlx run --link PUB,REP` or `wlx taskd --link PUB,REP` and a terminal client, `wlx console --sub PUB --req REP --as WHO`. **The browser console exists** (P4d-2b slice b1, 2026-09-26, read-only then; the box's writes since b2a and its session forms since b3a-2, below): `wlx serve --link PUB,REP --http HOST:PORT --health-token-file PATH` is its own process — a stdlib `ThreadingHTTPServer`, one `ZmqConsole` on a telemetry thread, server-sent events to each browser from a bounded queue, and every pane rendered in Python (`web.py`) so the page's script only swaps fragments. The wl-works fonts are bundled and served by the box, so the page never reaches the internet (PI, 2026-09-26). Reads are open to the LAN. **Writes come from the box** (P4d-2b slice b2a, 2026-09-28): `POST /commands` is accepted only from a loopback peer, with a `Host` naming loopback, the page's own `Origin` and `Content-Type: application/json` (spec §2), and recorded as the box's actor map (`{"kind": "box", "name": …}`) and shown as `NAME (box, unverified)`; every request is answered only when its `Host` names this console (`--allow-host` adds names). `wlx serve` owns each socket on one thread — a read-only telemetry thread, a command thread whose REQ socket waits for `taskd`'s acknowledgment (*sent*, *not delivered*, *busy*), and a mark thread that sends the signal ahead of every command. **A demo is steered and drawn here** (demo mode §4.4-§4.5, 2026-11-14): given `--link`'s fourth endpoint, `wlx serve --link PUB,REP,MARK,GAZE` takes a demo's pointer reports, `POST /gaze`, gated exactly as `/commands` is (`_writer`, the write checks factored out of `_command`, never `may_write` alone), answered 409 while no demo session runs; one page steers at a time, kept until it lets go or is quiet for `serve.STEER_HOLD_S`, and a gaze thread of its own owning a `link.ZmqGaze` pushes each report, packed as `pointer.MESSAGE` and numbered with `wlx serve`'s own rising count, with the non-blocking send. Each `Drawn` the telemetry thread reads goes to `Hub.offer_drawn`, never `offer`, and is drawn with the exact drawer on a thread of its own (`demoscreen.Drawer`), each drawing sent to every stream as its own server-sent event, `drawn`, in order and apart from the frames, with the key list for its screen's keys (`web.demo_keys`), a stream that connects being sent the latest. **The page shows and plays a demo** (demo mode §4.1-§4.3, §4.6, its Task 9): DEMO in the header on every demo frame; while the frame says demo, the demo screen in place of the replica pane, showing only a drawing of the session the frame is, opened full-window by F, a click or `#demo` and closed by Escape, under it the last trial's outcome and the key list (the number keys' inputs, B, Escape and §3.3's limits, `web.DEMO_LIMITS`); the pointer turned into degrees from the drawing's own eye group, `atan(x_cm / D)` per axis, and posted to `/gaze` at most once an animation frame while it moves and at least every `web.GAZE_EVERY_MS` (`demoscreen`'s one definition) while still, one in flight, with the page's random id and a rising `seq`, a 504 or 503 (no rig connected to the gaze endpoint, or the gaze thread busy; never between runs since the demo build's review, M1) said quietly and the reports kept going; the number keys and B only over the drawing or in the full window, never while typing in a box; Escape or the page going away a `release` (`fetch` with `keepalive`); a page that may not write sees the drawing and no dot; the CSP admits `data:` images, the drawing's PNGs, and nothing else. Its New session dialog offers a demo service `testmonk` alone, the departure and the id (`demo-YYYYMMDD-HHMMSS`) filled with the clock's now, and on a rig service whose idle frame says `gaze` and offers `testmonk` a **demo** box that fills the same and locks the subject, grayed saying why otherwise; the open sends `demo`, a boolean on the wire since this build (`link._command_from`, absent false). A stranded demo in a rig's demo folder says so (`Stranded.demo_folder`, schema 21, XC-504): the page and `wlx console` say it holds up only another demo, and *new session* stays live beside it. Writes from people signed in to wl-works are b2b slice 2, below. **The kiosk's page** (the kiosk plan's Task 18; the kiosk design §5.8): `/` serves it in place of the console while the idle frame carries a kiosk (`Idle.kiosk_frame`, wire schema 29, built by `Kiosk.frame` at housekeeping, never in a trial: rebuilt when the session log is written or once a second, the camera image from `Identity.frame()` every 2 s, at most 256 KiB, the animals' own files re-read every 5 s), and its open form, each `KioskOpen` setting a box (`kiosk.SETTING_FORMS`), on a service that can open one (`Idle.kiosk_host`); its own fragments on the same stream, each event saying its page's kind (`web.page_kind`) so a page of another kind loads again. Its presses are the wire's: `lane` (a run command for one animal's lane, the person carried inside), `enroll`, `assert_animal`, `end_assertion`, `edit_assignment`, `approve_assignment`, and `open` with its `kiosk` block; the box's own page sends them, and `wlx serve` refuses them from a page signed in to wl.works (`serve.KIOSK_AT_THE_BOX`, XC-666). An unapproved assignment shows its pre-flight as its lane's start would take it (`Kiosk._preview`, once per version, at housekeeping, on a session built and never opened). The service wraps any kiosk identity in `identity.Asserted`, so staff can say who is at the kiosk on real hardware. It is dark by default with a switch kept in the browser (`wlx.theme`), on the lab's dark surfaces (`web.LAB_DARK_CSS`, which the whole console takes in XC-664) | Runs against a fake `taskd` (`link.Simulated`), or a real one over loopback sockets |
| `neurofeatd` | Acquisition PC | C++ | SpikeGLX `fetchLatest` on the filtered AP stream -> MUA features -> ZMQ PUB | Synthetic feature publisher |
| `rhxfeatd` | Intan host | C++/Rust | RHX Spike Output socket -> features -> ZMQ PUB; bounded reader | Synthetic spike-raster publisher |
| `labhost` | Task PC | Python | The pull-only endpoint wl-works polls — **a surface of `console` since 2026-09-19, not its own process** (S9a §7): same server, separate path, separate auth. Served as `GET /health` by `wlx serve` (`health.py`, P4d-2b b1): `HealthResponse` schema 1, contract-tested against wl-preproc's own model; a bearer token read from a file outside the repository, compared with `hmac.compare_digest`, one `401` for every credential failure — the rules of wl-preproc's `responder/handler.py`. Exactly one reading is featured, the most urgent (PI, 2026-09-26), because wl-works shows only the first. **Five readings are a contract, read by key** (the rig readings design, 2026-11-21): `session` (the bare session id), `subject` (the animal ID, `animals.animal_id` of the folder; the Nickname is never sent), `session_kind`, `task` and `out_since` (the recorded departure, `Telemetry.left_cage_at`, ISO 8601 with its offset); with no session open, a stranded animal's `subject` and `out_since` alone, so nothing attaches; a demo publishes none. The rig's appendix of the lab-host protocol, `docs/ops/lab-host-protocol-rig.md`, says each one's presence and absence; every other reading is display. **A kiosk host** (the kiosk plan's Task 19, 2026-12-11; its field draft, accepted by wl.works that day): while a kiosk is open, `/health`'s readings are the kiosk's -- `session`, `kind`, `cage`, `group`, `subjects`, `subject`, `state`, `paused_since`, `resumes_at` and `restarted_at` read by key, each open animal-day's water for display -- and its verdict is `health._kiosk_verdict`'s table, `down` for one answer after a pause that opened and cleared since the last (`wlx serve` keeps the count it last answered with, `Hub.pauses_answered`, and before a session's first answer the count in its first frame received, `Hub.pauses_first_seen`), and `down` when the kiosk's water cannot be read for want of `--kiosk-root`, and `down` when `--kiosk-root` holds a kiosk session open on disk that no frame has named for `--stale-after`, counted from serve's start while it has no frame and otherwise from the first answer that saw it unnamed (`listing.Listing.open_sessions`, `serve.Hub.unnamed_for`, `health._kiosk_unsent`; XC-679); a kiosk page that cannot be built gives these rows live state, not the last page built (`kiosk.Kiosk.kept_frame`); a rig's body is unchanged byte for byte (`tests/fixtures/rig_health_a5f1b819.json`). `wlx serve --kiosk-root DIR` serves `GET /sessions?since=&limit=` behind the same token (`listing.py`, `listing.Listing`): wl-xpreproc's `{"cursor", "sessions"}` paging, one entry per kiosk session with a `subjects` entry per (animal, lab day) and a `days` entry per lab day, read from the rows on disk alone -- each session log read on from where it was last read, each lane's `trial_starts.jsonl` by `record.whole_lines` -- so a received total never falls; the cursor is the process's own counter, and a `since` it did not give (an earlier process's, which may number the same changes lower) lists everything again. Without `--kiosk-root`, as on a rig, `GET /sessions` is `404`. **The kiosk's appendix of the lab-host protocol**, `docs/ops/lab-host-protocol-kiosk.md` (the kiosk plan's Task 20, 2026-12-11; wl.works' Appendix C), says each reading's presence and absence, the verdict table with wl-xcon's own `down` rows for water unread (row 7, accepted by wl.works 2026-12-11; `subjects` then absent, read as unknown) and for a kiosk open on disk that no frame has named for the stale wait (row 0, accepted 2026-12-11; its stale wait added after and accepted by wl.works 2026-12-12), the listing's fields, the first listing after a `wlx serve` restart relisting every session, and what a kiosk cannot report: an unreachable kiosk looks idle | Contract tests |
| `syncbox` | Task PC | Python | **The sync box client** (XC-460; design `docs/superpowers/specs/2026-12-03-sync-box-client-design.md`, approved by the PI 2026-12-03 with its welfare items 1 to 5, and his answer for a resume the box cannot confirm, "Carry on, with a warning"; built on `jan-path`, and the built `Service._open` returns to him for his welfare review before the merge): a real session's number, `YYYY-MM-DD_NN`, comes only from the sync box, which mints it. `wl_xcon/syncbox.py`, standard library only, has three forms with one face (`open(request_id)`, `close(session_id)`, `current()`, `address`), each failure a `Refused` (a plain sentence, the box's status, and `unknown` where the box may have acted): **`Http`**, the real box, wl-sync's endpoint as read in its source (`GET /session`; `POST /session/open` and `/session/close` with the box's bearer token, read from its file at every call and never put in a message), resending on no answer, a 503 or a 500 with the same body, every bound a setting (default, unmeasured), its reply bound a deadline over the whole reply, never a limit on each read (`_Deadline`; the ruling of 2026-12-03), and its connection bound one budget over the name's lookup, run on a worker thread waited on within it, and every address the lookup gives (`_connect`; the ruling of 2026-12-03 on the whole-build review's I1), so a try waits at most `connect_s + reply_s`, the lookup included; a rig is best given the box by IP address, which needs no lookup; **`Simulated`**, wl-sync's rules in process (one above the day's highest folder, a resent open by its `request_id`, a close by its id, `closed` on a missed close, the `_99` limit), with faults to take in order; **`Absent`**, used when no box is named, refusing every call. `usable` is the number's whole check. **The rig talks to the box only when no session is open in the service** (the design's §2): before an open's session exists, after a close, before a resume, and once at startup; nothing in `taskd.Session`, a run or a trial calls `syncbox`, so no frame waits on it, and `POST /session/open`, which closes whatever session the box holds, is never sent while a session is open or stranded here. **On `wlx taskd`** (the plan's Task 2): `--sync-box HOST:PORT` (with `--sync-token-file PATH`, required) or `simulated` names it, `--sync-connect-timeout`, `--sync-reply-timeout`, `--sync-attempts` and `--sync-retry-gap` bound a real one (2 s, 10 s, 3 and 1 s by default, each said "(default, unmeasured)" on the startup lines; `service.SYNC_BOUNDS`), every one refused beside `--demo`, a token file or a bound refused where no real box is named (`service._sync_refused`); `Service.sync_box` is the box, `Absent` by default; the startup lines say which box and ask it once which session is open, a box that cannot be asked a warning, never a refusal, and a session it holds that is not stranded here warned of (`service._say_sync_box`); the idle frame says which box (`Idle.sync_box`, telemetry schema 26). **The open** (the plan's Task 3; welfare-listed, below): a real open sends no number (`OpenSession.session_id` `""`, a typed one refused), and `Service._open` asks the box last (`Service._sync_open`), the number checked whatever the box (`usable`, one folder name, free under `--root` and `--demo-root`, a used one refused and the box told to close it), a lost answer's `request_id` resent by the next open (`Service._sync_request`), a session the box closed to open this one a warning on its feed, and each exchange one row of the session's `xcon/sync_box.jsonl`; a demo never asks; the New session dialog shows which box where the id was, and with none named disables *open session* but for a demo. **The close** (the plan's Task 4): once an End has recorded a real session's return and closed it -- the open one, a stranded one, one astray in the demo folder -- the box is told to close its number (`Service._ended`, `Service._sync_close`), the exchange a row of that session's `sync_box.jsonl`; a box that cannot be told is a warning on the idle feed that its next open closes that session, one that says it was not open a note naming the one it holds, and neither changes the end; an End that ends nothing, an end awaiting its return, `wlx taskd` stopping, a demo and a stranded number no box gives tell it nothing. **The resume** (the plan's Task 5): once every refusal `Service._resume` has is passed, and before `Session.resume` writes, the box is read (`GET /session`, `Service._sync_read`): naming this session, the resume carries on; naming another, it is refused, saying which, nothing written, and End session still offered (*my call*, the design's table); holding none, not answering, or none named, it carries on with a warning on the session's feed that the box cannot confirm it (the PI, 2026-12-03: "Carry on, with a warning"). The exchange is a row of the session's `sync_box.jsonl`. `_resume` is not welfare-listed. | `Simulated`; `Http` against a stub and, in `tests/test_syncbox_contract.py`, against wl-sync's own endpoint |
| `eyelamp` | Task PC | Python | **The one rule on when the lamp at the animal's eye may be lit** (XC-958, XC-973; the contract with wl-xgaze, its part 7). **Welfare-relevant: the PI approved its rules as built on 2026-12-26 and kept it off the protected list** ([the record](welfare-list-proposal-eye-lamp.md)). It has run against a stand-in only: a real eye tracker and lamp are tried before the first animal (XC-1000). **A person's last word decides** (`Permission`): it may be lit only while the last word is a named person's that the head is fixed, in this session, for this opening of it; any named person may say it, from any console (the PI, 2026-12-26). A release, an End, another session, a head the box no longer knows and a refusal are each a word that ends it, whatever is open or known; a "fixed" counts only if none came since the page its person clicked on was drawn (`Gate._clicked`, on the form's open too; the click carries its page's own number, a `PageShown` made only where the request is read, `link._confirmed`). The last word is one file for each eye tracker (`~/.wlx/eye_tracker_order.<address>.word`), whatever the session. **One door for light** (`Wire.ask`, which every wire is built on): it judges a request by what it says, and one that could light a lamp goes no further without a pass made for exactly that request, once and for 5 s (`Permission.lets`); for the lamp at the eye the pass is made with the permission itself, from a person's checked click. **All that begins or ends the permission is here** (`Gate`, on which `xgaze.Tracker` is built), with the reading of its `state` (`State`) and of what an answer proves (`taken`: only `lamps_dark` true is a word that the lamps are dark). **What lights waits for the disk, what darkens never does**: it holds in memory, is sent at once and is written beside that (`Beside`), again until the disk takes it, with an alert until then. **A word that darkens is "asked" until the tracker confirms it** (`Permission.unproved`, `Gate._proves`; `dark` in the word's file): by a `state` asked after it that shows the lamp off, and nothing held there that could light it again. Until then the page says that the lamp may still be on, and each start sends "free" again and goes on; a null answer stops the repeats of that run, and confirms nothing. **After a restart of `wlx taskd` no permission counts by itself**: a person is asked whether the head is still fixed, no trial reads the eyes until then, and the lamp stays as it was for **`UNASKED_S`, 10 minutes, at most, resumed or not (the PI, 2026-12-26; each rig can set another, or `none`, by `wlx taskd --eye-lamp-limit S`; for a wl-xcon that is gone for good the lamp stays on until the session is closed, the PI, 2026-12-25)**; then "free" goes, by "wl-xcon", with an alert. Two clocks count it, from one restart to the next too, and the one that says longest holds: a computer that slept has used it up, a clock set back adds nothing, and after a restart of the computer (`this_boot`) none is left, unless no start had begun the count: then the first start gives the whole time. So the count, once begun, never gets longer. **A last word that cannot be read or written leaves no time at all**, whatever the limit. **No start that names an eye tracker fails with a lamp left lit** (`service.run`, `_go_dark`): without its disk or its lock it starts, darkens, lights nothing and says why on the page; whatever else ends it before its first pass, a demo it waits for, or a start that hangs past the limit, "free" goes, **but only where this computer's own last word is that the head is fixed, cannot be read, or darkens and was never confirmed** (`Gate.no_start`): otherwise the lamp may be lit for a session of another computer. **A start that does not name the eye tracker** sends nothing, and warns on the terminal and on every page of a lamp this computer lit and never confirmed off (`xgaze.left_lit`, `lamp_left`), until a person says, by name, that it is off, or a start with the eye tracker confirms it. Such a start says "off" once the disk has the word that says so (`Gate.kept`), or says that it has not. A person's Ctrl-C sends nothing, as at any time, and a command line that cannot be read names no tracker. **While `wlx taskd` is not running nothing of ours counts the time**: by the contract the lamps then stay on until a person closes the session (7.3 point 8), and only wl-xgaze's own limit holds, every lamp dark after 60 s of silence of its own programs towards the box (7.3 point 4). **One program for each eye tracker** on a computer, whatever the account (`only_one`, a lock by its address in `xgaze.LOCKS`): a second `wlx taskd` is refused, saying who holds it, and sends nothing. **`uncovered`** says what must go dark for what a `state` shows, whoever's session it is, and **`Keeper`** sends it, on a thread no trial waits for, there from the start and looked at before each trial, until a `state` asked after it proves it. **An End sends "free" first, every time, and `close` after it** (`ends`, `Keeper.step`): the lamp waits for no `close`, and a `close` for no more than one answer to "free" and one `state`. "Free" is repeated until it is answered or a `state` asked after it shows it taken; a `close`, however often it is repeated, voids nothing that was seen of the lamps. **`lamp_word`** alone says "off". **`Orders`** numbers each request that acts: always rising, one file for every process of the computer (`~/.wlx/eye_tracker_order`), so what lights and arrives late is refused by the tracker; with no room on the disk nothing that lights is sent, and what darkens has numbers stored ahead (`SPARE`). `REPEAT_S`, `WATCH_S`, `LOCK_S`, `PASS_S`, `NO_START_S` and `KEPT_S` are engineering defaults, unmeasured; `TOO_OLD_S` is the contract's | `tests/test_eyelamp.py`: random orders of presses, lost and late answers, silences, power cuts, lost numbers and kills of our program, against a stand-in that can hold a lamp lit and a model of its own of what people said |
| `xgaze` | Task PC | Python | **The session with the eye tracker, wl-xgaze** (XC-958; part 7, agreed 2026-12-25): what a person says of the head, the lamps' state, and whether an eye can be trusted before a trial. `Tracker`, one per `wlx taskd --eye-tracker`, is a state machine passed over between trials (`turn`), never in one; it asks `eyelamp` whether a lamp may be lit and decides nothing of it. **What lights a lamp** (`open`, `head` "fixed") goes once, on a person's own act, never queued or repeated; without an answer its connection is closed for good and `state` is looked at instead, until it is too old to be taken. The form's choice is the confirmation; nothing goes before our own open went through (`Service._tracker_opened`), nor for a demo or a cage session, and **an open that answers a far departure's question never sends the form's head**: the person is asked again. Any later "fixed" names what its page showed (`TrackerCommand.confirmed`), and is refused if anything changed since. **Before each trial** (`before_trial`, from `Session._tracker_ready`): go, wait, or our ordinary pause with a warning; only a task that reads the eyes waits for them, without a time limit (the PI, 2026-12-26), and **such a trial ends as `tracker_lost` on the frame after its permission ended** (`taskd._while_permitted`, one attribute read a frame). **No traffic in a trial but what darkens.** By the contract, Stop, a lost console and our own shutdown send nothing: the lamps stay until a person closes the session, and whoever stops `wlx taskd` reads so. `xcon/eye_tracker.jsonl` is its record (`docs/pending-wl-preproc-amendments.md`). **A sign stands at the top of every page for as long as a session is not closed** (`standing`), with its animal and since when, also after a restart, since its behavior lamps come back by themselves without a time limit (the PI, 2026-12-25); and each control that turns a lamp off says that it turns off all of them. **A refusal is shown in the tracker's own words, whole, also for a reason not known here.** A session whose `close` was refused counts as open there until the tracker says otherwise; where that `close` had `over`, a button closes it without (`close_unfinished`), and its recordings there are then not marked complete. A `close` answered with "no session is open", by the tracker or by `xgaze-run` without one, is done (wl-xgaze, 2026-12-27); it says nothing of the lamps. A refused `close` with `over` has closed the session all the same, unless that was not recorded since a restart of the tracker; a refusal may name no word (`ok` false, `why`), and an `open` refused so may have been taken, so `state` says. No `close` goes unseen, while `state` is silent, for a session before the one opened since. `xgazesim.Simulated` stands in for the tracker, by the contract's text at wl-xgaze's `2419076`; its program there has none of part 7's commands, so any other address is refused (XC-971), and `tests/test_xgaze_wire.py` tries the wire on it where it is there. **Its times** (`LOOK_EVERY_S`, `LOOK_FAST_S`, `STATE_S`, `REPLY_S`, `DARK_SAID_S`, `SILENT_LOOK_S`) are engineering defaults, unmeasured, but for the first two, which the contract gives; `STATE_S` and `REPLY_S` are `wlx taskd` settings. The console's part is `Telemetry.tracker` and `Idle.tracker` (`link.TrackerFrame`, schema 34) and the `tracker` command | `tests/test_xgaze.py`; `tests/test_xgaze_service.py`, through `wlx taskd`; `tests/test_xgaze_page.py` and `tests/test_page_browser.py`, the console |
| `xgazelink` | Task PC, console | Python | ***The head is released*, and an End, past the trial** (XC-973): commands are read between trials, so `wlx taskd` listens for these two on a socket and a thread of their own (`Listener`), beside the command socket and at a port the system picks (`TrackerFrame.release_port`); `wlx serve` sends them there first (`Releases`) and answers *sent* only where the rig says that the eye lamp is off. Nothing that can light a lamp is taken there. `ANSWER_S` is an engineering default | `tests/test_xgazelink.py`; `tests/test_xgaze_service.py`, in a trial that never ends |
| `xgazelive` | Task PC | Python | **wl-xgaze's live samples, read** (XC-971; its format version 1, read at `2419076`): both eyes at each image pulse, and each eye's `pulse_mark`. A sample used though its pulse is in doubt is counted for its eye (`LiveSource.doubted`), and **a trial with one from its start to its end has the eye named on its line, `eyes_in_doubt`** (`taskd.Session._play`, two reads a trial, none in a frame). **No session is given it yet**: `--eye-source xgaze:…` is refused | `tests/test_xgazelive.py`: wl-xgaze's own examples, and the way to the trial's line through `wlx taskd` |
| `handoff` | Task PC | Python | **The two files that hand a session to the data pipeline** (XC-356; design `docs/superpowers/specs/2026-12-13-session-manifest-design.md`; the contract is wl-xpreproc's): `session_manifest.yaml` at the session folder's root, written as a session opens or resumes (`Service._announce`, by `Service._routed` after the welfare-listed `_route`, from `config.json`'s `manifest` key), which makes the folder a session to its watcher; and `xcon/DONE`, the size and BLAKE3 of every record file, written once a session has closed (`Service._hand_over`). **`DONE` comes after the record's last row and nothing it lists changes after**: `Service._ended` owes it to each session whose return that End recorded, once the sync box's answer is in `sync_box.jsonl`, a stranded one's too, seen to have left the stranded list after the welfare-listed `_close_stranded` returned; only a closed session gets one, and none is written if a file changed while it was read. SQLite files are left out (XC-357). **Between sessions only, but for a kiosk's whose camera's logs are copied in** (below; that process may run beside a later session's trials, at the lowest priority, its cost unmeasured: XC-937): a slice of at most `SLICE` bytes to a housekeeping pass, in a pass that took no command, with no session or kiosk open, so nothing of it is in a run and an open waits for one slice at most. A refusal (a full disk, a folder gone, no `blake3`) is a warning on the feed saying what to do, changes no open and no end, and is tried again by the next start (`owed`) or by `wlx hand-over FOLDER` (`--again` after a repair by hand). `expected_systems` is the New session dialog's ticks: the rig file's `systems`, its `systems_ticked` ticked, a simulated sync box never, until the box can be asked (XC-740). A demo writes both, with no systems; `wlx run` writes neither. **A kiosk session** (XC-678; wl-xpreproc's kiosk intake design §5) writes a manifest for each animal that had a lane, in its own folder, under the kiosk's one number with `animal_folder` and the kiosk's open as `started_at`; after the close, each animal's `xcon/DONE`, a drinker's too, and `kiosk/DONE` (`write_kiosk`). An animal whose record is behind (`behind`: lane rows the session log carries and its files lack, or a `doses.jsonl` a fault row names that lacks a dose row the log holds) gets no `DONE` until a later lane mends it, said on the feed (`said_behind`). Every regular file is listed, dotfiles too, but SQLite; our own temporary file a power cut left is removed first and said in `handoff.jsonl`; a link is refused, named; the camera's picture logs are copied in just before `kiosk/DONE` (`picturelog`, below), and then the whole hand-over is a process of its own (`Apart`); one process at a time writes to a kiosk session, by a lock on its `kiosk/` folder (`_alone`), and a `DONE` that is there is never written over but by `--again`; the kiosk lists `syncbox` as a rig would (`Service._kiosk_systems`) | `tests/test_handoff.py`: sessions through `Service.step`, read by wl-xpreproc's own watcher and verifier |
| `picturelog` | Task PC (the kiosk) | Python | **The kiosk camera's logs of its pictures, copied into a closed kiosk session's folder** (XC-933; the kiosk design `docs/superpowers/specs/2026-12-06-kiosk-several-animals-design.md` §5.4b; the format is wl-xarcade's): each log whose run overlaps the session, from `wlx taskd --kiosk-pictures`'s folder to `kiosk/pictures/<run>.csv`, up to its last whole line, with a `picture_log` row of the session log for each and one for a folder not given or not readable. **After the `closed` row and before `kiosk/DONE`**, in a process of its own at the lowest priority (`handoff.Apart`), which the service never waits for. It raises nothing: what is wrong is in the row, and a sentence for the console. Bounded by `WORK_S` seconds and by `SPARE` bytes left free | `tests/test_picture_logs.py`, on logs wl-xarcade's own program wrote |
| `software` | Task PC | Python | **Which wl-xcon made a session** (XC-340): `name`, `version`, `commit` and `clean` (whether the files the program runs, the package, `pyproject.toml` and `display/`, are exactly that commit's), and no path, branch, computer or person. Taken once, as `wlx taskd` or `wlx run` starts (`take`), by asking the checkout's own git, never the network, within `BOUND_S` seconds in all; an opening only reads what was taken, so it waits on nothing. Written as `software` in `config.json` at the opening and on every run's start row in `runs.jsonl`, a kiosk lane's too, and on a kiosk's own `opened` and `restarted` rows: a session resumed by another version is told by its later runs' rows, `config.json` staying the opening's. What cannot be known is null, with one warning on the console as a session opens or resumes. **Not covered:** whether the display's built program is of that commit | `tests/test_software.py` |
| `identity` | Task PC (the kiosk) | Python | **The kiosk's input of who is at the screen** (the kiosk design `docs/superpowers/specs/2026-12-06-kiosk-several-animals-design.md` §5.3, approved 2026-12-06; its plan's Task 1): an apparatus beside the card, the pump and the sync box. `wl_xcon/identity.py`, standard library only, gives every form one face (`Identity`): `latest()`, the newest `Reading` (`seen` one of confirmed, nobody, unknown face, several faces; the confirmed animal and its confidence; `at` on the host's `CLOCK_MONOTONIC`; `source` `camera` or `staff_asserted`, with `by`), **a reference to a reading already built, allocating nothing**, since a kiosk reads it each frame of a trial; `drank(dose)`, who was seen drinking a dose, `None` until answered (§5.5); `frame()`, the latest reading's camera frame; `alive()`. **The forms**: **`Simulated`**, a script of `Step`s played by an injected clock (arrivals, departures, swaps, unsure spells, unknown faces, several faces; an unknown face carries `SYNTHETIC_FRAME`), the simulated cage's camera; **`Keys`**, the demo's, number key *k* confirming the *k*th animal through the pointer's own keys, `0` nobody, `u` unknown, `s` several (the page carries only 1 to 9 today: XC-653); **`Absent`**, used when no source is named, refusing every call (`IdentityAbsent`) and never answering "nobody", which would read as an empty cage; **`Hardware`**, `wl-xarcade`'s camera stream, not built, refusing (`NotBuilt`) and naming what it waits for: wl-xarcade's interface note, identity-sample format (its spec §14). **The staff source (D17)**: `Asserted` wraps any form; during enrollment a staff member's assertion is `latest()` while it holds, the camera still read through `camera()` but not overriding it; an assertion is refused unless enrolling, ends when its staff member ends it or enrollment ends, and is never restored (the plan's Call 9), each change a row of its `log`. **The group (D19)**: `Group(cage, group, enrolled, roster)`, the cage and group a kiosk session serves; `may_work` is enrolled and, when the console's roster names anyone, on it (§5.8). `confirmed(reading, threshold)` is the one rule for which readings name an animal: confirmed at or above the threshold (a console setting, 0.90 by default, an engineering default, unmeasured: the plan's Call 8), or a staff assertion. Not welfare-listed. | `Simulated`; `Keys` |
| `touch` | Task PC (the kiosk) | Python | **The kiosk's input of where a finger is, as a world** (the kiosk design `docs/superpowers/specs/2026-12-06-kiosk-several-animals-design.md` §5.4 and §5.4a; its plan's Task 2): an apparatus beside the card, the pump and the camera. `wl_xcon/touch.py`, standard library only but for `geometry.separation_deg`, gives every form one face (`Panel`): `latest()`, the newest `Touch` (its pixel, whether it is down, and `at`, **the kernel's own stamp on the host's `CLOCK_MONOTONIC`**), a reference to one already built; `alive()`. **The forms**: **`Simulated`**, a script of touches played by an injected clock, the simulated cage's panel; **`Absent`**, used when no panel is named, refusing every call (`TouchAbsent`) and never answering "no finger"; **`Evdev`**, the panel through the kernel's event interface, which **sets the device's event clock to `CLOCK_MONOTONIC` (`EVIOCSCLOCKID`) before its first read** and refuses a device that will not (`ClockRefused`), then decodes `input_event` records (`parse`) on a reader thread into one slot; it reads one contact (`ABS_X`, `ABS_Y`, `BTN_TOUCH`) and takes the axes as pixels (XC-656). **`World(panel, contains, inner, *, strobe)`** is a `run.World` whose `Touched(window)` is the panel down inside the window, judged by `contains` (`OnPanel`: the touch's own pixel through `D · tan` to a direction, and the window's true visual angle at its place, as gaze is judged; never a mean pixels-per-degree), every other guard `inner`'s; it calls `strobe()` once per contact a guard decides on, keeps that touch (`decided`; no record writes it yet, XC-657), and has no default strobe. **Since the kiosk plan's Task 13b (the PI, 2026-12-07; decisions.md TSK-84), `Touched` counts only a contact begun since its state began**: a finger down as a state begins counts for nothing until it lifts and touches again, an edge the world keeps from the panel frame by frame (`World.began`, `World.display`), never a comparison of `Touch.at` with the trial's clock; `pointer.Pointing`, the demo mouse in `wlx demo TASK`, keeps the same edge on its button, judging it again on a trial's first frame, after the trial's first poll, since nothing between demo trials takes the newest report in (the Task 13b review, I1). The world also answers `Touching(window)`, a finger down inside it, never strobed and refused in a task (`check`'s `touch-membership`): the trial loop asks it each frame of each window a `HoldTouch(window, seconds)` or `Untouched(window)` names and derives those two as it derives `Hold` and `Exited` from gaze (`run._Loop`), so a touch hold counts from the frame the finger was first inside in the state and a lift or a slide out is `Untouched`. `width_mm` gives a stimulus's narrower span on the panel at its own place (`D · tan`), and `FINGER_MM`, 15 mm, is the finger's placeholder width, a kiosk setting (`kiosk.Settings.finger_mm`, sent in a kiosk's open, `link.KioskOpen.finger_mm`, `None` where none is sent and `Settings.finger_width_mm` then the placeholder; a real kiosk's open passes it on through the welfare-listed `Service._open`, the PI's approval of 2026-12-07, as a demo kiosk's does); a kiosk lane's pre-flight warns, never refusing, of a dot a `HoldTouch` waits on that is not wider (`preflight.finger`, `dot-under-finger`), at the run's start and again at each change of a value mid-run (`taskd.Session.layout_also`, judged with the layout checks), a dot placed by one setting of whole positions judged at that place, never split as a span (a span told by the setting's declared kind, not its value's shape), and a check that cannot finish warning so in its place (`preflight.finger_judged`, `finger-not-judged`), never refusing the change nor leaving the start silent (the Task 13b re-review's R1), an open that sent no width judged by the 15 mm placeholder and named so there and in the kiosk's `opened` row (`finger_mm_placeholder` true, `finger_width_mm`; a width sent, 15 mm included, is never the placeholder); the warning is recorded in the lane's `warnings.jsonl` and start record, and reaches a console with the kiosk page (the kiosk plan's Task 18, which lists each lane's run warnings and a `finger_mm` box). **`RESPONSE_TOUCH`** is the kiosk's strobe, named in `codes.FRAMEWORK_EVENTS` and `service.KIOSK_CODES` and numbered nowhere here: wl-xtasks is asked (`codes.UNNUMBERED`; XC-654), and `response_touch(card, allocation)` refuses, naming the ask, until an allocation gives it. The demo pointer answers the same guard the same way (`tests/test_touch.py`). Not welfare-listed. | `Simulated` |
| `bridge` | Task PC (the kiosk) | Python | **The kiosk's USB bridge, `dio`'s first hardware form and the kiosk's pump** (the kiosk design `docs/superpowers/specs/2026-12-06-kiosk-several-animals-design.md` §5.4a; its plan's Task 21, 2026-12-12): `wl-xarcade`'s carrier board on the sync module, which strobes the sixteen code bits, drives wl-juicer's dose line, streams the scale and lights the cage's status light. `wl_xcon/bridge.py`, standard library only (the port is opened with `os` and `termios`), speaks protocol version 1 from `wl-xarcade`'s interface note alone (revision 4, sha256 `51b70a00…735f`), imports nothing of it, and is tested against a stand-in held to the note's own vectors, vendored in `tests/fixtures/wl-touchtrain/`; **the board does not exist yet, so nothing here has run on hardware**. **`Port`** owns the port: its own thread reads the answers, matches each to its frame by sequence number, sends the heartbeat, and makes the link again after a fault; the trial loop's side is `fault()`, every frame, a reference already held, and one write for a word or a dose, waiting for no answer. **`Card`** is `dio.Card` (it has no reward line of its own: the dose line is the pump's), **`Pump`** is `welfare.Pump`, and **`ScaleLog`** writes the scale's raw samples, one file per lab day. Any frame refused, unanswered or not written, the port gone, or a heartbeat loss pauses the whole kiosk (`kiosk.BRIDGE`) until the link is made again. Nothing is ever sent twice. Opened by `wlx taskd --kiosk --bridge PATH`, refused when the port is missing or its protocol version unknown; `--kiosk` then still refuses for its camera (`identity.Hardware`). No latency is claimed: the answer threshold, 0.1 s, is an engineering default, unmeasured (XC-692) |
| `dosing` | Task PC (the kiosk) | Python | **A kiosk's dose on the disk before its pump is told** (the kiosk design §5.5a; the PI, 2026-12-13): `Recorded` stands in front of the kiosk's pump, whichever it is, and is the only way to it. A trial's frame hands the dose over and waits for nothing; a thread writes it as one line of `<sid>/kiosk/dose_intents.jsonl`, syncs the file, and only then calls the pump, once. A write or sync the disk refuses, or one not done `RECORD_S` (2 s, an engineering default, unmeasured) into the trial's end, gives no water. `kiosk.Kiosk` alone builds one, so a rig has none. **Welfare-listed whole** (the PI, 2026-12-13; "Welfare-critical modules" below) |
| `assignment` | Task PC (the kiosk) | Python | **Each animal's standing assignment** (the kiosk design `docs/superpowers/specs/2026-12-06-kiosk-several-animals-design.md` §5.1, approved 2026-12-06; its plan's Task 3): its kiosk task file, plan, starting stage and settings, and the pre-flight items a person acknowledged for it. `wl_xcon/assignment.py` keeps it as `subjects/<animal>/kiosk.json`, beside `bounds.py` (`{"schema": 1, "animal", "current", "history"}`, written to a temporary file and renamed). **Only a person changes it** (a typed name or a wl.works member; the rig's `System` actor is refused), and **each change is one history row** (`Change`: when, who, the version, each changed field's `was` and `now`). `propose` makes a new version, unapproved and acknowledging nothing; `approve` keeps the version and records the acknowledged pre-flight items by name, with who and when; `proposed` judges a proposal and writes nothing. **`trials`** (since the plan's Task 9) is the run's length when the assignment names no plan, `PLAIN_TRIALS` (100,000, an engineering default) until a person sets it. The settings are stored as a run's values are; a kiosk reward is a whole number of doses, as the lane's bounds state it (the PI's item 12, 2026-12-06; `kiosk.DOSES`). **A file that cannot be read is refused naming its path** (`Torn`), never read as no assignment. **`carried(root, animal, assignment, task)`** finds where the lane goes on: the animal's last kiosk record (`<sid>/<animal>/xcon/` beside `<sid>/kiosk/`; a rig's `<sid>/xcon/` never counts) whose `config.json` holds the same version, task, plan, stage and settings under `assignment` (`CONFIG_KEY`, written by the kiosk's record), read with `taskd.went_on`; `None` once the assignment changed; `Torn` for a last record it cannot read. It only stores the acknowledgement: `preflight.gate` is asked of it at a lane's open (the plan's Task 8, after the PI's welfare review). Not welfare-listed. | n/a (files only) |
| `trialstream` | Task PC | Python | **Each trial's record line, published for the live-analysis PC** (`wl_xcon/trialstream.py`; wl-xlivefeed's plan, Tasks 2 and 3, 2026-12-06): one PUB socket of its own, on a relay thread, beside the console link and never inside it, offered each trial's `trials.jsonl` line at the trial boundary, right after `record.trial` writes and flushes it, and never in a frame; an offer never blocks or raises. Off by default: `wlx run` and `wlx taskd` open it with `--trial-stream ENDPOINT` and `--trial-stream-key PATH`, the rig's key read before anything binds; `wlx trial-stream-key` makes the rig's key and each reader's. `wlx taskd` holds one stream for its life, so every session it holds goes out on one publisher. Readable only by the readers the rig's key lists (CURVE and a ZAP gate of its own; Message contracts below). Not welfare-critical: it reads the record and sends nothing to the trial loop | None needed: the tests read it with a SUB of their own, on the simulated sessions |
| `openiris` | OpenIris PC | (existing C#) | dDPI tracking; UDP 9003; remote API; analog out | UDP replay server |

**`wl_xcon/library.py` holds the layer above tasks** (the paradigms design,
`docs/superpowers/specs/2026-12-02-paradigms-design.md`, §3.1 and §5.2-§5.3; its build's Task 2,
2026-12-03): the one name rule for paradigms, tasks, configs and part file stems (`task.NAME_RULE`,
2-48 characters, re-exported; `valid_name`) and wl.works' comparison of two names (`normalise`, its
`normaliseTaskName`); the `Paradigm`, `Config` and `Designing` declarations, each refused as it is
built where it cannot be, a `Config` among other things for a value `link._setting` would refuse or
a key of `declarations.BOUNDED` (the PI, 2026-12-02: a config never sets a bounded or welfare-capped
setting); the versions of a part (its file's bytes), a config (its task and settings) and a
paradigm (its text), none over a name, title or designer; and `declared`, the parser's read of a
file's declared name, title, code and paradigms, which never runs the file. **It loads the library
(§5.4; Task 3)**: a task imports shared parts as `from parts.<name> import ...` through a
load-scoped `__import__` in its module's builtins (`scoped_import`), each part compiled from its
source by `cli._from_source` (unchanged) once per load, shared within it, never put in `sys.modules`
or a bytecode cache; `cli._load_task_parts` returns the task with each part's version
(`LoadedTask`), `cli._load_task` the task alone, and a part that does not load is one sentence the
pre-flight's task checks item fails with. `load_paradigm`, `load_config` (both names held to the
rule before a path is built) and `load_designing` read the rest the same way, and `offered_configs`
is the one rule for the configs a rig offers and refuses (the plan's Ruling 5). **It writes the
library's index (§5.5; Task 4)**: `wlx describe LIBRARY --references BIB [--allocation PATH]
[--against INDEX]` writes `LIBRARY/tasks/index.json`, which wl.works reads (`describe`,
`index_text`, `write_index`): `schema` 1, the paradigms, each task with the fields wl.works'
task-pages spec §2 fixes (its review as `render_task` writes it, its settings, event codes and
structures) and its paradigms, file, parts and configs, the `designing` entries and the `retired`
names carried from the earlier index; sorted keys, lists sorted by name, no timestamp and no path
on the machine that wrote it, so two writes are the same bytes. Citation keys in a task's
docstring, a paradigm's text and a config's purpose and docstring resolve from wl-xcon's
`docs/references/library.bib` (`read_bib`, held to `tools/check_references.py`'s parser; `cited`,
to `tests/test_references.py`'s reading), each with its key and its entry's raw BibTeX; a key the
library does not hold, and a file that does not load, is left out and said as one line, the file in
the index's `leftOut` (wl.works refuses an index whose `leftOut` is not empty), its earlier entry
carried forward so a load failure never retires its name. **It checks the library (§5.6; Task 5)**:
`wlx describe LIBRARY --check` writes nothing and fails on `check_index`'s eight checks (the index
not current; names, citation keys among them; a task's paradigms; configs, each run through the
pre-flight's starting values item for the plain run and each plan; codes; history; designing;
imports, read by the parser), one line per failure led by its check's number. **The rig reads a
task among its library (§3.6, §5.7; Task 6)**: `rig_findings` gives the pre-flight's task checks
item (`preflight.task`) and `Session.run`'s backstop the rig's only refusals of a name -- the task's
declared name equal, under `normalise`, to the name another task file beside it declares, read by
the parser, or two of its configs sharing one -- and two warnings accepted in every kind,
`task-code-shared` and `paradigm-unread`; a file declaring nothing, as wl-xcon's own `rig.py` and
bounds files, is passed over, and an undeclared name is nothing. **The rig offers a config and
attaches the one picked (§5.8; Task 7)**: the pre-flight offers the configs in the folder named for
the loaded task's declared name (`Preflight.configs`, each a `link.ConfigRow`, and
`Preflight.configs_unread`, a line for each left out; `Service._start_offers`, never an item); a
start naming one (`StartRun.config`, held to the name rule on the wire) is judged by the offer's
own rule (`config_for_start`, `offered_configs`: it loads, belongs to the task, names only settings
the task declares, none bounded or capped by the session's bounds, each number within the task's
range) in `Service._start_from_config`, which `Service._routed` calls: refused with one sentence
before the welfare-listed `Service._route` is called, whose guards and `Service._start` it then
meets as any start does, and attached to the `RunSpec` `_start` built (`taskd.RunConfig`) only after
that returns, so both judge the values the start sent and never see the config. A config may set a
token setting its task declares, and never a reward setting or a size, which name no setting of the
task's (`tests/test_rewards_paradigms.py`); and each frame names the
offered task files' declared names and titles (`offered_titles`, `offered_title`, read with the
parser when the file is new or changed, `Service._titles`, so a kiosk's passes between trials parse
nothing that stands; schema 32). **The run's record names them (§3.5, §5.9; Task
8)**: a start row's `task` is the declared name (the file's stem for a task declaring none) and
`task_file` the path given, whose presence marks the new form; it writes `task_code`,
`paradigm_home` and `paradigm_also_in` as the version that ran declared them, the config with its
settings and `config_changed` (`taskd.config_changed`: each setting whose value differs from the
config's, else the task's start, in the record's form), null with no config, and `versions` gains
`config`, `paradigms` (`paradigm_versions`, null where unread) and `parts`; the end row gains
`config_changed` at the run's end values, and `parameter_changes.jsonl` is unchanged. The session's
levels, each `trial_starts.jsonl` line and `/health`'s task reading name the declared task, the
previous-session lookup (`resume._last`) finds a new row by it and an older row by its file name,
and a run going on from a stopped one offers that run's config to preselect
(`Preflight.continues_config`). **The page shows them (§5.8; Task 9)**: the task picker names
each offered file by its title and declared name and still sends the file name; a **Config** select
beside Plan offers *None: the task's own starting values* first, then each offered config by title,
with the configs left out said in one quiet line under the bar; a config picked puts its settings
into the next run's starting values on the Task parameters tab, each editable and marked *changed
from <title>* while it differs from the config's -- by its label and unit in the editor's own field,
before a session's first run too, from what the offer carries for each setting
(`ConfigRow.params`, a `link.ConfigSetting` each, filled from the loaded task in
`Service._start_offers`) -- takes the pre-flight again with them, and a start
sends them as `StartRun.values` with the config's name (none for None); a continued run's recorded
config is preselected once. Between runs, never in a trial. **Not welfare-critical**: nothing it returns reaches reward, the session's
clocks or stimulation. **In a kiosk (the merge of 2026-12-13)** each lane's run is named, coded and
recorded as a rig's is, its code beside the session-wide run and block numbers on the card; its
config is null, since an assignment names none (XC-712); a duplicate name refuses a lane by name,
and a shared code or an unread paradigm is a warning its assignment's approval accepts; the kiosk's
page names each task by its title and declared name; and the pre-flight staff approve from is taken
again when the library beside the task changes, its `stimuli/` files included (`library_stamp`). **The trial stream's envelope
names the task as the trial's start row does**: the declared name.

**`wl_xcon/drawings.py` describes a task for the console's setting drawings** (the setting drawings
design, 2026-11-20, §5.1-§5.3; its build's Task 4, 2026-11-24): a pure module of `taskd`'s side,
whose `describe(task, viewports, allocation=, geometry=)` turns a run's task and viewports into
names and structure, never values: each setting's drawing kinds, placed by the task's structure and
not by a list (a ceiling is no setting and gets none); each structure's trial timeline, walked from
its start to its correct outcome with its errors as branches and its marks as the allocation's names
in words; the screen with each viewport's field as the off-screen check reads it; the looks, the
pool's colors with each hue's linear sRGB at its set's own luminance, the special trials, the first
plan; and the relations the page's layout estimate reads, each as the named check reads it. Its key
hashes the description and, apart, the viewports. Between runs, never in a trial. **Not
welfare-critical**: nothing it returns reaches reward, the session's clocks or stimulation.

**How the description travels** (the build's Task 6, 2026-11-24): **on every frame**, as
`Telemetry.drawings` under schema 27 (24 on its branch, 26 until the sync box client took 26), so a page that joins late has it. Task 5 measured
it against the plan's rule (Call 2: at most 64 KiB of msgpack and 1 ms added to the 99th percentile
of the pop-out frame's `link.encode` plus `link.decode`, both engineering defaults) in direct view
and through the stereoscope, and both passed; the numbers are in
`docs/measurements/dev-machine/2026-11-24-drawings-size/` (a dev machine, not a rig). So no key and
fetch was built. `taskd.Session` makes the description at the first `_publish` after a run starts
-- the run's first boundary, before trial 0, between runs, never in a trial -- from the run's task with its spec's viewports (`SessionSpec.viewports`, which
`Service._build` and `wlx run` take from the rig file they load) and keeps it by the task's identity
and the viewports. One that raises leaves `None` on every frame and puts one `warning` on the changes
feed for the task's file, and the run goes on. `wlx serve` renders it as the `drawings` fragment,
`<script type="application/json" id="drawings-data">` (`web._json_script`: canonical ASCII JSON with
`<`, `>`, `&`, U+2028 and U+2029 escaped, so nothing inside can close the block). The rows' values go
beside it as the `drawing-values` fragment (`web._drawing_values`: each setting's value in force, the
value waiting, the draw in force and what its box says of it). Each sits in a `hidden` holder, and
`_send_frame`'s fragment diff sends each to a browser once per change.

**The page draws them beside the editor** (the build's Task 7, 2026-11-24): `wl_xcon/drawings.js`,
package data, is the drawings' library -- pure functions under one global, `WLX_DRAWINGS`
(`register` a kind's drawer, `draw` a pane, `place` labels by §5.7's rules, `figure`, a port of
`web._figure` held to it by a parity test) -- ASCII only, holding no color (every color a CSS token of
the page), asking the network for nothing and writing no markup as text; `web._SCRIPT` is that file
followed by the page's own script, so the page keeps one script under one nonce. Each settings tab's
editor ends with a pane (`web.DRAWINGS_PANE`) beside the box opened (below it under 900 px), which
the page's `drawPane` draws from the description, the values, what waits and every box's unsent
draft, sending nothing; a draft that cannot send is drawn at the value in force with its words, and
a ceiling opens no pane. The page's light `--ink` and dark `--bg` and `--accent-fg` are the lab's
navy, `#030711`, since the drawings stand on those tokens. The drawing kinds are registered by the
build's later tasks (the setting drawings plan's Tasks 8 to 11); until then each kind is drawn
empty, its caption alone. **The screen to scale and the fixation close-up** (Task 9) draw every
position `D·tan` per axis and every disc, window and ring as a true-angle circle of its own size
about its own place, by JS ports of `demoscreen.cm_of`, `degrees_of` and `_circle` and
`geometry.on_circle_deg` held to Python on a grid in both engines; no average pixels-per-degree.
Through the stereoscope each eye's half draws what that eye sees, its images the vergence offset
away, read from the screen's own `vergence_half_deg` (a rig number, as the viewports are; never from
one stimulus's estimate relation, the whole-build review's M3); a window seen by one eye is drawn
where the rig scores that eye, its center the vergence offset away (M2), and one both eyes are
scored in about each eye's image of what it is on, which the demo screen draws at the cyclopean
center instead (XC-600, with XC-005). Since the drawings' try-out revision (its plan's Task 4;
the description's version 2, with an array's `place` and `colors.odd_fraction`), the screen draws
every layout of "Array layouts" (`array_rotation`; `WLX_DRAWINGS.layoutsOf`: a person's list each
turn as `geometry.shown_direction` gives it, a turn listed twice or at 0 and 360 once), each layout's
discs true-angle circles of their own, the first in ink and the rest quiet; "Target position" lit
lights where the target may stand in every layout and numbers the first layout's positions from 0,
counterclockwise, as the record numbers `stimuli[].objects` (`placesOf`, `task.place_index`'s
reading, a chosen position past the ring drawn as any, the rig's fall-back, with its words); one
chosen position is ringed by a halo set out from each layout's disc there, drawn over the in-force
outlines (Task 8), and the group's box shows the position's field only while "chosen" is pressed,
its *more* saying of it at "any" that each trial draws where the target is (`PLACED_AT_ANY`;
XC-601). A
look's color at a saturation is CAM16-UCS arithmetic the page does not hold, so the page asks `wlx
serve` for its swatch, `GET /look-preview` (`serve.look_preview`: the light as the rig computes it on
the sRGB standard), which writes nothing and any viewer may ask, as `/color-preview` is, once the
drawings have stood unchanged for `ASK_QUIET_MS`, one ask in flight, each answer kept by its query.
**The color pairings and the brightness pair** (Task 10) compute a pool's swatches in the page, with
nothing asked: each hue's linear sRGB at its set's own luminance (the description's `colors.linear`)
scaled by the draft's luminance and each disc's fraction (the target's, "Target brightness", and the
distractors') and encoded by `WLX_DRAWINGS.srgbHex`, held to
`photometry.srgb_hex` in both engines. Where any hue of the set leaves what the sRGB standard shows at
that luminance, `photometry.realize` would make the whole set paler together (or refuse), so the page's
clipped swatches are only near and the drawing's key says so. Since the drawings' try-out revision
(its plan's Task 7, Ruling 8) the pairings draw a target's or distractors' color as it would play: a
look a person holds plays instead of the pool's on every trial (`Session.run`'s pairing step), so a
hue drafted on either color's card, or held (`drawing-values`' `rows[name].held`, a row whose source
is a person's), is drawn on every pooled array, captioned as it plays, and an array the hue leaves
with one color says so; with no draft and the pool's own hue in force the pairings are drawn as the
pool holds them.
**The shares, the answers counted and the staircase** (Task 11) carry two more ports, each held to
its Python in both engines: `WLX_DRAWINGS.needed`, the least right answers of a window meeting a bar
by the scheduler's own comparison (`Scheduler._met_up`, called in the test), and
`WLX_DRAWINGS.levels`, `task.Steps.levels` to the last bit. Which staircase levels are whole is read
from the description's arrays (`check._whole_numbers`' rule); the opened box's settings reach the
kinds as `members`, so a group opened with no field focused lights its own part. Shares asked
past 100 are drawn as the rig draws them (`check.IN_PROPORTION`; the whole-build review's I2): the
hundred cells each kind's `value / total` of them, by largest remainder, and what was asked past 100
as outlined cells of no kind beyond the grid, keyed "asked past 100", never lit by an opened share.
**The estimate** (Task 12; the design's §5.5, the PI's "Layout only") is a JavaScript copy, in the
page, of the layout checks alone: `WLX_DRAWINGS.estimate(desc, values)` reads the description's
`estimate` relations at a value for every setting (a draw at its ends) and gives each finding by the
code and subject `check.laid_out` gives it, held to `laid_out` (every value given, both setups) at 40
named and 100 drawn drafts in both engines. The words atop each pane (`wordsArea`, `div.words`)
compare it at the merged values with it at the values in force by Task 1's rule (cleared only where no
finding of the draft has its code and subject), each line marked "estimate", and always say what it
checked and that it does not judge whether trials can be completed or colors shown, never "nothing
to warn of". **The bar's *Explanations* switch** (the drawings' try-out revision's Task 5 and Ruling
7; off at first, kept per browser under `wlx.explanations` in guarded storage) hides by CSS alone
(`body[data-explain="off"]`) each figure's caption, every key item not marked `keep` (`ki-keep`:
`COLOR_APPROXIMATE`, the gamut clip, the value in force, a label moved to the key, a warning), those
two lines, and the estimate's mark past "estimate", whose line of none found then says "no layout
warnings" (`none_short`, the line's `::after`; Task 8); a press sends and redraws nothing. **The Log** (the run page's section of the moments, formerly "Moments of this run"; Task 6) folds under its heading: open at first, this browser's choice kept under `wlx.log-open` in guarded storage (`"0"` when closed), its closed hint "closed; nothing is lost" -- the moments are kept whether it shows them or not. It is no verdict: the rig's own words (Task 13) replace it where the rig judges drafts;
while it judges none (`estimate-only`, XC-595), it is all the page shows.
**The rig's words** (Task 13; the design's §5.5) are asked by `POST /draft-check`, beside `GET
/color-preview` and `GET /look-preview` as the paths that write nothing: any page this console serves
may ask -- no sign-in and no `may_write`, so a LAN viewer and the https page unsigned may -- but only
the console's own page (`Origin` and JSON, `_own_page`, else `FROM_THE_PAGE`), past the `Host` check
and `BODY_LIMIT`. **That a page needs no sign-in to ask is the design's** ("any page showing the
settings may ask"; the whole-build review's M6, accepted): a LAN client forging `Origin` with fresh
askers can push a page's ask out of the rig's `JUDGE_ASKERS` places, so that page's words may never
come, but it reaches nothing written; the page then keeps its estimate and asks again. Its body is exactly `{asker, seq, changes}` (`serve.parse_draft`, built by
`link._command_from`, so the rig's rules check it), sent as a `link.Judge` to the rig's command
endpoint on **a draft thread with a REQ socket of its own** (`Server._drafts`, `DRAFT_QUEUE_DEPTH`),
not the command thread's: a REQ socket holds a request until the rig acknowledges it at its next
boundary, so a draft there would hold every command queued behind it, and the one sent just after
would miss that boundary's drain (P40). Answered *asked*, *busy* or *not delivered*. The answers ride
every frame (`Telemetry.judged`); `_send_frame` sends each to a stream once, in the page's words
(`web.judged_words`: each finding's gist by `_gist` and its whole, led by `DRAWING_WORDS["rig"]`).
The page (`askRig`, `rigHeard`) asks with its own `asker` (16 hex digits from
`crypto.getRandomValues`, per load) `ASK_QUIET_MS` after the sendable drafts last changed (none that
cannot send, no ceiling's), its count `seq` raised by each change and by a new description, one ask
out at a time and the newest asked as each answer comes, and asks again after `REASK_MS` (a display
choice) when no answer came -- the rig drops the oldest of more than `taskd.JUDGE_ASKERS` waiting --
or the answer was `paused-only` or `no-run`; a draft `wlx serve` refuses outright (400, 403 or 413)
is never asked again, the estimate standing (M5). Another page's answer, one from before a new
description, and one older than the answer shown are dropped. An answer to the newest draft replaces
the estimate's lines, its "checked" and "does not judge" lines too; meanwhile "checking…" stands
under the estimate, an older draft's answer quiet beneath it, "(before your last edit)";
`paused-only`, `no-run` and `estimate-only` are said under the estimate, which stands.
**The judge's time, and why the rig judges no draft for now** (Task 2; the fix wave, the PI, 2026-11-25, "Make it
fast or turn it off"): `taskd.JUDGE_BUDGET_S` (an engineering default) binds the paused pass as it binds the gap
between trials, since a judge there lengthens a pause's response to Stop, Resume and a manual reward. Task 2 timed
`Session._judge` at about 0.39 s a judge whatever the draft (`docs/measurements/dev-machine/2026-11-24-draft-check/`,
a dev machine, not a rig). Its fixed part was the layout checks asking the same things again: each color set's
reach on the panel realized afresh per structure, place and draft, and each structure's whole check asked again;
both are pure, so each is now asked once and kept, bounded (`check._SHOWN`, `check._CHECKED`), and the layout in
force is made at the run's first boundary, beside the description. A draft never asked before then took about
0.044 s, its 99th percentile still past the budget in both setups
(`docs/measurements/dev-machine/2026-11-25-draft-check/`), so **`Session.JUDGE_WHILE_PAUSED` and
`JUDGE_WHILE_RUNNING` are false**: `_publish` answers each ask `estimate-only` without calling `_judge`, and the page
says, under the estimate, that the rig's checks of drafts are off for now and only the estimate is shown, and does
not ask that draft again. What is left, and a rig PC's figure, are backlog XC-595. Whatever the rig may judge, a
command drained in a pass is acted on in that pass, before any judge (`tests/test_taskd_judge.py`).

Welfare-critical modules requiring human review: reward scheduling and per-delivery limits,
fluid and session-duration accounting (a fluid **floor**, an out-of-cage **ceiling**),
token-to-fluid conversion, stimulation bounds and gating, and the bounded-config loader.

**In code, that is `wl_xcon/bounds.py`, `wl_xcon/welfare.py`, `wl_xcon/marks.py`,
`wl_xcon/stranded.py`, `wl_xcon/dosing.py`, `wl_xcon/sizes.py`, `wl_xcon/pour.py` and
`wl_xcon/exchange.py`, three functions in `wl_xcon/preflight.py` (`out_of_cage`, `gate`,
`missing_sizes`),
nine in `wl_xcon/service.py` (`Service._open`, `Service._end` with `Service._unended`,
`Service._close_stranded`, `Service._start`, `_unasked`, `_folder_name`, `Service._route`,
`Service._restart_kiosk`), three functions in
`wl_xcon/cli.py` (`_load_bounds`, `_settle_departure`, `_settle_return`) plus one line inside a
fourth — and, since
P4d-2b b2a, eleven functions in `wl_xcon/taskd.py` plus two parts of a twelfth
(`Session._command`'s `held` pass-through and one `except` line), one function in
`wl_xcon/link.py`, four functions in `wl_xcon/kiosk.py` (`bind`, `Kiosk.charge`, `Kiosk._pays`,
`Kiosk._room`), and seven functions in
`wl_xcon/bridge.py` (`Pump.calibrated`, `Pump.deliver`, `Port.dose`, `Port._send`, `Port._answered`,
`Port._expire`, `Port.settle`).** The
modules are kept small deliberately: everything in them can hurt an animal if it is
wrong, and a small file is one a person can actually read before signing it off.
**`marks.py` is the out-of-cage interval's two marks, decided once for the terminal and
the page** (P4d-2b b3a, 2026-09-29; the PI: "The page takes both times", under the
terminal's exact rules through one shared piece of code): the parser that turns a typed
clock time into an instant (`clock_time`, `clock_or_now`, which were
`cli._wall_clock_time` and `cli._clock_or_now` and moved unchanged), whether a far mark
was confirmed or amended, by whom and how, and the row that says so. `welfare` refuses
what is impossible, but a wrong instant that is merely plausible passes every refusal,
so the parsing and the confirmation are part of the limit. **Two of the `cli` functions are
`_settle_departure` and `_settle_return`**, the terminal's prompting around `marks` —
which answer a person gave, and the name and reason an amendment carries — and **the
line is `main`'s `_marks.depart(session, departure)`**, which marks the departure as
`marks` decided it, `confirmed=` included, which `welfare._refuse_unconfirmed` trusts
its caller on. **The third is `cli._load_bounds`**, the bounded-config loader this section's
first sentence names (on the list since 2026-11-07; the PI, asked that day: "Add it to the
list"): it loads a subject's bounded config, the file a `wlx run` or `wlx taskd` session's
ceilings and floor are read from, and refuses a file that does not define a `Bounds` as
`BOUNDS`. It reads that file from its source each time, never a bytecode cache that could
hold the limits as they were before a rewrite of the same size within the same second
(changed 2026-11-08; the PI, asked that day: "Approve the fix"). Since the reward structure
build (the PI's item 9, approved 2026-12-19) it then reads the sizes people added, the animal's
`sizes_added.jsonl` beside that file (`sizes.read_added`), adding the latest row of each name
through `Bounds.add` (since 2026-12-21, the PI's ruling R-E: a change of an added size, made on the
console, is a new row, the latest standing and the history kept), and refuses a row it cannot
read, a name both files define in any row, and a row `Bounds.add` refuses, each with a sentence
naming the file and the line. `Bounds.amend` changes an added size in the session's limits, its
unit kept and its value under its maximum. A change to any of these, or to the two `preflight` functions, the nine
`service` functions, the `taskd` and `link` functions and the two parts of
`Session._command` below, is a change requiring review; a change elsewhere is not.
Since 2026-11-07 the list is also data, and enforced (the PI: "turn the welfare check ... into
tests in the repository"): `tests/welfare_manifest.json` holds each item with the SHA-256 of its
source as last approved (a line, its count), and `tests/test_welfare_manifest.py` fails when an
item changes, cannot be found, or has its name bound more than once in its module; when the
manifest names what this section does not; and when the summary above counts or names a function
or part, or this section names a constant (a module's upper-case name), that the manifest lacks.
The suite cannot see an approval, only that a hash was updated, and the manifest lives in the
branch it judges, so **at a merge** `git diff <base> <head> -- tests/welfare_manifest.json
tests/test_welfare_manifest.py tools/welfare_diff.py` is empty, or each changed item's `approved`
names the PI's approval with its date and any change to the check itself has been read:
`tools/welfare_diff.py <base> <head>` prints each item `SAME` or `DIFFERS` between the two, and
fails on a manifest change whose `approved` does not name the PI and a date or is the base's
unchanged, on a removed item, and on a change to the check itself. **An item whose approval is
still to come** (its `approved` says `pending`) fails both the suite and that comparison, changed or
not (XC-703, 2026-12-13): code may join the list before the PI has approved it, but the branch
holding it stays red until he has.

**`preflight.out_of_cage` and `preflight.gate`** (P4d-2b b3a): the first is what refuses
a new run once the out-of-cage limit is reached between runs, and the second is S9a
§10's rule — fail blocks, an unknown proceeds only on a named acknowledgement written
into `runs.jsonl` — and a mistake in it lets a run start that should not.

**`stranded.py`, `Welfare.restore_departure`, and `service.Service._open`, `_end` (with
`_unended`, its refusals before anything is marked, which a run in progress asks too, so an
End refused before anything is marked never stops a run) and `_close_stranded`** (P4d-2b
b3a): the rule that no session opens while an animal's return is missing from the record,
how such a session is found and its return taken, and the page's route into the two marks.
`restore_departure` reads back a recorded departure without `left_cage`'s refusals, which
were applied when it was taken; a mistake in any of
these leaves an animal out of its cage with nothing saying so, or records its return
against the wrong instant. **Since XC-026 (2026-10-01) a stranded session can also be
resumed** (the PI: "Resume or end"): the page offers *resume session* beside *end
session…*, and `Service._resume` reopens the same session from its record (`resume.read`,
then `Session.resume`) — between runs, or waiting for its return when its runs were ended
before its process stopped (the PI, 2026-10-01: "Bring it back waiting"), its departure
restored by `restore_departure` and
never re-taken, its fluid so far by `Welfare.restore_fluid`, its next run numbered on and
every block and trial number continuing, its out-of-cage limit the one the session last had,
and its last run as its record left it (`Restoration.last_run`), which its next run of the same
task and plan goes on from where that run stopped with its process (the pop-out search build's
Task 6; "Plans and blocks" below).
It is refused, before anything is written: while a session is open; for an id that is not
stranded, or one marked not resumable; when its record cannot carry it (written before XC-026,
or before engine build B, so what the session is for is unknown; unreadable; a start row without
its run numbers; or a `config.json` naming another session than its folder, or a session kind
other than training, piloting or recording) or names two animals. **A damaged `warnings.jsonl`
row is left out, never a refusal** (the PI, 2026-10-11, XC-352's C11): a field missing, a code
or detail that is not text, an `accepted_in` that is not a list of those kinds, a warning
`warnlist.Entry` refuses (an empty code, a code holding ",", "(", ")" or "×", or a kind named
twice), a `session_kind` other than `config.json`'s, an `at` that is not a finite number, a
`by` that is neither an actor's map nor null, or half a line; its warning is asked again, and
the resume says so on the changes feed and in its `session resumed` row, which names the
calibration the session now runs on; one resumed on another calibration than its `config.json`
names is a warning its first run asks to accept, naming both (the warnings-over-refusals
review's I2), never a refusal; so is a stereoscope session resumed on another half-IPD than
its `config.json` names (its settings file removed, added or changed while `wlx taskd` was
down; `setup changed`, Task 7's review, I1), whose `session resumed` row names the half-IPD
it now runs on.
It is refused, too, when its animal's bounded
config or settings will not load, or its bounds changed since it opened; when the animal is
past its out-of-cage limit, on the recorded departure and that limit, after which the page
offers only *end* for it; and when
the record holds a value its animal's bounds or `welfare` refuse (a reward size over its
maximum, or a fluid that is not a real, non-negative number), which `Session.resume` checks
before its first write; the out-of-cage limit over its maximum, or one that is no number, is
refused one step earlier, by `Service._resume`'s own copy of that limit, as it checks the
past-limit stop. A resume is not a new session, so
the rule above still holds; with two stranded, each is resumed or ended on its own.
`Service._resume`, `Session.resume`, `resume.py` and `Service._built` are not on this list:
the PI was asked whether the resume code should join it, and answered "None of them"
(2026-10-02, approving XC-026's eleven-item welfare summary). `_built`, the build handler
`_open` has shared with `_resume` since that plan's Task 4 review, was in the same summary as
a change to `_open`.
**And `service._unasked`** (the b3a-1 review's Ruling 1): a
page's *confirm*, or a departure's *amend*, is taken only as the answer to the question
the service posed — for that mark, that session and the instant it asked about, and for a
departure the animal, deployment and setup of the open it was asked about — since the
PI's rule for a far mark is a warning the experimenter clicks through, and nothing on the
wire tells a click-through from a confirm sent blind; a mistake in it lets a far mark be
taken that no person was shown. **And `service._folder_name`** (fix round 1): one folder
name, the rule for a session id, an animal and a run's task from the wire and for a
stranded record's animal, whose `bounds.py` is code the service runs — a mistake in it runs
a file from outside `--subjects` on the return path, or from outside `--tasks` as a run
is checked. **And `service.Service._start`** (P4d-2b b3a), which asks S9a §10's
gate of a pre-flight taken as a run is started, never an earlier one, with the out-of-cage
item always among its items — so a run past the limit is refused before `RUN_START`, since
`Session.run` refuses none — and hands the run, for its start row, who acknowledged each
unknown (since engine build B, the name of whoever acknowledged it at an earlier run of the
session when it is carried, below), writing nothing itself; a mistake in it starts a run that
should not start. Since engine build C2b it hands the run the plan its start names, its pre-flight
taken for that plan -- a plan the task lacks fails that pre-flight's task checks, which the gate
refuses -- three lines (the engine C2b plan's Appendix A, item 1). **Since the pop-out search
build's Task 6 it hands the run the block of that plan its start names** (`start_block`), its
pre-flight taken for that block too -- a block the run cannot start at fails the task checks, which
the gate refuses -- two lines and a docstring sentence (the PI, 2026-11-07, asked in the UI:
"Approve").

**`Service._open` and `Service._start` and the warnings list** (engine build B: approved by the
PI as planned on 2026-10-08, and as built on the day he approves its welfare summary): an open is
refused, before anything is marked, until the warnings its session's kind accepts (the default
calibration's, a calibration's age past 30 days, a chaired session's free head) are accepted, each
by its code and its sentence, and that is its only new refusal; since the PI's rulings on XC-352
(2026-10-11, E1 and E2) a calibration that will not load, in whose place the default runs, and
one dated after today are among those warnings, accepted in every kind (until then no kind
accepted them, and they failed every run instead); none stops `wlx taskd`; what an open
accepted is written once the service holds the session. A run's pre-flight has a `warnings` item:
a fail for a warning the session's kind does not accept (or for warnings that cannot be listed),
otherwise an unknown acknowledged by name while any is not yet accepted this session, which names
and says each whole, however long (XC-353; since 2026-10-11 no length fails it, XC-352's B1), and
a pass once each is. The pre-flight's unknowns are acknowledged once a session and carried to its
later runs while each one's sentence is unchanged, under the name of whoever acknowledged them;
`_start` writes nothing, and what it accepted is written as the run starts, inside the run's
containment.

**`Service._open` and demo mode** (2026-11-14; the PI approved both changes and the design on
2026-11-07, asked in the UI: "Approve both and the design"; demo mode's design §8 and §15): a demo,
the mouse on a page as the eye, opens through `_open` as any session does, in a demo service
(`wlx taskd --demo`) or from a live rig's own page, with two changes. **A demo is refused for any
animal but the test monkey, `testmonk`, before anything is written** (named by the service's one constant for it
since XC-639: the PI, 2026-12-09, asked in the UI, "Approve both"; refusal and behavior unchanged):
after the open-session and stranded refusals and ahead of the departure's question, so no question is
marked, no folder is made and the id stays free, and nothing simulated enters another animal's
records. **A demo session gets the simulated card and pump, and on an unmeasured rig the stand-in
field, whatever the service was built with**: decided in `_open` and passed to `_build`, so no demo
can open a real valve. Neither touches a reward's size, a limit, the fluid count (a demo's rewards
are counted as any session's, on the simulated pump) or any clock, and every limit runs against
`testmonk`'s eight-hour file. What else keeps a demo apart is off this list, which the PI kept
unchanged on 2026-09-30: its own folder (`--demo-root`, or a demo service's), never resumed, only
ended (`Service._resume`), and a demo command reaching `Service._session_for` by any other path
refused. A stranded demo's return is taken by `_end` and `_close_stranded`, unchanged, with the
service pointed at the demo folder for that one call (`Service._in_demo_root`), and its End is
refused, ending nothing, while a session under `--root` has its id. **Only a record saying `demo`
for `testmonk` is a demo there** (2026-11-16, the whole-build review's I1): any other stranded
record in the demo folder -- a real animal's session in a folder later named as `--demo-root` -- is
the session it is, held in `stranded`, where `_open`'s unchanged rule refuses every open on it,
published as an animal's (`/health` degraded), resumed or ended in its own folder, and warned of at
start (`service._demo_folder_split`); every session there that is no demo, stranded or not, is named
at every start (`service._not_demos`).

**`Service._open` and the sync box** (XC-460; the PI approved the design's five welfare items on
2026-12-03, asked in the UI: "Approve design and items"; the sync box client's design §7, items 1 to
4 here, item 5 the close's): a real session's number comes only from the sync box. **The box is asked
only after every refusal `_open` has and the departure's decision** -- a session open, an animal
stranded, a demo for another animal, an answer nobody asked for, a session that cannot be built, its
warnings not accepted, a far departure asked and not yet answered -- **and before the departure is
marked**, the first thing written: the session is built on a stand-in number, `pending-sync-box`,
which nothing writes, and given the box's before `marks.depart`. So a refused open never reaches the
box, and the box, which closes an open session for a new one, is never asked while one is open or
stranded here. **A box that gives no usable number refuses the open with nothing written**: the
animal's out-of-cage time is not tracked until an open succeeds, and then counts from the departure
typed. **A departure refused after the box gave a number is refused as before, and the box told to
close that number** (`Service._sync_release`). **A typed number is refused on every real open**
(`Service._session_for`), so a far departure's question is bound to the animal, deployment and setup
it was asked for (`_unasked`, unchanged), its session `""`, and no longer to a number. None of it
touches a reward, a limit, the fluid count or a clock; `_unasked`, `_folder_name` and every other
listed item are unchanged, and no item is added to the list. **Item 5, the close, is told from
`_end`'s callers** (`Service._route` and `Service.step`, through `Service._ended`), only once `_end`
or `_close_stranded`, both unchanged, has returned with the return recorded and the session closed;
the box's answer, or its failure, is said on the idle feed and changes nothing of the end. **The PI
approved the design's items, not the code**: the built `_open` (`752fac1e`, the one `DIFFERS` in
`tools/welfare_diff.py b71281be HEAD`) returns to him for his welfare review before the merge.

**`Service._open`, `_end` and the kiosk session** (the kiosk plan's Task 7; the PI approved the
kiosk design's welfare items 1 and 7 on 2026-12-06, asked in the UI; the design §5.9): **one session
number for the whole kiosk.** An open carrying a kiosk block takes its number from the sync box
exactly as a rig open does, only after every refusal it has -- a session or a kiosk open, an animal
stranded, a demo, a typed number, a deployment other than cage-side, an allocation that numbers no
touch code, a service with no camera or no touch panel, a group or settings that cannot be, its
warnings not accepted -- and before anything is written; then `<sid>/kiosk/` is made with `opened`
its first row, and a folder that cannot be made refuses the open and tells the box to close the
number. "One open session" and "none while one is stranded" hold for the kiosk as a whole: while it
is open every other open is refused. Its End writes `closed`, and the box is told from `_ended`, as
for any session; an End naming another session ends nothing. No departure is marked and no return
taken: none of a kiosk's animals leaves its cage. Item 7, the wire's refusal of cage-side lifted for
a kiosk open only, is `link._command_from`'s, which stays off the list (the PI, 2026-12-06). None of
it touches a reward, a limit, the fluid count or a clock; every other listed item is unchanged, and
no item is added to the list.

**`Service._open` and the pump retry wait** (the kiosk plan's Task 16; the PI's approval, asked in
the UI on 2026-12-10: "Approve"). Welfare-listed `Service._open` passes the console's pump retry
wait to the kiosk's `Settings` (`pump_retry_s=block.pump_retry_s`), one setting beside those it
already passed: how long a pump that failed a dose keeps the kiosk paused
before the next dose tests it (ten minutes to start, at least a minute; decisions WEL-28). It rides
the open's kiosk block (`link.KioskOpen.pump_retry_s`, ten minutes where an open sends none), is
recorded in the `opened` row and kept across a restart; the demo kiosk's open passes it the same
way. No limit, dose or check changes, and no item is added to the list.

**A kiosk lane's pre-flight, acknowledged on its standing assignment** (the kiosk plan's Task 8; the
PI approved the kiosk design's welfare item 2 on 2026-12-06, asked in the UI): a lane opens with
nobody present, the first time its animal is confirmed (`kiosk.Kiosk.open_lane`), and its run starts
only after `preflight.gate` -- unchanged -- passes the pre-flight taken then, as a console's start
takes it (`Service._preflight`), asked with the items the assignment's approval acknowledged by name;
the start row records the approver as having acknowledged them. For the kiosk only: `Service._start`
is unchanged and never reached in a kiosk, whose start or check is refused in `_route`, saying a lane
starts only from its animal's approved assignment. The lane's bounds are its animal's, held to
`bounds.subject == animal`, its `Welfare` cage-side, whose refusal of an `out_of_cage` ceiling stands,
and **a kiosk reward is a whole number of doses** (the PI's item 12, the same day): bounds holding a
reward ceiling in mL, or a fraction of a dose, refuse the lane. No listed function changed for it.

**Each animal's controls in a kiosk** (the kiosk plan's Task 9; the PI approved the kiosk design's
welfare items 4 and 5 as written and changed item 6 on 2026-12-06, asked in the UI): **item 4**, an
edit for one animal comes inside a lane command (`link.ToLane`), handed to that lane's `Session` at
the boundary its run is parked at, so `Session.set` and `link._setting`, both unchanged, judge it
against that animal's bounds alone and it applies from that animal's next trial; a value command
sent bare in a kiosk is refused, saying it must name the animal. An assignment edited mid-session
whose settings alone change is staged in its lane the same way and refused whole, nothing proposed,
if the lane refuses any of it; once proposed, the lane's `config.json` records the version it now
runs under. **Item 5**, each lane's stops are its own -- a clock time, a trial count, a fluid amount,
through `Session._ends` -- with per-lane pause and stop (`kiosk.Kiosk.route`), a paused lane getting
no trials while its animal's arrivals are still logged, a stopped lane none for the session, and no
duration bound cage-side; **changed in `_ends`**: a trial ended `animal_changed` never counts toward a
trial-count stop and one ended `left` does, those since the stop was set taken off (a rig's trial
never ends so). **Item 6, as the PI changed it**: a kiosk's manual reward names no animal; it is given
at the spout and charged to the animal the camera sees drinking it, or recorded unattributed when it
sees none or cannot tell which (`welfare.attribute`); **changed in `Session._manual_reward`**: a kiosk
lane's session refuses one of its own first, in every phase, nothing given; a rig's is unchanged.
**No kiosk reward is a dose count charged as mL**: since the plan's Task 11 every kiosk reward path
-- a lane's trial reward (`kiosk.Kiosk.charge`, below) and the manual reward
(`Kiosk.manual_reward`) -- converts its doses to volume from the pump's calibration record, and
with none raises `kiosk.Uncalibrated` before anything is given or charged, a lane's run stopping as
a fault (below). The run's length when the assignment
names no plan is the assignment's `trials` setting (closes XC-689). No item is added to the list.

**Binding a kiosk trial to one animal** (the kiosk plan's Task 10; the PI approved the kiosk design's
welfare item 10 as written on 2026-12-06, asked in the UI, and item 11, `kiosk.bind` and
`kiosk.Kiosk.charge` joining the list, the same day; the design §5.3 and §5.9): **`kiosk.bind`** is
the one rule for whose trial starts at a boundary: exactly one animal confirmed -- by the camera at
the threshold, or by a staff assertion -- that may work (enrolled, and on the roster when one is
set), whose lane is running; nobody, an unknown face, several faces or a confidence below the
threshold bind nothing, and nothing is given. **`kiosk.Kiosk.charge`** is the only path from a lane's
trial reward to a dose: a lane's `Session.rig` hands its reward to the kiosk with the binding of the
trial in flight, and any other binding, or none, is refused (`kiosk.Unbound`), nothing given; since
the plan's Task 11 it then charges the lane's doses at their calibrated volume (below). **Item 10**, a staff
assertion (D17) gates trials and credits doses exactly as a camera confirmation does, each trial line
`identity_source` `staff_asserted` with `asserted_by`; the camera, still read, overrides nothing, its
answers `seen` rows naming the assertion, and its confirming another animal is warned, naming both,
once for each assertion; the session's end ends the assertion. During a trial its lane's
`kiosk.Watch` ends it `animal_changed` when another animal is confirmed -- unpaid, counted for neither
-- or `left` once nobody has been in view for the grace, a finger down keeping it. `Watch`, the
kiosk's `turn` and `step` are not listed: they end or start trials, and give nothing.

**A kiosk dose's volume, and who earned and drank it** (the kiosk plan's Task 11; the PI approved
the kiosk design's welfare items 8, 10 and 12 as written and item 6 as he changed it, on 2026-12-06,
asked in the UI; the design §5.4a, §5.5 and §5.9). **Item 12**: a kiosk reward is a whole number of
doses, and its volume is that count times the pump's calibrated volume of a dose, from the
calibration record the kiosk snapshots as it opens (`kiosk.Kiosk.calibrate`, from
`Service(dose_calibration=)`, into `<sid>/kiosk/dose_calibration.json` and a `calibration` row):
`kiosk.DoseCalibration`, revolutions per dose (1 to 4, wl-juicer's) times the gravimetric µL per
revolution, with the fluid, tube batch, date and who measured it. A kiosk with no record, or one that
cannot be read, gives no reward and guesses no volume: one warning, no lane opens, a manual reward is
refused, and a charge under a lane raises `kiosk.Uncalibrated`, nothing given (closes the Task 8
ruling's `kiosk.Unconverted`). **Changed in `welfare.py`**: `Welfare.deliver` refuses a reward in
doses, so a dose count is never charged as mL; `Welfare.deliver_doses` is a lane's charge, its own
ceiling, refusing a value past its maximum, charged in the kiosk's `welfare.Ledger` and then counted
as `deliver` counts, all before the pump runs. *Since the reward structure's Task 6 (its items 3-5,
design approved by the PI 2026-12-19; the code by his welfare review of 2026-12-21), `deliver_doses` takes the entry the
lane's trial table pays, its whole doses checked again against their maximum by
`Bounds.check_amount` and its exact mL charged, refusing an entry with no doses or one built at
another calibration; `Kiosk.charge` refuses a name not in that table before a dose is numbered; and
an open lane with its calibration gone is refused at its next trial's boundary, as its table is
built (`Kiosk._lane_ml_per_dose`, `Uncalibrated`).* **Item 8**: each dose is charged once, with who earned
it, and attributed once (`welfare.attribute`, `welfare.Attribution`): `earned_by`, `received_by` and
a basis -- `seen_drinking`, `credited_to_earner` when nobody was seen, or `unattributed` for a manual
reward nobody was seen drinking (item 6) -- with the identity source and, for a staff assertion, who
asserted it (item 10; an assertion holding when a dose is given is bound to it then, and one made
later does not take it). Earned and received are summed from their own sides (`Ledger.day`,
`welfare.DayFigures`, with the animal's floor beside them), so no dose counts twice, per lab day,
midnight in Brussels (`welfare.lab_day`). Tracked, not enforced; a cage-side
`Welfare.shortfall()` is `None`. **Changed in `kiosk.Kiosk.charge`**: after the binding check, the
charge goes through the lane's `deliver_doses` at the calibrated volume, as the next dose. A manual
reward (`Kiosk.manual_reward`, not listed) is `Settings.manual_doses` doses, three to start (the PI), a
console setting at the kiosk's open since XC-643 (`Service._open`; the PI, 2026-12-07, "Approve"),
through `Ledger.give`, charged to no lane, with a `manual_reward` row; an unattributed dose is warned on
the console for staff to assign (`Ledger.unattributed`). Each boundary asks identity who drank the
doses still owed (`identity.drank`), and the kiosk's end credits any it never answered for. The
dose rows on disk are the plan's Task 15's, with no listed code changed (the `taskd` row above), and
the staff view its Task 18's.

**A manual press's cap** (the PI, 2026-12-06, asked in the UI: "Animal's reward limit"). A kiosk
manual press can never exceed the per-trial reward limit -- `reward_correct`'s maximum, in doses,
the limit no console may set a trial's reward past -- of the animal confirmed at the spout (the
camera's at the threshold, or a staff assertion); with nobody confirmed, the camera unsure, or an
animal with no such limit, the smallest among the kiosk's lanes; with no lane holding one, it is
refused. A press past its cap is refused with a reason, never trimmed. **Changed in `welfare.py`**:
`welfare.manual_cap` gives the cap and whose limit it is, refusing a press past it or with none
(`Exceeded`); `Ledger.give` takes the cap as a required argument and refuses a press past it before
anything is charged or pumped. `Kiosk.manual_reward` (not listed) asks the cap, refuses as
`kiosk.ManualRefused` (shown on the console by `Service._route`, not listed), strobes the
allocation's `MANUAL_REWARD` first on the shared card through the kiosk's word log, as a rig's press
does (`LaneParts.manual_code`; refused with no code; closes XC-644), and records the cap, whose it was and
who was seen in its `manual_reward` row. `kiosk.Kiosk.charge` and `kiosk.bind` are unchanged.

**The USB bridge's dose path** (the kiosk plan's Task 21; the design §5.4a and §5.9, item 9, which
the PI put on this list on 2026-12-06: "Joins the welfare list"). **The PI approved its code on
2026-12-13**, asked in the UI: "Approve", the kiosk's dose code put to him as eight plain points at
`7f320ae8`, every one of these seven unchanged since. A kiosk's water goes out through `wl-xarcade`'s
carrier board, which takes dose counts and never a volume. `welfare.Welfare.deliver_doses` and
`welfare.Ledger.give`, unchanged, charge a dose and then call **`bridge.Pump.deliver`**, which looks
the charged volume up among those **`Pump.calibrated`** computed from the session's calibration
snapshot, one for each count from 1 to 15, and refuses a volume that is none of them, never rounding
it. **`Port.dose`** sends that count once, refused with nothing sent while the bridge is at fault, its
session is closed, or wl-juicer's queue, which the bridge cannot see, has no room by its own design
times; **`Port._send`** puts the frame on the wire, never twice. **`Port._answered`** matches each
answer to its frame by sequence number, **`Port._expire`** declares one missing past the threshold,
and **`Port.settle`**, at the trial's end, says what became of each dose. The port's thread settles
the answers and the trial loop takes them, so the last three change a dose under the port's one lock,
and one `settle` gives up on is late from then, never an answer to the dose sent after it. A dose
refused or never answered is a pump that raised: charged, marked `pump_raised`, never received water
(WEL-30), and the kiosk paused for the console's wait (WEL-28), from the last dose that failed. **A
dose a stop of the process cut short** (Ctrl-C) is in the record wherever the stop fell, once it was
charged: the bridge's answer says whether it was taken, and with no answer it is such a dose, marked
before the process goes, so a restart counts it received by nobody and begins with the pump's wait. A
mistake in any of these gives an animal a count nobody charged, or counts water it did not get.
**Since 2026-12-13 every dose is on the disk first** (the PI, asked in the UI: a killed program or a power
cut in the middle of a trial must not lose the record of water the animal may have drunk; the design
§5.5a): `dosing.Recorded` stands between the charge and `Pump.deliver`, for an earned dose and a press alike, and calls it, from its own
thread, only once the dose's line in `dose_intents.jsonl` is synced. No listed item changed for it.
**`dosing.py` is listed whole** (the PI, 2026-12-13, asked in the UI: "Yes, add dosing.py
(Recommended)"), since `Recorded` decides whether and when a charged dose reaches the pump, and its
rules are the PI's of the same day, asked in the UI: "Approve 1-5 (Recommended)": 1) every kiosk dose
written to its own record and synced before the pump is told; 2) an uncertain dose counts toward
every limit, never as received (WEL-31); 3) a record that cannot be saved gives no dose, plus a
wl.works alert after the merge; 4) an unreadable past-dose record restarts the kiosk held (no lane, no
manual press, pump off) until End, a later readable restart resumes; 5) a dose the log names only in a
damaged row counted by rule 2. On a disk full or failing he kept "no record, no water" and asked for
the alert ("Also alert wl.works"): a stopped kiosk alerts wl.works, built after the merge with the
daily-minimum warning job (XC-744). Not listed, and for the same review: `Kiosk._settle`, `Kiosk._keep_charged` and `_Faults` (`kiosk.py`),
which act on what `settle` says and keep every charged dose's row; `Kiosk._room`, which starts no
trial until the pump has given every dose it was sent (`Kiosk._poured`, the reward structure's
Task 12, below), nor one that could pay more than the pump has room for, by the engine's own account
of what a trial pays (`run.payments`) at the rewards that trial will play with; and `preflight.unmeasured`, whose pump
item now passes for a real pump on the session's measured calibration record alone. Where that record
is odd it is an unknown a person must acknowledge, one for each thing odd and each named for itself:
dated after today, or a volume per turn of the pump more than 2 times off wl-juicer's nominal 50 µL.
A record more than 30 days old passes and warns on the kiosk page (`warnlist.of_pump_calibration`),
since a lane kept shut could cost an animal its water; and a lane resumed after a restart is never
shut by the date of the record its session was running on, which warns too. Both limits are starting
guesses (S9a §10; XC-697).

**`Service._route` and `Service._restart_kiosk`: the kiosk's real pump waits for wl-xarcade's
protocol 2** (the PI, 2026-12-19, asked in the UI: the guard "Approve", and whether the two functions
join the list, "Yes, list both"; the kiosk design §5.4a and §5.9, item 14). The bridge paces a kiosk's
doses by a timer (`bridge.Port.ready` counting wl-juicer's queue by its design times), which can
overrun the queue's 15 doses, so until protocol 2 paces each dose by the pump's witness line a kiosk
does not run on its real pump. **`_route` refuses a kiosk open on a computer with the USB bridge**
before anything is sent to the bridge, its pump built, the sync box asked or a folder written, the
page saying why in one sentence naming protocol 2 and XC-746 (`REAL_PUMP_REFUSED`). **`_restart_kiosk`
brings a kiosk session found still open when such a computer restarts back held**: no trials, no
doses, the pump's dose line never switched on (`kiosk.Kiosk.bridged` arms nothing for a held kiosk),
until it is ended. The simulated kiosk and the demo kiosk are not affected. **It lifts with XC-746**:
the commit that builds protocol 2 in, with the witness-pacing change to `bridge.Port.ready` and
`bridge.Pump.calibrated`, deletes the two checks, a change to both listed functions for the PI's
review. What the checks read, `REAL_PUMP_WAITS_FOR` and the `Service.real_pump_waits_for` it gives
each service (`None` only in `tests/test_bridge.py`), is not listed.

**A kiosk session after a restart** (the kiosk plan's Task 12; the PI approved the kiosk design's
welfare item 3 on 2026-12-06, asked in the UI: "crash resume, same number, staff alert"; the design
§5.6 and §5.9). **Built with no welfare-listed code changed**: `stranded.py`, `Service._unended`,
`Service._close_stranded`, `Service._open` and `Service._end` are as they were, and the
open-without-close signal is `kiosk.open_kiosks`, not listed, where it stays (the PI, 2026-12-07,
asked in the UI), though item 3 placed it in `stranded.py`. A kiosk session writes no departure, so `stranded.find` never
finds one; `kiosk.open_kiosks` finds each kiosk folder whose `session.jsonl` holds no `closed` row (a
torn line passed over), and `Service` resumes the first by its first pass that finds nothing open,
before any command (`Service._restart_kiosk`): the box is asked which session it holds, as a rig's
resume asks (`Service._box_holds`), and `kiosk.Kiosk.resume` rebuilds the kiosk with its number --
its group and settings from its `opened` row, the pump's calibration from its snapshot, the trial
counter above every number in any lane's `trial_starts.jsonl`, its doses from its `charged` and
`attributed` rows -- writes a `restarted` row, ends any staff assertion (the plan's Call 9; an
`assertion` row by the restart, the system actor `taskd`), strobes `SESSION_RESUMED` once through its word
log (no lane strobes one) and warns on the console. Each lane is rebuilt from its own record as its
animal next arrives (`Kiosk.open_lane`; `resume.read(lane=True)`, `Session.resume` with no
departure), in the state the log left it (running, paused, stopped), its fluid never below what its
`charged` rows hold, **its stop by count going on** -- a plain run plays what is left of its
assignment's trials after those its record counts (none ended `animal_changed`), and a lane that ran
them all comes back stopped (the Task 12 review, I1); a plan's run goes on from the run its process
stopped in (`Session._going_on`, never `assignment.carried`), its stage, its block's count and a
staff member's scheduled stop with it ("Plans and blocks" below; the PI, 2026-12-07) -- **on the
assignment it was running**, its record's `config.json`'s (`assignment.from_record`; the PI, the same
day: an edit approved for its next session never takes effect early because of a crash); **a task
file changed while the kiosk was down starts its plan afresh** at its recorded start stage, nothing of
the stopped run's plan carried, its scheduled stop and fluid limits still held, and the console warns,
naming the task and why (the PI, 2026-12-07, asked in the UI: "start fresh") -- owing a gap that counts every restart since the animal's last trial (`Lane.restarts`; XC-646,
closed by the plan's Task 14, which writes the row). **A dose charged and never attributed before the restart is credited to its
earner once** (`credited_to_earner`, an `attributed` row by the restart), to the drinker a staff
assertion bound at its charge if one did, a manual reward nobody earned unattributed and warned
(Review Focus 3). Each dose is a `charged` row of `session.jsonl`, written after the pump (the PI,
2026-12-07, asked in the UI, in place of the plan's Call 6, "before the pump"): a manual reward's by
`Kiosk.manual_reward` once `Ledger.give` has returned, and **a trial's at the trial's end**, never in
its frames (the PI, the same day: the hot-path rule), kept from `_Charged.reward` in slots made before
the trial (`kiosk._Charges`) and written by `Kiosk.turn` at its boundary, a failed write kept for the
next. **What a crash would lose of these is in `dose_intents.jsonl`**, synced before the pump was told of the
dose (`dosing.Recorded`; the PI, 2026-12-13; the design §5.5a): the restart writes the missing `charged`
row, marked `pump_raised` and `uncertain`, so it counts against every limit and as received by nobody,
credited to its earner, and says how much and whose on the console and in the `restarted` row; and an `attributed` row once identity answers, **kept owed in order when
the disk refuses it** (`Kiosk._flush_attributions`; the final review, I1), as the `charged` rows are; each
animal's own dose rows are the plan's Task 15's. **At a restart a damaged dose that no line of either file can charge is skipped**, warned
about by its line, and counted for no animal (`kiosk._Doses`; M1). **A lane that ran before a restart
and cannot be rebuilt after it** puts `/health` at `down` until it is (`Kiosk._unrebuilt`; I3), as does
a kiosk with no pump calibration. **The page's *today* is the lab day**: the day's earlier kiosk sessions
on the host are read from their logs once, as the kiosk opens or resumes (`kiosk._Earlier`; I2), never in a
frame, for the page alone; a lane's stops count its own session. **A kiosk whose calibration cannot be
written as it opens is not opened** (`Service._not_opened_after_all`; M2). **Held,
not resumed** (`Kiosk.held`): a kiosk whose box holds another session, on a service with no camera or
no touch panel, whose card or pump cannot be built, whose log cannot give its group and settings, whose
dose records (`dose_intents.jsonl`) cannot be read back (the PI's rule 4 of 2026-12-13, above), or
whose folder cannot be read or written as it resumes
takes no boundary, opens no lane and gives no reward; nothing else opens beside it, and its End closes
it, as any kiosk's End does, with no return. **XC-688**: `Service.shutdown` leaves an open kiosk open
with a `service_stopped` row (`Kiosk.stopped`), never `closed`, so the next start resumes it; a fault
out of `wlx taskd`'s loop shuts it down the same way (`service._serve`; M3). **Ctrl-C
at `wlx taskd` is the process stopping, never a person ending a lane** (the Task 12 re-review 2, I4),
as on a rig: `Kiosk.stopped` first ends each lane's parked run `INTERRUPTED` (`Session.close_run`), its open block
and the run closed on the card first, each end word with its `ended` row (`Turn.END`; the kiosk wire answers' Q1),
and Ctrl-C mid-trial ends that trial and its run so and writes no `lane_stopped`, so every lane goes
on at the restart with its stage, its block's count and a staff member's scheduled stop. A kiosk's
End ends its lanes' parked runs saying who ended it, closed on the card the same way; a run's generator is never left to the
collector, and a run closed from outside with no reason for its stop (`GeneratorExit`) is refused an
end row quietly (`Session.trials`), reading back as stopped with its process; one that ended by
itself with no reason is a defect, refused loudly: no end row, and an error. A staff member's Stop of a lane still stops it. A fault
out of a kiosk's boundary is said on the console and as a `fault` row naming the kiosk
(the system actor `kiosk`), once while it repeats (`Service._kiosk_fault`, `Kiosk.fault`), the lane whose trial
raised stopped by its turn, and said naming its animal: the cause, its file for a file that failed,
that the animal gets no more trials and so no kiosk water this session, and that an End and a new
session restore it (`Kiosk.lane_fault`; the Task 15 re-review, R1), never as "still open" and never
taken for a repeat of another animal's; a manual press whose pump raises is contained the same way
and refused saying why, never the end of `wlx taskd` (XC-661), its dose keeping its rows; and an End a write fails is refused by `Service._ended`, the kiosk still
open and the box told nothing. A lane's end row or the `closed` row failing comes after every lane's
run has ended (`Kiosk.end` ends them all before it raises), so the refusal names the lanes whose runs
have ended, whose animals get no more trials in it, and any that run on (`Kiosk.parked`), never
"nothing was ended" (the Task 12 re-review 3, N1); sent again, the End closes it. While an End is
pending (`Kiosk.ending`, set as it begins) no lane opens: an animal arriving then gets a
`lane_refused` row saying the session is being ended. And `Kiosk.stopped` writes a trial's `charged`
rows a failed write kept, after the lanes' end rows and before `service_stopped`, so a stop never
drops a dose from the water record; one that fails again stays kept and is said on stderr with the
stop's other write errors (N2).

**The three `taskd` functions are `Session._ends`, `Session._hold` and
`Session._manual_reward`** (P4d-2b b2a, 2026-09-28; the third since the PI's 2026-09-28
amendment). **The first two are called from `Session._boundary`** (not on this list): one pass of
the boundary before a trial, from its drain to a held pause, called by `Session.trials` before
each trial it draws and answering `go`, `again` or `stop`; `Session._play`, not on it either,
then plays the trial, from its world's making to its `TRIAL_END`. Both were lifted out of the
loop on 2026-12-12 with no change in any record, so that an eye calibration can play its trials
through them (`Session._calibrate`, since that plan's Task 8, 2026-12-13).
`_ends` is the one place the trial loop asks `welfare.must_stop`, between
trials and on every pass of a paused session alike, and where a scheduled stop — "after X
mL this session" among them, read from `welfare.session_total()` — ends a session; it asks
the limit first, so a session at its limit ends as `limit`. `_hold` is the paused loop:
no trial runs, so the task rewards nothing; each pass still drains, publishes and asks
`_ends`. `_manual_reward` gives one: a person's press of *give reward*, one delivery of
the bounded config's `reward_correct` through `welfare.Rig.reward`, strobed
`MANUAL_REWARD` first — during a run at the boundary its press is drained at, paused or
not and after a stop is decided (the PI's ruling R-A, 2026-12-21: "Any time, except pump
still pouring"; until then only while held paused), refused while the pump's own pause holds
the session and the pump still owes a pour; and since P4d-2b b3a-2 (spec §6.0, PI
2026-09-29) in a `wlx taskd` session between runs and while its animal's return is awaited —
and refused at any other time: in the frame a press reaches the rig (a press during a trial
waits for that trial's end; XC-157), with no session open (XC-158), after a `wlx run`
session's run (XC-184). **Which phases outside a
run give one is `taskd.OUTSIDE_A_RUN`**, a constant `_manual_reward` reads, so it is part
of that function's rule: a change to it is a change requiring review (the b3a-2 final
review, m3; the page's `web._hand_reward_now` repeats it, pinned equal by a test).
`Session._command` hands every reward to `_manual_reward` first, in every phase, with
`held`, which only `_hold` sets and which `_manual_reward` no longer reads since R-A, and since the
reward structure (item 8, 2026-12-19) the size the press names — so a change to that pass-through is also a change to welfare-critical behavior. All
three call `welfare` unchanged, and none holds a clock or a limit of its own; they are on
this list because a plausible mistake in any — the limit asked on one path and not the
other, a paused session that forgot to ask, a reward given while trials run, given outside
a run where no session is open to count it, or paid from another entry — ends a session
late or rewards an animal when nobody meant it to, and passes every refusal `welfare` has.
*2026-10-18: the PI approved passing the `MANUAL_REWARD` number `_manual_reward` emitted into its
`_control` call, so the reward's row in `controls.jsonl` says which code it strobed (wl-preproc's ask,
XC-321 ask 1); a record-only change, since nothing about how much is given, when, or what is refused
moved.*

**The other two `taskd` functions are `Session.set`, whole, and `Session._schedule`; the
line is `Session._command`'s `except (Exceeded, TypeError) as refused:`; and the `link`
function is `link._setting`** (the P4d-2b b2a final review, 2026-09-28: `set`, the line
and `link._setting` are what the PI's items 3 and 4 rest on, and `_schedule` is what item
2 rests on). `set` is the one write path for a setting from a console: its two type
guards refuse a value that is not a number, for a welfare ceiling and for a numeric
parameter alike (M8, item 4), and it sends a ceiling's name to `bounds.validate`, which
is what keeps a reward size set from the page under its approved ceiling (item 3). **A task's own
setting outside its declared range** is checked again with the range widened to it, and since engine
build C3 with each condition of the run's plan and each extreme of a draw in force, once per
distinct set of values outside their ranges (`Session._beyond_range`, not on this list), refused
only for what breaks the run and otherwise
staged with its warnings, which are written to `warnings.jsonl` (the PI, 2026-10-11, XC-352's
D2); since the console settings build (2026-11-18; the PI, 2026-11-16, "Hard limits only where
impossible") every declared bound is a hard limit, so that check refuses such a value first,
saying the limit's reason, by the same path; the ceiling's branch is unchanged, byte for byte,
and so is `set`. **Since the reward structure's Task 8 (the PI's item 7, design approved
2026-12-19; the code awaits his review at the build's merge) `set` has a third vocabulary, a
reward setting** (`declarations.is_reward_setting`: a size's multiple, amount, form, groups, gap or
delay, a rule's N, K, T or list): its type guard takes a number or a word, and
`sizes.check_setting` refuses what its rule refuses -- a task's own amount past the animal's
maximum, with the bounded sentence, and on the Python loop pulses or a delay above 0, naming the
Rust engine (`Session.engine` false) -- then it is staged as a bounded change is and applied at the
next boundary by `Session._apply_staged`, which with `Session.resume` stays off this list (item 13).
A reward setting is its task's, across the session's runs of that task (the PI's ruling R-D,
2026-12-21: kept by the task's content hash, so a different task starts from its own values); it is
never drawn, factored, staircased, carried by a run's starting values, reverted or handed back
(REW-11 extended).
`link._setting` is M8 where bytes become a command — in `_command_from` for the wire's
`_decode_command`, and in `serve.parse_command` for a `POST /commands` body: a `set`'s
value directly and, through `_command_from` since P4d-2b b3a-2, each starting value a
page's `check` or `start` carries — refusing a value that is neither a finite number nor a
bounded word before any session sees it. The `except` line turns what `set` raises into a
refusal on the feed, and a ceiling's refusal into a row in the record, rather than the end
of a session (item 4); like `main`'s `confirmed=` line, it is one line, and with the
`held` pass-through above it is all of `_command` that is welfare-critical; the rest of
that function is ordinary. Since engine build C2a three branches of that rest, beside the pause,
hand `ClearOwed`, `Drum` and `Training` to `Session._clear`, `_drum` and `_train`, which are not on
this list and touch no reward, bounded setting, clock or pump; `_hold` drains through `_command`, so
one sent while paused is applied while paused (the PI approved the first two with the plan on 2026-10-13 and
the third on 2026-10-18: the engine C2a plan's Appendix A, items 1 and 4).
Since engine build C2b two more hand `NextBlock` and `BackBlock` to `Session._move`, likewise off
this list, touching no reward, bounded setting, welfare clock or pump (the engine C2b plan's
Appendix A, item 2, approved by the PI, 2026-10-19).
Since engine build C3 one line of that rest, ahead of `set` in the setting path, runs the live
refusal of settings no animal can get right (`Session._impossible`, off this list; TSK-69): it raises
only `Exceeded`, or what `set` raises on the same value, which the listed `except` line turns into a
refusal on the feed; a check that cannot run refuses the change, never the session; and it leaves to
`set`, unjudged, a ceiling's name, so no reward size passes through it, and every value `set`
refuses (the C3 spec's §14 item 2, approved by the PI for the design, "Approve all four",
2026-10-30). A run's start is refused for the same combinations by `wlx taskd`'s pre-flight
(`preflight.beyond`, failing its starting-values item) and, for a run that takes none, by
`Session.run` before its first trial; neither is on this list.
Since engine build C3 two more branches beside the pause hand `HandBack` and `SetRange` to
`Session._hand_back` and `_range`, off this list (the C3 spec's §14 item 1, approved by the PI for
the design, "Approve all four", 2026-10-30): each refuses what it cannot accept with its sentence,
a check that raises among them, and never raises; what it accepts applies at the next boundary in
`_apply_staged`, with the values staged. **Neither passes through `set`** (an amendment to the C3
spec's item 3, approved by the PI on 2026-10-31, "Approve (Recommended)": the engine C3 plan's
Appendix A, item 5). A
hand-back carries no new value: it puts back the run's own starting value, judged at the run's
start for trials no animal can get right and, in a `wlx taskd` session, checked by its pre-flight
(`wlx run --set`'s are not range-checked, XC-371). A range changes a draw's numbers, never its
kind, each a finite number from `link._setting`, refused where they cannot be drawn
(`check.undrawable`) and where an extreme outside the setting's declared range breaks the run
(`_beyond_range`, as a typed value). Both are refused where they would leave trials no animal can
get right, and both refuse a ceiling's name: a reward size is never held as a task setting nor
drawn.
Since the console settings build (2026-11-17) a fourth branch beside them hands `SetForm` to
`Session._form`, off this list, written beside `SetRange`'s, the listed first statement and the
listed `except` line unchanged: a person's draw of a timing setting, refused with its sentence and
never raising, as a range is. **It does not pass through `set`**: a draw is no value, each of its
numbers decoded by `link._setting` on the wire, called unchanged. It refuses a ceiling's name and
any setting neither in seconds, nor drawn by the task or a block of its plans, nor a ring's turn
(since the drawings' try-out revision's Task 2, 2026-11-28), so no reward size is ever drawn; what it accepts applies at
the next boundary as a `form` change row, which strobes, and is drawn each trial, fresh on a repeat
for a timing setting and otherwise as the draw it replaces is (`Session._replaced_repeat`),
until a typed value (`set`, unchanged), a hand-back or a revert ends it. A size scaled by
eccentricity (since the build's Task 6) takes the same branch and the same refusals, for a setting
a look draws its size by alone, so no reward size is ever scaled either. A fifth (the build's Task
7) hands `SetColor` to `Session._color`, written beside them, off this list: it maps the set and hue
picked to the one choice the setting declares, then calls `_impossible` and `set`, unchanged, as a
revert sets a value, refusing with its sentence and never raising; no ceiling has choices, so no
reward size is picked. A new color (`DefineColor`, the build's Task 8) never reaches `_command`:
`Service._route` and `_Routed.drain`, neither listed, take it to `Service._define_color`, which
writes a proposed color-set file beside `--tasks` and sets nothing.
A sixth (the build's Task 10) hands `Shaping` to `Session._shaping`, written beside `SetRange`'s,
off this list, the listed first statement and `except` line unchanged: the training switch, on,
frozen or the plan's full task (`task.FullTask`, `Plan.full`), refused with its sentence and never
raising, staged to the next boundary and applied there (`Session._apply_shaping`) as a `shaping`
change row that strobes nothing. **It passes through no `set` and moves no reward size, no session
duration and no fluid**: frozen holds the stage, the staircases and the pool's pairings, and full
plays task settings only, a full task giving a bounded setting refused at load (`bad-full-task`);
`_schedule`, `_hold`, `_ends` and `_manual_reward` are untouched.
Since the console interface rework (2026-11-19) **a box's command is judged answering its press**:
around the setting path's listed `try`, and around the hand-back's, range's, form's and color's
branches and the refusal outside a run, `_command` calls `Session._answering_for` and
`Session._answered`, off this list, the listed first statement, the listed `except` line and
everything after it unchanged. They hold the command's page-made id and a value's carried form
while it is judged, so a refusal made then (`_refuse`, which keeps them beside `refusals`) and what
it stages name them on the feed, and gather the warnings `_laid_out` accepts for it; they decide
nothing, refuse nothing and touch no reward size, clock or pump. The id is decoded beside the
command by `link._cid`, never by `link._setting`, which is unchanged. **A whole setting sent a
fraction** is refused by `Session._impossible`, off this list, raising only `Exceeded`, which the
listed line turns into a refusal; it never judges a ceiling's name, and `set` is unchanged.
Since its plan's Task 4 two more branches beside `SetRange`'s, as `Revert`'s is, off this list, the
listed first statement and `except` line unchanged and no second such line written, hand
`ApplyMany` (wire kind `apply_many`) to `Session._apply_many` and `Withdraw` (`withdraw`) to
`Session._withdraw`, each between the answering calls above. **An apply of several** -- a group
box's Apply or an Apply all, one act of 1 to 64 values, ranges, draws and color picks, each decoded
on the wire by its own kind's rule, so every value and number passes `link._setting`, called
unchanged -- is judged together and staged together or refused whole, nothing staged, each change
refused with its own reason or "refused with" the one that refused it: each change alone first
(`Session._value_faults`, the whole-number refusal among them, `_color_choice`, `_range_new`,
`_form_new`), each value then **through `set`, unchanged**, then the run with all of it at once
(`_possible`, `_laid_out`), as a revert is judged; what it accepts applies at the next boundary as
today, each change its own act and row. **A withdrawal** takes back, while it waits, every change
the act of its command id staged, and writes one `withdrawn` change row for each setting it covered
(XC-529), strobing nothing; once the act has applied it is refused, "already in force from trial
N", writing no row. **It is read ahead of the boundary that would apply it** (the rework's
whole-build review, C1): `Session._boundary`, not on this list, drains a boundary's commands once, hands
each `Withdraw` to `_command` before `_apply_staged` (one naming an act sent earlier in that same
drain waits for it, in arrival order; `taskd._ahead`), then applies what waits, `_repooled`,
`_check_marks`, and hands the drain's other commands on in arrival order, so a press made from the
frame that showed the change waiting reaches it in time, while a change staged in a pass still
applies only at the next boundary and is on that boundary's frame (`Telemetry.staged`), and a
mark's stamp is still written ahead of its note. The frame lists each act withdrawn by its command
id (`Telemetry.withdrawals`, kept as deep as the frame's refusals), the rig's word the page waits for
before it says "withdrawn". A reward size refused in an apply of several is written to the record
whatever its place in the act. **Neither touches a reward size**: a welfare ceiling's name in an apply refuses
the whole, with a sentence, its refusal written to the record as a ceiling's always is, and a
withdrawal naming a reward size's change is refused, so a staged reward is never taken back and
never sent beside other settings (XC-527: a reward size in either would need the listed refusal
recording repeated and a staged reward withdrawn, which is the PI's to approve, and is not built).
Neither changes `_schedule`, `_hold`, `_ends` or `_manual_reward`.
Since the setting drawings build's Task 1 (2026-11-24) **an unsent draft can be judged, writing
nothing** (`Session._judge`, off this list, answering a `link.Judge` with a `link.Judged`; on the
wire from its Task 3): the judging halves of `_apply_many`, `_beyond_range` and `_laid_out` are
pure methods of their own (`_composed`, `_beyond_findings` with `_beyond_refused`, and
`_layout_change`), each called by its original, which keeps its refusals, acceptance and feed and
says what it always said; the judge asks the same halves in `_apply_many`'s order, never `set` and
never `bounds`, and refuses a reward size among a draft's changes before asking anything of it.
What `set` refuses of an ordinary setting's value it asks through `_set_faults`, a copy of `set`'s
sentences held to them by `tests/test_taskd_judge.py`; `set` is unchanged. **On the wire since its
Task 3**: a `link.Judge` reaches `Session._command` as a command does, and a branch of its own, off
this list, right after the listed held pass-through, which is unchanged and still first, keeps it
(`_asked`) and returns, ahead of every refusal; `_publish`, off this list, judges one draft a frame,
where the rig may judge (`JUDGE_WHILE_PAUSED`, `JUDGE_WHILE_RUNNING`; else it answers `estimate-only`
without judging), and publishes the answers (`Telemetry.judged`), so the paused loop's frame inside `_hold`, unchanged,
answers a draft drained there. The listed `except` line is not reached by a `Judge`.
Since the pop-out revision's Task 5b (2026-11-19) one more branch beside `SetColor`'s, off this list,
the listed first statement and `except` line unchanged, hands `SetChoice` (wire kind `choice`) to
`Session._choice`, between the answering calls: **one of a setting's declared choices picked by its
words** (`link.choice_words`, the words its row's `choices` give; a look's shape, a disc, a ring or a
square, is no number, no word `link._setting` takes and no color-set light), mapped to the one
choice those words name, then `_impossible` and `set`, unchanged, as `_color` does, refusing with
its sentence and never raising. The words are decoded on the wire by `link._word`, as a color's set
and hue are, never by `link._setting`. **It never picks a reward size**: no ceiling has choices,
and a ceiling's name is refused first, its refusal written to the record as a hand-back's is; in an
apply of several it is one more kind of change, refused whole beside a reward size as
any change is, and a withdrawal takes it back as it takes a value. **A whole setting's range's and
draw's ends** are judged whole off this list (`Session._whole_ends`), and **a run's starting value**
in the pre-flight's starting-values item (`preflight.values`), never in `preflight.gate`.
Since engine build C3 a third branch beside the pause hands `Revert` to `Session._revert`, off this
list (the C3 spec's §14 items 1 and 3, approved by the PI for the design, "Approve all four",
2026-10-30). **Revert is on the welfare summary**: it takes the run back to an earlier moment of
it, restoring task settings and drawn ranges only. Each value it puts back goes through `set`,
unchanged; its hand-backs and ranges go as the two buttons' do, without the buttons' widened
re-checks of ranges widened since (each layer it restores was checked as it was made), as approved
by the PI on 2026-10-31 (the engine C3 plan's Appendix A, item 5); and all of it is judged at once for trials no animal can get
right. If `set` refuses any one value, or that judgment refuses the whole, or a check raises, none
of it applies and no change row is written, though a warning `set` accepted for one of its values
ahead of the refused one stays accepted. **It never reaches a bounded setting**: a reward size is
staged and applied by `set`'s and `bounds`' own branch, never held as a task setting and never
drawn, so no moment a revert goes back to holds one.
Since the pop-out search build (2026-11-07) one more branch beside the pause hands `Decline`, the
trainer's hold of the rig's suggestion under a confirmed progression, to `Session._decline`, off this
list (the PI approved the branch on 2026-11-07): it refuses with its sentence a suggestion no longer
standing, else writes a `declined` change row and starts the declined move's window afresh; it
touches no reward, bounded setting, welfare clock or pump. A confirmation goes by the existing
`NextBlock` and `BackBlock` branches, unchanged, to `Session._move`. The held pass-through and the
`except` line are unchanged, byte for byte.
`_schedule` fixes the target `_ends` compares against — a
trial count from the trial about to run, an instant on the session's clock, or mL this
session, refused when already reached — so a wrong target ends a session early or late
while every check in `_ends` passes. **`taskd._stop_left`, since the kiosk plan's Task 12** (the
PI, 2026-12-07, asked in the UI: "Add it"), is the same target carried across a restart: from a run
that stopped with its process, the last `schedule` row no `cancel` or `scheduled_stop` came after,
its clock instant and its mL as `_schedule` fixed them, and a count of trials what is left of it --
the trials played since it was set taken off, none ended `animal_changed`, as `_ends` counts them --
which the next run holds from its first boundary (`Session.trials`, not listed, which only holds
what `_stop_left` gives). A wrong remainder ends a session early or late as a wrong `_schedule` does.

The split between the two is what keeps each reviewable. `bounds.py` is **pure** — the
ceilings, the daily *floor*, and the arithmetic of whether a number is past one or short of
it, with no clock, no hardware and no state outliving a question. **Fluid has a floor, not a
ceiling** (PI, 2026-09-06): the daily figure is a minimum the animal must reach, supplemented
by hand after the session [@nc3rs2012refining; @gray2016physiological], so a delivery is never
refused on volume and `Floor` is a different
type from `Ceiling` precisely so the two cannot be confused at a call site. **One ceiling ends
a session, and it is time out of the cage** (PI, 2026-09-19): out of the home cage to back in
it, eight hours (the PI corrected the twelve recorded here on 2026-10-01), which is the
interval the institutional limit is about. Chair time and trial
count were the two until then; there is no session-length maximum, per-condition targets are
`scheduler`'s, and chair time is recorded by `HEAD_FIXED`/`HEAD_RELEASED` and bounds nothing.
**Checking a value and moving it are
two calls** — `Bounds.validate` then `Bounds.set` (PI, 2026-09-19) — because a change is
refused when a console offers it and applied a trial boundary later; `set` goes through
`validate`, so the ceiling rule has exactly one home. **An amount a size pays has one cap,
and one way in** (the reward structure's items 1 and 2, design approved by the PI 2026-12-19;
the code by his welfare review of 2026-12-21): `Bounds.cap` pays the maximum past it and says so, the one copy the
size table, the hand reward and the start page share; `Bounds.check_amount`, built on `cap`,
refuses at delivery an amount past its maximum, moving nothing; and `Bounds.add` is how a size a
person entered joins an animal's limits, refused for a name already there or a starting value
past its maximum, while `validate` and `set` still refuse to create one. **A `Ceiling.maximum` is not always a
protocol figure**: it is either that, or a *fault bound* set far above anything a protocol
would ask for, so that what it refuses is software commanding an impossible quantity rather
than an animal earning a ration. `reward_correct`'s maximum is the second kind and
`out_of_cage`'s the first; a bounded config is expected to say which at each entry.
*2026-10-18: the PI approved rewording `reconcile_report`'s fault message ("Approve rewording").
The sync box's delivered line is a count of reward commands that sits before the pump (S8 §5.1),
so a commanded total above it says a reward was counted but its pump call failed before it ran
(`Welfare.deliver` charges first, by design; asked whether to add that cause, he chose "Add it"),
or a command did not reach the line, or a recording is wrong, and never that the pump or the
tubing failed. A message-only change: the module's AST, every string blanked, is identical before
and after. In `welfare.py` the same day, text only: he approved correcting the comment on
`Welfare.commanded` ("Approve the comment fix": commanded is what was asked for, not what the
animal got); the comment on `Welfare.delivered` beside it was corrected too and asked about
afterwards, and he kept it ("Keep it"); and he approved rewording `Welfare.total_today`'s
docstring ("Approve rewording": the day's earlier figure from wl-works, water received by its
rule, plus this session's commanded total). `welfare.py`'s AST is identical with that one
docstring blanked.*

`welfare.py` has all three: the day's running total, two clocks — the out-of-cage one that
bounds the session and the restraint one that is recorded beside it — the wall they are both
read on (`SessionClock`, the host clock read once per session and carried forward on a
steady clock that counts the time the host is asleep; moved here from `taskd` by the P4d-2a
final review, because it decides the interval), the pump, and `Rig`,
which is what a task's `Reward` action actually reaches. **The whole route from a task's
declaration to fluid is readable in `welfare.py` alone**, which is the property to preserve —
"can anything deliver reward without asking the ceiling" should stay a question one file
answers.

**Every reward is paid from the trial's size table** (the reward structure's items 3 and 4, design
approved by the PI 2026-12-19; the code by his welfare review of 2026-12-21). `Rig.reward` resolves the `Reward`'s name
in the table in force (`Rig.table`, which `taskd.Session` sets at each trial boundary; or a table it
is handed, as the hand reward hands its own), refusing a name not in it and any reward with no table,
nothing charged; the default size's entry holds the rule's pick, so `Reward("reward_correct")` pays a
jackpot on a jackpot trial, and a `Reward` naming another size always pays that size. `deliver` takes
that entry, checks its `ml` again against the maximum of the size it names (`Bounds.check_amount`)
and charges it exactly, so a wrong table is refused at the charge and the run ends as a fault. Each
entry paid is kept with its instant (`Rig.paid`), emptied as each trial starts, for the rules' counts.
**`Rig.token` moves no fluid** (the plan's Task 15; the token design's §5): it passes a `Token`'s count,
with its frame, to the run's token bank (`Rig.bank`, set by the session as a run of a task declaring
tokens starts), and with no bank open it refuses; nothing in it is charged or given.
**A hand press pays `reward_correct` from the animal's limits at its amount now** (`sizes.now`, why
`hand`), through a table of that one size, never the trial's. **Or a size it names** (item 8, the
PI's "any named size the session uses one tap away", 2026-12-19): one of the sizes the session uses
(`Session.sizes_used`: those in the tables of its runs so far, between runs the last run's), at its
amount now as that run's declaration pays it, capped; any other name is refused, nothing given. The
page lists each beside *give reward* with its amount (`Telemetry.hand_sizes`, link schema 31), and
the `controls.jsonl` row adds the size's kind (`size_kind`), the amount asked and whether it was
capped. A kiosk's hand reward is unchanged. After a restart the last run's sizes come from its
start row's `task_file` (`Session._sizes_of`), since its `task` is the declared name, no path (ADR-0014).
**A kiosk's approval page builds a lane's sizes at the lane's own mL per dose** (`Kiosk._preview`),
as the lane's open does, so a size in doses is not refused there for want of a calibration; and it
takes its kept pre-flight again when the animal's added sizes change. It judges the animal's limits by the
lane's own rule (`Kiosk._limits`), so limits no lane opens on are said there, before staff approve.

**`deliver` also keeps the instant the reward was commanded, once the pump returns**
(`Welfare.last_delivery_wall_at`, P4d-2b b1, 2026-09-26). `Rig.reward` reads that instant
through `Session.wall_now` — the session's `SessionClock`, the one clock every welfare
instant is on — before `deliver` runs, so it is when the reward was commanded, before the
charge and the valve. The charge — `commanded` and `deliveries` — still lands before the
valve opens, as it always did, and the instant is stored only once the pump returns, so a
delivery the pump refused is charged but not timed. It is read for the console's time
since the last reward. Nothing compares it with a limit, and it is not refused when it is
not a number, so a display field can never end a trial.

**Whether a duration limit applies at all is declared, not inferred** (`welfare.Deployment`,
PI 2026-09-19). A rig session declares `RIG_FIXED` or `RIG_CHAIRED` and is refused without both
its mark and its ceiling; a cage-side kiosk session declares `CAGE_SIDE` and has no duration bound,
which S13 §4.0 carries. The field is required on `SessionSpec` with no default, because a rig
session nobody marked and a kiosk session with nothing to mark are indistinguishable to
anything that answers zero — and the absence of a mark must never be what disables a limit.

**Nor may the presence of both.** The interval is opened once, closed once and never runs
backwards: a return is refused unless it closes an open interval, refused while the animal is
recorded head-fixed, and refused before the departure; a closed interval refuses a preflight
and stops a running session rather than freezing its clock. **Out and back is one session**
(PI, asked and answered 2026-09-20): an animal returned briefly and brought out again starts a
new one, at the cost — which he weighed and accepted — of two session directories for an
animal returned mid-day, rather than one record with an unexplained gap. And **both marks are
wall-clock instants, and every welfare duration is read on the wall** (PI, 2026-09-20; P4d-2a
spec §10, 2026-09-26): the departure, the return and the head-fixation marks are kept as the
wall instants they are, so transport and chairing count by subtraction and no caller has a
second base to get wrong. The frame-derived session clock times trials and is passed to
`welfare` nowhere — a simulator counts frames without waiting for them, and mapping one base
onto the other is what failed. S8 §5.2 item 4 has all three accounts.

**Nor may a value that is not a number.** Every guard above is an *ordered* comparison and
**NaN is `False` against all of them**, so one NaN switched the duration limit off entirely —
through a bounded config's ceiling, and through `wlx run --out-of-cage-ago nan` (that flag is
`--out-of-cage-at TIME` since 2026-09-20 and can no longer carry a NaN; the guard stands for
every other caller). `bounds`
refuses a non-finite value at `Ceiling`, at `Floor` and at `validate`, so a limit that is not
a number cannot be constructed at all; `welfare` refuses one at the mark and on the computed
duration. **`inf` breaks them the other way and was not already refused**: it is ordered
but unreachable, so `seconds > inf` is `False` for every real duration and an `inf` ceiling is
never exceeded. An earlier version of this paragraph said `inf` was safe; that was measured
false, which is why the check is finiteness rather than a larger comparison.

Added 2026-09-06, because ceilings alone were not enough: `bounds.check_delivery` was called
by nothing outside its own tests for a week, so a task could command reward, a session could
run to completion, and no ceiling was ever asked. A bound nothing calls reads as present and
is not.

**Token-to-fluid conversion is welfare-critical since the reward structure plan's Task 16**
(2026-12-20; the token design's items T1-T3, approved by the PI 2026-12-19). It pays nothing of its
own: an exchange is the trial table's entry for the balance, charged by `welfare.Rig.exchange`
through `Welfare.deliver` (a kiosk lane's through `kiosk.Kiosk.charge`), as a reward is.
**The reward structure's code joined the list at its welfare review** (the PI, 2026-12-21, asked in
the UI, item 11 of its summary: "Add all of it"): `wl_xcon/sizes.py`, whole, the trial's size table,
every amount it pays capped and each exchange entry; `wl_xcon/pour.py`, whole, the pour wait and its
margin, its `MARGIN_S` of 18.78 s ("Approve 18.78 s for now", unmeasured, XC-806);
`wl_xcon/exchange.py`, whole, the token exchange; `preflight.missing_sizes`, which stops a run whose
task pays a size the animal's limits lack; and the call sites in `taskd` that decide fluid:
`Session._size_table` (the table built at each boundary), `Session._await_pour` (no trial while the
pump still pours), `Session._exchange_after` and `Session._block_ending` (when an exchange is paid),
and `Session._pay_out` (a person's pay-out of held tokens, only while paused with the animal held and
before a stop is decided); and the kiosk's `kiosk.Kiosk._pays` and `kiosk.Kiosk._room`, the doses a
lane's trial may need and whether the pump's queue has room for them. **Not yet welfare-critical,
because they do not exist:** stimulation bounds and gating (no `Stim` action). They belong on this
list the day they are written.

## The task model

**Within a trial: declarative data.** States, guarded transitions, entry/exit actions,
outcome codes. `taskd` executes it; the task never owns the frame loop. Statically
checkable, exhaustively simulatable, renderable as a diagram.

**What a trial pays: named sizes, a rule's pick and the trial's size table (the reward structure,
design approved by the PI 2026-12-19; its plan's Tasks 2, 3 and 5).** A task declares its rewards
(`task.Rewards`: one kind, `"animal"` or `"task"`, its sizes -- independent, linked to a base by a
multiple, or the task's own amount in mL -- its default size and its rules in order); a task that
declares none is the animal's sizes paying `reward_correct`, as before. At each trial boundary
`rewardrules.pick` names the size the trial pays (by condition, chance, streak or schedule; off the
welfare list, since it picks a name and never an amount), and **`sizes.build` makes the trial's size
table** (`wl_xcon/sizes.py`, the PI's item 6, to join the welfare list whole at the build's merge):
every declared size's `Entry` -- name, kind, why, `ml` paid, `uncapped_ml` asked, `exact_ml` after
the cap, `capped`, whole `doses`, form, groups, gap and delay, `as_record` giving the trial line's
`rewards[]` entry -- with the pick's entry under the default size's name. Each amount is capped
through `Bounds.cap` at the maximum of its own name, then, with a dose calibration, rounded down to
whole doses and never up (the PI's "Round down, record exact"), in exact decimal arithmetic so the
paid `ml` is never above the maximum by a rounding error. Refused at build, so the run does not
start: a size with no maximum, and with a calibration a size whose maximum is more than 15 doses,
the pump's queue (wl-juicer's; `bridge.QUEUE`, held equal by a test). Without a calibration (a chair
rig on the Python loop, "mL only until the engine") entries are in mL with no doses. `sizes.now`
gives one size at its current amount for the hand reward; `sizes.warnings` the console's sentences
for each cap and each size paying no dose; `sizes.check_setting` checks a person's reward setting
as it is offered, refusing a task amount past its maximum and, on the Python loop, pulses or a
delay. `sizes.write_added` appends a person-added size's row to `subjects/<animal>/sizes_added.jsonl`
on a line of its own after a torn one (P38) and synced, and `sizes.read_added` refuses a row it
cannot read by its line (item 10's writer); `cli._load_bounds` reads them back with the animal's
limits (item 9, in the welfare section). **Since its Task 11, a size the run's task pays and the
animal's limits lack is asked of a person** (item 10, to join the welfare list at the build's merge
with `preflight.missing_sizes`): the run's pre-flight has a `reward sizes` item that fails naming
each such size and `subjects/<animal>/bounds.py` (`sizes.lacking`: every declared size and each
linked size's base), the task checks item then building no table, so one cause fails one item. The
console's pre-flight asks for each one's starting value and maximum (`Preflight.missing`, in the
session's unit; `link.AddSize`), which the open session takes between runs
(`taskd.Session._add_size`, through `Service._route`'s hand-off to the session, unchanged; refused
during a run, as the service's other commands are) and `sizes.ask` checks -- both real and 0 or
more, the value not past the maximum, the unit the animal's other reward entries use, a name not
already in its limits, a maximum above 10 mL per reward only with its warning accepted -- before
it writes the row (who, when, the run) and adds the size to the session's limits. The session's
`config.json` gains it too, so a resume, which compares the animal's limits with it, still takes
the session; a process killed between the row and `config.json` is resumed all the same, a row
entered since the session's departure that `config.json` lacks taken as the size added
(`sizes.unrecorded`) and `config.json` repaired once resumed, while a size `config.json` lacks from
before the departure is still a change and refused. **Since 2026-12-21 (the PI's ruling R-E), an
added size is changed the same way** (`Preflight.added`, each a `link.AddedRow` at the values in
force; the page's `#change-sizes` form sends the same `AddSize`): `sizes.ask` takes a name the
added file already holds as a change, a new row, `Bounds.amend` applying it, its unit kept; a name
`bounds.py` defines is still never changed so. `sizes.unrecorded` takes a size whose latest row
differs from `config.json` as changed in the session. Each add and change is a `size` row of
`controls.jsonl` (`change` `added` or `changed`, with what it was; the final review's M-7). A kiosk
lane with an added size in doses past 10 mL at its calibration, its warning never accepted, does
not open (`sizes.unwarned_high`; M-9). `wlx run`, which has no console, refuses at
start with the item's sentence, naming its `--bounds` file, and a kiosk lane's run fails the item; the kiosk page's form is XC-805. Built between trials, never in a
frame. **Since its
Task 6, each trial's table is built at its boundary** (`taskd.Session._size_table`): after what was
staged applies and its condition is drawn, before anything of it is strobed, from the rule's pick at
that moment (`rewardrules.Moment`: the run's seed, the trial, its condition, block and place in it,
the paid streak and count, the run's seconds and the last timed pick that paid), held as
`Session.table` and `Session.pick` and given to the rig; the streak and paid counts are kept by
`rewardrules.Tally` at each trial's end, by the trial's own counting table, paid where the rig's
`paid` holds an entry. A trial that eases pays what its rule picks. **A run's start builds the table
once**, at the pre-flight (`preflight.task(bounds=, ml_per_dose=)`, failing its task checks item with
the build's sentence) and again as the run starts, so a size with no maximum, or one past 15 doses, is
refused before any trial (a size with no maximum by the `reward sizes` item since Task 11, above). A kiosk's room count (`Kiosk._pays`) reads the most doses of a table built
with staged values overlaid, reward settings among them, the default size counted at the largest
declared size. **Since its Task 8, a person changes a reward setting between trials**
(`Session.set`, item 7, in the welfare section): checked as it is offered, staged, and applied at
the next boundary (`Session._apply_staged`), before that trial's table is built, so no trial is
re-priced under way. The session holds each (`Session._rewarded`, read by `reward_settings` over
the declaration's own) across its runs; each change has its `parameter_changes.jsonl` row, a
bounded row's shape, a task's own amount's with `departs_from_task: true`, which marks the session
from that trial on (`Session.task_amounts_changed_from`, never cleared). A run's starting values
carrying one are refused as the run starts, and `_hand_back`, a range, a person's draw and an apply
of several refuse one; a revert never reaches one, since its act keeps no moment. `resume.read`
gives the last `set` of each and the mark (`Restoration.rewarded`, `task_amounts_changed_from`),
which `Session.resume` restores. The console's card lists the run's task's own reward settings
in their own section (`link.REWARD_SETTINGS`). **Since its Task 9, the record says what each trial
paid and why** (the design's §13): every trial line carries `reward_sizes` (the label, `"animal"`
or `"task"`), `rewards` (one `Entry.as_record` per reward the trial's charge returned from, in
order, from the rig's `paid` emptied as the trial starts, so a hand reward is never a trial's; a
kiosk lane's from its `_Charged.paid`, a dose the pump raised on after its charge included),
`pour_wait_s` (below; null on a kiosk lane's line, backlog XC-807) and, from the first trial a person's change to a
task's own amount applied to, `task_amounts_changed: true`; `fluid_ml` keeps its meaning and equals
the sum of `rewards[].ml` (held by a 500-trial test and by the fuzzer's I23); `params` never carries
a size. Each run's start row records the declaration (`rewards`: its kind and default, each size's
amount as the run starts, maximum, unit, base, multiple, form and delay, each rule's kind, pick and
settings in force), from the run-start build. wl-xpreproc and wl-xlivefeed are told
(`docs/pending-wl-preproc-amendments.md`, `docs/pending-wl-xlivefeed-amendments.md`).

**Since its Task 12, no trial starts while the pump is still pouring** (the design's §12, the PI's
item 11, approved 2026-12-19). `wl_xcon/pour.py` holds the wait and its bound, and the two call
sites are thin (the plan's Call 6). On a rig, `taskd.Session._await_pour` runs last at a trial's
boundary, after the drain, the commands and `_ends` and before the pause check, so a hand reward
given at the boundary delays the next trial too; it asks the pump (`pouring_s`: `bridge.Pump` from
its port's own account of when its queue empties, `welfare.Simulated` from a pace it is given, and
`welfare.Absent` refuses to say) and waits, idling no longer than the pump says it still owes, up to
a bound: the rewards' design time (their doses at the pump's pace, none on a rig with no dose
count), plus their delays, plus a margin -- with no dose count, once for each reward owed (the
final review's M-2, 2026-12-21) -- which is an engineering default, unmeasured, and awaits the PI at
the plan's Task 19 (backlog XC-806 measures the real wait, and both dose-time figures: the chair
rig's `pour.DOSE_BASE_S + pour.DOSE_REVOLUTION_S * N`, the kiosk's `0.05 + 0.2 N` in
`bridge.Pump.calibrated`). Past the bound the rig pauses
the session as `actor.System("pump")` (`taskd.SYSTEM_PUMP`, the record's
`{"kind": "system", "name": "pump"}`), the sentence "the pump has not finished the last reward after
N s; nothing more is commanded until it has" on the changes feed and accepted as the `pour unfinished`
warning; it never resumes by itself, and a person's resume asks again. The seconds a trial's start
waited are its line's `pour_wait_s` (0.0 when nothing was pouring). The kiosk asks the same at its
boundary (`Kiosk._poured`, from `Kiosk._room`): its bound is the doses the pump still owes at the
wait's start, at its pace, plus the margin, and past it the kiosk pauses for the pump with the same
sentence (its `fault` row, by `System("pump")`) and asks again after `pump_retry_s`. While a kiosk's
trial waits for the pour, its service waits between passes no longer than the pour has left
(`Kiosk.pour_left_s`), so the trial starts as the pour ends without a pass spinning. `pour.py` is
welfare-listed whole since the PI's welfare review of 2026-12-21.

**Since its Task 13, the console says whose reward sizes a session pays, and every cap** (the
design's §5, §7 and §9; no welfare-listed code changed). A run's start page, under its pre-flight,
says "Reward sizes: the animal's (from <animal>'s limits)" or "Reward sizes: set by the task"
(`link.Preflight.reward_sizes`), then each size as its first trial's table holds it at the run's
starting values (`Preflight.sizes`, `link.SizeRow`, built by `Service._preflight` with
`sizes.build`): its amount, its maximum and any cap, a capped size (or one paying no dose) in the
warnings' color, a linked size's base and multiple, its own value in the limits marked unused; on a
chair rig one line says its rewards are in mL until the Rust engine (the plan's Call 3). The header
says the same beside the fluid figures all session (`Telemetry.reward_sizes`; between runs, the
checked task's), and once a task's own amount has been changed "set by the task, changed from trial
N" (`Telemetry.task_amounts_changed_from`). **Every cap is on the warnings list** (`warnlist.of_sizes`,
codes `reward capped` and `reward pays no dose`, in every kind, from `sizes.warnings`): asked with the
run's pre-flight `warnings` item and accepted at its start like any other, beside the load-time
`long-reward-delay`; a cap a person's change brings about between trials is accepted as it appears,
by who set a multiple or a delay (`Session._reward_warned`, `how` `set`) or, where a raised base
capped a linked size, at the boundary that builds the table by nobody (`Session._sizes_warned`, `how`
`boundary`). **A resume rebuilds the rules** (`rewardrules.Carried`, `rewardrules.carry`): a plan's
run that goes on from the run its process stopped in (`Session._going_on`) draws its chances by
that run's seed and number, counts its streak and paid trials on from that run's lines (each by its
block's own table, `taskd._counted_by`), and runs its timed schedules' clock on from that run's last
line, the last paid timed pick with it, so the sizes paid after a restart are the ones an unbroken
run pays (`tests/test_reward_soak.py`); the start row says what it carried (`reward_rules_from`),
and every line carries the rule clock at its end (`run_s`). A run that is not a plan's, and a kiosk
lane, start their rules afresh (backlog XC-809).

**A task declares its tokens, and a `Token` leaves the loop on its frame (the token economy design,
approved by the PI 2026-12-19; the reward structure plan's Task 14).** `task.Tokens` holds what gains
and loses tokens (by an outcome's value, or `condition:<name>`), the maximum balance (a task setting,
not bounded config: item T9, which revised S8 §4 and REW-10), whether debt is allowed, the triggers
(`FullRow()`, `CashOut()`, `EveryN(n)`, `EndOfBlock()`), the exchange (`TokenExchange`: one of the
task's declared sizes, fixed or per token) and the row's look (`TokenLook`); `Task.tokens` is `None`
for a task with none, and its content hash is then unchanged. `Token(count, name)` and `Exchange()` are
actions compared by their fields; a `Token`'s count is the default of the reward setting
`reward:tokens:action:<name>` (`task.token_setting`), read once per trial at its values
(`run._token_counts`), so a frame finds it by identity. `run._emit` hands a `Token` to
`Effects.token(count, frame)` on the frame its edge is taken (`Unwired` refuses it, `Recorded` logs
it with its frame); an `Exchange` reaching the Python loop raises, since `check_task` refuses
`FullRow()` and `CashOut()` on it naming the Rust engine (`needs-engine`; the plan's Call 5), and
refuses, `bad-tokens`, a malformed declaration, an exchange size the task does not declare, and a
`Token` or `Exchange` in a task declaring no tokens. `run.payments` counts each `Exchange` and each
`Token` gaining tokens as a payment of the exchange (`run.EXCHANGED`), so a kiosk lane's room count
(`Kiosk._pays`, from `Lane.tokens`) counts it at the exchange size's maximum in doses. The bank, the
exchange through the size table, the record and the codes are the plan's Tasks 15 to 18; the four
codes are asked of wl-xtasks (`docs/pending-wl-xtasks-amendments.md`).

**Since its Task 15, each run of a task declaring tokens keeps a bank, every change a row** (the token
design's §5, §7 and §10; items T5 and T7; no welfare-listed code changed but `welfare.py`'s `Rig.token`,
which moves no fluid). `tokens.Bank` is an exact whole number, zero as the run starts (`taskd.Session.bank`,
one per run, given to the rig, `Rig.bank`, or a kiosk lane's `_Charged.bank`, its own animal's), ended
with the run. A `Token` changes it on its frame (`Rig.token`, reason `action:<name>`, the `Token`'s
name, since Task 16); the task's outcome and
`condition:<name>` rules change it at the trial's end, on its last frame (`Bank.outcome`). Each change is
a `tokens.Row` (`gain`, `loss`, `hand_give`, `hand_take`, `lost_at_end`, `exchange` from Task 16, and
`refused` for the part a gain past the maximum balance, or a loss past zero where the task allows no
debt, did not take), and every row but a refused one sums to the balance. The numbers are read at each
trial's boundary from the values in force (`Bank.begin_trial`): the task settings `tokens:max_balance`
and `tokens:debt_warn_trials` (each a console box since Task 17, `task.token_settings`) and the reward settings
`reward:tokens:gain:<key>`, `reward:tokens:loss:<key>` and `reward:tokens:action:<name>`, the last
reaching the loop because each trial's values now carry the reward settings in force. **Every trial line
carries `tokens`**: the balance at its start and end and its changes in order with their frames, null
for a task declaring none; a change made between trials (a hand token, Task 17) is no line's, so a
line's start is the line before's end plus the hand tokens between them. **A run's end loses what is
left** (item T5): a `lost_at_end` row, its reason the run's stop, and the end row's `token_balance` and
`lost_at_end`, written in the run's own end in `taskd`, never in `Service._end`; no fluid is paid for
them, and the next run, of the same task or another, starts at zero, but for a run that goes on after
its process stopped (Task 16, below). **Since Task 17, in a `wlx taskd` session a run's end holds what
is left for a person's pay-out** (the PI, 2026-12-20: "paying early should be explicitly clicked by the
experimenter, not done auto"): the bank is held (`Bank.hold`, which no change but a spend passes), the
end row's `tokens_held` saying how many, and the tokens are lost, as above, only when the next run
starts or the session ends (`Session._lose_held`, a `tokens_lost` row in `controls.jsonl` and the
bank's `lost_at_end`); a `wlx run` session and a kiosk lane lose them at the run's end as before. **A balance at or below zero for
`tokens:debt_warn_trials` trials in a row is warned** (item T7; `Session._tokens_warned`): "<animal>'s
token balance has been at or below zero for <N> trials", on the changes feed every spell and on the
warnings list (`warnings.jsonl`, code `token debt`, accepted at the boundary by nobody), never a
refusal.

**Since its Task 16, tokens are exchanged for fluid through the trial's size table** (the token
design's §6 and §10; items T1, T2, T3 and T6). `sizes.build` gives the table an exchange entry for
each balance from 1 to the most the trial can hold (`Table.exchange`, `why` `"exchange"`): a fixed
exchange pays its size and spends the whole balance; a per-token one pays its size's amount per token
for as many tokens as the size's maximum covers, rounded down to whole doses, spending only those,
the entry keeping the whole balance's asked amount as `uncapped_ml` (the plan's Call 9; rulings F6
and F7). `exchange.exchange` writes the bank's `exchange` row (tokens spent and kept) and, in a
session, a `controls.jsonl` row of kind `exchange` (the trial's number, spent, kept, mL, doses, the
run's completed trials, why), synced, **before** `Rig.exchange` commands the reward; a balance the
table holds no entry for is refused with nothing spent. `exchange.due` says when: after every N
completed trials of the run, counted by the trial's counting table (`EveryN`, its N the reward setting
`reward:tokens:every`), and after a block's last trial (`EndOfBlock`, judged before the line by the
scheduler's own rule, fall-back and time, `Scheduler.ends_if_expired`, and the plan's time limit),
one exchange a boundary; `taskd.Session._exchange_after` pays it after the trial's outcome and before
its line, so the line's `rewards` holds the entry and its `fluid_ml` the mL, once, and the next trial
waits for the pour at the next boundary (`_await_pour`). A kiosk lane exchanges through
`Kiosk.charge` with `sizes.Exchanged`, and its room count adds the dearest exchange once more for a
boundary trigger. **A kiosk lane whose largest reward and largest exchange pass the pump's 15-dose
queue together is warned as it opens** (XC-871; the PI's welfare review item 9, 2026-12-21: "Warn
when it loads"): an exchange waits while the queue lacks room for it (`kiosk._Charged.exchange_waits`)
and the trial's own reward is in it, so such an exchange is never paid while that reward pours, and
tokens it does not pay are lost at the run's end, recorded. The warning (`warnlist.of_exchange_room`,
code `exchange no room`) names both sizes, read at the run's starting values and its most balance,
and is asked with the run's other warnings in the lane's pre-flight (`Service._preflight`), accepted
by its assignment's acknowledgement and recorded in `warnings.jsonl`; never a refusal. **A run that goes on after its process stopped restores its bank** (item T6;
`resume.bank_carried`): the last line's `end`, then the rows after it -- an exchange whose trial wrote
no line (its tokens spent, its mL charged by `resume.read` as given, never paid again) and a person's
hand tokens before a trial with no line (Task 17's rows) -- and its count of completed trials, written
on its start row (`tokens_from`); the `session resumed` row says the balance and how many trials in
flight lost their changes. `Session.set` takes the token settings (`reward:tokens:gain:<key>`,
`loss:<key>`, `every`, `action:<name>`), each whole, a `Token`'s of its declared sign (ruling F38),
and the console lists them; `tokens:max_balance` and `tokens:debt_warn_trials` have their boxes since
Task 17. A rebuilt reward tally counts a trial paid by its own rewards, never its exchange
(`rewardrules.Tally.rebuild`).

**Since its Task 17, a person gives, takes and pays out tokens from the console** (the token design's
§9, item T4; the PI's ruling of 2026-12-20 on paying out). *give 1* and *take 1* beside the balance
send `link.HandTokens` (`kind` `tokens`, a whole count from -100 to 100, never zero, negative to
take), which the run applies at its next trial boundary (`Session._hand_tokens`): the bank's
`hand_give` or `hand_take` row by the person, clamped at the maximum balance, and a take past zero
where the task allows no debt taking the balance to zero with the rest `refused`, then a
`controls.jsonl` row of kind `tokens` (by, at, the trial it applies before as `trial_number`, the
count taken, the count asked, the balance after) and a feed line. Between runs of a `wlx taskd`
session it waits for the next run, applied as that run's bank starts, and dropped, said, if that
run's task declares no tokens or the session ends first; a run of a task declaring none refuses it.
A hand token moves no fluid; since Task 18 it strobes `HAND_TOKEN` with its row. **The pay-out**
(`link.PayOut`, `kind` `pay_out`; *pay out held tokens*, offered while the run's balance or the tokens
a run held are above zero, while the session is open; during a run given only while the session is
paused and held, and not once a stop is decided, the PI's ruling R-B of 2026-12-21) exchanges the whole balance through the last
trial's size table, `exchange.pay_out`, which checks the balance, its entry and the animal's limits
(`bounds.check_amount`) before anything is spent, then `exchange.exchange`, charged by `Welfare.deliver`
as every exchange; its `controls.jsonl` row is kind `payout` (by, spent, kept, mL, doses, size), read by
`resume.read` as fluid given (no line holds it) and by `resume.bank_carried` as the balance kept, and a
refusal is a `payout_refused` row with the limits' sentence. A run ended early pays nothing by itself:
the pay-out is the person's click. The frame carries `Telemetry.tokens` (`link.TokenState`: the run's
balance, the tokens held and those waiting), from which the console draws the controls.

**Since its Task 18, the screen draws the bank's count, and the four token codes are strobed** (the
token design's §8 and §10; the plan's Call 8). At each trial's boundary the session builds one stimulus
for each count from 0 to the most the bank can hold (`tokens.row`, a `tokens.TokenRow` of discs or
squares), at the look in force: the task's `TokenLook`, whose shape, size, spacing and place are five
console settings of every task declaring tokens (`tokens:look:shape`, `size_deg`, `spacing_deg`,
`eccentricity`, `direction`; ruling F18), the color the declaration's. Each frame the loop puts up, under
the name `tokens:row`, the one stimulus its bank's balance picks, `max(balance, 0)` by index
(`run.TokenShow`, `run._Loop.frame`), so a frame builds nothing for it and a change an edge takes shows
from the next frame; the console shows the balance signed. The first token sits at the row's place and
the rest run rightward, each `spacing_deg` of true visual angle from the last (`geometry.on_circle_deg`),
each drawn as an item at its own place (`screen`), never from a mean pixels-per-degree. `TOKEN_GAINED`
and `TOKEN_LOST` are strobed on the frame the bank takes a `Token`'s change (`run._emit`, one code a
`gain` or `loss` row, none for a change refused whole) and, for an outcome's rule, after the outcome
marker and before `TRIAL_END`; `TOKEN_EXCHANGED` with each `exchange` and `payout` row, and `HAND_TOKEN`
with each hand-token row, each row carrying its code (`event_code`). The codes are looked up by name,
and **a task declaring tokens is refused at load while the allocation lacks any of the four**
(`check`'s `unallocated-token-code`, naming wl-xtasks; ADR-0007). wl-xtasks numbered them on
2026-12-21 (XC-873): `TOKEN_GAINED` 4146, `TOKEN_LOST` 4147, `TOKEN_EXCHANGED` 4148, `HAND_TOKEN` 4149, written
by name in `tasks/allocation.py` until it publishes its own allocation, and held there by
`tests/test_allocation_codes.py`. The run's start row records the declaration
(`tokens`, every field). The console's bar adds the trials since the last exchange and, while the debt
warning stands, the trials in debt (`link.TokenState`'s `since_exchange` and `debt_trials`). **Tokens held
when the process stops between runs are held again** (XC-823): the run's end row records, beside
`tokens_held`, the last trial's exchange entry for each balance up to it (`held_exchange`), and a resume
holds the count again, less any pay-out since (`resume.held_after`), so a person can still pay it out
through those entries, checked against the animal's limits and charged as every exchange, or it is lost,
a `tokens_lost` row, when the next run starts or the session closes.

**A state whose wait is zero lasts no frame, since the pop-out revision (2026-11-19; TSK-78).** The
loop takes one edge a frame, its actions drawn on the next, and a state's waits count from the
frame after it is entered; but an edge entering a state whose plain `After` resolves to 0 or less
takes that `After`'s edge on the same frame (`run._Loop.passes`, built between trials), so with
`go_delay` 0 the array and the go are drawn on one frame. At most one such pass a frame, so a
cycle of zero waits ends on the longest trial, never looping inside a frame.

**The fixation point has a hold look and an act look, since the pop-out revision (the PI,
2026-11-16; TSK-79).** It stays on when the stimuli appear, and its change to its act look (an
`Update` of its looks) is the go. Each look is a setting of choices, and **a setting's start may be
one of its choices** (`Param.start`; XC-517): a run, the record (REC-27's form), the pre-flight and
the card take it as they take a choice set live, and a start that is none of them is refused as
the setting is built. A task that hides the point a window held the eye on, on an edge into its
reaction-time state or in that state's entry, is warned at load, accepted in every kind
(`fixation-hidden-at-go`, `check._hidden_at_go`).

**Between trials: ordinary Python.** Condition selection, blocks, staircases, adaptive
updates.

Representation is **Python declarations** (dataclass/pydantic) — plain text, diffable, and
readable in an ordinary IDE with autocomplete and type checking. Tasks are primarily
model-authored under experimenter direction, so the API optimizes for verifiability and
review rather than authoring ergonomics.

Event codes are **allocated in `wl-exptasks`, never invented in a task**; validation refuses
an unregistered code at load time.

**The task object, since engine build C1.** A task file defines one `Task` (`wl_xcon/task.py`;
engine spec §3.5): its trial structures by name, the default one -- the plain run's, and a
condition's that names none -- its plans (since engine build C2b, below), the settings it draws
at random each trial and from what (`Task.draws`, which a block type may replace with its own,
`Block.draws`; since engine build C3), what each of its
settings means (XC-288 §4.1: clear-cut with a direction, expected with
a direction and a note, or not a difficulty setting; and whether the setting is a criterion or a
stimulus), what it offers to choose (or `NO_CHOICE`) and how its reaction time is defined (§4.3;
the rig's own online estimate of it is each trial line's `rig_rt_s`, no key where the trial had
none: two frame numbers the loop stores as it takes the edge, `Result.reaction`, turned into
seconds between trials, unmeasured; `SessionRecord.trial` says what it runs from and to; XC-953),
and whether it needs a fixed head. The common settings' meanings are declared once, in
`wl_xcon/declarations.py`'s shared list, which a task overrides only with a note saying why; the
bounded settings' are a table there, outside `bounds.py`. `check.check_task` refuses a task that
leaves any of it undeclared, and gives one that needs a fixed head, in any session not declared
head-fixed (`RIG_FIXED`), a warning saying why, never a refusal (engine spec §20.1; the PI,
2026-10-11: "the experimenter needs free control most of the time"); `Session.set` validates
against the union of its structures' settings; each run's start row names the task's version by a
hash of what it declares (`versions.task`), never its path (§4.4), the hash carrying the format its
defaults were read at (`declarations.FORMAT`), and since the paradigms build the task itself by
its declared name (`task`, below). The format is defined here, in wl-xcon (the PI,
2026-10-11), and wl-xtasks writes its tasks in it.

**Paradigm, task, config and parts, since the paradigms build (2026-12-03; the paradigms design,
`docs/superpowers/specs/2026-12-02-paradigms-design.md`; ADR-0014).** The lab's library, wl-xtasks,
is a chain of three levels with shared code beside them, each level a Python declaration
(`wl_xcon/library.py`, Components above, holds every piece named here):
- **A paradigm** (`library.Paradigm`, `paradigms/<name>.py`) groups tasks and holds what the lab
  knows from them: a title, a summary, a description, its knowledge and design considerations,
  each text that may cite `docs/references/library.bib`, and who designed it. It runs nothing, and
  its version is its text's hash (`paradigm_version`).
- **A task** (`task.Task`, `tasks/<file>.py`) declares, besides everything above, its identity:
  a permanent `name`, a plain `title`, `designed_by`, `design_documents` (`"<repository>:<path>"`),
  its own `code` (0, or 100-255, strobed in its run's `RUN_START` and every `BLOCK_START`), its
  `home` paradigm and the paradigms it is `also_in`. **Six of these move no version**
  (`declarations.IDENTITY`); **`home` moves it** (the PI's answer 13). Name and code are literals
  in the `Task(...)` call, which the rig and CI read with the parser (`library.declared`), never
  running the file.
- **A config** (`library.Config`, `tasks/<task name>/<config name>.py`, a folder named by the
  task's declared name, so a renamed task file keeps its configs) is a set of starting values for
  the task's settings, with a title, a purpose and its designers. It adds or locks nothing, never
  sets a bounded or welfare-capped setting, and a run may start from none. Its version is its
  task's name and its settings, hashed (`config_version`).
- **A part** (`parts/<name>.py`) is shared code any task imports (`from parts.<name> import ...`),
  read from source through a load-scoped import at every load and never cached; its version is its
  file's bytes (`part_version`), and a change to what it declares moves each importing task's
  version, as its content changes.

**Names are permanent and never reused**: one rule, `^[a-z][a-z0-9]*(_[a-z0-9]+)*$`, 2-48
characters, for paradigms, tasks, configs and part stems, compared for duplicates as wl.works
compares them (`library.normalise`: lowercase, spaces, `_` and `-` removed). The rig refuses only
a duplicate task name or config name and a start naming a config it cannot read; a shared code
(`task-code-shared`) and an unread paradigm (`paradigm-unread`) are warnings, an undeclared name is
nothing, and a task declaring none is recorded by its file's stem. wl-xcon's five reference tasks
are engine fixtures, not lab tasks: each declares its file's stem as its name and no home,
paradigm or code (`tests/test_task_identity.py::test_reference_tasks_declare_their_stems`).
**`wlx describe`** writes the library's index, `tasks/index.json`, which wl.works reads, and
**`wlx describe --check`** is the library's CI (eight checks; Components above). **The run's
record** names what ran: a start row's `task` is the declared name and `task_file` the path given
(its presence marks the form), with `task_code`, `paradigm_home`, `paradigm_also_in`, `config`,
`config_settings`, `config_changed` and `versions`' `config`, `paradigms` and `parts`; the end row
gains `config_changed` (the record's shapes are in `docs/pending-wl-preproc-amendments.md`, their
last section).

**wl-xtasks holds the library in this layout** on its `paradigms` branch (built 2026-12-05 by the
paradigms plan's Tasks 11-14 and its fix wave; it merges after wl-xcon's, whose `wlx describe`
its CI runs): `paradigms/search_and_attention.py`; the pop-out search, `tasks/popout_search.py`,
declaring `popout_search`, code 100 and that home, its fixation point, ring and next-saccade answer
moved into `parts/` (`fixation`, `ring`, `next_saccade`); its config `tasks/popout_search/standard.py`,
which sets nothing; `designing.py`, empty; and `tasks/index.json`. Its workflow
`.github/workflows/index.yml` runs `wlx describe . --check` with wl-xcon's `main` checked out
unpinned, as a task is read by the wl-xcon that runs it; when the only failure is an index not
current, a place only wl-xcon's writing moved is a notice and the check stays green, and one the
author's change moved fails (`.github/scripts/stale_index.py`; regenerated by hand until XC-706,
always `--against` main's index at the merge-base, which is also the base a branch's run compares
with, so a retired name stays retired: the script fails a committed index dropping one).
The pop-out's content hash held through the move into parts and the identity fields and moved once,
at its home (the PI's answer 13): `tests/test_popout_paradigm.py` pins each migration step's hash
and review, reading which step the wl-xtasks checkout holds, since wl-xcon's CI checks out
wl-xtasks' branch named like its own, else its `main` (the plan's Ruling 6; the steps before the
last are dropped once both have merged, XC-880).

**Hard limits and the layout at the values set, since the console settings build (2026-11-18).**
Every bound a setting declares is a hard limit (the console settings design's §4; the PI,
2026-11-16, "Hard limits only where impossible"): a value past one is refused, `past-limit`, live
and at a run's start, by the paths that judged a value outside its range before
(`check.beyond_range`, which `Session.set` reaches through `_beyond_range` and the pre-flight
through `preflight.beyond`), saying the limit's one line of reason (`task.limit_reason`: below
0, a count below 1, a fraction above 1, or the task's own `Param.why`, 120 characters at most); a
bound with no reason is warned at load, `unexplained-limit`. A setting left open on a side
declares no span it was designed for, so the load judges it at its start (`check._at_start`), one
with no start left to the run's; a setting with both bounds is judged over them, and a set size
still declares its highest (`unbounded-set-size`, the PI's "Refuse at load" of 2026-10-14). **The
layout is judged at the values set** (`check.laid_out`): off the field, overlapping windows, a
crowded array, a window whose exit starts the answer reaching the objects, an object window
smaller than its object, touching objects, and a color set shown less saturated than asked or
past what the panel can show over a drawn luminance (`color-set-desaturated`,
`color-set-unreachable`; the whole-build review's I2) (`check.LAYOUT`), each naming the settings
beside their values; any refusal a structure's checks newly give at the values (a target index
past its array, a correlation past 1, a size of 0, a gaze window's radius or an object window's
ratio at or below 0, `bad-window-radius`, the whole-build review's I1); and a wait longer than any the task's own starting values give
(`longer-than-declared`). It is asked at a run's start, over each block, condition and each
draw's and staircase's two ends (`preflight.laid_out`, in `wlx taskd`'s pre-flight), and on every
change as it is offered -- a value, a range, a person's draw, a hand-back and a revert -- at what
the run will hold after it (`Session._laid_out`), compared with the layout at the values in force
(`Session._laid`): a new refusal refuses the change, nothing staged, and each new warning is
accepted by who made it and said on the feed; a layout check that raises at a run's start is
refused as `layout-unjudged`. Between trials, never in a frame. The checks
widened to a value outside its range (XC-352's D2) still run, behind the refusal (XC-516).
**The reference tasks keep only the bounds that stand** (the console settings plan's Task 5):
luminance's 80 cd/m² (the PI's, COL-29) and the training variant's primaries' full drive, a hold's
highest (its state ends at a fixed 10 s, or 3 s for the target's), a set size's highest, and the
standard 0 and 1; every size, window, place, ring, wait for fixation and rotation is open, and a
draw of one gives its own `low` and `high` (`bad-draw` otherwise).

**What a setting's box shows, declared by the task, since the console interface rework
(2026-11-19).** A `Param` may give a plain name, `label`, at most `task.LABEL_LIMIT` (40)
characters, and one sentence of what it is, `help`, at most `task.REASON_LIMIT` (120), each one
printable line (the design's goal 5; the PI, "Plain name, code name small"); declare itself
`whole`, its box showing no decimals and stepping by 1, its start, lowest, highest and step whole
where given or refused at load, `bad-whole` (goal 6; the task declares it, the console never
guesses it from the unit); a `step` above 0, else its unit's (`task.step_of`: `task.UNIT_STEPS`,
s 0.05, deg 0.1, mL 0.01, cd/m2 1, fraction 0.05, × disc radius 0.1, % 1; a whole setting 1; any
other unit 0.01); and, on a fraction, `percent`, shown ×100 with `%` while the setting, its
commands and the record keep the fraction. A task's `groups` (`task.Group`: a title of at most 40
characters, its settings' names, each once, and optionally a sentence placing each of them once as
`{name}`, read by the format parser, its words at most 120 characters) are settings that share one
box and one Apply (goal 8); each names a setting the task declares, sits in one group only, and is
never a ceiling, `reward_correct` or any entry the task rewards through, since "a reward size is
sent alone, by its own Apply" (`check.REWARD_ALONE`), and a group's settings share one section,
where its box sits (`task.section_of`; `bad-group`, at load). Each frame lists the task's groups,
title, settings in order, sentence and section (`Telemetry.groups`, each a `link.GroupRow`;
`Session.groups`; schema 23), which the page draws as one box (the console row above). Two settings declaring one plain name, case and spaces
aside, are refused at load too (`bad-label`), since their boxes would read alike. Each malformed
value is refused as the setting or group is built; each field is at a default that changes nothing
(`declarations.FORMAT` unraised), and each is part of the task's content hash. The reference tasks
declare their set sizes and target indices whole and nothing else; wl-xtasks' tasks, curated with
the PI, carry the names, sentences and groups. **A whole setting sent a fraction live** is refused
with a sentence where a change is judged (`Session._impossible`, ahead of its bounds), nothing
staged, never in `Session.set` (the plan's Review Focus 5); each row carries what the box needs
(telemetry schema 23).

**Sizes scaled by eccentricity, and object windows as a ratio, since the console settings build
(2026-11-18).** A setting a look draws its `size` by (`task.size_settings`: a `Disc`'s, `Square`'s,
`Cross`'s or `Polygon`'s, an array's looks and a look setting's choices among them) may be scaled on
its card (the design's §5; the PI, 2026-11-16, "Size = factor x eccentricity", 0.3° per degree as
in his 2020 arrays; STE-31): a person's form, `task.Scaled(factor)`, sent as a `SetForm` of shape
`scaled`, judged and staged as any form (`Session._scale`) and carried in each trial's values from
the next, `spec.values` keeping the fixed number beneath it, so no `Scaled` reaches telemetry. Each
object is drawn at `factor` times its own true eccentricity from straight ahead
(`task.size_at`, `geometry.polar_of_deg`; never an average, STE-27), bound where a fixed size is
bound, at the item's own cyclopean place (`screen._bind`), from values made between trials. An
object window may be a multiple of its object's radius (`ObjectWindows.scale`, exactly one of it
and `radius`, refused as built; on an array with a look of no single size, refused at load,
`unsized-window`), each object's window that ratio times half its own size at its own place
(`ObjectWindows.radius_at`), the same whether the size is fixed or scaled. The layout reads a
scaled size over the sizes it gives where it is drawn (`check._scaled_sizes`, `task.sized_places`):
a stimulus straight ahead is not drawn, and one drawn smaller than its fixed size says both
(`scaled-small`, a warning); a size past its declared bound at some object is refused
(`past-limit`); a window ratio below 1 is `window-inside-object`. Each trial line writes each
stimulus's `size_deg` and each array object's `size_deg`, `window_deg` and `drawn`
(`record._stimuli`), the scaling itself as its setting's `params` value, its `drawn` the form row's id, and a block end's
`varied` a `{"by": "scaled", "from", "factor"}`; the card says what each object gets in degrees
(`ParamRow.gives`), all as wl-preproc was told (XC-513, group 2).

**The training switch, since the console settings build (2026-11-18; its design's §8; TSK-77).**
A run with a training progression, a staircase or a pool has one switch, `Shaping`, staged to the
next trial: **on**, training as declared; **frozen** (`Scheduler.freeze`), a training
progression's stage moved by no rule, fall-back or time, nothing suggested and a suggestion
standing withdrawn, no staircase stepping, each frozen trial entering no bar nor, in a training
progression, its stage's count of trials or targets, nor its stage's time limit, whose clock
stops while frozen and picks up with the time it had left (`Scheduler.clock_held`; the PI,
2026-11-18, "Stop the clock"; the run's own time limit runs on), a person's move, value and
hand-back still applying; **full task** (`Scheduler.play_full`), the plan's declared finished version
(`Plan.full`, a `task.FullTask`: a block of the plan and values over its conditions, checked at
load, `bad-full-task`), entered as a block of its own, the stage left closing `shaping`, its
staircase held at its hardest level and its values where a condition's own would sit, under a
person's value and draw, each named `drawn: "full"`, no move by hand while it plays; on again, the
stage left reopens as a block of its own at its staircase's level, **picking up where it was**
(the PI, 2026-11-18): its trial count, its criterion and fall-back windows, a confirmed
progression's bars and the panel's last answers, and its time left as the full task found them,
the full task's trials and time in none of them (`scheduler._CARRIED`; `taskd.Session
._stage_spent`), each block's report in the run's end row counting its own trials. Each switch is judged at what it
leaves (`_possible`, `_laid_out` with the full task's block, `Session._full_judged`), written as a
`shaping` change row (`name` `"shaping"`, its two positions, no `sequence`), kept in each moment
(`Moment.shaping`) so a revert takes it back, and said on each trial line (`shaping`), as wl-preproc
was told (XC-513, group 4); a resumed run's replay of its record leaves frozen and full-task lines
out (`went_on`).

**Counting and repeats, since engine build C2a.** Each trial structure declares its counting table
(`task.Counting`; engine spec §16.1-16.2), naming the state its stimulus appears in: every answer
counted; a fixation break, no fixation, a lost tracker and a fault owed, shown again; a break after
the stimulus appears spent or owed as the task says, with no default (`check.check_task` refuses a
structure without a table); no response a miss where withholding is an answer; a wrong answer under
"until N correct" unpaid, never placed as a repeat; and a repeat limit, none unless a task sets one,
counting failed tries in a row of one trial, which any answer ends (the task's limit holding in
every block unless the block sets its own). A block may count by a table of its own
(`scheduler.Block.counting`). The scheduler places a repeat at a free random slot within the next k
trials, k at least 3, never the very next, unless nothing else can be drawn (§16.3); judges every
answer for a block's rule, and only answers (a block whose own table pays a broken hold, or a
failure to acquire the fixation point, as counted -- a hold-training block -- has it judged a miss;
a lost tracker and a fault never), and a break on a catch trial, wrong in every block (the PI,
2026-12-24; XC-952) -- a streak (a proportion of 1.0) every try in order, a percentage
every try unless a trainer sets it to *first answers only* (the recorded setting is
`first_answers`); ends a criterion block once its criterion is met, every target is used up and no
drum is waiting, drawing every condition past the targets; drums a block or a run when asked (every
trial that is not right back at once until it is, a console warning after ten failed tries in a
row); and forgives a condition's debt past its limit -- flagged as possible avoidance only when the
animal's own failures reached it -- or when a person clears one trial of it, or the rest, from the
console. **Drumming and *clear* are training aids** (the PI, 2026-10-18): off until a block declares
drumming or a trainer switches either on, with a standing banner on the console (a warning outside a training session) while one is on,
worded for the session's kind. Each trial's row records what it did to the count, whether its
stimulus appeared, the trial it repeats, the condition before it and the aids on; each run's end
row records the shortfalls, each condition's counts, and the run's `trials`, a trial and its
drummed repeats one, beside its `presentations`, the lines written. A trial that reaches the longest
trial, five minutes at the session's rate (`run.LONGEST_TRIAL_S`), is a missed acquisition
(`task.HANG_COUNTS_AS`, counted as no fixation is), owed by its structure's table and one of the N
in a plain "run N trials" run, whose table (`scheduler.EVERY_TRIAL`)
spends every non-answer, and said on the console. A hold runs its own time: the load-time check warns where a timeout on its
state can cut it short, a timeout listed before the hold that ties it included (`hold-cut-short`).
**What a trial draws, since engine build C3,** is arithmetic in one pure module,
`wl_xcon/variation.py`, shared by the code that checks, plays, records and reviews it: each value
from a hash of the run's seed, the trial's number in the run and the setting, never from the
scheduler's generators, so adding a draw moves no condition or repeat; a prepared list in shuffled
passes; the non-aging wait's tail drawn again; a factorial's conditions and their names; and a
sequence-balanced block's de Bruijn sequence, each cycle played as the linear one, its first
trials a lead-in. **The trial loop draws between trials**
(`taskd.Session._draw`): each setting from the open block's own draw, else the task's, or from its
condition's own range, but one a person holds; a repeat, ordinary or a drum's, keeps a `same`
setting's value and source and draws a `fresh` one anew; a factorial's conditions play as
hand-listed ones (`Session._plan`). Each trial's line says what it drew and from where (`drawn`)
and what a person held (`live`), a drawn direction written from 0 to 360, which of a person's
changes kept it out of moving up (`eased`) and its place in a designed block's plan (`planned`);
each run's start row records the task's draws, every field, and what each factorial made
(`generated`), and its end row, for each block, what varied in it -- by its conditions, by a draw
and from which range, or by a person (`varied`) -- and a designed block's plan (`planned`). The
change log (`parameter_changes.jsonl`) holds every change by its kind, each act with a change id:
a value set, a hand-back, a range, a revert, and the clears and switches also written to
`controls.jsonl`, and since the pop-out search build a confirmed progression's two, the rig's
suggestion of a move or of widening the task's pool (`suggested`) and a person's hold of one
(`declined`), appended after the rest; those that strobe `PARAM_CHANGED` carry `sequence`, and resume reads every kind,
failing closed on a row it cannot (REC-28; XC-288 §3.4). **A designed
block** (`task.SequenceBalanced`,
`task.Priming`) plays a plan the scheduler draws as it opens, from a generator of its own: a break
in it is never placed as a repeat, a sequence-balanced block's lost place recorded as a `designed`
shortfall, unless the block brings the trial back at once, under the repeat limit. **A trial a
live change eased** (`Scheduler.record`'s `eased`) is left out of a block's criterion and, in a
training progression, of a stage's number of trials and targets, and still judged toward the
fall-back.

**Plans and blocks, since engine build C2b.** A task declares its plans (`Task.plans`; engine spec
§13.1), and the operator chooses one at run start -- from the page, its pre-flight taken for
it, the task's first preselected for a session's first run and the plan last run for its later
ones (a plain last run repeated as the plain run), the plain run one more choice, or
`wlx run --plan` -- or none, the plain run.
A plan is its block types (`task.Block`: a named set of conditions, each naming the trial
structure it plays and counted by that structure's table unless its block has its own; ending once
every target is used up and, as declared, a criterion is met, a number of trials is run, or its
time runs out), how they follow (`Fixed`, `Cyclic`, `Balanced` -- shuffled rounds within the run --
`Random`, or `ByCriterion`, a training progression that moves up on a stage's rule or its time,
back one on a fall-back rule, and keeps its top stage going) and a run time limit. **A training
progression may be confirmed** (`ByCriterion(confirm=True)`; the pop-out search build, 2026-11-07;
the PI, "Rig suggests, trainer confirms"): no stage moves on its rules; between trials the rig
suggests moving up where a stage's criterion is met on its last answers given at the stage's
hardest step (its staircase at its last level, or a value a person holds at that level or beyond it
in the harder direction, `task.at_hardest` -- "Any trial played at the hardest step counts, whoever
set it there", the PI, 2026-11-07; a value merely near it stays eased -- or any
for a stage with none; an answer at an easier level neither counts nor breaks the window), and
back where the fall-back's is on its last
first answers, each judged on answers as a staircase classes them, never on a trial a person's
change eased toward moving up (`Scheduler.suggestion`); the suggestion is a `suggested`
change row and the frame's `suggestion`, withdrawn once its bar is missed by more than the plan's
margin, in answers (`ByCriterion.margin`, `Scheduler.holds`; the PI, 2026-11-08, "Stay up until 3
below"; 0, as soon as it stops being met), and a person
confirms it with *next block* or *back one* naming it, their `controls.jsonl` row naming it too,
or holds with `Decline`, a `declined` row (`Session._suggest`, `_move`, `_decline`); an answer to
a suggestion no longer standing is refused with a sentence. Every stage works on until a person
moves the run; a stage's time still moves it up. **A task may draw each trial's pair of looks from
a pool of pairings** (`task.Pool`, `Task.pool`; the pop-out search build's Task 5; the PI, "A pool
of four", "Start with fewer, add more", "Trainer picks at the prompt"): the pool's setting is a
whole number, the sum of the numbers 1, 2, 4 ... of the pairings it holds, so the existing `set`,
a run's start and the wire carry it unchanged, and one naming no pairing is refused with a
sentence at load, at a run's start and live (`check.unpooled`); each pairing is named, on the
console, in the review report and in those sentences, by its two looks' words, or by its colors'
names, `blue among red`, where each look's color is a color-set light, else by its place
(`Pool.named`; the build's final fixes); each trial draws one of the
pairings it holds, each as likely, into the odd one's look and the distractors', each line marking
both `drawn` `"pool"`, a repeat keeping its pairing and a person's value on either look holding
it -- **a held look that leaves a ticked pairing one color is a warning** naming each such pairing,
never a refusal (`pairing-one-color`, one of `check.LAYOUT`, `check._held_one_color`, judged with
what a person holds, `laid_out`'s `held`; the PI, 2026-11-28, "Warn"); under a confirmed progression the stage's bar to move up, judged over every pairing pooled,
also suggests widening it (`Scheduler.widening`, a `suggested` row of move `"widen"`, the frame's
`widen`), the stage's move offered first in one prompt that one hold answers whole, the trainer
widening with a `set`, which, as any change to the pool, starts both bars afresh and leaves the
staircase where it is (`Session._repooled`); a widening standing is confirmed where the pool's value
applied at a boundary adds a pairing, by a `set`, a hand-back or a revert, and the change row
applying that value names it (`suggestion`, as a confirming move's control row does; XC-491,
`taskd._pool_adds`, the one rule for both, and `Session._confirms`); the pool carries into the next
stage. **The trainer
taking one half of a prompt re-offers the other at once** (the PI, 2026-11-07, "Re-offer the other
at once"): a move up taken, the widening beside it is made again in the next stage on the bar that
met it (`Session._remake_widening`); a widening taken, the move up beside it is made again on its
own window, which the widening does not empty (`Scheduler.afresh`'s `keep_up`, the widening judged
on a twin window, `_widen`; `Session._remake_move`) -- each a new `suggested` row naming the one it
makes again (`remakes`), the old one answered "made again". **A block may
step one of its settings by a staircase** (`task.Staircase`, `Block.staircase`; the pop-out search
build, 2026-11-07): between trials, as the trial loop draws (`taskd.Session._climbing`), a level
harder after `down` right answers in a row and a level easier after `up` failures, by TSK-33's
classes (`task.staircase_verdict`), never past either end, started afresh as each block opens --
but a stage of a training progression the run returns to resumes at the level its staircase had
when the run left it, its count fresh (`Session._leave` at the move, `_climbing`, `_left`, rebuilt
by `went_on` after a crash from the lines and the start row's `left`; the PI, 2026-11-08, "Pick up
where it left"); a
person's value on the setting holds it and a hand-back resumes it at the level nearest that value,
and each trial's line marks the value it gave `drawn` `"staircase"`. **A task may declare special
trials** (`task.Special`, `Task.specials`; the pop-out revision's Task 3, 2026-11-19; TSK-80): each
kind its name, the setting giving its percentage of trials (in percent, 0 to 100) and the structure
it plays, refused at load where the structure is the task's default or absent or the share no such
setting (`bad-special`), their percentages past 100 at the task's starts a warning
(`specials-over-100`). Between trials, a trial of the default structure is drawn special or normal
from the run's seed (`Session._special`: `variation.unit(seed, trial, "special trial", 0)` against
the shares cumulated in declared order over 100, or over their sum past 100), a repeat keeping the
kind of the trial it repeats (`_specials`, pruned with `_paired`); a special trial plays its kind's
structure with the stage's values, draws, staircase value and pairing, counts in its bars and its
condition's count, **and steps no staircase** (the PI's "Only normal trials move it"; `giving` and
`stepping` apart in `Session.run`, `went_on` stepping only on a normal line). Each line writes
`trial_kind` (`"normal"`, the kind, or null for a task declaring none) and `stepped`
(`_Climb.step`'s answer, null where no staircase runs), and the start row `specials` (XC-543).
**A catch's array has no target** (`Array.found_by="none"`, one of `task.FOUND_BY`; the pop-out
revision's Task 4, its design's §8): neither look check judges it, since its objects may all look
alike, and a structure scoring a `SaccadeTo` or a `Hold` on its family's target is refused
(`bad-array`); **a place left empty** is a `Blank` among an array's looks, drawn as no item
(`screen._items`), no object to the layout checks (`check._neighbors`) and recorded `drawn: false`
on its `objects[]` entry. Each array entry writes `found_by`, and a `"none"` array `target: null`
with the declared place as `odd_place` (null on every other array; XC-543, wl-preproc 2026-11-19).
**An array may place its target** (`Array.place`; the drawings' try-out revision's Task 1, 2026-11-28;
its spec's Goal 2 and the PI's answers of 2026-11-28): a *place setting* (`task.is_place`, its
choices `task.ANY_PLACE` `"any"` and `task.CHOSEN_PLACE` `"chosen"`; two segments on the console)
beside the array's `target`, then a whole-number setting holding the chosen position, numbered from
0 at the first object, counterclockwise, as `stimuli[].objects` and the windows `<of>.<i>` number
them (a field on the console: a box shows at most `link.CHOICES_LIMIT` segments, and every position
up to the largest ring is allowed). Every reader of the target -- the looks, the object windows,
the record -- reads `Array.target_index`, which reads an unresolved place, or a position past the
ring, as 0 (`task.place_index`). **Resolved between trials, at the run loop's composition of the
trial's values** (`Session._place`, by `task.place_targets`), after the staircase, a condition, the
full task and a person have given `n` and before `_eased` and the world: at `"any"` an index among
the trial's own objects, each as likely, keyed by the run's seed, the trial's number and the setting
(`variation.unit`), written into the position setting and marked `drawn` `"place"` (`taskd.PLACE`;
`{"by": "place"}` in its block's `varied`), a repeat keeping the index of the trial it shows again
where its ring still holds it (`_placed`, pruned with `_paired`); a chosen position inside the ring
is its own value; **a chosen position past the ring falls back to "any"** for that trial, never
wrapped and never refused: the index drawn goes to the trial's screen, windows and record of where
its target was (the line's `stimuli[].target`, `record.trial`'s `places`), while its `params` keep
the position chosen. The layout warns `target-place-past-ring` (one of `check.LAYOUT`,
`check._past_ring`) as the values come to put a chosen position past the ring -- a position or a
place set, a set size lowered, a staircase's or a block's smaller ring -- once while it stays so,
its subject the position's setting; the load refuses no placed array as `target-outside-array`, and
refuses a place that is no place or a placed target that is no setting (`bad-block`). The census
resolves a place as a run does, its seed 0 (`simulate._placed`). **A trial run at a chosen position
counts toward no bar** (the PI, 2026-11-28, "Don't count them"; TRN-15): `task.chosen_places` names
each place setting at "chosen" in its values, and `Scheduler.record`'s `aside` keeps it out of moving
up and out of moving back alike -- the criterion's window, the fall-back's, a confirmed progression's
bars and the panel's last answers, and a stage's number of trials and its targets -- while it runs,
is recorded and steps no staircase (the PI, 2026-11-29, "Don't step it"); `went_on` replays no such
line toward a bar or a step, and the Training
pane says so under the stage (`web._not_counting`). One predicate says what a place setting is,
its choices exactly "any" and "chosen" (`task.is_place`), for the load, the console and the count.
**Each special kind's structure is judged for what no animal can get right** (TSK-69 revised;
`check.impossible`'s `specials`) on every condition playing the default structure: each kind at
load, whatever its percentage; at a run's start and live (`Session._possible`), each kind above 0,
so raising one is judged when it is set. Percentages set past 100 live are a warning on the feed
(`specials-over-100`, one of `check.LAYOUT`, `check._over_100`). The demo screen labels no
*target* on a catch's array (`pointer.drawn_windows`).
**Every number in a staircase
or a bar may be a setting** (the fix round, 2026-11-07; the PI, "everything should be adjustable in
the console"; TSK-75): a staircase's `down` and `up` and its levels by a step (`task.Steps`), read
from the run's live values between trials, a step changed re-deriving the levels at the level
nearest the value (`taskd._Climb.restep`); a criterion's and a fall-back's proportion and window,
read at each judgment (`task.rule_at`), their windows kept as long as their settings' highest so a
change restarts nothing. **A run may start at a named
block of its plan** (`start_block`; the pop-out search build's Task 6; its design §3.6, "the
trainer picks"), the blocks before it still there to move or fall back to: `wlx run
--start-block`, and `CheckRun` and `StartRun`'s `start_block`; one the run cannot start at (no
block of that name, no plan, an order that draws its blocks at random; `check.unstarted`) fails
the pre-flight's task checks, is refused by `wlx run` before its session opens and by
`Session.run` as their backstop; its start row records `start_block`, null for the first.
**The console's start carries it** through `Service._start`, welfare-listed, its pre-flight taken
for that block (the PI approved the change on 2026-11-07, asked in the UI; see that function's
paragraph above). The pre-flight offers the plan's stages, each staircase's levels and the level it would
start at, and the pool's pairings (`Preflight.stages`, `pool`), which the page's Setup tab draws
and its start sends as values only where a person changed them, and shows the animal's previous
session's end of the plan as its record left it (`Preflight.previous`; `resume.previous`,
`taskd.ended_said`), never carried (the design's §3.6: "nothing carries the stage across sessions on its
own"). **A resumed session's first run goes on from the run its process stopped in** (the
pop-out search plan's Review Focus 4): where it plays the same task, by its content, and plan,
names no block to start at, and that run's record holds no end for it or Ctrl-C ended it, it
starts at that run's stage, its staircase where the last step left it, count and all, its pool,
and a suggestion of a move or a widening still standing under its own id -- read back from the
record by the engine's own rules (`resume.LastRun`, `taskd.went_on`, `Scheduler.judged`), said in
its pre-flight (`Preflight.continues`) and on its changes feed; a person's value held is not
carried, nor a repeat waiting, and a record it cannot read back starts the run at its first
block. **And since the kiosk plan's Task 12 (the PI's answers of 2026-12-07, asked in the UI), on
rigs and the kiosk alike: its stage's count goes on** -- "40 trials done before the crash leaves 60
after": the trials that run played in the stage since it entered it count toward the stage's number
of trials and its conditions' targets again (`taskd._stage_lines`, `Scheduler.carry`; a designed
block's plan starts again, only its number of trials carried), **through any number of restarts**
(the Task 12 re-review, I3): while the stopped run played only in the stage, the walk goes back
through the runs before it (`resume.LastRun.before`, `taskd._stage_carry`), each one stopped with
its process, of the same plan and task by its content, the run after it started in the stage, to
where the stage was entered -- **and a staff member's scheduled
stop survives the restart** (`taskd._stop_left`): the last `schedule` row of that run no `cancel` or
`scheduled_stop` came after, held again from the next run's first boundary, its `schedule` row
written again there (`carried`), a clock time and a session's mL as they were set -- one that fell
due while the process was down ends the run there -- and a count of trials what is left of it, none
ended `animal_changed`; a row it cannot read back holds nothing, said on the feed. A run a person
or its plan ended carries neither, and a stop ends with its run, as it always has. **A run whose
task file changed while the process was down starts its plan afresh and says why** (the PI,
2026-12-07: "start fresh"; `taskd.carry_dropped`, one sentence for a rig's changes feed and a kiosk
lane's warning): the console warning names the task, says its stage and that stage's count were
played by another task and are not carried, and that its scheduled stop and its fluid limits still
hold. A block is one
stretch of trials under one type inside one run, opened by `BLOCK_START` before its first trial
and closed by `BLOCK_END` after its last. **Time limits are read between trials, in the run loop,
never in `Session._ends`**: on the time trials ran, pauses not counting; a drummed trial waiting
finishes first; neither is a welfare limit, and a run they end is `completed`, never `limit`, its
end row saying why (`end_reason`). A plan that can draw no further trial ends its run with a
sentence (the per-advance progress check).
A person moves a run on a block, or back one, from the console.
A live edit wins over a value a condition sets (engine spec §14.7). The load-time checks refuse a
plan that cannot run (`bad-plan`) and warn of one that may not do what was meant. Each run's start
row names its plan and writes it as declared, its end row says how each block ended and which block
of the stream it was (`block_ends`), and each trial's row names the structure it played and any
value a live edit overrode.

A session is a sequence of runs, each a sequence of **blocks**, and **interludes** (sub-tasks
such as calibration that the session enters and leaves without ending; engine build C6). Token
economies require session-scoped state and a persistent display layer that per-trial scenes do
not reset.

**The simulated animal plays a gaze task through the rig's gaze world, since the pop-out search
build** (XC-456, 2026-11-07). A simulated session (`wlx run`, `wlx taskd`, any `taskd.Session` whose
`world` is unset) plays each trial with gaze guards through `gaze.Tracked`, its gaze a simulated
eye's (`wl_xcon/simeye.py`: `Eye`, the sample source, and `Seeing`, `Tracked` showing it the
display; chosen per trial by `simulate.agent`), so the trial is scored by the rig's own map,
staleness, saccade detector and saccade rules (EYE-19), never by a rate. The eye is shown what the
display draws each frame and told each state's first frame, and plays the task's rules as a trained
animal knows them, read from the trial between trials: it fixates the fixation point when it is
shown; it answers once at the go, landing on the target at its `accuracy`, otherwise on a
distractor if one is drawn, else on empty space, after a log-normal latency about its
`rt_median_s`; on `early_rate` of trials it leaves fixation before the go; on `1 - engagement` it
looks away; on `false_alarm_rate` of trials (default 0, which adds no draw) it leaves the fixation window
in a catch's go, a `Hold` ending the trial in a right outcome, to an object drawn else empty space,
and `gaze.Tracked` scores it `FALSE_ALARM`. Its saccades have a minimum-jerk profile with Gaussian noise on every sample, ones the
detector confirms at the session's 240 Hz; its map is the identity (`simeye.MAPPING`). Its numbers
are engineering defaults with no published source sought, but the 85% correct of the engine spec's
"normal" animal (TSK-40), and are `taskd.SessionSpec`'s (`accuracy`, `rt_median_s`, `early_rate`,
`engagement`, and since the pop-out revision's Task 7 `false_alarm_rate`, 0 by default), set in
code (XC-146). A trial with no gaze guard, or one asking a guard no gaze
world answers (a lever, a touch, the photodiode; `simulate.gazes`), stays with the hazard
`simulate.Subject`, as does a census given one (`simulate.simulate`). Until then every simulated
trial was the `Subject`'s, which fires a guard by a hazard rate and has no gaze: the XC-410
review's probe L scored 115 CORRECT / 85 WRONG_TARGET by its rates where the rig scored where the
eye landed. The simulator is not the rig, but `gaze.Tracked` is: a frame through the eye builds
only what a rig's frame builds and the eye's sample (`tests/test_simeye.py`). **Given a
`simeye.Realism`, the eye has real optics and faults** (the eye-calibration block's design, §16): each
eye's raw vector comes from `tools/calibration_design.py`'s curved forward model, its meaning drifts
and jumps, P4 is lost past an eccentricity, an eye is lost for a stretch, flickering or for good, as
our own tracker's marks or as OpenIris's zeros through `eye.parse`, and its gaze scatters about the
dot; `Eye.truth` keeps the truth to test against. A session given `simulate.agent` on such an eye
plays its calibration block on it and scores the tasks after it through the map the block made
(that plan's Task 8; `tests/test_calibration_session.py`).

**One gaze position from both eyes, or from the one that tracks** (the eye-calibration block's
design, §6, for direct view; the PI, 2026-12-12). Given an `eyes.Eyes`, `gaze.Tracked` settles it
once a frame, and a window on both eyes, the saccade detector and the gaze signal all read its one
position: the two eyes' mean, or the one left when the other is lost or is left out for its map's
quality (`EyeRule`). An eye alone is corrected by half the mean difference over the last 0.1 s both
were in use that trial, so losing one does not move the position, and a lost eye returns only after
0.05 s of valid samples. With neither, the last position is held for the tracker's staleness and
then there is none. A late datagram is no loss. A window that names one eye reads that eye alone.
`Eyes.changes` says, between trials, which eyes were used from which frame and why, in room made
before the trial. Without an `Eyes`, the stereoscope's rule stands: each eye on its own, both
required where a window asks for both. **Every session with gaze gives one** since that plan's Task 8
(2026-12-13), the eyes its map in force lets the tasks use (`EyeMaps.rule`), and writes its changes
between trials (`eyes_used.jsonl`, below).

**The eye-calibration block, played by the session's own trial loop** (that design's §2, §3, §7 and
§12; its plan's Task 8, 2026-12-13). A run of a task whose structure waits on the calibration key
(`calblock.is_block`; wl-xtasks' `gaze_calibration`, whose code, 101, its run and block strobe, and
`tasks/calibration.py`, the same block with no code) is a block, not a scheduler's run: `Session._calibrate`
asks `calblock.Chooser` for each dot, plays it through `_boundary` and `_play` like any trial, with
the dot's place and window given (`calblock.places`, so the page needs no value typed), reads each
eye's hold from the samples the trial was shown (`calblock.HoldSamples`, a ring made between
trials) and judges it (`calblock.judge`), and puts each new map in force (`eyemaps.EyeMaps`), all
between trials. A first-ever session's first dots are taken by the key until three make a rough
map; a later one starts from the animal's last map under the same tracker, speed, optical setup
and view (`eyemaps.past`), which the tasks use unshifted from the session's first task, warned of
until a block runs (the PI, 2026-12-13), and which the block shifts on its first good center hold. A poor result waits at the
boundary for a person's choice (`link.EyeCommand`, one of repeat, simpler, last, anyway), asking
`_ends` on every pass, so a welfare limit still ends the run; a stop while it waits, or any
stop that would leave the tasks no usable eye, leaves the map out of use, puts the map from before the
block back in force as a new version (`EyeMaps.put_back`, which a resumed session reads back), and
says so. *Repeat* shows the dots short of their holds and the worst six, every hold kept
(`Chooser.again`). A carried map leaves out an eye refused when it was last judged, and one with no
usable eye is passed over (`Origin`, a row's `carried_from`). A person may skip or repeat a dot, end the block, pick a map's kind, or
change one of the block's settings (`calblock.Settings`) from the next dot. A task started with no
block run, a map put in force though poor, an earlier map passed over for its tracker, and windows
past the outermost dot, a block's map left out when its run stopped, and a task that reads gaze with no
eye in use, at its start or from a boundary on, are each warned of (`warnlist.of_eye_calibration`,
`of_no_eye`), never refused. **Three
files**, none in a session with no gaze: `eye_maps.jsonl`, a row per map, shift, choice, setting and
unused map; `eyes_used.jsonl`, each trial's changes of the eyes used by frame, then `none` as it
ends; and `eye_calibration.yaml`, the map in force by wl-xpreproc's reader's keys only, rewritten
whole at each change. Every trial's line names its `mapping_version`, the map in force as it
started (0 with none, null with no gaze). A resumed session goes on with the last whole row's map
(`EyeMaps.resumed`; `resume.read` says where none can be read back). The console sees the block
in `Telemetry.eye` (`link.EyeFrame`, schema 33).

**Drift, measured on the tasks' own fixations** (that design's §8; its plan's Task 10, 2026-12-13;
`wl_xcon/drift.py`). Each trial's first completed hold on its fixation point is in its result
(`run.Result.fixation`, the frames `FIXATION_ACQUIRED` and `FIXATION_END` were strobed on), whatever
its outcome. A task's trial with a fixation point has its world's source wrapped in slots made once
for the longest trial (`drift.Frames`), so each frame keeps one reference and builds nothing; at the
boundary after it, `Session._drift_after` reads each eye's median gaze over the hold, through the
map the trial was scored on, and `drift.Drift` keeps it where the point was within 1° of center and
the hold 0.3 s or more. The measure is each eye's and the position in use's median offset over the
last ten, the warning 0.3° on the position in use, from three fixations on. A person's `shift`
(`link.EyeCommand`) in a run, paused or not, or automatic correction when switched on and all ten
are in past the warning, moves each eye's map by minus its median as a new version
(`EyeMaps.shift`, given the new net total), its row naming who or `automatic` and the fixations it
came from; the list starts over at every new version (`Session._drifting`). Between runs, during a
block, with no map or with fewer than three fixations, the shift is refused saying why, and the
strip says it too (`EyeFrame.shift_why`), with the measure, whether the running task measures drift
at all, and a rerun suggested once a net shift passes 1°. Every number is a console setting
(`drift.Settings`, through the `eye` command's `set`).

**The dots run again in the middle of a task, and back to the same place in it** (that design's
§9; its plan's Task 11, 2026-12-13). A person's `rerun` (`link.EyeCommand`) in a run with gaze and a
map in force is held to the trial loop's next boundary inside the task's open block, once the
plan's questions are asked and before anything is drawn; there the loop steps aside
(`Session._step_aside`, a generator `trials` delegates to). The run keeps everything it holds in
memory -- its scheduler, block, counts, order, staircase and trial `index` -- and the calibration
task the session last ran as a block (else the checkout's `tasks/calibration.py`) plays the
chooser's rerun (`calblock.Chooser`, mode `rerun`: one hold per dot but those set aside today, then
the six worst until every eye in use is good) through the same `_boundary` and `_play`, so a stop,
a pause, a mark and the welfare limits (`_ends`) act on it as on any trial. Its trials take the
session's numbering and their own task's count (`Levels.start_aside`), every other place 0, are
counted at the session and that task alone (`Levels.end_aside`), and are written with
`interlude: "eye_calibration"`, `index` -1, `run` the run stepped aside from and block and condition
null (`record.INTERLUDE`); the readers that count a run's trials after a restart pass over them
(`taskd._played`), the fluid reader does not. `CALIBRATION_START` (258) goes out just before the
first one's `TRIAL_START` and `CALIBRATION_END` (259) after the last one's `TRIAL_END`, on every way
out but a dead process, with no `BLOCK_START` between. Its time is taken off the task's: the open
block's and the run's time limits count from starts moved on by it; the out-of-cage clock is not
touched. A command that moves the run (a block moved, a drum, owed trials cleared, training,
shaping, a suggestion declined) is held until the dots end, then carried out at the boundary the
run steps back to; a shift by drift and a second rerun are refused while they run. Nothing switches
on its own: the old map, with its shift, and the new are both scored on the rerun's holds and shown
side by side (`EyeFrame.rerun`, `old_*`, `new_*`) until `use_new`, which puts the new one in force as
a version whose holds name the rerun's trials and whose net shift is zero, or `keep_old`; either is
a `choice` row, and neither touches an earlier "start anyway". Refused, each with a sentence,
between runs, in a calibration block, in a kiosk lane (the plan's Call 11), with no gaze, with no
map, and where the calibration task cannot be loaded or the bounds file lacks `reward_calibration`
(the block's one refusal, §11).

**An answer the settings let come before the saccade detector is ready is warned of** (XC-505; the
PI, 2026-11-14, "Warn when settings allow it"). The detector is per trial (S5 §5): it takes its
first velocity on a trial's fifth sample and is ready only once it has `saccade.Params.warmup_samples`
of them, on frame 54 at the defaults, one sample a frame (`check.blind_frames`, held to the detector
and to `gaze.Tracked` by `tests/test_saccade_warmup.py`), so a state that waits on a saccade
(`SaccadeTo`, `SaccadeOnset`, or a clock one starts) begun sooner ends on its other exits, the task's
error. `check.answers_inside_warmup` counts, over each structure's states from its start, the fewest
frames to each state's entry as `run._Loop` runs them (`check._entries`): each wait at its value, a
draw at its lowest; a zero wait a pass on its entering frame (TSK-78), which leaves its state alone
where it surely is one; every other step a frame; no edge the detector decides followed. It warns,
`answer-inside-saccade-warmup`, in every kind, of each such state a trial can enter before the
detector is ready: at load over the plain run and every plan's blocks and conditions (`check_task`),
and at the values set (`check.laid_out`: the run's pre-flight and each live change), each at the
session's own frame period (`preflight.task`, `preflight.laid_out`, `taskd.Session._layouts`).
Nothing else changes.

**Two objects whose looks the pool swaps are warned of at the run's values** (XC-475; the PI,
2026-12-03, "Check the actual settings, warn"). A pool of pairings (`task.Pool`) holding two that
swap, one's odd look the other's distractors' (the pop-out's blue among red beside red among blue),
shows, on a trial of exactly two objects, one disc of each color, which has no right answer.
`check.pool_swaps` judges it as `check.impossible` judges a condition's trials, each pairing of the
pool in force as one trial's two looks together (a look a person holds or draws left out, as
`taskd.Session._pairing` leaves it), and **a block's staircase at the run's values**: its `Steps`
from the floor and by the step in force (`check._levels_set`), never over their declared ranges
as the load reads them (`check._staircase_levels`), so a staircase on a set size from a floor of 4
shows no two objects and one from 2 does (the pop-out's Crowd has none since 2026-12-06, BAS-06:
its one number of discs is judged as set). It warns, `pool-swaps-at-two-objects`, in every kind,
naming the block, its conditions, the settings that give two objects and the pairings that swap,
**at a run's start** (`preflight.laid_out`, one of the pre-flight's warnings) **and on a change
that brings it about** (`taskd.Session._layouts`, so `_laid_out` accepts it by whoever made the
change and says it on the feed, the change going through), never at load. XC-343's refusal
(`impossible-trial`, which reads no pool) is unchanged.

## Message contracts (draft v0)

- **Eye samples** (openiris -> taskd): OpenIris-native UDP poll on 9003
  (`WAITFORDATA` -> JSON). We stamp arrival with `CLOCK_MONOTONIC` and compute staleness.
  The protocol is not modified. The ACCES analog copy is a recorded channel, not the
  control path.
  **A live source in a session** (`wlx taskd --eye-source openiris:HOST[:PORT]`, port 9003 by
  default; the eye-calibration block's Task 9): `eye.Newest` polls it in a thread of its own and
  keeps the newest sample, so a frame's `poll` never waits, locks or allocates; it gives each sample
  once, stamped with the frame's time, and `None` between. A source that fails is a lost signal
  (`TRACKER_LOST` under the task's tolerance), never an exception in a frame. The session's gaze
  trials are then `gaze.Tracked` on it, with the map in force and the eyes in use; with no
  `--eye-source` the gaze is the simulated animal's, as before. `Newest`'s interface (one writer,
  one reader, the newest value, `close`) is kept small as the model of a compiled engine's eye
  input (the PI, 2026-12-13). What a poll costs a frame is on the dev machine alone:
  `docs/measurements/dev-machine/2026-12-13-eye-poll.md`.
- **Neural features** (`neurofeatd`/`rhxfeatd` -> taskd): ZMQ PUB/SUB, msgpack,
  schema-versioned; feature vector, channel-map hash, source sample index, publisher
  monotonic time, sequence number. Latest-wins.
- **Control/telemetry** (console <-> taskd): ZMQ REQ/REP for commands, PUB for telemetry,
  and PUSH/PULL for an operator's mark signal — eight bytes, read by the trial loop once
  per frame and stamped in the frame it arrives (P4d-2b b2a). **The calibration key rides the
  same socket** (`link.BY_HAND`, 2^63, past every mark number, `serve.MARK_ID_LIMIT`; the
  eye-calibration block's Task 7, 2026-12-13): `POST /commands` `{"kind": "by_hand"}` sends it
  ahead of every command; `taskd` tells it from a mark by its number, never stamps it, and in a
  trial that waits on `task.ByHand` the loop reads it every frame, before the gaze signal's test:
  in a state that waits on the key it ends the trial `CORRECT`, paying `reward_calibration`, at
  most once a trial; in a state that does not, it is taken there and pays nothing, never carried
  into a later state. A press anywhere else pays nothing too, and each is written as a `by_hand`
  control row saying why; those waiting before a dot are read off at its boundary, 64 at most. A
  calibration whose animal's limits lack `reward_calibration` is refused before its run starts as any
  task lacking a size is, the refusal giving the line its entry starts from, half the
  correct-trial reward at the same maximum (`preflight.reward_sizes`): by `wlx taskd`'s pre-flight
  (its `reward sizes` item, which asks a person for it), by `wlx run` before its session opens, and by
  `Session.run` for any other caller. Bearer token, rate limit, and a write-arbitration rule for concurrent
  writers.
- **Trial stream** (taskd -> the live-analysis PC, `wl-xlivefeed`; `trialstream.py`, wl-xlivefeed's
  plan, Tasks 2 and 3, 2026-12-06): **ZMQ PUB on a socket of its own**, beside the console link,
  whose sockets and `link.SCHEMA` it leaves untouched. **Each trial's line is one two-part
  message**, sent atomically (zmq_send(3), read 2026-12-06): part 0, the envelope, compact JSON
  with its keys sorted, `schema` (`trialstream.SCHEMA`, 1), `publisher` (16 hex characters,
  fixed for the stream's life), `seq` (from 0, rising by 1 on every line offered, sent or
  dropped, so a reader sees a lost line as a gap), `session`, `task` (what `trial_starts.jsonl`
  writes for the trial's run), `run` and `demo`; part 1, the line's UTF-8 bytes exactly as
  `trials.jsonl` holds them, without the `\n`. **`SCHEMA` covers the framing and the envelope's
  keys only**, and rises when either changes. The line inside carries no version, as
  `trials.jsonl` carries none: its shape is the record's, versioned with it, and **a change
  that renames or removes a key of the line is told to wl-xlivefeed as it is told to wl-preproc**
  (the plan's Call 1). Offered at the trial boundary only, never in a frame: sent with
  `DONTWAIT`, never blocking and never raising, on an in-process PUSH: **the PUB lives on a relay
  thread of its own** (`zmq.proxy`, in libzmq with the GIL released), so the readers'
  subscriptions, which a PUB reads in whichever call next touches it, are read there and never
  in `offer` (the review of 2026-12-06, I1: a listed reader's flood of subscriptions cost the
  trial thread's next offer tens of milliseconds). A line a PUB drops at its high-water mark
  (`--trial-stream-hwm`, 1 or more, 1000 by default, a choice, unmeasured; 0, ZeroMQ's no limit,
  is refused) is silent here and seen only as the reader's gap in `seq`. **The PUB's limits, set
  before it binds** (`trialstream.MAX_INBOUND_BYTES`, `HANDSHAKE_MS`, `HEARTBEAT_IVL_MS`,
  `HEARTBEAT_TIMEOUT_MS`; each a choice, unmeasured): no message over 1024 bytes is taken from any
  host, keyed or not (`ZMQ_MAXMSGSIZE`, inbound only, so lines of any length go out), so no host
  makes the rig hold a frame it declares; a connection that has not finished its handshake in
  2 s is dropped; and a reader that stops answering ZeroMQ's heartbeats (every 2 s) is
  disconnected after 10 s and its queue freed. No heartbeat of the stream's own: a quiet stream
  shows only as the age of its last line. **libzmq has no cap on connections**, so a host that
  reaches the port can still open connections faster than they are dropped, until the rig
  process runs out of descriptors and cannot open its own record files: **the rig's host
  firewall must let only the live-analysis PC's address reach the stream's port**, and the
  stream binds the rig's lab address (`tcp://RIG_LAB_ADDRESS:PORT`), never `0.0.0.0`. **Off by default; readable only by the readers the
  rig lists** (the PI, 2026-12-06, "Require a key", replacing the plan's "no authentication";
  separate keys, ruled on Task 2's review): the rig's key file (`--trial-stream-key`, made by
  `wlx trial-stream-key rig`) holds the stream's CURVE keypair and a `readers` section, one line
  per reader, its name and public key; each reader's own file (`wlx trial-stream-key reader`)
  holds its keypair and the rig's public key, and is copied to that reader alone, or is made on
  the reader itself (`wlx trial-stream-key reader --public-only --rig-public=KEY`; a key is passed as `--opt=VALUE`, since a Z85 key may begin with a dash), its secret never
  leaving it, and listed on the rig by its public key alone (`wlx trial-stream-key add`). The
  rig's key is refused if anyone but its owner may read or write it. The PUB is a
  CURVE server whose ZAP gate (RFC 27), on the stream's own context, admits only a listed
  reader's public key, which CURVE's vouch lets a reader claim only with its secret; the ZAP
  domain is enforced, so with no gate nobody is let in. A reader is revoked alone by deleting its
  line and starting `wlx run` or `wlx taskd` again: the list is read once, before anything
  binds, and CURVE asks the gate only at a reader's handshake. **Who read it is said**: each
  listed reader's first admission (its name, public key and address) on the command's output as
  it happens, and every reader's admissions and the refusals as the stream closes; never a
  secret, and never in the record. **It exposes** every trial's full
  line, the animal, the outcome and the fluid given among it, to each listed reader, and takes
  nothing back. **It never opens the command socket, and never unlocks it**: `--trial-stream`
  binds one PUB (and, in-process alone, its gate's REP on ZAP's address and its relay's PULL), and `--link` stays loopback
  unless `--link-allow-remote`, whatever the stream binds. **A kiosk's trials are never on it**
  (2026-12-12): the envelope names a session and never an animal, a kiosk session holds several,
  each lane counting its runs from 0, and wl-xlivefeed takes a session's animal from its first line
  (its `live.py`, `LiveRunner.add`, read at `96aab81`), so it would show every animal's trials as
  one animal's. Each lane is built on `trialstream.Off()` (`Service._lane_session`), and **a kiosk's
  service opens no stream at all**: given `--trial-stream` it binds no port, so the port stays free
  for a rig service on the same computer, and says why as it starts (`service.KIOSK_UNSTREAMED`). Each
  animal's `trials.jsonl` holds its trials as ever. Adding the animal to the envelope is XC-690.
- **The screen** (taskd <-> `wlx-display`, since build E): **shared memory**, one region
  `/dev/shm/wlx-display` (ADR-0013, the fourth path beside ADR-0003's three): the layout in one of two
  generation-numbered slots only when it changes, the frame number and live numbers in a seqlock block each
  frame, a futex tick per refresh, a ring of per-refresh reports back, the output's mode, a heartbeat, one client
  at a time. Linux only. Versioned by `shm.SCHEMA` (2) and the header's offsets; a client refuses any other.
- **Browser** (browser <-> console): HTTP, with server-sent events carrying rendered HTML
  fragments to the page (P4d-2b spec §1). WebSockets are deferred to the replica pane, if
  V11 shows a browser can carry it at display rate.
- **Who did it, in the record** (P4d-2b b2b slice 1, 2026-10-02): every row that names who
  (`controls.jsonl`, `welfare_notes.jsonl`, `runs.jsonl` and its pre-flight
  acknowledgments, `parameter_changes.jsonl`, `refusals.jsonl`, and since engine build B
  `warnings.jsonl`, each of whose rows names who accepted its warning and when) holds `by` as an actor's map
  (`actor.to_map`): `{"kind": "box", "name": …}` for a name typed at the rig PC, or
  `{"kind": "member", …}` for a wl.works member (**`wlx serve` makes one** from a token it
  has checked, b2b slice 2, built 2026-10-05; see the console's second listener below). A row the process writes itself, and a
  mark's stamp, holds `null`. **A string is a name recorded before b2b**; readers take
  it as written (`actor.read`), and no record is rewritten. The page shows the two kinds
  apart (`web._who`), so a box name typed to look like a member's still reads as typed.
- **The console's second listener** (P4d-2b b2b slice 2, built 2026-10-05; spec
  `2026-10-02-p4d2b-b2b-remote-signin-design.md`): `wlx serve --https HOST:PORT --tls-cert
  PATH --tls-key PATH --rig-page NAME=URL --wl-works-issuer URL --wl-works-cache PATH`
  also serves the rig's page over https on the lab network. A member signs in there with
  wl.works (PKCE); the browser holds the tokens in `sessionStorage`. `wlx serve` checks
  each Bearer token offline against wl.works' keys (`signin.py`, imported only when
  `--https` is given) and dispatches the command as that token's `actor.Member`. A broken https setup never
  stops `wlx serve`: the https page is off, the terminal and the rig PC's page say why, and
  the rig PC's page serves. wl.works is asked after binding, and its key set is fetched again
  every 15 minutes (b2b-ready, 2026-10-06). The rig
  PC's plain-http page is unchanged: a box name, loopback only. **`taskd`'s REP socket
  still trusts a member map from any local sender** (`actor.from_map`; XC-218), so
  loopback remains what bounds it. The welfare-critical list below is not widened.
- **Hardware truth:** every trial event gets a strobed word into the recorders, and every
  word the card sends, escapes and payload words included, is logged in the order sent to
  `xcon/words.jsonl`, each with its instant on the session's anchored clock
  (`Session.wall_now`) and no frame index (lab-time spec §3.1, XC-391), and, read just after
  it, its instant on the host's `CLOCK_MONOTONIC` (`mono`; the kiosk plan's Task 2), the clock
  a kiosk's touch panel stamps its events on, so an offline fit of the strobes against `mono`
  places each touch from its own kernel stamp (agreed with wl-xarcade 2026-12-06). The log is
  `codelog.Timed`, wrapped around the card in `Session.__post_init__` before `welfare.Rig` is
  built on it, and it is written at boundaries only: first in `Session._publish`, in `run()`'s
  `finally` and in `Session.end`; a write that fails is said once on the changes feed and
  never stops the session. **Each trial is framed in the
  stream** (XC-155): `TRIAL_START` (32) and its `TRIAL_NUMBER` escape (`0x8001`, four
  words) at the boundary before its first frame, and `TRIAL_END` (33) after its outcome
  marker. A trial with no outcome (a hang) still gets `TRIAL_END`; a trial that faults or
  is interrupted gets none. The escape is unbroken on every path the loop takes, but not
  on every exit: a card fault, a Ctrl-C, a SIGTERM or a crash between its words cuts it
  short, and wl-preproc's decoder then takes the next words as its payload whatever they
  are, losing that trial and what comes next with it. When a `wlx taskd` session goes on
  to another run with nothing strobed between, that is the next run's `RUN_START` and, if
  the escape was cut after its first or second word, that run's escape (below), and what
  the decoder makes of the rest can lose the opening of its first block and its first
  trial too (XC-199). wl-preproc's `assemble` then folds that run into the faulted one,
  which reads as closed by design, since the next run's `RUN_END` marker closes it; and a
  cut after the second word reads run number 2, 3 or 4 as a bare `SESSION_END`,
  `BLOCK_END` or `RUN_END`. A block's `BLOCK_START` escape and a run's (below) are cut
  short the same way. Read the stream
  through wl-preproc's `decode_stream`, never by value: from trial 1 the escape's payload
  words take marker values (1-4 are `SESSION_START`, `SESSION_END`, `BLOCK_END` and
  `RUN_END`, 32-38 the trial markers), trial 3's checksum is `BLOCK_START`'s `0x8002`,
  and trial 7's is the run escape's `0x8006`. The
  number counts from 1 across
  a session's runs and is the trial's `trial_number` in `trials.jsonl`, the field
  wl-preproc now joins a line to its recorded trial by: its `events/rigtrials.py`
  keys each line by it, and `nwb/conditions.py`'s `join` matches that key to the
  stream's `TRIAL_NUMBER` (its `main`, `b0f8b52`, 2026-10-01).
  Every line carries ten position numbers (`levels.Position`; session-levels spec §3),
  and since XC-026 (2026-10-01) the fluid commanded during the trial (`fluid_ml`) and its
  last reward's instant (`last_reward_at`), and since the reward structure's Task 9 each reward
  it paid (`rewards`, beside the label `reward_sizes`; "What a trial pays" above), and since XC-399 (2026-10-28) where each
  stimulus it showed was, and when (`stimuli`: for every `Show` and `Update` on the
  screen for a frame or more, its kind, its frame, when its presentation went off, the
  fields an `Update` set, whether its appearance is something to draw, its (x, y) and its
  true eccentricity and direction beside them, the direction from 0° to 360° and null at
  eccentricity 0 since 2026-10-30, an array's objects and target too; REC-26),
  which the trial loop keeps by reference (`run.Result.placed`) and the record resolves as
  the line is written, never in a frame. A position that cannot be resolved is written null with why (`unresolved`), never
  raised, so a trial that ran always has its line, and each unresolved stimulus is said on
  the changes feed once a run for each reason. **A run never starts with a place's setting
  unset** (XC-415; the PI, 2026-10-30, "Refuse to start"): a setting that can hold no value is
  refused at load wherever it places a window, a stimulus, an update or an array's objects (its
  set size, ring radius, phase or target index), or sizes a window, and one nothing gives a value
  in a structure the run plays is refused before the run starts -- by `wlx taskd`'s pre-flight,
  by `wlx run` before its session opens, and by `Session.run` (`check.unplaced`); so a position,
  an array's objects or its target is unresolved only where a value cannot be read (one `wlx run
  --set` binds that is none of its kind, XC-159). **Each trial's start is written too**, as a
  row of `trial_starts.jsonl` — its ten numbers, its run and its task — at the boundary,
  after its words are computed and before its first strobe (XC-026 spec §8a item 1): a
  trial that dies mid-trial has strobed its number and has no line, and a resume takes
  every number from these rows, so none is issued twice after a process crash (below).
  `CONDITION` is not emitted yet (XC-197).
  **Each block is marked too** (the session-levels spec, 2026-10-01): `BLOCK_START`
  (`0x8002`, its `block_in_session` and its task's own code, `Task.code`, 0 for a task
  declaring none; the paradigms design §5.10) just before the block's first `TRIAL_START`, and `BLOCK_END` (3) after its last
  `TRIAL_END` when its block type is done or its run ends by design; a run that faults
  or is interrupted (a Ctrl-C or a SIGTERM) sends no `BLOCK_END` for its open block,
  as it sends no `RUN_END`; a kiosk lane parked at a boundary as its kiosk ends or its
  process stops sends both (`Turn.END`), and on a kiosk every end word has its `ended` row
  in the session log, naming its lane and its place in `words.jsonl`. A block is a
  stretch of trials under one block type inside a run, not a run (the PI, 2026-10-01).
  **And each run, in wl-preproc's terms** (XC-205, sent since 2026-10-01): its `RUN_START`
  escape (`0x8006`, the run's `run_in_session` and its task's code, as for a block),
  unbroken, right after the allocation's `RUN_START` code (4135) and before the run's
  first `BLOCK_START`; and its `RUN_END` marker (4) on an end by design, after the run's
  last `BLOCK_END` and before the allocation's `RUN_END` code (4136). So a run reads
  4135, the escape, each block with its trials and its `BLOCK_END`, marker 4, 4136. A run
  that faults or is interrupted sends neither the marker nor 4136, and a run stopped
  before its first trial is the escape and the marker with no block between. The escape
  and the marker go out whether or not the allocation has 4135 and 4136; wl-preproc
  stores those two and reads nothing from them.
  **And each fixation, for the eye's calibration** (the eye-calibration codes design,
  `docs/superpowers/specs/2026-12-08-eye-calibration-codes-design.md`; the PI, 2026-12-08):
  the trial loop strobes wl-preproc's `TARGET_POSITION` escape (`0x8004`, role 0 and the
  fixation point's x and y in hundredths of a degree, five words, unbroken) with each action
  that puts the fixation point up or moves it, `FIXATION_ACQUIRED` (256) once a hold on a
  window scoring it (its acquisition window or a tighter one) has run the settle (`fixation_settle`, a console setting on every task that fixates,
  starting at an unmeasured 50 ms; one not shorter than the hold is the warning
  `settle-swallows-hold`), and `FIXATION_END` (257) as that hold completes, before
  the completing edge's own actions; never `FIXATION_END` on a break. **The framework's, for
  every task**: `eyecodes` finds the fixation window from the trial's structure (the first
  `Entered` or `Hold` reached from its start, on a `Window` that scores a stimulus) and
  `taskd` passes `run_trial(..., fixation_codes=True)` for every trial of a session of one
  animal, so no task writes them. **A kiosk lane strobes none of the three, whatever its task**
  (2026-12-12): its animal is head-free and answers by touch, and no eye tracker reads it. A
  touch task has no fixation window to find; a gaze task assigned to a lane has one, and its
  hold would have been strobed as a fixation no eye made. **So a lane is not offered the settle
  either**: `fixation_settle` is not among its settings, `settle-swallows-hold` is never said of it,
  and one its assignment gives is said, at the starting values, to do nothing there. They go through `welfare.Rig.mark`, unchanged, as a task's marks do; a census
  (`simulate.run`) strobes none. 256 and 257 were allocated before ADR-0007 and are emitted,
  not allocated; no allocation names them.
  **A resumed session goes on in the same recording** (XC-026, 2026-10-01): the crashed
  run, its open block and its trial cut short stay unclosed, as for any interrupted run;
  the resume strobes the provisional `SESSION_RESUMED` (4137) once, when the allocation
  has that code, and the next run's escape carries the next run number, with every block
  and trial number continuing, so one recording never repeats a trial, block or run
  number. **That holds across a process crash, not a power loss**: the start rows a
  resume numbers from are flushed to the operating system before their strobes, never
  `fsync`ed, so a host that loses power can lose rows whose numbers the recording
  already holds, and a resume would issue them again. **A resumed rig-fixed
  session strobes another `HEAD_FIXED` (4128) at the resume, with no `HEAD_RELEASED`
  (4129) between, unless its runs were ended before the crash** (XC-026 spec §8a item 2,
  and §3's note of 2026-10-01): a run needs the head marked fixed, and nothing recorded
  whether it was released across the crash. A session ended before the crash had its
  4129 strobed by End session and comes back waiting for its return, with no run to
  start, so its resume strobes no 4128. So a stream holds one or more 4128 and at most
  one 4129, after the last 4128: at the session's end, or before the 4137 of a resume
  that brings it back waiting. The session's own restraint time counts from the latest
  4128, an undercount. Restraint bounds nothing (the PI, 2026-09-19 and 2026-09-26).

## The display: direct view, and stereo as viewports

**Two setups share one screen, fixed 57 cm from the eyes** (`2026-09-28-direct-view-design.md`;
the PI, 2026-12-01, with the ASUS PG32UCDM3; 50 cm before).
**Direct view** — both eyes see the whole panel — is where most experiments run, the first
animal task included. The split-screen mirror stereoscope is a removable device in front of the
same screen. The operator picks the setup at session start. Each setup has its own field in
`geometry.py`, built from the rig's settings (`tasks/rig.py`): the whole panel less the light
sensors' housings, or the stereoscope's viewport stopped by its mask.

**A task says which setup it is written for**: `Trial.view`, `"direct"`, `"stereoscope"` or
`"either"` (the default). Disparity, a random-dot stereogram or a stimulus shown to one eye needs
`"stereoscope"`, a load-time finding at every load. Check 8 against the session's field, and the
finding for a task written for the other setup, need the session's geometry, and **the checks now
run against the session's own field, from `--rig` and `--view`** (`wlx run` and `wlx check`,
direct view part 2, 2026-09-29): a task that does not pass in the chosen setup is refused before
the session opens. *Since the PI's rulings on XC-352 (2026-10-11, A12)* a task written for the
other setup is a warning saying what that setup changes, not a refusal, unless it shows each eye
its own image in direct view, which an unmirrored screen cannot show; its field still holds it.
The setup is in the session record and in telemetry (schema 32; the setup since 9).

Through the stereoscope each eye views one half of the panel through redirection mirrors
[@wheatstone1838contributions; @cox2019temporal; @dougherty2021binocular]. Therefore one
window, one flip, one refresh clock, no genlock — **two viewports on one framebuffer**, in
cyclopean coordinates with disparity as a stimulus property. A task without disparity or
per-eye content is the zero-disparity case of the same path, and runs in either setup.

Per-eye viewport geometry (center, folded optical path length, deg/pixel) is computed from
the rig file (`geometry.py`, `viewport.py`) until V9 measures it. **Vergence is not set by
angling the mirrors** (optics drawing §6 rules that out): each eye's image is moved by a
software offset, `atan(E/D)` from the rig file's half-IPD `E` and path `D`
(`Geometry.vergence_half_deg`, engine build A1), computed, not measured. Photodiode patches
sit outside both viewports, at a bottom corner, and under the sensors' housings in direct
view. Panel left/right nonuniformity is by construction an interocular mismatch and is
photometered in V9 (validation.md; V1 is display timing). *(Corrected 2026-10-08: this said V1.)*

The **screen description** (`wl_xcon/screen.py`) and the **exact drawer** (`wl_xcon/exact.py`, with
`look.py` and `viewport.py`) exist since engine build A1 (2026-10-07). **Since build E's Task 6
(2026-11-21) a session's trials are paced on a display** (`wl_xcon/display.py`): each trial's world is
wrapped in `display.Paced`, which on a frame whose screen changed resolves it once
(`screen.Resolver`, each stimulus's items and each color's light kept for the trial; XC-315) and
publishes its layout to the display process's region, writes each frame into its seqlock block and
waits for its tick; a frame with no change builds nothing. A display that stalls past `STALL_S` or
refuses a layout ends the trial as `Outcome.FAULT` (`run.Fault`): one too large for its slot
(`TooLarge`), or one the display drew black because it could not draw it (`display.Refused`, on the
report's `shm.REFUSED`; build E's whole-build review, I1); a frame the display has not taken
`CATCH_UP` refreshes on is counted (`missed_*` in `Telemetry.display`). **Since Task 9 a display that dies
pauses the session, and its return resumes it** (the design's §5.7 and §9 item 3, the PI's "Resume by
itself"): a trial that ended `FAULT` because the display failed (a stall, a region gone; never a
layout refused, `display.Paced.failed`), or a boundary that finds it dead, between trials
or at a run's start, pauses the session at that boundary as the rig itself, `actor.System("display")`
(`taskd.SYSTEM_DISPLAY`, the record's `{"kind": "system", "name": "display"}`, accepted by
wl-preproc as written on 2026-11-24): `PAUSE` strobed, or the `pause unmarked` warning accepted by the
rig. Each pass of the paused loop asks, from its per-pass `publish` (the plan's Call 6, so the
welfare-listed `Session._hold` keeps its code), whether the display is alive at the rate the run began
on (its mode read afresh, `warnlist.REFRESH_WITHIN`), and resumes the session as the rig when it is,
`RESUME` strobed; back at another rate it stays paused, saying both, and **a run does not start on a
display at another rate than the session's frames are paced at** (the whole-build review, I2: the same
sentence, refused). A display found restarted at a boundary is said on the changes feed, its old
region's unread reports counted lost (M3). `_ends` is asked on every pass as
before, so the out-of-cage limit and a scheduled stop end a session the rig paused. A person's resume
while the display is not back is refused with a sentence, and a person's pause during the rig's makes
the pause the person's (a `pause` row by the person, `event_code` null), never resumed by the display;
no console can send as the rig (`link._actor` refuses a system actor). This changes what the
welfare-listed paused loop does, and goes to the PI's numbered welfare review before merge.
`display.NoOp`, every simulated
session's display unless it is given another, resolves nothing and shows every frame on time; the
display's late refreshes reach telemetry at each boundary (`Telemetry.display`, schema 25). **Since
Task 7 a session runs at its display's reported rate**: the display writes the output's mode into its
region (`shm.SCHEMA` 2, ADR-0013), `wlx taskd` takes each session's frame period from it and checks it
against the rig file's mode (`Rig.refresh_hz`, `bit_depth`, `variable_refresh`, `panel_identity`;
`warnlist.of_display`, a mismatch a warning), and refuses an open while it cannot be had; **a session
draws at the resolution its display reports** (the PI, 2026-11-24, "Draw at the display's";
`display.setup_for`): every size and position in degrees on the rig file's panel in centimeters, the
light-sensor patches scaled to keep their size on the panel, the mismatch warning saying so; `wlx taskd
--display noop` (the default) and `wlx run` run on a no-op display in the rig file's mode
(`display.NoOp.at`), `--display process` on the display process, Linux only; a session that is no
demo on the no-op display is warned that the screen shows the animal nothing (`display-none`). What
the screen shows between trials is a console setting on every task (`task.between_settings`: the
trial's background, the task's own `Trial.between`, or a gray; the task's own by default where it
declares one, else the background, DISP-35). **Since Task 8 the display process takes an output**
(`display/wlx-display`): `wlx-display direct` presents through `VK_KHR_display` on a display plane, no
compositor, at most two images in flight, in the output's 10-bit format where it offers one (else its
8-bit one, dithered), paced by `VK_EXT_present_timing` where the driver offers it (each frame presented
for its refresh at an absolute time, its first-pixel-out time written into its report a few refreshes
later, so 0 there means not yet known: `shm.ReportBuffer.first_pixel_known`, ADR-0013), else by the
vblank counter (`VK_EXT_display_control`), else by the clock; a held output is refused with "cannot take
the display: …" and leaves no region; the card's output table is reported "unchecked" (XC-580).
`direct --dry-run` draws one frame in the output's format without taking it; `wlx-display window` runs
the same loop in a desktop window labeled "development: not timing-valid" (its mode's `development`
true); `wlx-display list` names the outputs, their modes and what a surface on each offers. The
present-timing FFI that `ash` lacks is hand-written (`display/gpu/src/ffi.rs`) and checked at compile time
against the pinned Khronos `vk.xml` (`display/gpu/src/layout_check.rs`, generated). **On a screen since 2026-11-24** (the PI's sitting at wh-dws0; driver timestamps, not light;
its measurement folder `docs/measurements/wh-dws0/2026-11-24-display-proof/`): `direct`'s first
light (`tools/display_first_light.sh`) showed every frame at the refresh after its tick, and **the desktop proof**
(`tools/display_proof.sh`, Task 10: the pop-out on `direct` at 120 Hz on the Samsung G8 for at least 60 s, 7200
refreshes; its pass mark no late frame, every frame shown at the refresh after its tick, and each frame's work inside
4.17 ms at least 99.9% of the time, with the GPU's graphics clock held at its lock in every sample, design §9.1 as
amended 2026-11-24) **passed**, with present timing. **The fallback without it** (`--no-present-timing`, paced by
the vblank counter) stopped at that sitting with "Vulkan refused waiting for a vblank: TIMEOUT", having waited for a
vblank before presenting any image; it now presents black frames first (Task 10c), and at the PI's second sitting
the same day it ran: first light 1201 refreshes, none late, every one at the refresh after its tick, and the 60 s
pop-out 7294 frames, none late, every one at N+1, reported with no pass mark (the same measurement folder). Every
GPU match passes on wh-dws0's NVIDIA card (RTX 4080 SUPER, off-screen). The proof is repeated on the rig's own panel, the
PG32UCDM3, when it is bought (XC-588). **The GPU's clocks are locked for the proof and for sessions** (the PI, 2026-11-24, "Lock the
clocks": pitfall P32; `nvidia-smi -lgc`, by hand on wh-dws0, at boot on the rig, XC-583). `direct` needs the cards'
device nodes (`/dev/dri/card*`), which the seat's own login has and an SSH login lacks (pitfall P35). A tile no item's
bounds touch is written without the canvas (Task 10b), still held to `exact`. The screen log (engine build F) will read the same reports. Since demo
mode (2026-11-14) a demo's world resolves its screen for the page (`pointer.Drawing`), and
`wl_xcon/demoscreen.py` draws it with the exact drawer for `wlx serve`, never in the rig service's
process: at a preview of the panel (`viewport.preview`, its size chosen by
`tools/measure_demo_drawing.py`'s measurement, `docs/measurements/dev-machine/2026-11-14-demo-drawing-preview.md`),
through the sRGB standard, as a PNG in an SVG labeled as demo mode §4.4's table says, on a thread of its
own that draws the newest screen next. It draws the exact drawer's image bit for bit, faster
(`demoscreen.draw`): the background once, then each group of stimuli by `exact.draw` over its own
box alone (its `region`), `exact.py` unchanged.

**Color, since engine build A2.** A cone color (`DKL`, `ConeContrast`) is a contrast about its
background in the lab's one observer, the CIE 2006 10° cone fundamentals (`wl_xcon/cones.py`; the
CIE's table bundled unmodified in `wl_xcon/cie/` under CC BY-SA 4.0 and read only when its
checksum is the CIE's, ADR-0012), turned into CIE XYZ through the session's calibration
(`photometry.cone_xyz`): on the default through the CIE's LMS-to-XYZ_F,10 matrix inverted, on a
measured record through its primaries' spectra (ADR-0011), and on one measured without spectra as
on the default, with a warning (XC-352's E3). `check` holds every light to the panel
by full conversion against every lit value of its background, and the exact drawer's last step
turns each pixel into output levels through the calibration's measured, black-subtracted transfer
(`exact.output_levels`), clipping one the panel cannot make, whose light `exact.shown` gives and
`check`'s `unrealizable-color` warning names (the PI, 2026-10-11, XC-352's A20). Each session's `config.json` records
the observer, how its cone colors converted and which luminance their isoluminance held.

**Color sets, since the pop-out search build (2026-11-07).** A `ColorSet` (`wl_xcon/photometry.py`)
is plain data, named CIE 1931 chromaticities with an apex and a luminance, read from a file beside
its task (wl-xtasks' `stimuli/`), and a `ColorSetLight` is one of its colors as an absolute light,
so it runs on the black background, where no cone color does. `photometry.realize` puts the set on
the session's calibration with each color's **macaque luminance**, L + M at L:M 1 on the
Stockman-Sharpe 2° fundamentals (`cones.macaque_luminance`; the CIE's own 2006 2° table, bundled
unmodified and read only when its sha256 is the CIE's, ADR-0012 amended 2026-11-07), equal to a D65
light's at the set's cd/m², 15 on every rig (the PI, 2026-11-07; COL-37) -- or a light's own, a
number or a setting (`ColorSetLight.luminance`; the pop-out's `color_luminance`, 15 to start, which
the trainer may change, TSK-75): through the primaries'
spectra on a measured record, through wl-style's model of the sRGB primaries on the default and on
a record without spectra, with a warning there (`color-set-without-spectra`). A panel that cannot
show the whole set moves every color toward the apex by one shared share, never dimming or
clipping one, and `check` warns by how much (`color-set-desaturated`); one that cannot show even the
apex refuses it -- **but where a setting gives the luminance, the part of its range the panel cannot
show at all is a warning naming the reachable top** (`color-set-unreachable`, `check.reachable_top`;
the PI's warnings over refusals), and only a value above it set live is refused
(`taskd.Session._impossible`, ahead of the listed `Session.set`; `check.unshowable`); **a run
starting above it starts at it**, with a warning a person accepts with the run's others,
`start-at-reachable-top`, naming the setting, the value asked, the value used and why
(`check.in_reach`, one function for the pre-flight, `Session.run` and `wlx run`; the PI,
2026-11-20, from his try-out, "Start at the brightest it can, warn"), the value used recorded as
the run's own start; a run is refused only where no value the setting allows shows the set (XC-494,
which the load refuses first, `unrealizable-color`); over the range, `color-set-desaturated` says which part desaturates, and at a
value set live the share given up there, each a layout warning naming its set (`check.LAYOUT`). The set is realized between trials, once for each luminance a run draws it at on
each calibration (`photometry.realized`), never in a frame. **The record
names a color-set light's set by its name alone** (`record._written`; REC-27, revised 2026-11-07 by
the build's final fixes), and each run's start row defines every set its task declares once
(`color_sets`): as its file reads, and as the run's calibration drew it at each luminance its
starting values give, each color as shown, the share of chroma given up together and each color's
output levels; a luminance a later trial draws it at first is that trial line's `color_realized`
(wl-preproc's name for it, 2026-11-14, XC-491), once a run (`taskd.Session._realize`); a task declaring two different
sets of one name is refused at load (`color-set-named-twice`). **A light has a saturation, since the
console settings build (2026-11-17; its design §6)**: `ColorSetLight.saturation`, a fraction 0 to 1,
a number or a setting, **scales its CAM16-UCS chroma at a fixed hue** (the PI, 2026-11-18; COL-39):
the realized color's (a', b') in the set's design frame (its `gray_lightness`, or the generator's J'
65, `photometry.GRAY_LIGHTNESS`), taken toward the apex's at the same J' by `s`
(`photometry.saturated_xy`), only its chromaticity kept, its macaque luminance, its fraction of the
set's, held (`photometry.colorset_xyz`); `s = 1` is the realized color and `s = 0` the apex,
exactly. A CAM16-UCS hue line is no straight line in xy, so a saturation between may leave the
panel's gamut where both ends are inside: such a light is moved toward the apex in xy by the least
share that shows it, as `realize` moves a set (`photometry.colorset_xy`), and warned
`color-set-desaturated`, naming the light, its saturation and the share (a range read every 0.05,
`check.SATURATION_STEPS`; live, the value set). The checks read each light at its own saturation:
one at 0 is its set's apex whatever its hue, so it adds no `color-set-desaturated`, and two lights
alike but for a hue are alike when both are at 0 (an odd one is then odd no longer,
`impossible-trial`). The record writes each light's `saturation`, each realization's `macaque_row`,
each set's `design` (its file's, or null), and **each look's `light_xy`**, the CIE 1931 `[x, y]` it
is drawn at, on each `stimuli[]` and `objects[]` entry of a trial line (null for an array's own
entry, a look in no set's light, and where it cannot be read; `record._light`), all accepted by
wl-preproc 2026-11-18 (XC-513, closed), so a reader computes every light from the record alone:
`u = (x/y, 1, (1 − x − y)/y)`, `L = fraction × luminance`, `XYZ = u × L / (macaque_row · u)`.
**Since 2026-11-29 (XC-562), every `stimuli[]` and `objects[]` entry of a trial line that writes
`light_xy`, an eye's own included, also writes `light_xyz_cd_m2`, the CIE 1931 XYZ in cd/m² the rig
drew that look's light with, null exactly where `light_xy` is null** (the shape wl-preproc's
requester accepted 2026-11-28, in place of its earlier ask for a luminance and a set name): three
floats, and both keys from one computation, `photometry.colorset_light`, whose XYZ
`photometry.colorset_xyz` hands `screen`, so the light a line names is the light drawn and no
reader needs the rule above. Its Y is CIE luminance; the look's macaque luminance is
`macaque_row · XYZ`, and the two agree only at D65's chromaticity (`photometry.macaque_row`).
**Since 2026-12-01 (XC-565), a ring (`Annulus`) and a `Bar` drawn in a color set's light write
`light_xy` and `light_xyz_cd_m2` as every other look drawn as one flat light does, where both were
null before; a ring or a bar in a fixed color, no color set's light, still writes both null.** The
looks the record reads a light from are `task.FLAT_LOOKS`, the named kinds `screen.as_look` draws as
one flat light, and a `Look`'s flat fill; `test_record` holds the tuple to `as_look`, so a kind drawn
flat cannot again write null (the pop-out's fixation ring at the go did, and a bar would have).
A setting whose choices each show a color-set light is picked by set and hue on its card
(`task.color_choices`; two choices of one set's one hue warn `ambiguous-color-choice` at load). **A new
color is defined from its card three ways** (the console settings build's Task 8; the design's §6;
COL-38; `wl_xcon/colordef.py`): a hue angle in its set's CAM16-UCS design frame (`ColorSet.design`,
the file's optional `design`), CAM16 computed in the standard library's `math` (`wl_xcon/cam16.py`)
under the viewing condition the PI's generator used, colour-science 0.4.7's defaults, which a test
holds to isohue's own colors; a DKL direction about the set's gray in the set's 2° observer on the
sRGB standard; or CIE x, y. `wlx serve` previews it (`GET /color-preview`, writing nothing), and
`wlx taskd` saves it in any phase (`link.DefineColor`, `Service._define_color`, outside every listed
item) as its set's whole file with the color added under `stimuli/proposed/` beside `--tasks`, never
the set's own file, for the PI to review and commit; how the panel in use shows the set with it is a
warning on the changes feed. Cone colors still convert through the lab observer and hold V_F,10.

## Neural plane and stimulation

Both systems record; either may gate the loop; **Intan always stimulates.**

| | Local-activity gating | Distant-area gating |
|---|---|---|
| Source | Intan RHX Spike Output socket | SpikeGLX `fetchLatest`, filtered AP stream |
| Client | `rhxfeatd`, Intan host | `neurofeatd`, acquisition PC, C++, loopback |
| Artifact | Severe (same amplifier); RHS amp-settle plus our blanking | Absent |

RHS stimulation is **hardware-triggered from a digital input** — no software in the trigger
path. Stim parameters are pushed over RHX's TCP command interface at safe points only
(session start, block boundaries, ITI), **read back and confirmed**, and bounded by the
rig/subject config. Delivery is counted against the RHS stim-output line, not against
intent.

Three stimulation tiers: epoch-triggered and gaze-triggered are **v1** (so welfare
interlocks are v1 work); neural-triggered is post-v1.

## Sync conventions (day-one requirements)

Owned by `wl-sync`; our obligations are to feed it correctly. One shared barcode line into
the recorders and the camera GPIOs; two photodiode patches with fixed roles; 16-bit strobed
event words; every TTL we emit also recorded; offline reconstruction scripts with
round-trip tests.

## Data outputs and lab integration

Per session: JSONL trial/event log, parquet behavioral tables, a complete config and
provenance snapshot (resolved parameters, bounded config, gaze-mapping versions, task and
code versions, plot declaration, parameter-change log), and since 2026-12-13 the two files
wl-xpreproc takes a session in by, `session_manifest.yaml` and `xcon/DONE`, conforming to its published
schema (`handoff`, above; a kiosk session's, one manifest per animal, since 2026-12-20, XC-678). Raw neural data never touches the task PC.

**The rig cannot push to the ELN.** wl-works binds only to WireGuard and lab machines have
no route in **for the application layer**, and `wl-preproc` enforces "never initiates a
connection" with an AST guardrail. **One narrow exception exists since ADR-0009
(2026-09-20): a lab host has a route to wl-works on UDP 123 only, to synchronize its
wall clock against the lab's own clock box, by PTP with NTP as the fallback** (the PI,
2026-12-23; never `time.wl.works`, which is on the internet: ADR-0009's amendment) — because welfare marks are now clock times and the daily fluid figure
spans deployments that must agree what time it is, and nothing did. **That route does
not exist yet**: naming the server settled which system serves the time and not how a
lab host reaches it, and the ask is open in `docs/pending-wl-works-amendments.md`. Be precise about
what changed: a system time daemon is a different layer from the AST-guarded
application source, so the guardrail above is untouched; what is no longer unqualified
is the routing claim itself, narrowed rather than reversed. NTP serves bookkeeping time
— which day it is, when a mark was made — and the timing record remains the sync box's
hardware ticks and the strobed event words (S3) [@mills2010network; @karsh2026sync],
**with one exception, lab time** (the lab-time build, 2026-11-29; XC-391 to XC-393): **the
one case where the rig's own clock times a record**, the last resort when the sync box
failed on a rig with neither an NI nor an Intan recording. wl-preproc then times the
session from two files in its `xcon/` folder: every word the card sent, each with its
instant on the session's anchored clock (`words.jsonl`, `codelog.py`; "Hardware truth"
above), and each process's clock rows (`clock.jsonl`, `hostclock.py`): an `open` (joined
to its `session opened` or `session resumed` note by `opened`), a `pair` at the first
boundary `hostclock.PAIR_EVERY_S` after its last row (wl-preproc's "once a minute", an
engineering default), and a `close` from `Session.end`; a process killed before its end
writes none, and loses the words it sent since its last boundary, since words are written at
boundaries only (the whole-build review's I3): the missing `close` is how a reader tells. Each row reads the anchored clock, the host's own (`time.time`) and the
anchored clock again, and records the host clock's synchronization state. **Only the
`open` and the `close` ask chrony** (`chronyc -n tracking`, bounded by
`hostclock.CHRONY_TIMEOUT_S`, after the welfare note is written), **and the open's
warning**; a `pair` never runs a subprocess, so no Stop or manual reward during a run ever
waits on one. **Where wl-time's `wl-clock` is installed it is asked
first** (XC-930, 2026-12-23), at those same three and never by a pair, bounded by
`hostclock.WL_CLOCK_TIMEOUT_S`, so the longest of them is `hostclock.LONGEST_WAIT_S` (3.5 s by
the limits, not measured). **No command waits on one while a session is open**: the `open` row is
written at once with what the kernel says, and its reading, taken on a thread of its own, is put in
that same row at the first boundary after it comes (`hostclock.Opening`); only a `close` waits. A row then carries its verdict, reason, state,
offset and bound too, an `open` or a `close` its whole report, and **the open's warning goes by
its verdict**; where it is not installed the keys are left out and the warning goes by chrony's state, as
before. The `open` row comes in those two steps there too, so one whose process is killed, or whose session
is closed, before chrony answers keeps the kernel's state. **wl-clock's output is read to
`hostclock.WL_CLOCK_REPORT_LIMIT` and a byte, never further, and it is killed with every process of its group**
(`hostclock._first_bytes`). **A kiosk's `close` is the last thing its End or its stop does**, once its session log
has its last row and its pump is closed (`kiosk.Kiosk._close_lab_time`).
**A pair takes chrony's latest reading, held** (or wl-clock's; the whole-build review's I1,
2026-12-03): every chrony read those make is held, and a pair takes it, without a lock and
never waiting on a read under way, while it is at most `hostclock.HELD_CHRONY_MAX_AGE_S`
(120 s, a design choice) old, its `read_at` the reading's own instant; otherwise it reads the
kernel's `adjtimex(2)`, whose `error` is `maxerror`, the kernel's bound, and which reads as
synchronized only while that is under `hostclock.KERNEL_SYNC_BOUND_S` (1.0 s, a design
choice). So a chronyd that stops shows in every pair within
`hostclock.STOPPED_DAEMON_SHOWS_WITHIN_S` (2,000 s, from chrony's and Linux's source
constants, not measured) of its last update. A pair's `offset` is null, always (I2): the
kernel's is no measurement, and the host's offset is in the `open` and `close` rows. **The open warns whenever the host clock is not
confirmed synchronized**, its state unknown included (`warnlist.HOST_CLOCK`, the PI's
"Warn for unknown too"): a warning in every kind, never a refusal. `wlx taskd` reads it as
it starts and again on a thread of its own once the reading it holds is
`service.HOST_CLOCK_EVERY_S` old on its wall (an engineering default), so no command waits on
chrony (the PI's ruling of 2026-11-25: a Stop or a manual reward is never noticeably delayed
by background checking); the reading held is listed by the idle frame, the open and every run's
pre-flight
(`Service.open_warnings`), so a resumed session is asked it with its first run; `wlx run`
lists it among its own, and `wlx demo` accepts it with the rest the idle frame lists. A
resumed process is numbered one past the largest on file, and a torn line in either file
is skipped and said on the changes feed, never refusing the resume. **Rigs run chrony**
(the PI, 2026-11-20), synchronizing to the lab's clock box once it runs (ADR-0009)
(XC-103). On a chronyd host the kernel's state agreed with chrony's on every row of ten
minutes, synchronized throughout; a second run recorded the kernel's `maxerror`, highest 0.493 s, so the
1.0 s bound's peak before a chronyd update is derived at about 0.53 s, a margin of about 0.47 s on
that host (`docs/measurements/wh-dws0/2026-12-03-lab-time-2.md`; following chrony into not
synchronized is still unobserved: XC-609), and the kernel's offset read 0, so it carries nothing
(`docs/measurements/wh-dws0/2026-12-03-lab-time.md`); a host clock stepped 0.2 s ahead read "fast" in chrony with a positive offset
(`docs/measurements/wh-dws0/2026-12-03-chrony-sign.md`). Application integration
is otherwise still pull-based and reuses `wl-preproc`'s existing lab-host protocol: live
session state is exposed as **readings on `GET /health`**, and the finished session
summary is **a file in the session directory** that `wl-preproc` ingests, because the
protocol declines result upload. What the rig wants from the ELN at a session's open (the
animal's permanent id, its newest weight and water state, the day's water so far, its open
rig visit and the lab's people list) **is read by the rig's own page, signed in through
wl.works**, from a read-only resource of wl.works' (its stage 10c-1, designed 2026-10-11 and
not built; backlog XC-100): wl.works withdrew the `prepare-session` action it was to push
on 2026-10-11, and sends a rig no action and no data. No welfare-affecting action —
reward, stimulation, session start, parameter change — is ever published through the
protocol, since wl-works' permission model is flat by design. Drafted at
`docs/pending-wl-works-amendments.md`.

**The live-analysis PC's views are pulled too** (wl-xlivefeed's design, 2026-12-06): wl.works pulls
`GET /views` from it with a bearer token, as it pulls `GET /health` from a rig, and shows them on
an open session's page labeled live, never as the session's report. That is wl-xlivefeed's ask of
wl.works (its `docs/pending-wl-works-amendments.md`, W1 to W4), not yet built there; `wlx serve`
is to fetch the same views for the console's Live analysis pane (wl-xlivefeed's plan, Task 8, on
wl-xcon's `live-pane` branch; not built). Neither the live PC nor the rig pushes them anywhere.

Behavioral visualization lives here; **neural visualization stays in `wl-expviz`**.

## Platform

**NI-DAQmx 2026 Q2 supports RHEL 9.6/10.0, openSUSE 15.6/16.0 and Ubuntu 22.04/24.04 LTS —
not Fedora** (read 2026-08-31). `wl-stack` standardizes the lab on Fedora, so the task PC
deviates deliberately: **Ubuntu 24.04 LTS**, recorded as a rig-class decision, dual-booting
Windows to satisfy the MonkeyLogic swap. `PCIe-6353`-on-Linux is **UNVERIFIED** until a card
runs on a bench (P10). The task PC runs the lab's code on **Python 3.13** in its own environment
beside Ubuntu's system 3.12 (2026-12-20); nidaqmx's support for 3.13 is **UNVERIFIED** and is checked when
the task PC is installed. PsychoPy is not installed here: it is a V1-only comparison tool in its own 3.12
environment (ADR-0002, "Amended 2026-12-20").

## Open questions

Tracked in the design spec §16. The ones that block others: escape-hatch strictness (S1),
touchscreen configuration, photodiode patch placement against the real optics, and the
event-code allocation. *Display panel and refresh: answered by build E's mode check* (2026-11-21, Task 7): the
display reports its output's mode, the session runs at the reported refresh, and a mode unlike the rig file's
(`Rig.refresh_hz`, `bit_depth`, `variable_refresh`, `panel_identity`) is a warning (`warnlist.of_display`); the
panel's care features are not among what it can read (XC-587).
