# The eye-calibration block: design

**Approved by the PI on 2026-12-12**, on a summary put to him in the question dialog ("Yes, plan and build it"), with both questions of §19 answered. Not built yet: the plan is [2026-12-12-eye-calibration-block](../plans/2026-12-12-eye-calibration-block.md). His welfare approval is separate and still to come (§11).

Code read on branch `calibration-block`, at main `a5f1b819`, and on `kiosk-design` at `ac151174`, which merges first. Line numbers are the former's.
**[call]** marks a choice made here that the PI has not been asked about one by one. The marks stay after the approval, since he approved a summary. "Simulation" means no tracker and no animal: those figures rank options and promise nothing about our rig.

## 1. Intent

Every gaze window, saccade and reward depends on turning the tracker's raw signal (P1 − P4, two reflections in each eye) into degrees. Today the parts exist and nothing connects them: `gaze.Calibrating` is used by no session (`gaze.py:612`), no session reads a live tracker (`eye.UdpSource` has no user), and no trial records which map it ran on.

**Success is:**
- At session start the animal fixates dots for reward, and the rig ends with a map per eye, in use at once, with an honest figure for how far off it is.
- The experimenter sees it improve, can accept a hold by key, skip or end at any time, and is never blocked by a bad result.
- Through the day, drift is shown, correctable by one press, and every correction is saved.
- Afterward, any moment of the session resolves to the eye or eyes used and the map in force. The raw signal is never altered (EYE-12).

## 2. The block

**An ordinary task.** `tasks/calibration.py` already shows one dot and pays for a hold on it. It stays a task, played by the same trial loop as any other.

- **Own chooser of dots [call].** The ordinary scheduler counts a trial as it ends (`taskd.py:9415`), before the gaze can be judged (`taskd.py:9553`), and cannot count per eye. So the block has a small chooser of its own (new module `calblock.py`, pure logic) and plays each dot with the same play-one-trial code as a task. That code must first be lifted out of the trial loop: `Session.run` today (`taskd.py:8531`), `Session.trials` once the kiosk branch has merged (§17).
- **Dots, direct view:** 19. The present 13 (`calibration.constellation`, `calibration.py:402`) plus (±7, 0), (0, ±7), (2.71, 2.71) and (−2.71, −2.71). Degrees are true positions on each axis, as every stimulus is placed.
- **Order:** random passes. Each pass shows every unfinished dot once, shuffled from the run's seed. The central dot always comes first in the first pass.
- **A dot is done** at 5 good holds for each eye. Its count on screen is that of the eye with fewer.
- **Dots out of the tracker's reach.** Eight of the 19 lie at 10.8° or 15.3°, and P4 is probably hidden beyond about 10° in macaques [@ressmeyer2026openirisdpi, §2.2]. Five good holds there may be impossible. A try counts as "no signal" for an eye when that eye has no usable samples in the trial's last 0.3 s. After 3 such tries in a row at a dot past 8°, the dot is set aside for that eye, shown hollow as "out of the tracker's reach", and not counted against the result. Each session starts the count again, so a dot gets three tries a day. Three tries is the PI's answer (§19); the 8° and the 0.3 s are **[call]**. Nearer than 8° it is an ordinary failed try. *Repeat* shows a dot that was set aside again, and the key rewards it.
- **Dots the animal won't work.** After 10 failed tries a dot is set aside as "never held", so the block always ends. Counted per eye, and a dot closes once each eye is finished with it. **[call]**
- **An eye out of service.** An eye that gave no usable sample at any dot nearer than 8° in the first pass is out of service for the block, and the other eye alone decides when a dot is done. Without this, an eye that never tracks would cost ten tries at every dot. *Repeat* on any dot brings it back. **[call]**

**A good hold, judged per eye [call]:**
1. The hold completed: 0.6 s inside the window. (Or the person pressed the key: §3.)
2. The reading is the median of the hold's last 0.3 s. (Sources: §13.)
3. At least half the samples in that 0.3 s are valid for that eye (§5). wl-xpreproc asks the same of a hold.
4. Steady: the median distance of those samples from their own median is at most 0.5°, once any map exists.
5. Plausible: within the raw range the tracker declares and, through the map in force, within 25° of straight ahead. This closes XC-457.

A hold can be good for one eye only. The animal is paid for completing it either way.

**Stopping early [call].** After each pass from the second on, the block stops by itself when every reachable dot has 2 good holds, both eyes are good (§4), and the new map moved less than 0.1° on average from the last pass's. A switch turns this off.

**By hand, any time:** *Skip this dot* (closes it; *Repeat* reopens it), *End now and use this map*, pause, mark.

## 3. Starting off

- **A usual day.** The rig loads this animal's last map, from the newest earlier session with the same setup, the same tracker, the same tracker speed and the same optical setup **[call]**; a map from another tracker is in other units. **Speed and optical setup are saved with every map (§12).** The lab's own tracker, wl-xeyes, will run at 1000 or 500 images a second, chosen per session, and the PI wants the calibration done at the speed that will be recorded. So a map made at the other speed is not the starting map, and a block run at a speed other than the session's is warned of. A source that declares no speed or optical setup (OpenIris) is recorded as "not stated", and matches only another "not stated" **[call]**. With no match, this is a first-ever session (next item). The central dot comes first, with an 8° window **[call]**. Its first good hold shifts each eye's map by (dot − gaze), and the window returns to 4°. If gaze is farther off than 8°, the key does the same job. **Until the block runs, the tasks use this map as it was left, unshifted, from the session's first task, and a warning stays listed until a block has run** (the PI, 2026-12-13, "Use yesterday's map, warn"). It is put in force as the session's version 1, a `map` row that says it was carried.
- **Which map, and which of its eyes (2026-12-23, the whole-build review's I4) [call].** Each eye's quality is carried with its map. An eye that was poor or not judged when its map was last put in force is left out of the carried map. If neither eye of the last map is usable, the newest earlier map with a usable eye is taken, of that session or an older one, by the same match. If there is none, there is no carried map. The warning names the session the map was judged in, the eye left out, and each session passed over. *Start anyway* (§7) covers its own session alone. A `map` row's `carried_from` holds the session and each eye's word, kept on a resume.
- **The first-ever session, or no usable map.** The central dot, then the four at 7°, going around the circle, each accepted by key. With three dots not on a line, the rig has a rough straight-line map. It is used to run the block, never marked good. From then on windows work by themselves, and the five dots are shown again in the ordinary way.
- **The manual key (A).** Works at any time in any calibration: it accepts the hold on the current dot and pays the calibration reward.
  - The samples are the 0.6 s before the press. They still face tests 2 to 5. **A press always pays, even if the samples are then refused**, and the screen says which eye was refused and why. **[call]**
  - A console command waits for the end of the trial, so the key instead travels the fast path the mark key uses, checked once per frame (`link.ZmqMarks`, `link.py:5839`; `taskd.py:8939`). It is read before the loop's test for a lost signal (`run.py:802-826`), so it works when no eye is tracked.
  - The task gets a new guard, "accepted by hand", whose edge ends the trial correct and pays. One press pays once. A press with no dot up does nothing, and says so, and never counts for the next dot.
  - Such a hold carries no 256/257 codes unless its window hold also completed, so wl-xpreproc does not use it. The same dots are shown again, so nothing is lost offline.
- **When the map changes.** The screen's estimate is refitted after every good hold. The new map comes into force at the end of each pass, between trials. **[call]** It does so however the pass ends: its last dot held or skipped, or the block ended by hand, whose map is then that of the holds made (the review's I1, 2026-12-23).
- **Starting a task without calibrating** adds an entry to the existing warnings list (`warnlist.py`), accepted by name and recorded. It is not refused.
- **No eye in use (the review's I2, 2026-12-23).** When a task that reads gaze starts with no eye the tasks can use, or loses its last one between two trials, a warning says so: why each eye is not used, that every trial will end as a lost tracker, and to run the calibration block. Nothing is refused.

## 4. The fit

Per eye, from one reading per dot: the median of that dot's good holds.

1. **Leave out lost holds first.** A hold without P4 fails test 3 and never enters. The spread-of-dots check (`calibration.conditioning`, limits 0.05 and 0.10) then runs only on dots that eye really saw. This closes XC-283.
2. **Drop outliers.** Where a dot has 3 or more holds, drop any hold farther from its dot's median than the eye's median distance + 3 interquartile ranges, the rule in [@ressmeyer2026openirisdpi, §2.4].
3. **Test both kinds of map by leaving out one dot at a time.** Fit on the other dots, predict the one left out, and measure the miss in true degrees. Do this for every dot. The mean miss is that map's score. It works with one hold per dot.
4. **Choose.** The straight-line map (affine) needs 3 dots. The curved one (second-order) is a candidate only if it passes its spread limit with any one dot left out, so it needs at least 7. The lower score wins; a tie goes to the straight-line map. Then refit on all dots.
5. **The person can switch** the kind per eye. The screen gives both scores.

**"Off by about" is that score**, not the leftover error of the fit, which flatters the map.

| Score | Called | Used online |
|---|---|---|
| 0.5° or less | good | yes |
| over 0.5° to 1° | fair | yes |
| over 1° | poor | no, unless he starts anyway |
| fewer than 5 dots **[call]** | not judged | as poor |
| fewer than 3 dots, or all on a line | no map | no |

- **How well this does, in simulation:** at 0.35° of scatter in where the animal looks, the straight-line map beats the curved one, 0.242° against 0.326°; at 0.10° the curved one wins, 0.096° against 0.151° ([the simulation record](../../measurements/dev-machine/2026-12-12-calibration-constellation-p4-loss.md), section 9). Today's `fit_eye` always takes the curved map when it can (`calibration.py:212`), so it changes. A scratch run of the leave-one-out choice landed near the better of the two in each case; the build committed that run as [a record](../../measurements/dev-machine/2026-12-12-calibration-map-choice.md).
- **The score reads high with few holds**, because the dot left out carries its own scatter. In the same scratch run at 0.35°, one hold per dot scored about 0.51° for a map truly off by 0.26°; two holds scored 0.38°. It errs on the safe side.
- Beyond the outermost dot used, the map is extrapolation. A task whose windows reach farther gets a warning. Until the pupil fallback exists (XC-006), **gaze past P4's reach may not be readable at all**, so a task needing it cannot count on being scored.

## 5. The tracker: ours, or OpenIris

The lab's own tracker comes first and OpenIris is the backup (the PI, 2026-12-12). Ours is now a project of its own, **wl-xeyes**. The block works with either and waits for neither.

- **One interface.** The rig polls a source for the newest sample, as `UdpSource`, `Replay` and the simulated eye already allow (`eye.py:205-247`, `simeye.py:411`). A sample holds each eye **separately**: raw x and y, valid or not, why not, the method, and who said so (tracker or inferred). Today a sample missing one eye is thrown away whole (`eye.py:158`), as is one where one eye's map fails (`gaze.py:343`); both change.
- **A source declares** its name, its speed in images a second, the id of its optical setup, its raw range, and what "raw" means. Speed and optical setup may be "not stated". `CR1 - CR4` (P1 − P4) is all wl-xpreproc accepts, so another definition needs their agreement first.
- **If the tracker sends a validity mark, it is used as sent**: blink, P4 lost, other loss, and the method. A marked blink is recorded, but the trial still treats it as a lost signal **[call]**: tasks allow 0 s of blink by default (`task.py:755`), so honoring the mark would end trials on our tracker that go on with OpenIris. That change is a decision of its own.
- **If it doesn't, as with OpenIris, it is inferred per eye, where its message is read** (`eye.parse`) and nowhere later: the simulated eye and the demo's mouse send P4 and the pupil as exact zeros (`simeye.py:128-130`, `pointer.py:356`), so a zero rule on every sample would lose them always. An eye is lost when its part is missing or not a finite number, its pupil's width or height is 0, or a P1 or P4 coordinate is exactly 0. This is wl-xpreproc's rule for OpenIris recordings, less its quality figure, which our message does not carry. The reason is written "inferred". **Never "blink"**: OpenIris does not tell a blink from P4 lost. UNVERIFIED on the live message until the bench test (V3).
- **A wrong number cannot always be caught.** A tracker locked onto the wrong reflection still sends one. Only tests 4 and 5, the outlier rule and the score stand against it.

**What calibration would gain from our own tracker** (for its design, not needed here):
- A validity mark per eye on every sample, with the reason: blink, P4 hidden, search failed.
- The capture time and frame number of each sample, and a confidence for each reflection.
- P4 visible farther out, through camera and light placement.
- Pupil − P1 on every sample beside P1 − P4, so one calibration can fit the fallback's map too (XC-006).
- An id for the optical setup that changes when a camera or light moves, so an old map is not reused after it (§3).

## 6. Which eye is used online (closes XC-001, direct view)

- **Both eyes good or fair and valid:** their average. **One lost, or poor:** the other alone. **Neither:** no position.
- **One answer per frame, for everything.** Windows and the saccade detector read the same position. Today they disagree: a window on both eyes needs both (`gaze.py:363`), and the detector's position falls back to one (`gaze.py:303`).
- **No jump at a switch [call].** The two eyes' maps never agree exactly, so dropping from the average to one eye would move the position by half their difference, and could look like a saccade. The rig keeps a running average of (left − right) over the last 0.1 s both were valid. Alone, an eye is corrected by half of it, so the position is continuous. The running value starts afresh each trial. An eye left out for poor quality gets no such correction.
- **No flicker [call].** A lost eye is dropped at once and returns only after 0.05 s of valid samples.
- **Neither usable:** as today. The last position is held for up to 0.05 s (`eye.py:176`), then the signal is "lost", the trial's clocks freeze, and past the task's tolerance the trial ends `TRACKER_LOST`. It is never taken as centered. The calibration task sets that tolerance to 2 s, so there is time to press the key. **[call]**
- **A window that names one eye** gets that eye or nothing.
- **The stereoscope is unchanged**: each eye on its own, both required where a window asks for both.
- **The record.** New file `xcon/eyes_used.jsonl`: for each trial, the state at its first frame and then one row per change, with trial, frame, time, eyes (`left`, `right`, `both`, `none`) and why. Between two rows the state holds, so every sample in a trial resolves to one answer. Between trials the rig reads no gaze, and the file says `none`. Changes collect in memory allocated before the trial and are written after it. If that space ever fills, the row says from which frame the record is incomplete. This says what the rig used, not what offline analysis should use.

### 6.1 Amendment of 2026-12-19: a noisy eye, and a standing eye per animal

**Decided by the PI on 2026-12-19**, in a brainstorm on which eye controls tasks. It confirmed the rule above and added the two items below, which are his. How they work together, and everything else marked **[call]**, is engineering, not yet put to him. The text above stands as decided on 2026-12-12. **Not built** (XC-759).

**The PI's two additions (2026-12-19):**
1. **A noisy eye switches automatically.** When one eye's live precision falls past a limit, control follows the other eye alone until it recovers. This uses the same no-jump correction and the same 0.05 s return rule as a lost eye. It is recorded in `eyes_used.jsonl` with its own reason, and shown on the console. The limit is a console setting.
2. **A standing per-animal eye setting:** both (the default), left only or right only. It is kept with the animal's other settings and used every session unless changed. The console shows it and can change it for one session; the change is recorded.

**What the tracker reports per eye today** (read 2026-12-19: wl-xeyes `main` at `68b8da5`, `include/xeyes/live.hpp` and `src/validity.cpp`, and its design of 2026-12-12, §5 and §6):
- Each live sample carries, per eye, a mark (good, blink, P1 lost, P4 lost, pupil lost, late, not believable, no image) and a **confidence from 0 to 1** for each signal. For P1 − P4 (`fine_confidence`) it is 1 − 8 × the image's noise ÷ P4's height, where 8 is the least signal-to-noise its validity accepts (`p4_min_snr`). For pupil − P1 (`coarse_confidence`) it is 1 − the hidden share of the pupil.
- That is a figure for one image, not a precision: not in degrees or arcminutes, not taken over time, and no good, fair or poor. Its console shows, per eye, the share of samples lost in the last 10 s and whether the precise or the coarse signal is in use. Noise is measured in its daily check, not live.
- wl-xcon reads neither confidence (`eye.py` has no field for one).
- **So no live per-eye precision exists yet, and the limit's units and start are UNVERIFIED.** The ask of wl-xeyes (XC-760): send, per eye in every live sample, a live precision of the P1 − P4 signal, with its units, the time it is taken over, and the value at which it would call an eye noisy; or say that `fine_confidence` is meant as that measure, and which value of it is noisy. The builder sets the limit's start from the answer, and labels it as the builder's until then.
- **wl-xcon derives no measure of its own from gaze [call].** An eye's sample-to-sample change rises in every saccade, in both eyes alike. Telling noise from movement is for the tracker, which sees the image.
- **A source that sends no measure never makes an eye noisy [call]**, and the console says "noise not reported: no automatic switch". OpenIris sends none, and nor does wl-xeyes yet.

**How the two work together [call]:**
- **The standing setting comes first.** With "left only" the right eye is never used: its validity, its precision and its map are not looked at, so it can be neither dropped nor switched to. "Right only" likewise. With "both", §6 and addition 1 apply as written.
- **The one standing eye lost: no position**, as when neither eye is usable. The last position is held for up to 0.05 s, then the signal is "lost", the trial's clocks freeze, and past the task's tolerance the trial ends `TRACKER_LOST`. The other eye is not used in its place, even when it tracks. The row says `none` and why the standing eye was lost.
- **Noise only chooses between two eyes; it never leaves the rig with none.** An eye is left out for noise only while the other is allowed, valid and within the limit. So a standing one eye stays in use when noisy. With "both", a noisy eye stays in use while the other is lost, and two noisy eyes give their average. The console shows an eye noisy whether or not it was left out. A row is written only when the eyes in use change.
- **An eye left out for noise comes back at once** if the other is lost or turns noisy too, since it was valid throughout; alone, it is corrected by half the running difference. Otherwise it returns after 0.05 s of samples that are both valid and within the limit. One good sample among noisy ones does not bring it back.
- **The no-jump correction** is the lost eye's: the eye left alone is corrected by half the running (left − right) difference. That difference is taken only on frames both eyes were in use, so frames past the limit never enter it.
- **The setting narrows what the map's quality allows** (`EyeMaps.rule`), and never widens it. With "left only" and the left's map poor, no eye is used, and §7's screen opens for the left alone; *Start anyway* then uses the left. A poor right eye opens nothing under "left only".
- **A window that names one eye** still gets that eye or nothing, whatever the setting or the noise. A run whose task names the eye the setting leaves out gets a warning at its start, never a refusal.
- **The calibration block**, under a standing one eye, counts, judges and ends on that eye alone. The other eye's holds are fitted and recorded where they come, but never waited for. The noisy switch acts in the block's trials as in any other, since it only chooses which eye drives the windows; each eye's hold is still judged on its own samples (§2, test 4).
- **The stereoscope** is unchanged: each eye on its own. The setting is shown and recorded there, and changes nothing.

**Where the setting lives [call].** A new field, `eye`, in the animal's `settings.py` (`geometry.SubjectSettings`), beside its half-IPD. Not in `bounds.py`, since it pays nothing. Direct view reads that file for the first time. No file, or no `eye` in it, means "both", with no warning. Any value other than the three opens the session with "both" and an entry on the warnings list (`warnlist`), never a refusal. The setting holds until someone edits the file.

**The one-session change [call]** applies from the next trial, never in mid-trial, and does not rewrite the file. It is a row of `eye_maps.jsonl`: the old and new setting, who, clock time, and the trial it applies from. A resumed session reads it back and keeps it. The next session reads the file again.

**The record.**
- `eyes_used.jsonl` gains the reasons `left noisy` and `right noisy`, with the eye's `measure` and the `limit` on the row. Their numbers are kept in room made before the trial, so `Eyes.settle` still builds nothing in the frame loop. The return is `left back` or `right back`, as for a lost eye.
- Each trial's first row gains `setting` (`both`, `left` or `right`), so the file alone tells an eye left out by the setting from one that was lost.
- wl-xpreproc and wl-xonline are told of the new reasons and field with the rest of §12's list.

**The console** (the drift strip, §10): per eye, its live measure against the limit, and "noisy" while it is left out; the standing setting, and this session's change of it. `Telemetry.eye` carries them, so `link.SCHEMA` goes up by one from what main then holds.

**Settings,** added to §13's table:

| Setting | Start | Reason |
|---|---|---|
| Noisy-eye limit | UNVERIFIED: units and start from wl-xeyes' answer (XC-760); until then the builder's, labeled | PI, 2026-12-19, that it is a setting; the value **[call]** |
| Standing eye | both, from the animal's `settings.py` | PI, 2026-12-19 |

**The simulated eye gains**, as seeded settings: a live precision per eye, stretches where one eye or both turn noisy (with matching scatter), and "not reported".

**Tests the build must add:**
1. **Noisy, then switched.** With the right eye good, the frame the left's measure passes the limit uses the right alone, corrected by half the running difference. The position does not jump (within a float's rounding), the detector sees no saccade and no window is crossed. The row says `left noisy` with its measure and limit.
2. **Recovery.** The left returns only after 0.05 s of valid samples within the limit; a single good sample among noisy ones does not bring it back. The row says `left back`.
3. **Never none for noise.** Left noisy with the right lost: the left stays. Both noisy: their average. "Left only" with the left noisy: the left stays. In none of these does the trial lose its signal.
4. **Switched back at once.** Left out for noise, then the right lost: the left is used from that frame, corrected, with no frame of `none`.
5. **No measure, no switch.** A source that sends none (the OpenIris adapter, and the simulated eye's "not reported") never drops an eye for noise, and the console says so.
6. **"Left only" ignores the right.** The right's loss, noise and poor map never move the position. With the left lost, there is no position: held 0.05 s, then lost, then `TRACKER_LOST` past the tolerance, though the right tracks.
7. **The setting read.** From the animal's `settings.py`: no file or no field gives "both" with no warning; a bad value gives "both" and a warning; each trial's first row names it.
8. **The one-session change.** It applies from the next trial, not the one in play; its `eye_maps.jsonl` row has who, time, trial, old and new; a resume keeps it; the next session reads the file again, and the file is unchanged.
9. **With the map's quality.** "Left only" with the left poor uses no eye and opens §7 for the left; with the right poor, nothing opens.
10. **A window naming the left-out eye** still reads that eye, and its run starts with the warning.
11. **The block under "left only"** ends on the left's holds alone, and records the right's.
12. **The whole session.** In a simulated session with noisy stretches and a mid-session change, `eyes_used.jsonl` agrees with the truth on every frame.
13. **The frame loop.** `Eyes.settle` with a measure allocates nothing (the existing allocation check), and full room still sets `incomplete_from`.
14. Each of these is proved able to fail by the branch's one mutation sweep before its merge (§16).

## 7. A poor result

The screen opens when the block ends and either eye is poor, unjudged or unmapped. It gives plain reasons, each dot's miss per eye, the dots never held, and four choices. Each shows beforehand which eyes the tasks would use.

1. **Repeat the missing or worst dots**, then judge again. The dots short of the block's number of holds are shown until they have it, and the 6 the maps miss by most (§9's number) again; no other dot is shown or paid. Every hold made is kept. No repeated dot takes more than 5 good holds more. It is judged at each pass's end, and over once both eyes are good. A dot never held is tried afresh; one skipped, or out of the tracker's reach, stays out. **[call]** (the review's I5, 2026-12-23)
2. **Use the simpler map** (straight-line).
3. **Use last session's map**, shifted to today's center and then scored on today's dots, both where the choice is shown and when it is made; it is offered whenever the shifted map has a usable eye (the review's I3, 2026-12-23).
4. **Start anyway.** With both eyes poor, the better one is used alone **[call]**, and a warning stays listed. With no map at all, no gaze window can be met, and the warning says so.

The choice, who made it and the scores it was based on are saved.

**The run waits for the choice [call].** A command sent between runs is refused today (`taskd._command`), so the calibration run stays open at its last boundary, as a paused run does, and asks the welfare limits' question (`_ends`) on every pass. Stopping the run instead leaves the map out of use and says so: the map in force before the block is put back as a new version, in an `unused` row naming the version left out, and a resumed session reads it back and goes on leaving it out (Task 8's fix round, 2026-12-13). **The same holds of any stop during the block that would leave the tasks no usable eye**, by the button, a limit or an error: the map from before the block comes back, or none where there was none (the review's I2, 2026-12-23). A process that dies puts nothing back; the resumed session's tasks are warned (§3). A kind of map picked while the result waits is put in force and judged, and the wait ends if the result is poor no longer.

**This replaces two earlier rules:** "no first task without a validated map" (EYE-09, engine spec §12 item 2, and §20 item 1's refusal, which is now not to be built) and the refusal of a degenerate grid (EYE-05). A bad grid still makes no map; it no longer stops the session.

## 8. Drift

- **A central fixation**, in any task: the trial's first completed hold on its fixation point (what codes 256 and 257 bound, `eyecodes.fixation`, `eyecodes.py:68`), with the point within 1° of center and the hold at least 0.3 s. The reading is the median of the hold after the 0.05 s settle, per eye. One per trial, whatever the trial's outcome. **[call]** A task without one shows "drift not measured".
- **The measure:** per eye, the median of (gaze − point) over the last 10 central fixations, x and y apart. The strip also gives it for the position in use.
- **The warning** at 0.3°, on the position in use.
- **Shift the map now:** moves each eye by its own median, between trials, as a new map version. New net shift = old net shift − that median. The last-10 list starts over at every new map version, so nothing is corrected twice. The button is gray until there are 3 fixations, with the reason. **[call]**
- **Automatic correction:** off by default, no limit. It does what the button does, when all 10 fixations are in and the warning limit is passed. **[call]**
- **When the buttons work:** while a run is open, paused or not; between runs they are gray and say why, since a command sent then is refused. **[call]**
- **Always on screen:** the net shift since the last calibration, per eye, x, y and size.
- **For the builder:** `MappingLog.recenter` **replaces** the offset and does not add to it (`calibration.py:620`), so each shift passes the new net total.
- **The log and record:** each correction, by hand or automatic, with clock time, trial, offset per eye, old and new version, who or "automatic", and the fixations it came from. Turning the switch on or off is a row too.

**The risk of an animal that habitually looks off-center.** A steady habit is absorbed at calibration, since "looking at the dot" is defined by what the animal does there. A habit that changes looks exactly like drift from the center alone, and correcting it makes the map wrong everywhere by that amount. So the switch starts off, the total stays visible, and the strip suggests rerunning the dots once the total passes 1° **[call]**. A rerun can tell them apart if the habit is only at the center: drift moves every dot alike. A habit that is the same at every dot cannot be told from drift at all.

**A false warning is possible.** In a scratch simulation with 0.35° of scatter and no drift, the median of 10 passed 0.3° by chance in about 7% of sets. At 0.2° of scatter it all but never did.

## 9. Rerunning the dots mid-session

- **What exists:** pause and resume, but no trial can run inside a pause (`taskd._hold`, `taskd.py:5869`). Interludes are designed (engine spec §13 item 4) and **not built** (XC-025, build C6). A run can start only between runs.
- **What this needs:** a *step aside* in the session's trial loop (`Session.trials` after the kiosk merge). At a trial boundary the task's run keeps its block, counts, order and staircase in memory, the calibration chooser plays its dots with the shared play-one-trial code, and the same block goes on. Its trials keep the session's numbering, belong to no block of the task, and name the task they ran.
- **They must be marked in the record [call].** The run's own trial index does not move, since a scheduled stop after N trials counts by it. Each such line carries `interlude: "eye_calibration"` and `index` −1, and its place in run and block is 0. The readers that count a run's trials back after a restart (`_stage_lines`, `went_on`, both in the kiosk branch) must pass over marked lines, or a resumed block would lose its count. The fluid reader must not: those trials were paid. Its boundary asks the same welfare question a task's does (`_ends`) and can be paused.
- **Build only this much now [call]**; C6 can use it later for other interludes.
- **The rerun:** starts from the map in force. One hold per dot, all 19 except those set aside today. After each pass the map is judged; until every eye in use is good, each further pass takes the 6 worst dots, and a dot stops at 5 holds **[call]**. He can stop at any time.
- **Old against new:** both are scored on the new holds, the old map with its shifts. They stand side by side, and nothing switches until he presses *Use the new map* or *Keep the old one*. Either way it is saved. A switch sets the net shift to zero.

## 10. The console

A tab of its own, **Eye calibration**, and the drift strip above all tabs. The approved mock-ups stand, with two corrections: 19 dots and 95 holds in place of 17 and 85, and a fair eye is used, not left out.

| Screen | Field | Reads |
|---|---|---|
| Calibrating | dots done, holds | the chooser's counts; dots set aside are named apart |
| | dot map | each dot's lower per-eye count; hollow when out of reach |
| | live eye marks, "held 0.4 of 0.6 s" | **new** lossy gaze telemetry; today only the demo has a live view |
| | eye cards | score, word, kind of map, both scores, at the start and now, map in use |
| | this block | time, rewards, fluid, holds by key, skipped |
| | settings | hold, holds per dot, reward: from the next dot |
| Ended badly | reasons, misses, four choices | §7 |
| Drift strip | off by, corrected, eyes in use, calibrated at, map version | §6, §8 |
| | shift, rerun, log, switch | §8, §9 |

`link.SCHEMA` goes up by one from what main then holds (27 here, 29 on the kiosk branch).

## 11. Reward and welfare

- **Its own entry, `reward_calibration`**, in each animal's bounds file beside `reward_correct`, starting at half of it. **It stays its own number** (the PI, §19): changing the correct-trial reward never moves it. The task names it in place of `reward_correct` (`tasks/calibration.py:115`). It is paid by `welfare.Rig.reward` and `Welfare.deliver`, which take any named entry, so it counts as fluid like any reward.
- **Welfare-listed functions changed: none.** The manual key pays through the task's own reward action, so `Session._manual_reward` is untouched. `bounds.py`, `welfare.py`, `_ends`, `_hold`, `_schedule`, `set`, `Service._open`, `Service._start`, `preflight.gate` and the listed parts of `Session._command` stay as they are. `tests/test_welfare_manifest.py` will show it. If the build finds it must touch one, it stops and asks.
- **Still for the PI's welfare approval**, though no listed code changes:
  1. each animal's bounds file gains an entry that pays fluid. Add it while no session is stranded: a resume is refused when the file changed since the open (`service.py:1932-1945`);
  2. a key press pays during a trial, as often as dots are shown and once per trial at most;
  3. the step aside runs rewarded trials inside another task's run, and must ask `_ends` at every boundary.
- **A file without the entry.** `Bounds.value` would fail in mid-trial, and I found no check that catches it earlier. The build adds one, in the checks before a run: starting a calibration is refused with the line to add. It never falls back to the full reward. It is the block's one refusal, and tasks can still run. **[call]**

## 12. The record, and wl-xpreproc

- **`xcon/eye_calibration.yaml`**: the map in force, shifts folded in, rewritten whole at each change. Only the keys their reader knows (`mapping_version`, `raw_definition`, `targets`, and per eye `model`, `coefficients`, `conditioning`, `rms_residual_deg`), since it forbids others. Poor eyes are left out unless he started anyway; with no map there is no file. No second `.yaml` ever goes in `xcon/`. (Their main now reads this name only and ignores the rest.)
- **`xcon/eye_maps.jsonl`** (new): one row per version and per decision. Coefficients and shifts kept apart, kind, both scores, quality, every hold used or refused with its reason and raw reading, the tracker's name, **its speed in images a second and its optical setup** (or "not stated"), who, clock time, trial. §8's corrections and §7's choices are rows here. The next session's starting map and a resumed session's map are read from here.
- **Every trial's line gains `mapping_version`.** `Tracked` has it (`gaze.py:266`) and nothing writes it, though EYE-12 says it is cited.
- **Strobed codes.** Each dot already gives `TARGET_POSITION`, 256 and 257 through the framework (`eyecodes.py`). The session-start run strobes the calibration task's code in its block words. A rerun is bounded by `CALIBRATION_START` and `CALIBRATION_END` (258, 259). The 4107 and 4108 of those names in `tasks/allocation.py` are strobed by nothing and go.
- **From wl-xtasks:** one task code in 100–255, the next free. **Allocated 2026-12-23: 101**, `gaze_calibration` (wl-xtasks' `tasks/gaze_calibration.py`, on its branch `calibration-block`), which plays as `tasks/calibration.py` does, trial for trial. This checkout's own file is the engine's fixture and strobes 0.
- **To ask of wl-xpreproc:**
  1. mirror the number in `GAZE_CALIBRATION_TASK_CODE`;
  2. accept trials between 258 and 259 that belong to no block of the running task;
  3. read `eye_maps.jsonl`: they fit one map per eye for the whole session, so a rerun or a shift in mid-session is not modeled;
  4. consider choosing the kind of map by held-out error, as here;
  5. know of the new trial keys (`mapping_version`, `interlude`, and `index` −1 with it) and the two files (wl-xonline too).

## 13. Settings

All on the console. A change applies from the next dot or trial and is recorded.

| Setting | Start | Reason |
|---|---|---|
| Hold on a dot | 0.6 s | PI; [@ressmeyer2026openirisdpi, §2.4] |
| Good holds per dot | 5 | PI; at least five per target in [@kimmel2012tracking] |
| Calibration reward | half the correct-trial reward | PI |
| Dot size / luminance | 0.3° / 40 cd/m² | as now (EYE-11) |
| Window / first dot's window | 4° / 8° | EYE-11 / **[call]**, for a moved chair |
| Time to look at the dot | 4 s | **[call]**; has no start now (XC-183) |
| Tracker-loss tolerance, this task | 2 s | **[call]**, time to press the key |
| Reading taken from the last | 0.3 s | averaged over 300 ms in [@kimmel2012tracking]; a median, over 100 ms, in [@ressmeyer2026openirisdpi, §2.4] |
| Least valid share | half | wl-xpreproc's rule |
| Steadiness limit | 0.5° | **[call]**, engineering |
| Plausible gaze | 25° | **[call]**, the field plus a margin |
| Tries before "out of reach" / "never held" | 3 / 10 | **[call]** |
| Early stop: on, least holds, least change | on, 2, 0.1° | **[call]** |
| Good / fair limits | 0.5° / 1° | PI |
| Eye return delay / difference average | 0.05 s / 0.1 s | **[call]**, engineering |
| Drift warning; fixations used | 0.3°; 10 | PI; drift was at most 0.3° an hour in [@kimmel2012tracking] |
| Central means within; least hold | 1°; 0.3 s | **[call]** |
| Automatic correction | off; acts at the warning limit | PI; **[call]** |
| Suggest a rerun at a total of | 1° | **[call]** |
| Rerun: holds per dot; dots per extra pass | 1; 6 | PI; **[call]** |

## 14. Approaches considered

| | For | Against |
|---|---|---|
| **Ordinary task, own chooser (chosen; the coordinator's call)** | same windows, rewards, codes, record and simulated animal as any task; little new to trust | the play-one-trial code must be lifted out first |
| Special rig mode | free to do anything, such as reading the key directly | a second loop that pays fluid and draws dots, to be reviewed and kept in step |
| Calibration steps inside every task | no separate block; always fresh | most tasks fixate only at the center, which fits no map; changes every task. Their central fixations are used for drift |

## 15. Not included

- The pupil fallback past about 10° (XC-006).
- The stereoscope's two one-eyed grids (XC-005). Not blocked: dots, holds, fit and score are per eye throughout, the dot list is an input, and a hold may feed one eye.
- **True eye alignment, later and as an option** (the PI, 2026-12-12): an extra run with one eye at a time, to measure how the two eyes really point. Not built here. The per-eye holds leave room for it: a hold may already feed one eye, and the record keeps each eye's readings apart.
- Head-free use, and the design of our own tracker (wl-xeyes).

## 16. Testing, on the simulated eye

The simulated eye has no bias: one reading for both eyes through a map that changes nothing (`simeye.py:109`, `:411`). It must gain, each a seeded setting:
- a raw signal per eye from a known curved optical model, so a fit has something to find;
- slow drift, and a sudden shift;
- P4 lost past a limit, varying from hold to hold, sent **either** as a mark **or** as OpenIris's zeros;
- one eye lost for a stretch, flickering, and for good;
- scatter about the dot, an off-center habit, and dots it refuses.

Tests that matter most: the fitted map recovers the known one; a block with the outer eight lost still ends, and well; losing an eye makes no saccade and no window crossing; `eyes_used.jsonl` agrees with the truth on every frame; each shift leaves the right net total; a shift after a shift does not correct twice; the key pays once per press and once per trial; a rerun returns to the same block with its counts unchanged; their own reader accepts the file. Each is proved able to fail by the mutation runs in CI: one sweep of the changed modules, dispatched by hand before the merge. `tools/mutate.py` is not run on this machine. New work in the frame loop is checked to allocate nothing, and its time is measured by a script in `tools/` before any figure is stated.

## 17. Build order

The kiosk branch (`kiosk-design`) rewrites the trial loop, `service.py`, `link.py` and `web.py`, and merges first. So what does not need those files comes first.

1. **Samples per eye**, with validity; the inference rule; both message forms.
2. **The simulated eye's gains.**
3. **The fit**: per-dot reading, outliers, both maps, scores. The scratch simulations become a committed record.
4. **Which eye**: one position for windows and detector.
5. **The chooser and the map's keeper**, as pure logic: dots, good holds, early stop, the map log. No session uses them yet.

**Wait here for the kiosk merge.**

6. **Lift play-one-trial out of the trial loop.** No change in behavior, proved by identical records.
7. **The calibration task, its key and its reward entry**, with the check that the entry is there.
8. **The block in a session**: last session's map, the choices on a poor result, the record files, `mapping_version` on trials. Ends with a whole simulated session start.
9. **A live source** in a session, named when the rig starts. OpenIris's is written already; ours joins when it exists.
10. **Drift**: measure, shift, switch, log.
11. **The step aside and the rerun.**
12. **The console**: gaze telemetry, then the three screens, with no text cut or overlapping.
13. **Codes and neighbors**, when the `paradigms` branches merge. Amend the engine spec's §12 and §20 and the architecture as built.

Only 9 needs a tracker, and then only to try on the rig.

## 18. What only the rig can settle

- Where P4 is lost in our animals, and whether it differs by direction or pupil size (XC-081).
- How much gaze scatters about a dot. It decides which map wins, how many holds are enough, and how often the drift warning is false.
- How fast drift really comes.
- What OpenIris sends when one eye is lost (V3).
- Whether 0.5° and 1° are the right limits.

## 19. Asked of the PI, and answered

Both on 2026-12-12, in the question dialog.

1. **Eight of the 19 dots are probably beyond where the tracker can see the animal's eye. The animal may look right at one and get no reward, because the rig cannot tell. Should the rig give up on such a dot after three tries?** Answered: **yes, three tries a day**, then set it aside. He can still reward one by key. It costs the animal up to about 24 unrewarded tries a day, and finds out whether the tracker could see farther that day.
2. **The calibration reward starts at half the correct-trial reward. If the correct-trial reward changes later, should the calibration reward follow it?** Answered: **no, it stays put**. It is its own number in the animal's file, so changing one never moves the other unseen.

Nothing else is open with the PI but the welfare approval (§11).
