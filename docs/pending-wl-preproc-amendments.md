# Amendments to wl-preproc

Delivered 2026-10-11 as a dated section of wl-preproc's `HANDOVER-wl-expcontroller.md` (`7183347`); answers are read there.

**Reply read 2026-10-11 (wl-preproc `1dda41b`): see "ANSWERED 2026-10-11" below.**

**Answered 2026-11-07 (wl-preproc `295f9c9`, its handover's "2026-11-07: the rig's record, read whole").** The asks of
engine builds C2a, C2b and C3, XC-399's and the appearance-valued setting's are merged there: every field is read when
the NWB file is built; a change row that strobed nothing is timed through the rig's clock fit; each change row's own
fields are published as `parameter_changes.detail`; XC-442 (stop writing clears and switches twice) is unblocked. The
sections below keep their headings as sent. **And one from the pop-out search, opened 2026-11-07**,
**answered 2026-11-14** (wl-preproc's session, by message): accepted, with one rename, the trial line's `realized` now
`color_realized`. **And one from demo mode, opened and answered 2026-11-14**, the last section.

**Told, not asked, written 2026-12-06 and not yet delivered (the kiosk plan's Task 2):** a framework event named
`RESPONSE_TOUCH`, its number asked of wl-xtasks, and a new key in every `words.jsonl` word row, `mono`, each word's
send instant on the host's `CLOCK_MONOTONIC`. It goes with the kiosk's other asks (the kiosk plan's Task 20). Its
section is headed "TOLD, NOT ASKED" with that name.

**Opened 2026-12-11 (the kiosk plan's Task 20; XC-678), answered 2026-12-13 by wl-xpreproc's kiosk intake design,
built 2026-12-20 on branch `session-manifest`:** a kiosk session's record, one session number for several animals. Its
manifests and markers are written as that design's §5 asks; what is built, and one ask (XC-790), are the last section
of this file, "TOLD 2026-12-20".

**Opened 2026-12-13, not yet delivered (the eye-calibration block's Task 8; its design §12, asks 3 to 5):** the eye
maps a session puts in force and the eyes it used, two new files, `eye_calibration.yaml` rewritten as the map changes,
and `mapping_version` on every trial's line; and, with the rerun's build (its Task 11, 2026-12-13), ask 2, trials
between 258 and 259 that belong to no block, and ask 5's `interlude` lines as built, against the conditions you gave.
Ask 1, the calibration task's code, is **101** (2026-12-23), and a demo session holding a whole block can be made. Its section is headed "OPEN — the eye maps". wl-xonline
(wl-xlivefeed since 2026-12-25) is told the same by message.

**Opened 2026-12-19, not yet delivered (the reward structure plan's Task 9; XC-451):** each reward a trial paid, its
size, why, paid and uncapped amounts and cap, on the trial line; the reward declaration on the run's start row; the
change rows for reward settings; the hand reward's new fields; and, after the token build, `tokens` and the exchange
row. Written from wl-xcon's branch `reward-structure-design` (not merged). The last section of this file.

**Answered 2026-12-03 (built and merged at wl-preproc `main` `7051ea2`; read from wl-xcon's paradigms design at `ec4315fc`, written here after the fact):** the paradigms build's asks (the design §5.13.1): `TaskTypeCode` 1-7 retired in place, a task's own code 100-255 in `RUN_START` and every `BLOCK_START`, a calibration block by the gaze-calibration task's code, and each run's declared `task`, `task_file`, `task_code`, paradigms, config, `config_changed` at its start and end and the versions of its config, paradigms and parts, read and listed. Left with wl-preproc: the gaze-calibration task's code and each later code when wl-xtasks allocates them (XC-618), and a real `runs.jsonl` from this build to compare (XC-619). The last section of this file.

**Told, not asked (XC-475, 2026-12-03):** a new warning code, `pool-swaps-at-two-objects`, a value in `warnings.jsonl`'s `code`, not a shape. Its section is headed "TOLD, NOT ASKED" with that code.

**Told before the change, at wl-preproc's request (XC-565, built 2026-12-01):** a ring (`Annulus`) and a `Bar` drawn in a color set's light now write `light_xy` and `light_xyz_cd_m2`, where both were null; built on branch `ring-light-stranded`. Its reader already names this null case, and only its words go stale. Its section is headed "TOLD BEFORE THE CHANGE".

**Answered 2026-11-20 (XC-391 to XC-393, by message), built 2026-12-03 on branch `lab-time`:** lab time's two files, `xcon/words.jsonl` (every word the card sent, with its instant on the anchored clock) and `xcon/clock.jsonl` (each process's open, its clock pairs and its close), in the shapes accepted, processes from 0; with the two corrections to its amendment 27 that are wl-preproc's to make, and what the measurements of 2026-12-03 say about the host clock's state. Its section is headed "ANSWERED 2026-11-20 (by message): lab time".

**Answered 2026-11-28 (XC-562, wl-preproc's own ask, by message):** each look's light in cd/m², `light_xyz_cd_m2`, beside its `light_xy`, the shape its requester accepted; built 2026-11-29 on branch `light-xyz`, its commit named to wl-preproc at its merge: "Merge light-xyz: write each look's light XYZ beside its chromaticity", 2026-11-29. Its section is headed "ANSWERED 2026-11-28".

**Answered 2026-11-19 (XC-529, by message from wl-preproc's session):** the console interface rework's one new change kind, `withdrawn`, accepted as named by the PI: appended after `shaping`, not strobed, `was` equal to `now`, `cid`, `withdrawn` and `staged_by` as written, one row for each setting a withdrawn act covers, all sharing one fresh change id; Apply all adds no shape; a refused withdrawal writes no row. Its section is headed "ANSWERED 2026-11-19 — the console interface rework", kept as sent.

**Opened and answered 2026-11-24 (build E, Task 9; wl-preproc's session, by message): a third kind of actor, the
rig itself, `{"kind": "system", "name": "display"}`, accepted as written.** Nothing renamed; a pause that strobed nothing
carries `event_code` null and is timed through the clock fit. It is the first section below, ahead of the older asks.

**Updated 2026-10-11.** Of the four asks opened in August, **all four are done**; each is marked below
with wl-preproc's evidence, and the headings are left as they were. What is open now is XC-288's ask
(XC-321), the asks of engine spec §21 and the older backlog items, all delivered 2026-10-11 and listed
in the section "delivered 2026-10-11" below; the XC-026 note is accepted (see its section).
The first three were opened 2026-08-31 while designing S2
([`superpowers/specs/2026-08-31-S2-event-vocabulary-design.md`](superpowers/specs/2026-08-31-S2-event-vocabulary-design.md)),
and the fourth (`read_online_map`, now `read_xcon_map`) was added before XC-026. Written here rather than applied
there, following that repository's own convention for `wl-works`. The first three were read
against `wl_preproc/contracts/events.py` at commit `f7fb10a` (2026-08-31); the
2026-10-11 section is wl-preproc's own reading of its source, not rechecked here.
**And one from XC-026, opened 2026-10-01**: what a resumed session's stream holds, and **one
from XC-288, opened 2026-10-10**: the change log, reasons, timed events and pauses, both at the
end of this file, before the note that is not an ask. **And one from engine build C3, opened 2026-10-30**:
what varied in each trial and block, and the change log grown, the last section of this file.

**Of the first three (all since done), two were free, and the third was small.** Items 2 and 3 change no numbers and
no wire behaviour — one records an ownership split in a docstring, the other corrects a
premise. Only item 1 touches the frozen interface, and it adds one escape without altering
any existing value.

**Note on timing.** `wl-preproc` was committed to on 2026-08-31 and a
`spec/second-order-calibration` branch merged the same day, so this is written against a
moving target. If any of it collides with work in flight, this document is the losing side.

---

# ANSWERED 2026-11-24 — build E: a third kind of actor, the rig itself, `{"kind": "system", "name": "display"}` (new, 2026-11-24) (sent: by message to the wl-preproc session, 2026-11-24)

**Sent and answered 2026-11-24** (wl-preproc's session, by message), point by point to the four asks below:

1. "Accepted as written: `{"kind": "system", "name": "display"}` on pause/resume rows and warnings.jsonl's `by`.
   Don't rename anything."
2. "`ended_by` takes `system` as written. That nothing of ours writes it there is fine."
3. "Their listing counts system pauses separately" (on wl-preproc's side).
4. "The join needs nothing more, provided the rig's own pause strobes PAUSE exactly once and its resume strobes
   RESUME. If the rig's pause strobes nothing (an allocation with no PAUSE code), its row must carry `event_code`
   null, so they time it through the clock fit. A person's pause during a system pause, with `event_code` null and
   no strobe, is right as ruled."

Built so in wl-xcon's build E, Task 9, and pinned by `tests/test_display_fault.py` (the system pause's `PAUSE` once and
its resume's `RESUME`; a system pause on an allocation without `PAUSE` writing `event_code` null; a person's pause over
a system pause strobing nothing) and `tests/test_record.py::test_a_system_pause_and_resume_are_recorded_as_wl_preproc_will_read_them`.
The text below is the ask as sent.

Opened 2026-11-24 for build E's Task 9 (wl-xcon branch `build-e`), **before any of it is written**, as XC-513 and
XC-543 were. Yours to accept, rename or refuse. **Our build goes on once this is sent**, to the names below; **an
answer that renames anything is built before our merge.** To be sent to wl-preproc's session by the controller.

## Why it exists

When the rig's display process dies (a dead process or a stalled heartbeat), the trial it was in ends as `fault`, the
session pauses itself at that boundary, and when the display is back in the session's mode **the session resumes by
itself** (wl-xcon's engine spec §11 item 3, `docs/superpowers/specs/2026-10-07-engine-design.md`; build E's design
§5.7 and §9 item 3, `docs/superpowers/specs/2026-11-20-build-e-display-design.md`, recording the PI's answer of
2026-11-20, "Resume by itself"). Nobody pressed either, so neither can be written as a box name or a wl.works member:
both are recorded as done by a new kind of actor, the rig itself.

## What changes on our side

**The actor, exactly as written:**

```json
{"kind": "system", "name": "display"}
```

Two keys and nothing else: no `account`, `issuer` or `token_id`. `name` says which part of the rig acted; `display` is
the only one this build writes. (The engine spec's other automatic pause, §13 item 9, when the animal stops working,
is a later build's; it would use this kind under a name of its own, told to you when it is built.) No console can send
it: our wire refuses any command whose `by` is a system actor, so every row that carries one is the rig's own.

**Where a `by` carries it** (`wl_xcon/record.py`; each row's shape is otherwise unchanged):

1. **`controls.jsonl`, a `pause` row and its `resume` row.** As a person's: `event_code` the allocation's `PAUSE` or
   `RESUME` (null where the allocation has none), `trial_index` the trial about to run, `run`, and the resume's
   `paused_s`. A faulted trial's `PAUSE` follows its `fault` outcome at that boundary; a display found dead between
   trials, or at a run's start, pauses before the next trial in the same way.
2. **`warnings.jsonl`'s `by`**, on the `pause unmarked` warning (`code` `"pause unmarked"`, `how` `"pause"`): a system
   pause on an allocation without `PAUSE` or `RESUME` accepts it as the system actor, as a person who pauses accepts it
   today, once a session.
3. **Not a session's end, nor a run's.** The display never ends a session. A system-paused session still ends on the
   out-of-cage limit, a stop or its run's end, each written as today. `welfare_notes.jsonl`'s `session ended` row keeps
   `by` null, and `runs.jsonl`'s end row (`block_ends[].by`, `shortfalls[].by`) never carries this kind in this build.

**One sequence a reader of `controls.jsonl` will now see.** A person who presses pause during a system pause takes the
pause over, so it never resumes by itself: one more `pause` row, by the person, then a person's `resume`. That gives
two `pause` rows before one `resume`. We intend the person's row to strobe nothing (`event_code` null), since the
system pause's `PAUSE` already marks where the gap begins. A person's `resume` while the display is down is refused and
writes no row.

## What your readers do with it today

Read in source at **`d8fe06b`** (2026-11-14, the checkout our suite runs against), and again at your `main`,
**`ec4ab12`** (2026-11-24). Between the two, every reader named below is unchanged; only the lines of
`schema/core.py` and of one `schema/events.py` row moved, and both numbers are given. **Nothing refuses it, and nothing checks the kind.** We fed the two rows above to your readers
at `d8fe06b`: no problem was reported, and they were read as `by_kind` `system`, `by_name` `display`, the rest null.

- **Controls**: `events/rigrecords.py:148-150` (`_actor`) takes any map's `kind` and `name` as text. They are stored
  in `RigControl.by_kind`, `varchar(16)` (`schema/core.py:237`; `:333` at `ec4ab12`), through
  `schema/events.py:339` (`_actor_columns`), and written into the NWB file's `controls` table as `system`. That
  column's description, `nwb/rig_record.py:268`, says "box or member".
- **Warnings**: `events/rigsession.py:139-148` (`_warning`) reads the kind the same way. It is stored in
  `AcceptedWarning.by_kind` (`schema/core.py:175`; `:271` at `ec4ab12`), at `schema/events.py:694` (`:693`), and
  listed as `{"kind": "system", "name": "display", "account": null}` in the session listing (`listing/entry.py:200-201`).
  `ListedActor`'s `kind` is any string, but its description in `docs/schemas/session_listing.json` names only `box`
  and members.
- **The listing's `pauses`** (`listing/entry.py:204`) counts every `pause` row, so a system pause is counted with a
  person's.
- **NWB's `ended_by`** (`nwb/run_record.py:59`, `:133`; `nwb/rig_record.py:92` for unopened blocks) is read from
  `runs.jsonl`'s `block_ends[].by.kind` by `events/rigruns.py:117-119` (`_by_kind`), as any text. It is the kind of
  whoever moved the run on or back, not a session's end. This build writes no system actor there.

## The ask

1. Will your readers of `controls.jsonl` and `warnings.jsonl` take `{"kind": "system", "name": "display"}` as
   written? Or would you rather have another kind's name, another key, or a shape that names the part of the rig some
   other way?
2. Does NWB's `ended_by` take `system` as written, should one ever reach a block's end? Or what would it like
   instead? The same goes for the `controls` table's `by_kind` and the change log's, whose descriptions say "box or
   member".
3. Should the listing's `pauses` count a system pause with a person's, or separately?
4. Does your join of control rows to codes want anything else of a person's pause over a system pause, as described
   above: two `pause` rows, the second with `event_code` null, then one `resume`?

## What is deliberately not asked for

- The `fault` outcome: already mapped on our side (`task.py`'s `Outcome.FAULT`, strobed through `codes.py`), and
  only now produced.
- No new code: the pause and the resume strobe the allocation's own `PAUSE` and `RESUME`.
- Any timing claim: how long a display takes to come back is not measured here and is not claimed.

---

# OPEN — one new escape: `PARAM_CHANGE`

> **DONE — wl-preproc added it: `contracts/events.py:157`, commit `5ea827b` (2026-08-31), as listed in its 2026-10-11 handover.** The text below is the ask as written.

## The ask

```python
class Escape(IntEnum):
    ...
    PARAM_CHANGE = 0x8005

PAYLOAD_WORD_COUNTS[Escape.PARAM_CHANGE] = 2   # uint32 change sequence number, high word first
```

No existing value changes. The payload is a **pointer, not content**: a monotonic sequence
number that joins to a record in the session directory carrying what actually changed.

## Why it has to be in the stream at all

wl-xcon supports live parameter editing between trials — changing, for example, a
search array's eccentricity from 0 to 10 degrees while the animal is working. That is a
stated must-have, and it is also the most likely way this controller quietly damages a
dataset: a change made at trial 300 is invisible at analysis time unless it was recorded.
Our own risk register calls it P16.

Every trial already carries a complete resolved parameter snapshot in the session record, so
the *content* is safe. What the snapshot cannot give is **the moment on the recorded clock**
where the discontinuity falls. A `SimpleEvent` code would supply the moment but not which
change it was, which is ambiguous the instant two parameters move in one inter-trial
interval.

## Why a pointer and not the values

Following this file's own reasoning for `BLOCK_START`: content belongs in the stream when the
recording must stay interpretable without external files. A block's task type qualifies —
"self-describing in the recording even when the ELN is wrong or late." Parameter values do
not: they always travel with the session directory, and encoding floats into 16-bit words to
duplicate them would cost precision and buy nothing. Two words for a uint32 also reuses the
exact shape `TRIAL_NUMBER` and `CONDITION` already use, so it needs no new payload idiom.

## What it costs

One enum value, one dictionary entry, and one line in the schema export. `decode_stream`
needs no change — it reads `PAYLOAD_WORD_COUNTS` and checksums generically.

---

# OPEN — record the ownership split, because two manifests currently contradict

> **DONE — answered 2026-09-01 ("we agree", in wl-preproc's `docs/CHECKPOINT.md`); commit `7e100ab`; `wl.yaml:522` now declares `event-code-protocol`, so the codec is visible to `wlo`.** The text below is the ask as written.

## The finding

`wl-exptasks/wl.yaml` publishes `task-event-vocabulary` and states *"Nothing is allocated yet"*
and *"wl-preproc reads event handling from here rather than defining it."* Neither is true:
`contracts/events.py` defines the range allocation, the markers, the task-type namespace, the
escapes and the framing, and freezes them.

`wlo validate` cannot catch this. It checks that a published artifact name resolves to exactly
one publisher — and it does. It has no way to know the description is false.

## The ruling taken on our side (2026-08-31)

Ownership splits on **decodability versus meaning**: if getting it wrong makes the recording
*undecodable* it is wl-preproc's; if it makes the recording *uninterpretable* it is
wl-exptasks'.

| Range / artifact | Owner |
|---|---|
| Framing, escapes, checksum, payload word counts, DVA encoding | **wl-preproc** |
| `Marker` 1–255 | **wl-preproc** |
| `TaskEvent` 256–4095 | **wl-exptasks** |
| `TaskTypeCode` 100+ | **wl-exptasks** |
| Task-specific / condition 4096–32767 | **wl-exptasks** |

## The ask

Nothing moves and nothing is renumbered. `TaskEvent`'s four existing values
(`FIXATION_ACQUIRED` 256 … `CALIBRATION_END` 259) **stay exactly where they are** — ownership
moving is not permission to renumber, and this file's own warning about renumbering silently
relabelling prior recordings applies with full force.

What is asked is that the split be **stated** in `TaskEvent`'s docstring, so the next person
to add a code knows which repository allocates it. `wl-exptasks`' manifest is being corrected on
our side in the same change.

If you would rather keep `TaskEvent` 256–4095, say so and we will allocate ours in
4096–32767 instead. The layering matters more than which side of it that range falls on.

## And one thing the registry cannot see at all

`wl-preproc/wl.yaml` publishes seven artifacts — session manifest, job request, health
response, behaviour camera sidecar, done marker, the syncbox log header mirror, and the NWB
session. **The event codec is not among them.** So the most load-bearing cross-repo contract
in the recording path is invisible to `wlo`: nothing can ask who owns it, nothing appears in
`wlo dependents`, and a change to it notifies nobody.

Declaring it — something like `name: event-code-protocol`, `kind: python-model`, `at:
wl_preproc/contracts/events.py`, `stability: stable` — costs one manifest entry and makes the
edge visible. We have deliberately **not** added a matching `consumes` entry on our side yet,
because consuming an artifact nobody publishes is a `V014` warning rather than a recorded
dependency. Ours lands the moment yours does.

---

# OPEN — the DVA comment's premise, under ADR-0005

> **DONE — commit `ae1ece1` (2026-08-31) restated the comment.** The text below is the ask as written.

## The finding

`encode_dva`'s comment reasons about why positions are transmitted in degrees rather than
pixels:

> "The task already knows the geometry because it renders the stimulus, and MonkeyLogic holds
> `ScreenInfo.PixelsPerDegree`."

**The conclusion is right and nothing needs to change on the wire.** But under our ADR-0005,
MonkeyLogic will not be deployed as the working controller — wl-xcon is the day-one
stack, and the MonkeyLogic swap is maintained only at the rig-contract layer.

## The ask

Restate the second clause. The argument survives intact without it, because it never depended
on MonkeyLogic specifically: **whatever renders the stimulus knows the geometry, and the
pipeline deliberately holds none.** wl-xcon holds per-eye viewport geometry,
per-display-mode deg/pixel, and a versioned gaze mapping, so it satisfies the premise at least
as well.

One caveat worth carrying across, since it did not exist when that comment was written: our
rig has two setups sharing one screen — direct view, where both eyes see the whole panel, and
a removable **split-screen mirror stereoscope** in front of it (`2026-09-28-direct-view-design.md`).
Through the stereoscope a single screen carries two viewports with their own centres and their
own folded path lengths, and the display runs in one of two modes with different deg/pixel.
Degrees remain the right unit — more so, not less — but "the" pixels-per-degree of a rig is not
a single number, which is an argument for never putting pixels on the wire.

---

# OPEN — `read_online_map` needs a reader for a controller that is not MonkeyLogic

> **DONE — the reader exists as `eye/xcon.py::read_xcon_map` (line 242), named for our controller rather than for MonkeyLogic. The name `read_online_map` below is the ask's name for it and is kept as history.** The text below is the ask as written.

## The finding

`eye/calibration.py::read_online_map` takes a `.bhv2` path and parses a MonkeyLogic binary.
`CalibrationSource.ONLINE`'s own docstring already anticipates this: *"The behavioural control
system will change, and whatever replaces MonkeyLogic will also save a calibration."*

Under wl-xcon ADR-0005, MonkeyLogic is not deployed, so **there will be no `.bhv2` to
read** and `ONLINE` — the source you rank above carry-forward, because it is the map the animal
was actually held to — would be unavailable for every session.

## The ask

A second reader, for a small text file written into `expcontroller/`. We write it, you read it;
neither side reverse-engineers the other's binary.

Every field below is one you already compute or consume, so the format asserts nothing new:

| Field | Why |
|---|---|
| `model` | `CalibrationModel`: `affine` or `second_order` |
| `coefficients`, per eye | in `basis()` order — `[1, dx, dy]` or `[1, dx, dy, dx², dy², dx·dy]` |
| `raw_definition` | stated explicitly as `CR1 − CR4`, so a future change on either side is loud |
| `targets` | the constellation actually presented, in degrees |
| `conditioning` | as computed by `_conditioning`, so you can check our arithmetic against yours |
| `rms_residual_deg` | as `validate_map` computes it |
| `mapping_version` | ours; every trial cites it, and a recentre or drift correction increments it |

**We fit your basis to your raw vector.** The shape of the map is not ours to design — §2 of our
S5 spec adopts `purkinje_vector` and `CalibrationModel` verbatim rather than defining a second
model that could drift from yours.

## A second, smaller offer: per-trial gaze staleness

`EyeQuality` holds `tracking_loss_fraction` and `blink_rate_hz` per eye, described as *"a lower
bound on how much of a session is unusable."* We can supply a third quantity of the same kind,
which the recording alone cannot give you.

Every gaze decision we make records **how stale the sample it used was** — the tracker's own
`DataQuality` column says detection succeeded, but not that the sample the controller acted on
was fresh. When a stall overlaps a gaze-contingent epoch the trial now proceeds and is marked,
rather than aborting, so a per-trial staleness summary is what keeps that decision honest: it
arrives as a column an analysis must actively drop rather than a flag it can miss.

Offered rather than asked for. If it does not belong in `EyeQuality` it will sit in our own
behavioural table and you can ignore it.

## One thing your conditioning table changed on our side

Your measured constellations (`MIN_CONDITIONING`, and the table above it) show a **ring of eight
scoring 0.0000 on the second-order basis** — degenerate despite having more points than the fit
needs, because points on a circle make the constant, `dx²` and `dy²` columns linearly dependent.

A ring is the intuitive calibration pattern, and adopting it would have silently foreclosed the
second-order rung for every session. Our calibration block now presents a **3×3 grid** and
computes conditioning online, refusing to complete on a degenerate constellation rather than
discovering it in your pipeline. Recorded here because that table is doing work outside your
repository now, and a change to it would reach us.

---

# OPEN — a resumed session's stream: 4137, numbers that go on, and the crashed run's end

> **ACCEPTED — wl-preproc has built the run and block escapes this section depends on:** `RUN_START` `0x8006` (`events.py:162`) and the `RUN_END` marker; accepted 2026-10-01 per `docs/pending-wl-xcon-amendments.md` in wl-preproc (told to us by its 2026-10-11 handover, not checked here). The `assemble` consequence below was asked of nobody and stays recorded.

Opened 2026-10-01 by XC-026 ([its spec](superpowers/specs/2026-10-01-xc026-resume-design.md)
§6, "Told to wl-preproc once built"). Read against wl-preproc's `main` at `6a67ae2`
(2026-10-01), `wl_preproc/events/assemble.py` as it stood there.

## What changed on our side

`wlx taskd` now resumes a session whose process stopped before its animal's return: the same
session, in the same sync-box recording.

- **4137 `SESSION_RESUMED` marks a resume.** A provisional code in our `tasks/allocation.py`,
  beside 4135 and 4136; wl-xtasks owns the final number, as for those two. It is strobed once
  at each resume, when the allocation has it.
- **Numbers continue across it.** The resumed session's next `RUN_START` escape (`0x8006`)
  carries the next run number, and every block (`BLOCK_START`, `0x8002`) and trial
  (`TRIAL_NUMBER`, `0x8001`) number carries on, so one recording never repeats a trial, block
  or run number. That holds across a process crash. A power loss can lose rows a resume numbers
  from, since they are flushed and not `fsync`ed; that is our XC-210.
- **The crashed run stays unclosed**, as any run that faults does: no `RUN_END` marker (4) and
  no 4136 for it, no `BLOCK_END` for its open block, and no `TRIAL_END` for the trial cut short.
- **The head-fixed codes.** A resumed rig-fixed session strobes another `HEAD_FIXED` (4128) at
  the resume, with no `HEAD_RELEASED` (4129) between, since a run needs the head marked fixed
  and nothing recorded whether it was released across the crash. **Unless its runs were ended
  before the crash** (End session, its return not yet given): its 4129 is already in the
  stream, and it comes back waiting for its return (the PI, 2026-10-01: "Bring it back
  waiting") with no run to start, so its resume strobes no 4128. So one recording holds one or
  more 4128 and at most one 4129, after the last 4128: at the session's end, or before the 4137
  of a resume that brings it back waiting. A session ended from a restart with no resume never
  strobes 4129. Restraint bounds nothing on our side; the codes are its durable record.

## One consequence in `assemble`, for you to decide on

`assemble` closes a run left open only at the next `RUN_START` escape, at the last event before
it, and closes that run's open block there too. After a crash and a resume, the last event
before the resumed run's escape is that run's 4135, which follows the 4137 (and, rig-fixed, the
resume's 4128). So **the crashed run's `last_s`, and its open block's, span the downtime**
between the crash and the resume: minutes, or more, in which nothing ran.

The tightest bound the stream gives for the crashed run is its last event before the 4137. We
ask nothing yet: 4137's number is provisional until wl-xtasks allocates it, and reading it
would tie `assemble` to a code `contracts/events.py` does not own. Recorded so that a run's
length read from a resumed recording is not taken at face value meanwhile.

---

# OPEN — XC-288: the change log, reasons, timed events and pauses (new, 2026-10-10)

Opened 2026-10-10 by XC-288 ([its spec](superpowers/specs/2026-10-10-xc288-training-records-design.md), approved by the PI that day), backlog XC-321. The ask is in its
[§6](superpowers/specs/2026-10-10-xc288-training-records-design.md#6-where-the-records-go) and [§7](superpowers/specs/2026-10-10-xc288-training-records-design.md#7-which-build-carries-what). Not read against wl-preproc's
source for this entry; the file list below is what the rig will write, not a description of what wl-preproc
reads today beyond the spec's own statement that it reads none of these.

## What changed on our side

The rig records every change to what the animal experiences, why, and what happened inside each trial, in the
session folder, in every session ([§3](superpowers/specs/2026-10-10-xc288-training-records-design.md#3-what-the-rig-records-in-every-session)). The session folder is
what wl-preproc already ingests. These files are new or grown:

| File | Row shape (spec section) |
|---|---|
| `parameter_changes.jsonl`, grown into **one change log** | One row per setting moved; a preset is one row per setting, all sharing one `change` id. Carries `change`, the instant it applied, the `trial_number` of the first trial it applied to, its run, what (setting, from, to), its declared meaning and direction, who (a wl.works account id), what was offered, the odds when the rig chose at random (empty until a later build), and the procedure and version when one acted. **Only rows that strobe `PARAM_CHANGED` carry `sequence`**; the join to the recording is the codes' count, the n-th `sequence` row to the n-th code, until XC-008 puts the number on the wire ([§3.4](superpowers/specs/2026-10-10-xc288-training-records-design.md#34-one-change-log)) |
| `reasons.jsonl` (new) | **One row per reason, pointing at the `change` id it explains** (or at a pause's `id`), so a reason given later never rewrites a line already written. A preset's rows share one reason through their id. A change unexplained at the close is recorded "no reason given" by the rig. The code list only grows ([§3.5](superpowers/specs/2026-10-10-xc288-training-records-design.md#35-reasons)) |
| the timed event log (new) | Every state the task entered and left with its instant and why it left, and every code strobed with the instant it strobed. Instants are the session's wall clock; events inside a trial are frame offsets from the trial's start ([§3.2](superpowers/specs/2026-10-10-xc288-training-records-design.md#32-a-timed-event-log), [§3.11](superpowers/specs/2026-10-10-xc288-training-records-design.md#311-the-rigs-clock)) |
| `controls.jsonl` | Pauses, stops, resumes, marks and manual rewards, **its writers and fields unchanged; its new rows gain an `id`**, so a reason row can point at a pause ([§3.10](superpowers/specs/2026-10-10-xc288-training-records-design.md#310-what-stays-where-it-is)) |

*Amended 2026-10-18 (XC-321 ask 1, the PI's approval)*: every row of `controls.jsonl` and of `parameter_changes.jsonl` also carries `event_code`, the number its act strobed or `null` when it strobed nothing; a row written before lacks the key, which a reader takes as unknown. So `controls.jsonl`'s fields are no longer unchanged, and the change log's rows join to `PARAM_CHANGED` codes by that number, not by count alone.

## The ask

1. **Read those four into the published dataset.** Today wl-preproc reads none of them (the spec's §6). The join
   keys are the `change` id, `sequence` and `trial_number`, as above.
2. **Accept the agent's file in the session folder without reading it.** A SQLite file, one per session, built by
   the rig's tooling after the session closes ([§5.1](superpowers/specs/2026-10-10-xc288-training-records-design.md#51-one-file-per-session-sqlite)); it is rebuilt by the rig's
   tooling whenever a format version changes or later notes arrive. Ingest must not
   fail on its presence.

## What is deliberately not asked for

- **The agent's file is not read or published.** It is rebuilt from the logs and from wl.works' facts, and
  carries account ids only; it is not part of the dataset.
  *Revised 2026-10-11*: the PI, having discussed it with wl-works ("wl-works and i discussed the id thing
  being too conservative. each person will have an id, but the name should also be present in places
  where who said or did something is useful"): each person keeps a permanent account id, still the join
  key, and the person's name is recorded beside it wherever who said or did something is useful, so the
  change log's who above and the agent's file carry names as well as account ids
  ([§3.6](superpowers/specs/2026-10-10-xc288-training-records-design.md#36-who) and
  [§5.2](superpowers/specs/2026-10-10-xc288-training-records-design.md#52-what-it-holds)'s notes;
  decisions.md TRN-08). The file is still not read or published.
- **No new escape or code.** The change log joins to the stream through the existing `PARAM_CHANGE` pointer
  (the first item of this file) and the codes' count; nothing here asks for a new value.
- **No timing claim.** The rig's event-log instants are wall-clock bookkeeping; the sync box stays the timing
  ground truth ([§3.11](superpowers/specs/2026-10-10-xc288-training-records-design.md#311-the-rigs-clock)).

---

# OPEN — delivered 2026-10-11: engine spec §21 and the older backlog asks

On 2026-10-11 the PI decided to send every open ask to its sibling repositories ("Send all now"). wl-preproc's
handover section lists these eleven; it also lists, as closed, the four August asks above and the XC-026 escapes,
and Offer 2 (the online detector as an eighth registry entry), which had no reply and stays an offer, not a task.
Where a number is given it is the backlog's. wl-preproc did not verify that its ingest tolerates an unknown
SQLite file in the session folder, nor that engine build B's output is "already written"; the handover says so.

| Backlog | The ask | Blocks (wl-xcon) | Source |
|---|---|---|---|
| XC-321 | Read XC-288's training records; accept the agent's file unread | build C (+I) writes them | the XC-288 section above |
| XC-197 | Say how `CONDITION` (`0x8003`) numbers are assigned; carry an "overridden" flag in the trial table | the flag: build F; numbering: XC-207 | [engine spec §14.7, §21](superpowers/specs/2026-10-07-engine-design.md#21-asks-of-other-repositories-sent-once-this-spec-is-approved) |
| XC-323 | Read monocular and session-start calibrations (the stereoscope's monocular grids, interlude recalibrations as `CALIBRATION_START`/`END` epochs, their target positions) | build T | engine spec §12.4, §21 |
| XC-324 | The continuous mode's record shape (the once-a-second check strobes, the screen log's frame record) and the anchor code (the allocation itself is wl-xtasks', ADR-0007) | build K | engine spec §13.6, §8.4, §21 |
| XC-325 | Read `config.json`'s `session_kind` and `calibration`, each run's start row's `calibration` id, and `warnings.jsonl` | nothing (what build B writes) | engine spec §19, §21 |
| XC-326 | Align stimulus onsets through the screen log's frame record and the flip count | build F | engine spec §8, §21 |
| XC-093 | Amend the `bcam` sidecar contract for primary-triggered cameras (`digital_line`, `frame_rate_hz` required; a trigger source for "the primary triggered") | P9 | [P9 spec §7](superpowers/specs/2026-09-27-P9-camera-system-design.md#7-outside-this-repository-asks-not-assumptions) |
| XC-094 | Say whether a `pupil − CR1` fallback is carried (a second `raw_definition`, which `eye/xcon.py:73` refuses by design) or kept out | XC-006 | [S5 §1](superpowers/specs/2026-08-31-S5-eye-tracking-design.md#1-most-of-the-calibration-is-already-decided-and-not-by-us) |
| XC-095 | Correct the eye spec's `DataQuality` description (OpenIrisDPI writes 100 on every row) | nothing | [CHECKPOINT, 2026-09-27 afternoon](CHECKPOINT-history-2026-08-31-to-2026-11-07.md#what-moved-on-2026-09-27-afternoon-b1-merged-b2-designed-the-camera-ci) |
| XC-096 | Per-trial gaze staleness into `EyeQuality` (the offer above; "yes, in `EyeQuality`" or "no, leave it in the behavioral table") | XC-007 | [S5 §10 item 3](superpowers/specs/2026-08-31-S5-eye-tracking-design.md#10-open-items) |
| XC-098 | Who writes `session_manifest.yaml`; wl-xcon supplies `started_at_source` and `stimulus_calibration_id` by whichever route | nothing | [S10 §6 item 1](superpowers/specs/2026-08-31-S10-data-and-lab-integration-design.md#6-open-items) |

**The new ones, in a sentence each, so a reader of this file does not need the handover.** XC-323: the map's provenance
depends on reading which eye a grid was and when a recalibration ran. XC-324: a trial that lasts minutes needs
a record shape `assemble` tolerates. XC-325: a session run with an accepted warning, or in a non-experimental
kind, should be marked so in the published dataset; only carrying, not acting on, the warnings is asked.
XC-326: wl-xcon records the frame each change was strobed on, and the sync box measures the actual onset
(through the speaker tap, V7, which waits on XC-089); the two must join. No timing number is claimed here.
**Nothing here changes the frozen codec**, and wl-xcon sends nothing new on the wire until wl-preproc says it is on `main`.

---

# ANSWERED 2026-10-11 — wl-preproc's reply at `1dda41b`

Read from wl-preproc's `HANDOVER-wl-expcontroller.md` (section "2026-10-11: open asks from wl-xcon"),
its `docs/pending-wl-xcon-amendments.md` (section "OPEN — blinks in the DPI tracker, and raw eye video
from the first sessions") and `docs/superpowers/specs/2026-10-11-eye-loss-design.md` (§1, amendment 9),
all at its `main` `1dda41b`. Its later `main` `9773bda` changed only `docs/CHECKPOINT.md` and `wl.yaml`.

**Answered.**

| Backlog | wl-preproc's answer (2026-10-11) | What is left |
|---|---|---|
| XC-093 | Accepted as the sidecar's version 2: the primary camera may be named as the trigger; `digital_line` and `frame_rate_hz` required; version 1 reads as today. Built when P9 needs it. | Tell it when (XC-093). |
| XC-094 | Carry it, designed once XC-006 settles the switching rule and the second map. | XC-094 waits on XC-006. |
| XC-095 | Corrected: its eye spec §1.1 and §6 say `DataQuality` is necessary, not sufficient (100 on all 1,177,799 frames of each eye). `EyeQuality` and the validity mask now read a lost eye from the 0s OpenIrisDPI writes (branch `fix/eye-loss`). | Closed. |
| XC-096 | No: staleness stays in our behavioral table, not `EyeQuality` (one row per session per eye; staleness is per trial). | Closed. Whether the published trials table carries it is decided with XC-321. |
| XC-098 | wl-xcon writes `session_manifest.yaml` at the session folder's root. | Built 2026-12-13 (XC-356; the last section here). A session with no task PC still needs another writer, not yet settled. |
| XC-197 | (a) The task assigns condition numbers, from 1, fixed within a task version, 0 for none. (b) The "overridden" flag is accepted for the published trials table. | Tell it both field names (XC-197). |
| XC-321 | The agent's file is accepted unread: ingest never reads `xcon/`. Reading the records into the dataset is open there, not scheduled. | Extension constraint and the re-archive note (XC-357); XC-321 stays. |
| XC-323 to XC-326 | Listed as open in its handover with no answer. | All four stay as they were. |

**Corrections for XC-006,** quoted from the eye-loss spec: `DataQuality` is 100 on every frame, blinks
included, so it cannot be the switching rule; P4 is reported through every blink, and outside blinks has a
coordinate at 0 on 13,275 left-eye frames (1.13%) and 2,626 right-eye frames (0.22%), "with the pupil high in
the image ... the eye looking up, P1 at 0 too on 12,947 of the left eye's".

**Two asks back, for P10.** (a) Detect a blink from the image, not only a lost pupil, and pad its flanks
(P1 to P4 jumps stay above baseline about 40 to 50 ms before the pupil is lost and about 80 ms after it
returns), spoiled frames reaching taskd as "no sample": XC-358. It also offers, until P10 exists, to run its
offline "no sample" rule online on the samples we receive; we have not taken that up. (b) Record raw eye
video with OpenIrisDPI from the first sessions (`RecordVideo` on, `DecimateVideoRatio` 1), which it needs
for P10's validation. It asked whether the lab's OpenIrisDPI PC records it and where the files land.

**Our answer to (b), from the PI, 2026-10-12:** "Yes, it will record" (his choice: "The OpenIrisDPI PC
records raw video from the first sessions"). He gave no file location, so **the folder is not yet named**;
wl-preproc archives every file of a session folder and reads none of the video yet. Storage at 500 Hz in
both eyes is the cost it flagged. This is an answer to send, not an open item here.

---

# OPEN — engine build C2a: each trial's count and each run's shortfalls

Opened 2026-10-18 by engine build C2a ([its plan](superpowers/plans/2026-10-11-engine-c2a.md), "Calls taken in this plan", calls 10 and 11), backlog XC-365. Read against wl-preproc's `wl_preproc/events/rigtrials.py` (`_FIELDS`) and `rigruns.py` through the worktree's `wl-preproc` link, 2026-10-11 (an export, `ecd1616`), and read again 2026-10-18 in wl-preproc's main at `9f78a3e` (committed 2026-10-18), where the six required fields and the end row's `.get` reads are as described below.

## What changed on our side

Each `trials.jsonl` line keeps the six fields wl-preproc requires and gains eight beside them: `counting` (`counted`, `spent`, `owed` or `unpaid`: what the trial did to its condition's count), `shown` (whether its stimulus had appeared), `repeat_of` (the `index` of the trial it shows again), `at_once` (whether it came straight after that one), `previous` (the condition before it in its block), `drummed` (a drum's repeat), `drumming` (`block`, `run` or null) and `aids` (the training aids on as it was drawn: `drumming`, `clear`). Each `runs.jsonl` **end** row gains `shortfalls`: a list of `{block, condition, trials, because, possible_avoidance, after_trial, by}`, `because` one of `cap`, `rig` or `cleared`; `conditions`: a list of each block's per-condition `{block, condition, trials, presentations, right, wrong, right_first, owed, repeats, moved_past, possible_avoidance, drummed, failing}`, a trial and its drummed repeats one trial (the PI, 2026-10-18); and `presentations`, its lines, while its `trials` now counts trials, a trial and its drummed repeats one -- before C2a the two were equal. A trial that faulted has no line and is not in `presentations`; because a try is counted before its line is written, a run that ended in a fault can leave `trials` and the per-condition counts one try ahead of the lines. **`counting` records what the trial paid, not whether it was an answer**: under drumming every try that is not right is recorded `owed`, wrong answers included, and past a criterion block's targets, where nothing is owed, an `owed` line means "not shown again" unless drumming brought it back at once, which the next line's `drummed` and `repeat_of` say. Judge answers by `outcome`, never by `counting`. `controls.jsonl` gains three row kinds beside its existing ones, each with the common `kind`, `by`, `at`, `at_local`, `trial_index` and `run`: `clear` (a person's clearing from the count: `condition`, `block`, `rest`, `cleared`, the trials cleared, and `owed`, what the condition still owes), `drum` (a drumming switch: `scope`, `block`, the block it is for, `was` and `now`, what drumming read before and after) and `training` (a training switch: `setting`, `clear` or `first_answers`, `was` and `now`). **The `training` rows are the only record of when "first answers only" was on**: a trial's `aids` lists `drumming` and `clear` but not that setting, and it changes how a percentage rule judges the drummed tries. No new `runs.jsonl` row kind: the shortfalls ride the end row, since wl-preproc reports any row but a start or an end as a problem.

*Amended 2026-10-30 (engine build C3)*: each `clear`, `drum` and `training` row above is also written to
`parameter_changes.jsonl`, as a change row of the same kind (the C3 section below), and stays in `controls.jsonl`
exactly as above until you read and time the change log's rows (our XC-442). The `training` rows, in either file,
remain the only record of when "first answers only" was on.

## The ask

**Read them into the published dataset**, so an analysis can tell what each trial paid (`counting`; it is not the answer, which `outcome` says), tell a spent trial from an answer, follow the realized sequence, tell a trial run under a training aid, and see each condition's counts, its forgiven debt and whether it was flagged as possible avoidance. Both readers tolerate the fields today (a trial line's extra fields are ignored; an end row is read with `.get`), so nothing breaks before this is done.

## What is deliberately not asked for

No new escape, code or marker: nothing here is strobed. No change to the six required trial fields.

---

# OPEN — engine build C2b: each run's plan, how each block ended, and each trial's structure

Opened 2026-10-20 by engine build C2b ([its plan](superpowers/plans/2026-10-19-engine-c2b.md), Task 1), backlog XC-404, **before any of these fields is written**: the build writes this first, and wl-preproc is told before the build merges. Read against wl-preproc's `wl_preproc/events/rigruns.py` (the `start`/`end` row filter and its `.get` reads), `rigtrials.py` (`_FIELDS`), `schema/core.py` (`stop_kind` stored as text up to 64 characters) and `schema/events.py` (a block's type kept only where every trial of it names one `block`), in wl-preproc's main at `b74d4f3` as read 2026-10-19.

## What changed on our side

**A run plays one of its task's plans** (the PI, 2026-10-07: "the operator chooses at run start among the plans it declares"), or the plain run of N trials as before. Each `runs.jsonl` **start** row gains `plan`, the plan's name in its task (whose content hash `versions.task` already carries), or null for the plain run, and `plan_form`, the plan as declared, in the form the content hash reads it (each declaration by its class's name and the fields it sets away from their defaults), so a reader can tell a balanced plan from a random one without the task file; its `blocks` lists the plan's block types **as declared**, in the plan's order -- not the run's sequence of blocks, which the end row's `blocks_run` and `block_ends` give -- and its `trials` is null for a planned run, whose lengths are its plan's. Each **end** row gains `block_ends`: a list, one per block the run opened, in order, of `{block, ended, by, after_trial, block_in_session, position, passed_at}` -- `ended` one of `rule` (its own end rule met), `time` (its own time limit), `fall_back` (a training progression's fall-back rule), `next` and `back` (a person moved the run on a block, or back one, `by` naming who), `run_time` (the run's own time limit ended the run with it open) or `run` (the run ended with it open otherwise: a stop, the out-of-cage limit, a fault, or the plan unable to go on); `after_trial`, the run's last trial before it ended, counted from 0 as `trial_index` is; `block_in_session`, the block's number in the session's stream, the one its `BLOCK_START` carries, **or null for a block that ran no trial**, which is neither opened nor closed in the stream and takes no number (a plan's block can be over before it draws one); `position`, its place in the run's sequence of blocks, from 0 -- a training progression's stage, which a fall-back or a person's *back one* moves back by one; and `passed_at`, for a training progression's top stage, where the animal keeps working once its rule is met, the trial after which that rule was first met, null otherwise -- since `BLOCK_END` carries no reason and the stream cannot. The end row gains `end_reason` too, beside `stop_kind` `completed`: `plan_done` (its plan's last block ended), `plan_time` (the plan's time limit), `stalled` (every block type the plan has was opened since its last trial and each ended before it drew one) or `cannot_draw` (a block that can draw nothing and does not end); null for a run that ended any other way. Its `shortfalls` gain `because` `time`, what a block still owed when its own time ran out, and `run_time`, what the open block still owed when the run's time ran out (the PI, 2026-10-19: "recorded as not run, 'time ran out'"), each forgiving nothing. A run that a plan's time limit ends, or whose plan can draw no further trial, ends `completed` with a sentence saying so -- **never `limit`, which stays the out-of-cage welfare stop's** (a plan's time limit is not a welfare limit). Each `trials.jsonl` line gains `structure`, the trial structure it played (its condition's, or the task's default), and `overridden`, the names of the values its condition set that a live edit replaced (engine spec §14.7; empty otherwise). `controls.jsonl` gains `next_block` and `back_block` rows (`block`, the block left; `to`, the one moved to; `dropped`, the condition whose drummed trial was waiting to come back and was dropped by the move, or null). **Their `event_code` is null**: a move closes a block that ran a trial with `BLOCK_END` (code 3), as an advance does, but every block that ends on its own strobes one with no row, so the n-th row naming 3 would not be the n-th 3 in the recording, and each move row is timed by its own `at`. **Each block still opens with `BLOCK_START` before its first trial and closes with `BLOCK_END` after its last, every trial of it naming one `block`, its type** -- a cyclic plan's second visit to a type is a new block with its own number -- so a block's type is kept as today. No new `runs.jsonl` row kind. **And a setting's value that is a polar position** (since true visual angle merged on 2026-10-20, a setting whose value is a whole position may offer `task.Polar` values, and a plan's condition may set one) **is recorded, wherever a value is written -- each `trials.jsonl` line's `params`, a start row's `layers` and `resolved`, a `parameter_changes.jsonl` row's `was` and `now` -- as an object: `{"eccentricity": 8.0, "direction": 45.0, "x": 5.675270513286652, "y": 5.675270513286651}`**, eccentricity and direction first, in degrees of visual angle, the direction counter-clockwise from rightward (engine spec §5.1), and beside them the per-axis degrees the screen is drawn in, converted exactly (`geometry.polar_deg`: `atan(tan e cos θ)` across and `atan(tan e sin θ)` up), so a reader that wants (x, y) has it without converting (the PI, 2026-10-20, "Both, polar first"). Its keys are `Polar`'s own field names and the (x, y) every per-axis position is written in. A value written as an (x, y) pair is a two-item list, as today, and every existing task writes its positions so. This is not XC-399 -- each shown stimulus's true eccentricity and polar angle on its trial line, which comes after C2b -- only how a setting that holds a polar position is written. **Revised 2026-10-30** (the PI, "0 to 360 everywhere" and "Empty at center"): that direction is written as the task wrote it but from 0° to 360°, so `Polar(8, -90)` is written 270, and null at eccentricity 0, so `Polar(0, 45)` is written with a null direction, normalized as the XC-399 ask below says.

*Amended 2026-10-30 (engine build C3)*: `overridden` also names a setting a person held over its condition's own
range; each `block_ends` entry gains `varied`, `planned` and `counts`, and `shortfalls` gain `because` `designed`; and
`plan_form`, still in the form the content hash reads, now carries a block type's own draws (`Block.draws`), a
condition's own ranges and a block type's factorial (`Block.factorial`), as declared and unexpanded (the start row's
`generated` lists what each factorial expanded to). Each is in the C3 section below.

## The ask

**Read them into the published dataset**, so an analysis can tell which plan a run played and how it was declared, how each block ended (its rule, its time, a fall-back, a person's move, the run's time, or the run's end) and which block in the stream each entry is, why a completed run ended, what a timed-out block left unrun, which structure each trial played, and which trials ran with a value a live edit put over their condition's. Ask too, as wl-preproc's to decide: whether `plan` should be a column on `core.RunRecord`, a field on `ListedRun` and the NWB runs table (each `extra="forbid"`, so wl-works' validators must accept it before it appears), and whether the NWB `blocks` table should carry a block's end reason. Both readers tolerate the fields today (a start or end row is read with `.get`; a trial line's extra fields are ignored), so nothing breaks before this is done.

## What is deliberately not asked for

No new escape, code or marker: a plan's name, a block's end reason and a structure travel in the session folder, never the stream (wl-preproc's own rule, `contracts/events.py`: "parameter VALUES do not"). No change to the six required trial fields. **No condition numbers yet**: `CONDITION` (0x8003) stays unsent and the condition's name is in the trial line, until the lab's condition registry numbers conditions for good (the PI, 2026-10-19, "Wait for the registry"; XC-197; engine build C5).

---

# Not an ask — one consequence recorded

`contracts/events.py` states that Intan RHS receives the strobe only, because its 16 digital
inputs cannot carry 16 data lines plus strobe plus barcode. That is correct and we are not
asking for it to change.

Recorded here only because it constrains us in a way that was not obvious from outside:
**analysis in Intan's own timebase is blind to event identity until barcode alignment has
run**, and a real-time client on the Intan host cannot condition on event identity read from
that machine's digital inputs. Our neural plane must therefore learn trial state over the
message bus rather than off the wire. No change requested; noted so the constraint is written
down somewhere before someone assumes otherwise.

---

# ANSWERED 2026-11-06 — saccades in true visual angle, online and offline together (new, 2026-10-19)

Opened 2026-10-19 on the PI's decision, backlog XC-398. Yours to accept, amend or refuse. **Built on both sides, 2026-11-06:** yours merged as `82380d2` with the contract fixtures v2 (SHA-256 `501e630945402b8064ea4a32708b8a20adba6d7ae90a3afd7209d96359c281c4`), and our `saccade.py` moved to them as its version 4 in one commit, v2 vendored byte-identical at `tests/fixtures/wl-preproc/saccade-v2.json` and held to its stated tolerance (EYE-19's revision of that day). What remains of the widening on our side is the rig's eye records (XC-400).

## The finding

The PI ruled on 2026-10-19 that a stimulus is forward-calculated for its own location, never from an average
pixels-per-degree ("it changes subtly as a function of eccentricity of the stimulus and the exact distance the observer
is from the monitor"). Calibrated gaze, here and in wl-preproc's reading of it, is in degrees per axis: a point `(X, Y)`
cm from straight ahead at distance `D` is `(atan(X/D), atan(Y/D))`, so its direction is `normalize(tan x, tan y, 1)`.
Distances taken in those coordinates shrink off center: a 2° step straight up from (20°, 0°) is 1.879° of visual
angle, from (30°, 0°) 1.732°. wl-xcon's gaze windows and stimulus-spacing checks now measure the true angle between
directions (its branch `true-angle-windows`, `geometry.separation_deg`). **Saccade detection does not**, on either side,
and on purpose: our `saccade.py` mirrors your detector exactly (Engbert–Kliegl velocities per axis, the elliptic test,
and `_amplitude` as your `measure.amplitude`'s `np.hypot`), so online and offline detection agree (S5 §5), and your 1°
microsaccade cut assumes it. Asked whether to keep that match or move both to true angle, the PI answered **"Change
both repos"**: "Ask wl-preproc to move its detector and size to true angle too, then change ours to match; contract
tests in both change."

## The ask

**Move saccade detection and saccade size to true visual angle, and say what you choose so wl-xcon matches it to the
sample.** A proposal, yours to change:
1. **Size**: the angle between the first and last usable samples' directions, `atan2(|u × v|, u · v)`.
2. **Velocity**: each sample's angular velocity in the local frame at the window's center sample, its rightward and
   upward axes (as wl-xcon's `viewport.local_true_angle` builds them), so the elliptic test keeps its two thresholds,
   horizontal and vertical noise still scaled apart.
3. **The 1° microsaccade cut**, read in true angle (unchanged at the center; larger in screen degrees off center).
4. **The shared contract fixtures** that pin our detector to yours, updated on both sides in one exchange: you change
   and publish first; wl-xcon matches and its contract tests read your new fixtures.

Nothing on the wire changes. Until both sides move, the two keep matching as they do today.

**Widened the same day** (the PI, asked how far true angle goes in the eye-movement coding, answered **"Events and
every sample"**): each detected saccade and fixation also carries its **true direction** (in the eye's frame at its
start; `atan2(dy, dx)` on the screen's axes bends off center) and its **endpoints' true eccentricity and polar angle**,
`atan(√(tan²x + tan²y))` and `atan2(tan y, tan x)`; and **each eye sample carries its true eccentricity and polar
angle** beside its per-axis position. The rig's own eye records follow your definitions (XC-400). And, separately,
**each shown stimulus's true eccentricity and polar angle** will be on its trial's row (XC-399): its field names and
shape come to you before they are written.

**Your reply (2026-10-19):** a written spec first, since `np.hypot` also sits in six other detectors and the seven-way
agreement, the main sequence and stored detections read the same coordinates; and versioned contract fixtures, v1 the
per-axis behavior (which our `tests/test_saccade.py` reads instead of importing your live code, before anything
changes), v2 the true-angle one beside it, never replacing it. *(2026-10-19: v1 is vendored here at `tests/fixtures/wl-preproc/saccade-v1.json` from `10ea913` and pinned by SHA-256; `tests/test_saccade.py` no longer imports your detector.)*

**The range of every angle, relayed 2026-10-30 and adopted** (the PI, 2026-10-30, "0 to 360 in both repos" and "Empty at center", relayed to you the same day): your true-angle spec (`docs/superpowers/specs/2026-10-30-true-angle-saccades-design.md`) adopted it as its amendment 1 (`6173264`, 2026-10-30; cited here as `dc3ef56` until 2026-11-06, a commit amended before your merge and never published): every stored angle in [0°, 360°), a position's or an endpoint's polar angle and an event's direction alike, `atan2`'s result in degrees mod 360, and 0 where that rounds to 360; the polar angle NULL at zero eccentricity, and an event's direction NULL for a zero displacement. The rig's own eye records follow it (XC-400). **A setting's number stays the number it holds**: one you publish from `params` as a trials-table column is not normalized, even where a task uses it as a direction, since neither repo can tell it is one; the rig warns the task's author at load to write it from 0 to 360 (`direction-outside-0-360`, the PI's "Warn at load" of the same day), and each stimulus's entry in `stimuli` (below) carries the direction from 0° to 360°.

---

# OPEN — XC-399: where each shown stimulus was, in true eccentricity and direction, on its trial's line (new, 2026-10-28)

Opened 2026-10-28 on the PI's decision of 2026-10-19 (**"Record both, tell wl-preproc"**), backlog XC-399 (built; your reading of it is XC-416), **before any of these fields is written**. **Sent 2026-10-30** to wl-preproc's session, the third of four asks, once the fields reached `main` at `957ec98` (it was stacked on engine build C2b). Revised the same day after its review (a timeline, entries never drawn, positions that cannot be resolved, the vergence offset), before anything was sent. Read against wl-preproc's `wl_preproc/events/rigtrials.py` (`_FIELDS`, the six fields a line must carry; every other field is ignored) and `nwb/conditions.py` (`trial_columns`, one trials-table column per setting in `params` **that varies across the trials**, which `nwb/intervals.py::_setting_columns` names) through this worktree's `wl-preproc` link, which is **a local export from 2026-10-02, not your main**; C2b's ask above read your main at `b74d4f3` (2026-10-19) and found `_FIELDS` the same. **Revised 2026-10-30** on the PI's answer to the direction's range, which this ask had left pending: every direction is written from 0° to 360°, and none at eccentricity 0 (`direction` and the example below).

## What changes on our side

Positions are per screen axis, `(x, y)` = `(atan(X/D), atan(Y/D))`, so `√(x² + y²)` overstates how far out a stimulus is off the axes: 28.28° for 27.24° at (20°, 20°), 42.43° for 39.23° at (30°, 30°). **Until now no trial line said where its stimuli were**: a position was in `params` only where a setting held it (`target_x` and `target_y`, or since C2b a whole position, REC-25), and a literal one -- the fixation point's (0°, 0°), every object of an array -- was in the task file alone.

**Each `trials.jsonl` line gains `stimuli`**: a list with one entry each time the trial put a stimulus on the screen (a `Show`) or changed one already there (an `Update`), in the order they took effect, **only those on the screen for at least one frame of the trial**: a `Show` or `Update` on the transition that ends the trial would take effect on the frame after its last, and one that its presentation's `Hide` took effect with (a `Show` and a `Hide`, or an `Update` and a `Hide`, on one transition) was on it for no frame, so neither has an entry:

```json
"stimuli": [
  {"name": "fix", "kind": "show", "frame": 1, "off": 61, "changed": null, "drawn": true, "unresolved": null,
   "eccentricity": 0.0, "direction": null, "x": 0.0, "y": 0.0},
  {"name": "target", "kind": "show", "frame": 85, "off": null, "changed": null, "drawn": true, "unresolved": null,
   "eccentricity": 27.23631347517073, "direction": 45.0, "x": 20.0, "y": 20.0},
  {"name": "target", "kind": "update", "frame": 97, "off": null, "changed": ["opacity"], "drawn": true,
   "unresolved": null, "eccentricity": 27.23631347517073, "direction": 45.0, "x": 20.0, "y": 20.0},
  {"name": "search", "kind": "show", "frame": 85, "off": null, "changed": null, "drawn": true, "unresolved": null,
   "eccentricity": 0.0, "direction": null, "x": 0.0, "y": 0.0, "target": 0,
   "objects": [{"eccentricity": 8.0, "direction": 0.0, "x": 8.0, "y": 0.0}, ...]}
]
```

**Every entry carries these eleven fields** (an array's and a per-eye stimulus's add the fields below them):
- **`name`** (text): the stimulus's name in its task, the one `Hide`, `Update` and its window use.
- **`kind`** (text): `"show"`, a `Show` put it up, or `"update"`, an `Update` changed it while it was up.
- **`frame`** (integer): the trial's frame from which it was so, counted from 1 at the trial's first frame, as the trial loop counts (the frame a `Show` makes it visible, the frame an `Update` first differs). **A `Show` and an `Update` can take effect on one frame** (the `Update` in the same transition as the `Show`, or in the state it enters): both have entries at that frame, in that order, and the `Show`'s describes the screen for no frame -- what was shown is the `Update`'s. Not a time: frames are matched to the recording by flip-patch edges from `TRIAL_START` (engine spec §8.4), which the screen log will carry (build F).
- **`off`** (integer or null): the first frame of the trial on which its presentation -- the stimulus from the `Show` that put it up to the `Hide` that took it down, an `Update` belonging to the presentation it changed -- was no longer on the screen, after a `Hide`; **null when it was on through the trial's last frame** (a `Hide` on the transition that ends the trial included). Half-open, as a duration is a subtraction: an entry describes the screen from its `frame` up to, not including, the next entry of the same presentation (an `Update`) or its `off`, whichever is first, or the trial's end. So a gap trial (the fixation point's `off` before the target's `frame`) and an overlap trial (its `off` null, or after) read differently.
- **`changed`** (list of text, or null): for an `Update`, the fields it set, in this order among `at`, `looks`, `disparity`, `eye`, `layer`, `opacity`, `at_left` and `at_right` (an `Update` that moved nothing repeats the position, and this says what it did change); null for a `Show`.
- **`drawn`** (true, false or null): **whether its appearance is something to draw, not whether it reached the screen** -- **false for a `Blank`** (a catch trial's stimulus: a `Show` of nothing, recorded where it was placed); **null when its appearance is a setting with no value** (the reference detection task leaves `target_appearance` to the run); true otherwise. Nothing draws a trial's screen before the display process (build E), and a stimulus whose position could not be resolved has null `x` and `y` beside `drawn: true`.
- **`unresolved`** (text or null): null when everything in the entry resolved; otherwise why not -- that its position, an array's objects or its target **could not be read** (a value that is none of its kind, as `wlx run --set` can bind one), or **`"setting 'set_size' has no value"`** where one names a setting with no value -- and the fields it could not give are null. (A run whose position, set size, ring radius, phase or target index names a setting with no value is refused before it starts since 2026-10-30, XC-415, so no run of today's writes the second.) **A line is never lost to a position**: a trial that ran and paid has its line.
- **`x`, `y`** (degrees): the cyclopean per-axis position, `(atan(X/D), atan(Y/D))`; a position the task wrote as `Polar(e, θ)` converted exactly, `x = atan(tan e·cos θ)` and `y = atan(tan e·sin θ)`, as REC-25 writes a setting's polar value. **In direct view it is exactly where the screen draws the stimulus** (both eyes see one screen, the vergence offset is 0 and a disparity is refused there). **Through the stereoscope** no image is drawn at it: the left eye's image is drawn at `x − d/2 + v` and the right's at `x + d/2 − v`, `d` its disparity (in `params` or the task file) and `v = atan(E/D)` the vergence offset, `E` and `D` being `config.json`'s `setup.half_ipd_cm` and `setup.viewing_distance_cm` (engine spec §5.4).
- **`eccentricity`** (degrees of visual angle): its true angle from straight ahead, **`atan(√(tan²x + tan²y))`**.
- **`direction`** (degrees, or null): its polar angle, counter-clockwise from rightward (engine spec §5.1: 0° right, +y up), **`atan2(tan y, tan x)`**, written **from 0° to 360°**: the angle mod 360, then 0 where that gives 360.0 (a tiny negative angle, −1e-15 say, is 360.0 mod 360 in float64), as your spec's amendment 1 of 2026-10-30 normalizes it, so the two repos agree to the sample -- straight down is 270, never −90, and leftward 180. **Null at eccentricity 0**, where the position is the origin and has no direction, decided exactly (the eccentricity written is 0), with no tolerance. The PI, 2026-10-30, asked "Today a task that writes 270 degrees sees 270 on the console but -90 in the record": **"0 to 360 everywhere"** ("As tasks write it, e.g. 270. One form in the task, the console and the record"), **"0 to 360 in both repos"** (your database and NWB files too), and **"Empty at center"** ("The record writes no direction at eccentricity 0, and the console shows only '0°'. Matches wl-preproc.") Until then this ask said (−180°, 180°], pending him.
- **How they are computed**: by `geometry.shown_polar` -- `geometry.polar_of_deg`, then the direction normalized as above by `geometry.shown_direction` -- `polar_of_deg` taking `atan2(√(u_x² + u_y²), u_z)` and `atan2(u_y, u_x)` of the direction `u = (sin x cos y, cos x sin y, cos x cos y)`, which is `(tan x, tan y, 1)` scaled by `cos x cos y`: the two formulas above, for every position a screen shows (|x|, |y| < 90°), equal to rounding (about 10⁻¹⁴°). **Always from `x` and `y`**, never copied from the task: a stimulus written `Polar(10, 135)` reads `eccentricity` 10.0 and `direction` 135.0 only to rounding. Where a setting holds the whole position, its value is in `params` as REC-25 writes it: as written, its direction from 0° to 360° and null at eccentricity 0 (REC-25's revision of 2026-10-30). **A setting that holds a number is in `params` as the number it holds**, even where the task places a direction with it (`Polar(8, P("dir"))`, `dir` = -90 gives `params` -90 beside this entry's 270); the rig warns the task's author at load to write such a setting from 0 to 360 (`direction-outside-0-360`; the PI, 2026-10-30, "Warn at load").

**An array's entry adds two**:
- **`objects`**: a list, entry `i` its object `i` -- the object the screen calls `<name>.<i>` and its window `<of>.<i>` -- each `{eccentricity, direction, x, y}` as above (one an appearance setting holds included, when the run sets it); the array's own fields are its center. The objects sit on a true circle of its radius about its center (STE-28), so each is `radius` from the center in true visual angle, not in `(x, y)`. Null when they cannot be placed (`unresolved` says why).
- **`target`** (integer or null): the index in `objects` of the object the array declares its target (`Array.target`, 0 unless set; every array has one); null when it cannot be read.

**A stimulus drawn by per-eye positions** (on the stereoscope only; no reference task has one) has null `eccentricity`, `direction`, `x` and `y`, since nothing is drawn at a cyclopean position, and adds **`left`** and **`right`**: each eye's own position as drawn (engine spec §5.4: that eye's own direction, **after the vergence offset**), each `{eccentricity, direction, x, y}` in that eye's own frame. **A per-eye array** keeps `target` at the top level of its entry, one index for both eyes, and has its `objects` inside `left` and `right`, each eye's ring about that eye's position, none at the top level. **They include the vergence offset** (+`v` on the left eye, −`v` on the right, `v` as above), so they are not comparable with a cyclopean entry until it is taken off. An eye given no position (which the load check refuses) is null.

**The position is cyclopean**: a disparity is not applied to `x` and `y`. A trial that showed nothing has an empty list; a trial that faulted writes no line, as today. The six required fields are unchanged.

## The ask

**Read `stimuli` into the published dataset**, so an analysis takes each stimulus's eccentricity and polar angle from its trial's line instead of computing `√(x² + y²)`, and can tell when each was on the screen. Yours to decide: how a list per trial is published (the trials table holds one value per trial per column; a JSON column, a column per stimulus name's first entry, or a table of its own keyed by trial and frame); and whether your eye events' endpoints, which your saccade spec gives the same two formulas (the section above, "Widened the same day"), should take the same names, `eccentricity` and `direction`, so a saccade's landing and the target it went to are read by one name. Both readers tolerate the field today (a trial line's extra fields are ignored), so nothing breaks before this is done.

## What is deliberately not asked for

No new escape, code or marker: positions travel in the session folder, never the stream (your `contracts/events.py`: "parameter VALUES do not, since they always travel with the session directory"). No change to the six required fields or to `params`. Not the screen log (engine spec §8.5, build F), which will carry every change's frame and full resolved description: this is only where each stimulus was, and when.

# OPEN — a setting's value that is an appearance (new, 2026-10-28)

Opened 2026-10-28, **before any such value is written**: found by the review of wl-xcon's XC-399 branch, and older than it.
Read against wl-preproc's `origin/main` at `bbdfa0e` (2026-10-20), with `git show`: `wl_preproc/events/rigtrials.py` (a
line's `params` must be an object; its values are not read one by one), `wl_preproc/nwb/conditions.py` (`trial_columns`,
`block_conditions`, `_summarise`), `wl_preproc/nwb/intervals.py` (`_setting_columns`), `wl_preproc/events/rigrecords.py`
(`read_rig_records`: a `parameter_changes.jsonl` row's `was` and `now` kept as JSON text with sorted keys, `_json`, into
`core.ParameterChange`'s `mediumtext` columns) and `wl_preproc/nwb/rig_record.py` (`_add_changes`: the NWB file's
`processing/rig_record/parameter_changes` table, `was` and `now` as that JSON text).

## What changed on our side

**A task's setting may offer appearances as its choices**, which is how "circles among squares" becomes a value applied
between trials rather than a new task: the reference task `fixation_detection`'s `target_appearance` offers a disc and a
square, and `visual_search`'s `target_appearance` and `distractor_appearance` offer discs and squares in its red and
green. A setting may equally hold a piece of one -- a color, a contrast, or a `Look`'s shape, fill, edge or outline --
when an appearance names it by `P`. **Until now a run with one chosen faulted writing its start row** (the value is not
JSON), before its first strobe, so no record holds one. **Such a value is now recorded, wherever a setting's value is
written** -- each `trials.jsonl` line's `params`, a `runs.jsonl` start row's `layers` and `resolved`, a
`parameter_changes.jsonl` row's `was` and `now` -- **as an object: the declaration's class by name and every one of its
fields**, `{"class": ..., "fields": {...}}`, nested declarations written the same way. It is the form wl-xcon's task
hash reads a declaration in (`declarations.canonical`, the form of a start row's `plan_form`) with one difference:
**every field is written, those at their defaults included**, where the hash leaves a default out, so a reader never
needs the defaults of the wl-xcon that wrote the line. **A setting the appearance refers to stays a reference by its
name**, `{"class": "P", "fields": {"name": ...}}`. Its value is found where that setting's value is: in a trial line,
the same line's `params` entry of that name; in a start row, the same row's `resolved` entry (`layers` holds only the
values each layer gave, so the name may be in another layer than the appearance); and for a `parameter_changes.jsonl`
row, which holds only the setting it changed, the `params` of each trial line the change applies to, from the first
trial after the row's code in the recording on, since every change made between two trials applies at once to the
trial after them. The reference task's disc, as a trial line's `params` holds it (keys sorted, as every line is
written):

```json
"target_appearance": {"class": "Disc", "fields": {"color": {"class": "Gray", "fields": {"cd_m2": {"class": "P", "fields": {"name": "target_luminance"}}}}, "contrast": null, "size": 1.0}},
"target_luminance": 40.0
```

Its square is the same with `"class": "Square"`. A class is named as wl-xcon's vocabulary names it (`Disc`, `Gray`,
`DKL`, `Weber`, `Look`, `Flat`), an enum as `{"enum": ..., "value": ...}`, and a tuple as a list. **A choice's index is
deliberately not written**, alone or beside it: a number there would become a number column and be summarized by its
least and greatest, which says nothing about a disc or a square. A number, a word, an (x, y) pair and a polar position
are written as before (the polar position as in the C2b section above). This applies wherever a setting's value is
recorded, today and in any row added later.

## The ask

**Say whether this is the form you want to publish.** Nothing on your side has to change for it to be read: `rigtrials`
takes any `params` object, and `conditions.py` writes a setting that is not a number as JSON text with sorted keys --
in the trials table's `setting_target_appearance` where it varies across a session's trials, among a condition's
constant `settings` or its varying values' distinct list otherwise -- so the disc above is published as the text of its
object; `rigrecords.py` keeps a change row's `was` and `now` as the same JSON text, and `rig_record.py` publishes it in
the `parameter_changes` table, so a change of appearance there names its luminance by reference, its value in the trials
table when the luminance varies, or in the conditions table's constant `settings` when it does not. If you would rather publish an appearance otherwise (its class alone in a column of its own, say), it is yours to
decide; the record keeps every field either way.

## What is deliberately not asked for

No new escape, code or marker: parameter values travel in the session folder, never the stream (your own rule,
`contracts/events.py`: "parameter VALUES do not"). No change to the six required trial fields.

---

# OPEN — engine build C3: what varied in each trial and block, and the change log grown (new, 2026-10-30)

Opened 2026-10-30 by engine build C3 ([its spec](superpowers/specs/2026-10-30-engine-c3-design.md), approved by the
PI that day, [§10](superpowers/specs/2026-10-30-engine-c3-design.md#10-the-record-and-wl-preproc);
[its plan](superpowers/plans/2026-10-30-engine-c3.md), Task 3), backlog XC-383 (its C3 part) and XC-441, **before any
of these fields is written**. The build's first task writes this section, and it is sent before the build merges.
It also answers your own later ask 2 of 2026-10-18 for build C3: "the file name and row shape of the grown change
log" (your `docs/pending-wl-xcon-amendments.md:85`). Read against wl-preproc's `main` at `4bd10f1` (2026-10-30), with
`git show`: `wl_preproc/events/rigtrials.py`, `events/rigruns.py`, `events/rigrecords.py`, `events/rigtiming.py`,
`schema/core.py`, `schema/events.py`, `schema/main_sequence.py`, `nwb/conditions.py`, `nwb/intervals.py`,
`nwb/gather.py`, `nwb/rig_record.py`, `contracts/protocol.py` and `listing/entry.py`. Every line number below is at
that commit. **This section amends the C2a section above**, because clears and the two switches are written to the
change log too, **and widens the C2b section's `overridden`**. Neither section has reached your `main` (your
handover names neither at `4bd10f1`; our XC-365 and XC-404), so all three go to you together. **One thing here
differs from the spec**: a draw is recorded with every field, its defaults included, not in the form the task's
content hash reads (its §10, "in the hash's form"), so a reader never needs the defaults of the wl-xcon that wrote
it. The hash and `plan_form` keep their form.

## What changes on our side

**Values drawn at random each trial**
([§2](superpowers/specs/2026-10-30-engine-c3-design.md#2-drawn-values-in-a-task),
[§3](superpowers/specs/2026-10-30-engine-c3-design.md#3-the-non-aging-wait)). A task may draw a setting each trial
from one of these distributions:
- a uniform range, `Uniform`;
- a weighted set, `Weighted`;
- a normal cut to a range, `TruncatedNormal`, cut to the setting's declared range unless it declares its own;
- a prepared list, `Listed`, played in shuffled passes unless it says "in order";
- a non-aging wait, `NonAging(minimum, mean, maximum)`: the minimum, plus a wait whose chance of ending is the same at
  every moment. A wait drawn past the maximum is drawn again, so every wait falls between the shortest and the
  longest.

The task declares a default (`Task.draws`), which a block type may replace (`Block.draws`), and a condition may draw a
setting from a range of its own. **Each drawn setting declares what a repeat of its trial takes, a drummed repeat
included: the same value (`same`) or a fresh one (`fresh`).** Each draw comes from a generator keyed by the run's
seed, the trial and the setting, kept apart from the scheduler's. So a run replays from its start row's `seed` and the
change log. `wlx run` given no seed now draws one and records it; until now it used 1. A drawn value is in the trial
line's `params`, as every value is, so **today it reads exactly like a value its condition set** (the table below).
A non-aging wait's declared `mean` is the mean of the constant-hazard wait before redrawing, so the waits' realized
average is lower than the declared `mean`. These numbers describe the declared distribution, not the rig: durations are
not yet converted to frames, and the realized interval before the stimulus is not yet recorded.

**Conditions made from factors**
([§4](superpowers/specs/2026-10-30-engine-c3-design.md#4-conditions-from-factors)). A block may declare
`Factorial(factors, exclude, target)`. At load it expands into ordinary conditions, each named from its levels in the
factors' declared order, for example `"target_contrast=0.1, side=left"`. That name is the trial line's `condition`, as
any condition's name is. A level may be a number, a choice, a position, or a range of its own. **A condition's name
longer than 200 characters is warned at load** (`long-condition-name`): past 200 a person cannot clear it from the
console, and past 255 your main-sequence table gives it no group (the table below).

**Designed orders** ([§5](superpowers/specs/2026-10-30-engine-c3-design.md#5-designed-orders)). A block may play one
of two designed orders:
- **sequence-balanced**, `SequenceBalanced(depth, cycles)`: a de Bruijn sequence of its conditions played `cycles`
  times, drawn from the run's seed, and drawn again each time the block opens. **Each cycle is the linear de Bruijn
  sequence** (the PI, 2026-10-31): with `n` conditions, `n` to the power `depth` trials plus `depth - 1` (17 for 4
  conditions at depth 2, 66 at depth 3), so each pair of conditions in a row, a condition after itself included (at
  depth 3, each triple), occurs exactly once in every cycle. **The first `depth - 1` trials of each cycle are a
  lead-in** that only precedes what follows: each such trial's `planned` says so (`lead_in`, below), so an analysis
  can drop it. The block ends when its sequence is played out or its number of trials is run, whichever comes first,
  and owes nothing then.
- **priming**, on one setting the block names (its `feature`): either a set chance that the next trial repeats the
  value of the last trial whose stimulus appeared, or runs of one value whose lengths are drawn, each followed by a
  switch to another value. A run's length counts only the trials whose stimulus appeared (`shown`). A priming block
  ends on its number of trials or its time limit, and its conditions owe no number of trials.

By default a trial that breaks is not played again, and the sequence goes on. In a sequence-balanced block the lost
place is recorded as a shortfall (below). A priming block loses no place, since a break before the stimulus is not a
trial of its run and a break after it is a shown one, so it writes no shortfall. A block may choose "again at once"
instead: the broken trial comes straight back with the same planned place, and past the task's repeat limit it is
moved past as any repeat is, a shortfall `because` `cap` or `rig` as the C2a section describes.

**Live edits and eased trials** ([§6](superpowers/specs/2026-10-30-engine-c3-design.md#6-live-edits),
[§7](superpowers/specs/2026-10-30-engine-c3-design.md#7-eased-trials-and-a-blocks-rule)). Each of these acts takes
effect from the next trial:
- A person's value now replaces a draw too: the task's, a block's, or a condition's own range.
- A *hand back* button gives a setting a person holds back to what gives it in the open block: its conditions, its
  draw, or the run's value.
- A person may change the numbers of the draw the open block uses, its own or the task's, for the rest of the run
  wherever that draw applies: a uniform's ends; a truncated normal's mean, spread and cut; a wait's shortest, average
  and longest. The trials stay drawn. A condition's own range, a weighted set, a prepared list, a direction setting's
  range and the draw of a setting the task declares not live are not changed live in C3.
- A *revert* goes back to an earlier moment of the run, a change in it or the run's start: the values a person held
  then, and the ranges in force then. A setting held now and not then is handed back. It never touches a reward size,
  the out-of-cage limit, a count or a training aid.

A trial that a live change made easier is an **eased** trial. Whether a change eased it is read from each setting's
declared meaning. An eased trial is left out of moving up: of the answers its block's criterion judges (the criterion
that ends a block, or a training stage's pass rule) and, in a training progression, of its stage's number of trials
and its targets. Otherwise it counts as any trial does: toward moving back (a plan's fall-back rule), and, outside a
training progression, toward its block's own number of trials and its condition's target, so such a block can end on
eased trials. And a sequence-balanced stage below a training progression's top moves up when its sequence is played
out, eased trials or not (the PI, 2026-10-31, "Only warn at load"; the load warns of such a stage,
`sequence-stage-moves-up`). *Corrected 2026-11-06: the ask as sent on 2026-11-06 said an eased trial does not count
toward a block's end rule, and that a stage is never ended on eased trials; neither is so, as built or by the spec's
[§7](superpowers/specs/2026-10-30-engine-c3-design.md#7-eased-trials-and-a-blocks-rule).*

**Each `trials.jsonl` line gains four fields**, beside the six you require and those the sections above add:
- **`drawn`** (an object): each setting drawn for this trial, and where its range came from:
  - `"task"` or `"block"`, while that draw is as declared;
  - `"condition"`, for a condition's own range;
  - the integer `change` id of the live act that put the range in force (a `range` row, or a `revert` that restored
    a changed range; the change log is below).

  It is `{}` when nothing was drawn. A setting that a person held for the trial was not drawn and is not listed. **On
  a repeat, drummed or not** (the trial it repeats is its `repeat_of`), a `same` setting takes the value of the trial
  it repeats and is listed with that trial's source, even after the range has changed live; a `fresh` setting is
  drawn again and listed with the source in force. A `same` setting that the repeated trial did not draw, because a
  person held it, is drawn again.
- **`live`** (a sorted list of text): the settings a person held at a value for this trial, over its conditions, its
  draw or the run's value. It is empty otherwise. **`overridden` stays the subset of them that a condition gave**, and
  since C3 that includes a condition's own range. So C2b's meaning is unchanged for a value a condition sets. A live
  range is not in `live`: its trials stay drawn, and `drawn` names the range's change id.
- **`eased`** (a sorted list of text): the settings whose live change kept the trial out of moving up. It is empty
  otherwise.
  - **A trial whose `eased` is not empty was left out of moving up**: of the answers its block's criterion judged
    (a block's own criterion, or a training stage's rule, which decide `block_ends`' `ended` `rule` and its
    `passed_at`, in the C2b section), and, in a training progression, of its stage's number of trials and its
    targets. Otherwise it was counted as any trial: its fall-back rule (`fall_back`) counted it; outside a training
    progression its block's own number of trials and its condition's target counted it, so a block can end `rule` on
    eased trials there; and the end row's `conditions` count it toward its condition. A sequence-balanced stage below
    a training progression's top ends `rule` when its sequence is played out, eased trials or not (the PI,
    2026-10-31, "Only warn at load"). *Corrected 2026-11-06: the ask as sent on 2026-11-06 said such a trial was left
    out whenever its block's end rule was judged.*
  - A clear-cut setting keeps the trial out when a person's value set it easier than the trial would otherwise have
    had it. "Otherwise" means its condition's value, the run's value or, for a drawn setting, the value the seed draws
    for that trial from the range as written (on a repeat, a `same` setting's is the value of the trial it repeats, a
    `fresh` one's drawn on the repeat's own number). A setting whose values are choices, or are appearances, is read by what
    its meaning says changing it does.
  - **A range changed live is judged as a whole** (the PI, 2026-10-31): every trial drawn from it is kept out while
    it reaches any value easier than the range the task writes allows (for a uniform, either end moved the easier
    way) or which way it moved cannot be read, mixed changes among them, and, for an expected setting, while it
    differs from the range written at all, until it is put back, by its written numbers sent again or by a revert.
    Its change row says which way it went (`meaning`'s `went`, below).
  - An expected setting keeps the trial out when a live change held it at any value other than that one, either way.
  - Where which way a change went cannot be read, a live change keeps the trial out: an animal is never moved up on
    doubt. It cannot be read only for a value read against the trial's background (a luminance, say), against another
    setting that holds no number, or against no value at all.
  - A setting declared not a difficulty setting never keeps a trial out.
- **`planned`** (an object, or null): in a designed block, the trial's planned place.
  - In a sequence-balanced block: `{"cycle": c, "position": p, "lead_in": l}`, `cycle` and `position` each counted
    from 0. `lead_in` is true on the first `depth - 1` trials of each cycle, which only precede what follows (one
    trial at pairs, two at triples), and false on the rest, whose pairs (or triples) each occur once a cycle.
  - In a priming block: `{"run": r, "switch": s, "value": v}`. `run` counts the block's runs of one feature value
    from 0. `switch` says whether this trial is the first of its run. `value` is the value planned, written as a
    setting's value is.
  - Null in any other block.

  A trial played again at once has the same `planned` as the trial that broke. Read with C2a's `previous`, `shown`,
  `repeat_of` and `at_once`, it lets an analysis set a block's planned sequence against its realized one.

**Each `runs.jsonl` start row gains three fields:**
- **`draws`**: the task's draws as declared, `{setting: draw}`, or null when the task draws nothing. **Each draw is
  written with every field, its defaults included**, as a setting's value that is an appearance is (the section
  above): `{"class": "Uniform", "fields": {"high": 0.8, "low": 0.2, "repeat": "fresh"}}`. A truncated normal is
  written with its cut, the setting's declared range where the task gives none. A range of directions is written
  from 0° to 360° (below). This is not `plan_form`'s form, which leaves out the fields at their defaults: `plan_form`
  stays the declared plan as the C2b section says, so a block's draws, a condition's own ranges and a factorial are in
  it in that form, unexpanded. Each drawn setting's `same` or `fresh` is in one or the other.
- **`generated`**: for each block type whose factorial expanded, an entry `{block, conditions, excluded}`. Its
  `conditions` lists every condition generated, each as `{name, values, target}`, a level that is a range of its own
  written in `values` as `draws` writes a draw. `excluded` lists the exclusions applied, each `{factor: level}`. It
  is `[]` when no factorial expanded, as in a plain run. The record then names every generated condition without the
  task file. *Added 2026-11-06:* a generated condition's name keeps the task's own terms for a level of a direction
  setting, a number or a range of its own (`target_dir=-90.0`, `target_dir=uniform from -45.0 to 45.0`), never
  turned to 0° to 360°, since a condition's name is the task's words, as a given value is written as given.
- **`directions`**: the names of the settings that place a position's direction (a `Polar`'s), sorted, `[]` when none.
  Each is an angle, written from 0° to 360°, so take circular statistics of it: a draw declared -45° to 45° sits near
  0° and near 360°, and a plain mean of it reads 180°.

**Each `block_ends` entry on the end row gains three fields** (XC-344):
- **`varied`**: an object naming each setting that varied in the block, each with a list of the ways it varied:
  - `{"by": "condition"}`: its conditions give it different values, or ranges of their own;
  - `{"by": "draw", "from": f, "distribution": d}`: it was drawn. One entry for each draw the block's trials were
    drawn from (each condition's own range a draw of its own): `from` takes the values a trial line's `drawn` takes,
    and `d` is that draw, written with every field as the start row's `draws` writes it;
  - `{"by": "person"}`: a person held it on some of the block's trials.

  It is read from what the block declared and did, never from the values its trials happened to get. A block that ran
  no trial has `{}`.
- **`planned`**: a designed block's planned sequence, or null for any other block. For a sequence-balanced block it
  lists the conditions in planned order, played or not: a place that no trial line's `planned` names was never played.
  For a priming block it lists each planned run as `{value, length}`, as far as the block played.
- **`counts`**: for each condition that ran a trial in the block, `{"trials": n, "overridden": k, "eased": e}`: its
  trial lines in the block, those on which a person's value overrode something its condition set (`overridden` not
  empty), and those kept out of moving up (`eased` not empty). A condition's trials still count toward it whatever a
  person did (the C2b section), so a factorial cell can be met by trials that never showed its level; these say how
  many. `{}` for a block that ran no trial.

**The end row's `shortfalls` gain `because` `"designed"`**: a planned trial in a sequence-balanced block that broke
and was not played again. Each such trial gets one entry: `trials` 1, its planned condition, `after_trial` the trial
that broke, and `by` null. It is never flagged as possible avoidance. That trial's `planned` names the place that was
lost. A priming block writes none (above). **A sequence-balanced block cut short** by its number of trials or a time
limit owes nothing, so the places it never reached are in its `planned` and in no shortfall.

**The change log** ([§8](superpowers/specs/2026-10-30-engine-c3-design.md#8-the-change-log-and-revert);
[XC-288 §3.4](superpowers/specs/2026-10-10-xc288-training-records-design.md#34-one-change-log)).
`parameter_changes.jsonl` grows into one log of every change to what the animal experiences. It keeps its name and its
rows' present fields: `name`, `was`, `now`, `by`, `run`, `event_code`, and `sequence` on a row whose act strobed
`PARAM_CHANGED`. Each row gains these fields:
- `kind`;
- `change`: an integer id, never 0, unique in the session, shared by the rows of one act (a revert's, for example);
- `at` and `at_local`: the instant it applied, on the session's anchored clock, written as a control row writes its
  instant;
- `trial_number`: the first trial it applies to, numbered as that trial's line and its `TRIAL_NUMBER` escape number
  it. That trial may never run, if the session ends first;
- `meaning`: the setting's declared meaning, an object of six keys, or null on a row that names no task setting (a
  welfare ceiling's, such as a reward size, and every `clear`, `drum` and `training` row):
  - `kind`: `"clear-cut"`, `"expected"` or `"not a difficulty setting"`;
  - `role`: `"criterion"`, `"stimulus"` or `"neither"`;
  - `raising`: what raising the value does to the task, `"easier"` or `"harder"`, or null for a setting that is not
    a difficulty setting;
  - `relative_to`: what `raising` is read against: null (the value itself), a number, another setting's name, or
    `"background"` (the trial's background), raising then meaning moving the value away from it;
  - `went`: the way this change went by that meaning, `"easier"` or `"harder"` (for an expected setting, the
    expected way, not a fact), or null where that cannot be read or the setting is not a difficulty setting. **On a
    `range` row, and a `revert` row that puts a range back**, it is the new range judged as a whole against the
    range the task writes (the PI, 2026-10-31): `"easier"` where it reaches any value easier than the written range
    allows (for a uniform, either end moved the easier way; a normal's spread changed counts so, its values moving
    both ways), `"harder"` where it moved only the harder way, null where it is the written range again or which way
    cannot be read;
  - `step`: `now` minus `was`, in the setting's unit, or null where either is not a number;
- `offered`: an empty list until a later build;
- `odds`: null until build D.

**Where a person's value, or a revert's, lands on a setting drawn or given by its conditions at that moment** (by the
open block's draw or the task's, or by its conditions, a value or a range of their own, no person holding it), **its
row writes `was` null, and `meaning`'s `went` and `step` null**: no trial held one value before it, and what the
animal saw is in each trial line's `params`.

C3 writes these kinds:

| `kind` | One row for each | `name`; `was` and `now` | Its own fields | Strobes `PARAM_CHANGED` (so carries `sequence` and that code as `event_code`) |
|---|---|---|---|---|
| `set` | person's value applied | the setting; its value before and after | none | yes |
| `hand_back` | setting handed back | the setting; the person's value, then the run's value where `to` is `"run"`, else null | `to`: what takes the setting back in the open block, `"conditions"`, `"draw"` or `"run"` | yes |
| `range` | change to a draw's numbers | the setting; the draw before and after, with every field, as the start row's `draws` writes it | `from`: `"task"` or `"block"`, whose draw it changed; `block`: that block type's name where it is a block's own draw, else null | yes |
| `revert` | setting a revert restores | the setting; what it held before, then what it holds again: a value, null for a setting handed back, or a draw as `range` writes it | `moment`: the change id of the moment it goes back to, 0 for the run's start; `from` and `block`, as `range` writes them, where it restores a range | yes, once for each row |
| `clear` | person's clearing from a condition's count | `"owed"`; what the condition owed before and after | the control row's `condition`, `block`, `rest` and `cleared` | no |
| `drum` | drumming switch | `"drumming"`; what drumming read before and after | the control row's `scope` and `block` | no |
| `training` | training switch | the training setting, `"clear"` or `"first_answers"`; off or on, before and after | the control row's `setting` | no |

**Every row names something in `name`, the three kinds also written to `controls.jsonl` included**, because your
reader leaves out a row that does not (the table below). **A row written before C3 has no `kind`. Read it as a
`set`**, the only kind there was. Each row that strobed `PARAM_CHANGED` strobed it once, so the n-th row carrying that
number still matches the n-th such code. A revert never names a bounded setting (a reward size or the out-of-cage
limit). `at` is the rig's bookkeeping, not a time on the recording's clock. It has no stated accuracy until a `tools/`
script has measured the rig's clock.

**Clears and the two switches are written to the change log too** (XC-363), amending the C2a section above. Today
your reader carries every `controls.jsonl` row, and it would leave the change log's rows of these kinds untimed (the
table below). So **C3 writes them in both files**: the control rows exactly as C2a writes them, and the change-log
rows beside them. We write both until you say you read and time the change-log rows. We will tell you before we stop
writing the control rows (our XC-442). `next_block` and `back_block` (C2b) stay control rows only.

**Directions** (the PI, 2026-10-30: "0 to 360 in both repos", "Empty at center"; and the same day, "Warn at load": a
setting's number is shown and recorded as the number it holds). Every direction the rig produces runs from 0° up to
360°, counter-clockwise from rightward, and is null at eccentricity 0: the angle in degrees mod 360, and 0 where that
gives 360.0. In C3 that covers:
- **a drawn value of a direction setting** (a number a task's position reads as its direction), in the trial line's
  `params`: a task declares the draw in its own terms, `Uniform(-45, 45)` say, and a value drawn as −30 is written
  330;
- **a range of directions**, wherever a draw is written, end by end, so its lowest may be above its highest:
  `{"class": "Uniform", "fields": {"high": 45.0, "low": 315.0, "repeat": "fresh"}}` runs from 315° up through 0° to
  45°, crossing rightward. A task still declares its lowest at most its highest, spanning at most 360°.
  In a direction draw, equal ends mean the whole turn (a span of 360 is written `low` equal to `high`), and a draw
  from one direction is refused at load: write the value.

**A value a person or the task gives a direction setting is written as given everywhere, change rows included**, as
the XC-399 section above says: a person's −90 is −90 in `params` and in its change row's `was` and `now`. So are a
condition's value and a run's starting value in `params`, a generated condition's `values` and a priming `planned`'s
`value`. Only a value the rig draws is normalized when written. The rig warns the task's author at load to write a
direction setting from 0 to 360 (`direction-outside-0-360`), but not for a setting it draws in every block of every
run, with no choices and no start outside 0 to 360, whose every value in `params` is then drawn. A whole position (a
`Polar`) is written as the C2b section says, its direction from 0° to 360° wherever it is written. On 2026-10-30 you
adopted the same rule for every angle you store (your true-angle saccades spec,
`docs/superpowers/specs/2026-10-30-true-angle-saccades-design.md`, amendment 1, at `dc3ef56` on your branch
`proof/true-angle`). Your `main` still writes a saccade's direction in (−180°, 180°] (`eye/detect/measure.py:44-53`).

## What your `main` does with each today

| What | Today | Where |
|---|---|---|
| A trial line's `drawn`, `live`, `eased`, `planned` | **Ignored.** A line must carry the six fields, and only those six are kept | `events/rigtrials.py:37`, `:71`, `:90-91` |
| A drawn value in `params` | **Read like a value the condition set.** It gets a trials-table column wherever it varies across the session, and appears in its condition's `varying` summary beside a person's values, with nothing to tell them apart | `nwb/conditions.py:98-106`, `:126-136`; `nwb/intervals.py:84-92` |
| A person's value on every trial of a condition | **Misread** as the condition's own constant setting | `nwb/conditions.py:102-103` |
| A drawn position (an object, not a number) | Summarized by at most 20 of its distinct values, with no range | `nwb/conditions.py:20`, `:62-70` |
| A generated condition's name | Kept as text and grouped by. A name longer than 255 characters gets no main-sequence group | `events/rigtrials.py:91`; `nwb/conditions.py:83`; `schema/main_sequence.py:34`, `:98`, `:228` |
| A start row's `draws`, `generated`, `directions` | **Ignored.** A start row is read only for `task`, `calibration`, `at` and `run_in_session` | `events/rigruns.py:119-124` |
| A `block_ends` entry's `varied`, `planned`, `counts`; a shortfall's `because` `"designed"` | **Ignored.** An end row is read only for `stopped_because`, `stop_kind` and `at` | `events/rigruns.py:125-128` |
| Change rows of kind `set`, `hand_back`, `range`, `revert` | Kept: each row's setting, its `was` and `now` as JSON text, and its whole line. Each is timed by its place in the count of `PARAM_CHANGED` codes | `events/rigrecords.py:166-171`; `events/rigtiming.py:140-164`, `:171`; `schema/core.py:162-189` |
| A change row's `kind`, `change`, `at`, `trial_number`, `meaning`, `offered`, `odds`, and a kind's own `to`, `from`, `block`, `moment` | Kept only in the database's copy of the line (`row`). The NWB file publishes only the setting, `was`, `now`, `sequence`, run, the kind of actor and the session time. So **a hand-back, a range change and each row of a revert are misread as changes of value**: a range's `was` and `now` read as if the setting's value had become a distribution, and a revert reads as unrelated changes | `schema/core.py:188`; `nwb/gather.py:117-120`; `nwb/rig_record.py:84-101` |
| The count wl.works is sent as "live parameter changes" | Counts every row, including hand-backs, range changes, revert rows, clears and switches | `contracts/protocol.py:530-540`; `listing/entry.py:274-275` |
| A change row without a non-empty `name` | **Refused**: reported as "not a change naming its setting" and left out. At most 20 problems are kept per session | `events/rigrecords.py:153-155`, `:166`; `schema/core.py:86-87`; `schema/events.py:296` |
| `clear`, `drum`, `training` rows in the change log | Kept, because they are named, but **untimed**. A change row is timed only by its code, these strobe nothing, and the rig's clock fit times control rows only. As control rows today, they are kept, timed through that fit, and published in the NWB `controls` table | `events/rigtiming.py:171`, `:173-186`; `events/rigrecords.py:173-179`; `nwb/rig_record.py:104-125` |
| A direction in [0°, 360°), null at eccentricity 0 | Nothing on `main` reads a direction from the rig's record. A position is JSON text. A null where a number column holds numbers becomes NaN, the same as an absent value | `nwb/conditions.py:130-136` |

## The ask

1. **Read the trial line's `drawn`, `live`, `eased` and `planned` into the published dataset, beside `overridden`**
   (XC-404). With them an analysis can:
   - tell a condition's design from a drawn nuisance and from a person's override;
   - leave eased trials out of a measure of learning, as the rig leaves them out of moving up;
   - set a designed block's planned sequence against its realized one.

   Today your reader keeps six trial fields (`events/rigtrials.py:37`) and summarizes every varying setting per
   condition (`nwb/conditions.py:98-106`), so drawn, condition-set and overridden settings read alike. You accepted
   the overridden flag on 2026-10-11 (your `HANDOVER-wl-expcontroller.md:287`) and have not built it. How to publish
   these fields is yours to decide. In particular, decide whether a condition's `settings` and `varying` should leave
   out, or mark, the values a person set (`live`) and the values drawn (`drawn`), which today read as the condition's
   own.
2. **Read the start row's `draws`, `generated` and `directions`, each `block_ends` entry's `varied`, `planned` and
   `counts`, and the
   `"designed"` shortfall**, beside the C2a and C2b fields (XC-365, XC-404). Whether the NWB `blocks` table should
   carry `varied` is yours to decide, as is whether it carries a block's end reason.
3. **Read the change log by its `kind`, and publish `kind` and `change` beside the setting in the NWB
   `parameter_changes` table**, with a kind's own `to`, `from`, `block` and `moment`. Then a hand-back, a range change
   and a revert are not read as changes of value, and a revert's rows read as one act. Say, too, whether wl.works'
   count of "live parameter changes" should count only the `set` rows.
4. **Time a change row that strobed nothing as you time such a control**: through the rig's clock fit, by its `at`.
   `events/rigtiming.py:173-186` does this for control rows only. Until it does so for change rows too, the clears'
   and switches' rows have no session time in the change log, which is why we write them in both files. Tell us when
   we may stop writing the control rows.

Your readers tolerate everything here today except a change row without a `name`, which we will not write. A trial
line's extra fields are ignored, a start or end row is read with `.get`, and a change row is kept whole.

## What is deliberately not asked for

No new escape, code or marker. A drawn value, a range, a hand-back and a revert travel in the session folder. The four
kinds that change a setting strobe `PARAM_CHANGED`, as a person's value does today; clears and switches strobe
nothing, as now. No change to the six required trial fields. No condition numbers: `CONDITION` stays unsent until the
condition registry (engine build C5). And none of these yet:
- reasons for changes (C4, `reasons.jsonl`);
- a preset applied, and a task revised (C5);
- interludes (C6);
- condition edits at the rig (the build right after C3);
- the timed event log (C7);
- a random pick's odds (D).

No timing claim: the change rows' `at` is wall-clock bookkeeping, and a non-aging wait's declared numbers describe a
distribution, not the rig.

---

# ANSWERED 2026-11-07 and 2026-11-14 — the pop-out search: each trial's stage, staircase, pairing and set size, and two change kinds (new, 2026-11-07)

The lab's first real task (`docs/superpowers/specs/2026-11-07-popout-search-design.md`, approved by the PI 2026-11-07) adds
fields to two files we write, told here before any is written, as our convention is. Shapes are JSON.

**Each `trials.jsonl` line gains four keys** (absent on lines written before them; `null` where a trial has none):
- `stage`: the name of the block (stage) the trial ran in, a string (`"Alone"`, `"Fade-in"`, `"Crowd"`), for any plan;
- `staircase`: `{"setting": <name>, "level": <number>}`, the value a block's staircase gave its setting on this trial,
  or `null` when the block has none or a person held the setting (the held value is already in the change log);
- `pairing`: `{"odd": <color name>, "distractors": <color name>}`, the colors this trial drew from the task's pool;
- `set_size`: an integer, the number of items the trial showed, when the task has an array.

**`parameter_changes.jsonl` gains two kinds**, appended after `training` (they strobe nothing, so your clock fit times
them, as for a switch):
- `suggested`: the rig suggests a move; `detail` `{"move": "up" | "back" | "widen", "block": <name>, "bar": {"correct": <int>,
  "of": <int>}, "at_hardest": <bool>}`;
- `declined`: a person holds instead; `detail` `{"suggestion": <the suggested row's id>}`.
A person's confirmation is the existing `next_block` or `back_block` row (who and when, as today), its `detail` gaining
`"suggestion": <id>` when it answers one.

**The run's start row gains `start_block`**: the name of the block the run started at (the trainer picks it), beside
`plan`; absent or `null` means the first.

Yours to accept, rename or refuse before we write them; until your answer we build to these names.

**Added in the build's fix round, 2026-11-07, told before it is written (with the color-set ask below, not yet sent,
XC-491): a `suggested` row may carry `"remakes": <the id of the suggested row it makes again>`.** The PI's rule
("Re-offer the other at once"): when one prompt offers a move up and a widening and the trainer takes one, the other is
offered again at once under a new id -- a move up taken, the widening in the stage moved to (its `block` that stage,
its `bar` the numbers that met it in the stage left); a widening taken, the move up on its own window. Absent on every
other `suggested` row. The old suggestion gets no row of its own: the new row naming it is its answer.

**Added 2026-11-08, told before it is written (with the asks below, not yet sent, XC-491): a run's start row may
carry `"left": {<stage name>: <its staircase's value>, ...}`.** The PI's decision of 2026-11-08 ("Pick up where it
left"): within a run of a training progression, a stage the run returns to resumes its staircase where the run left
it. The map is the stages a run starts having left -- `{}` for a run that starts afresh, the stopped run's for a run
that goes on from one after a crash -- so a second crash keeps them. `null` for a plan of any other order. Each value is
the staircase's own value then, in the setting's unit; a reader rebuilds the rest from the run's lines.

**Answered the same day** (wl-preproc, in its session, with the requester's answer): accepted `suggested`, `declined`, the
`suggestion` id and `start_block` as named. The trial-line keys were simplified at its question: `stage` is dropped (it is
always the line's existing `block`); the pairing and the set size travel in `params` as settings, `odd_color` and
`distractor_color` marked `drawn: "pool"`, and a staircase's setting (`distractor_fraction`, `set_size`) marked
`drawn: "staircase"`, two new source tokens its reader reads today; so no top-level `staircase`, `pairing` or `set_size`
key is written. Its reader of the two change kinds comes after its current minors; until then such a row is published as
written and noted as a kind it does not yet know.

**ANSWERED 2026-11-14 (below) — added 2026-11-07, told before it is written: a color-set light names its set, which
each run's start row defines once.** The pop-out's two looks, `odd_color` and `distractor_color`, are discs whose color is a `ColorSetLight`,
one color of a color set (wl-xtasks' `stimuli/isohue.json`: four named CIE 1931 chromaticities, an apex, a luminance held
in macaque cone luminance, and a sentence naming the numbers' source). Written in the appearance form above (REC-27),
each trial line would carry the whole set twice, 1.6 KB of a 3.9 KB line (measured on a simulated session of the
task, 2026-11-07). So, before any such line is written: **a `ColorSetLight` is written wherever a setting's value is written** (a
trial line's `params`, a start row's `layers` and `resolved`, a change row's `was` and `now`) **in that form, every
field, but its set by name alone**:

```json
"odd_color": {"class": "Disc", "fields": {"color": {"class": "ColorSetLight", "fields": {"color": "blue", "colorset": "isohue", "fraction": 1.0, "luminance": {"class": "P", "fields": {"name": "color_luminance"}}}}, "contrast": null, "size": {"class": "P", "fields": {"name": "disc_size"}}}},
"distractor_color": {"class": "Disc", "fields": {"color": {"class": "ColorSetLight", "fields": {"color": "red", "colorset": "isohue", "fraction": {"class": "P", "fields": {"name": "distractor_fraction"}}, "luminance": {"class": "P", "fields": {"name": "color_luminance"}}}}, "contrast": null, "size": {"class": "P", "fields": {"name": "disc_size"}}}}
```

`colorset` is the set's name, a word where the appearance form would have had the set's object; `color` is the color's
name in it; `fraction` the share of the set's luminance it is drawn at, a number or a setting by reference whose value is
the line's own `params` entry, as for any reference; **`luminance`** (added in the build's fix round, 2026-11-07, before
any of this was sent: every number the task uses is a setting the trainer may change, the PI's "everything should be
adjustable in the console") the set's brightness at full, cd/m² of macaque luminance, a number, a setting by reference
(the pop-out's `color_luminance`, 15 to start), or `null` for the set's own `luminance_cd_m2`. **Each run's start row
gains `color_sets`**, every color set its task declares, by name, each as its file reads plus how this rig drew it on
the run's calibration (the row's existing `calibration`), **`realized` a list, one entry for each luminance the run's
starting values draw the set at** (one for the pop-out):

```json
"color_sets": {"isohue": {"name": "isohue", "colors": {"blue": [0.19104, 0.18939], "purple": [...], "red": [...], "green": [...]}, "apex": [0.31272, 0.329], "luminance_cd_m2": 15.0, "held": "macaque_2deg_LM1", "source": "<its sentence>", "realized": [{"luminance_cd_m2": 15.0, "desaturation": 0.0, "xy": {"blue": [x, y], ...}, "xyz": {"blue": [X, Y, Z], ...}, "drive": {"blue": [r, g, b], ...}}]}}
```

Each `realized` entry's `luminance_cd_m2` is the luminance it is at; `xy` each color's chromaticity as shown,
`desaturation` the share of its distance from the apex in xy that every color gave up together so the panel could show
them all (0 when it shows the set as written), `xyz` each color's light at full, CIE 1931 XYZ in cd/m², and `drive`
each color's output levels, red, green and blue, each 0 to 1, at that luminance (`xyz` added in the fix round's
re-review, M-5, before this was sent). `color_sets` is `null` for a task with none. **Each `trials.jsonl` line gains
`color_realized`** (sent as `realized`, renamed at wl-preproc's ask on 2026-11-14, below; always written, so the line's
shape does not move): `null`, but on the run's first line drawn at a luminance its run had not yet written -- a
trainer's `set` of `color_luminance` -- where it is that set's realization there, by set name, in the same entry form:
`"color_realized": {"isohue": [{"luminance_cd_m2": 12.0, "desaturation": ..., "xy": {...}, "xyz": {...},
"drive": {...}}]}`. **So a reader knows each trial's drawn light without the rig**: the line's `params` give the look's
`luminance` (by reference) and `fraction`, and the run's start row and its earlier lines give the realization at that
luminance; each look's light is that color's realized `xyz` times its fraction, CIE 1931 XYZ in cd/m². Each luminance is written once a run,
never on every line. **The start row, not `config.json`**: `config.json` is written once as the session opens, before any task
is chosen, and a `wlx taskd` session may run several tasks; the start row is where a run names its task, its values and
its calibration. A task's color sets have one definition per name: wl-xcon's load check refuses a task declaring two
different sets of one name, which no reader of a line could tell apart. Nothing on your side has to change to read
either: `rigtrials` takes any `params` object, `rigruns` passes over a start row's keys it does not read (read at `wl_preproc/events/rigruns.py`, 2026-11-07), and
`conditions.py` publishes the disc as the JSON text of its object, now naming its color in a few words. Yours to
accept or rename; until your answer we build to these names.

**Answered 2026-11-14** (wl-preproc's session, by message, with the requester's reply the same day): **accepted as
named** -- `remakes` on a `suggested` row; the start row's `left`; a `ColorSetLight` written with its set by name
(`colorset`, `color`, `fraction`, `luminance`); and the start row's `color_sets`, each set's `realized` list
(`luminance_cd_m2`, `desaturation`, `xy`, `xyz`, `drive`) -- **with one rename: the trial line's `realized` is
`color_realized`**, its shape unchanged, at its ask: "A bare `realized` beside a trial's other fields reads as if the
trial itself were realized." The start row's `color_sets[name].realized` keeps its name. Built here on branch
`xc491-answers-2026-11-14`. **Its two questions, as answered:**

- **`start_block`**: `null` when the trainer named none and the run does not go on from a stopped one; otherwise the
  stage's name -- the one the trainer picked, the first included, or the stage a resumed run goes on from.
- **A widening's answer names it.** A standing widening is confirmed at the boundary where the pool's new value
  applies, if that value adds a pairing, whatever changed it (`set`, `hand_back` or `revert`; `taskd.Session._repooled`),
  and **the change row that applies that value carries `"suggestion": <the widening's change id>`**, the same field a
  confirming `next_block` or `back_block` control row carries: the last row of the boundary's changes to move the pool,
  judged by the rule that confirms the widening (`taskd._pool_adds`), so the row and the widening's fate never
  disagree. Absent on every other change row, a pool change that adds nothing among them (it withdraws the widening and
  names nothing). Taken beside a move up, which is then made again (the PI's "Re-offer the other at once"), the row names
  the widening, not the move.

wl-preproc's reader of all of it, `suggested` and `declined` among them, is merged on its main as `d8fe06b`
(2026-11-14; our start row's `left` published as its runs table's `stages_left`). Our side merged as `1d77392`,
and wl-preproc was told that commit the same day.

# ANSWERED 2026-11-14 — demo mode: a `demo` key in a demo session's `config.json` (new, 2026-11-14)

**Sent and answered 2026-11-14** (wl-preproc's session, by message, with the requester's answer): **the key is
accepted as named.** What it does with one: "a demo reaching us means someone is testing end to end", so it
processes it as asked, not refused, and everything it publishes from it says it is a demo (the NWB file's
description and the listing, naming what stood in for the eye), in a later branch of its own; until then a demo
reads as any session of `REFERENCE` would (XC-502). The text below is the ask as sent.

> **Since XC-639 (2026-12-09):** the test monkey is `testmonk`, its folder its animal ID, so a demo's `config.json`
> `subject` is `testmonk`, which wl-xpreproc's subject (element-animal's `varchar(8)`) and its rig reader's ID rule
> take; `REFERENCE`, nine capitals, gave no ID and could not land. `REFERENCE` below is the test monkey as it was then.

## What changes on our side

Demo mode lets a person play a task with the mouse standing in for an eye, on the rig's own gaze path, against the
simulated card and pump (wl-xcon's `docs/superpowers/specs/2026-10-06-demo-mode-design.md`, approved by the PI
2026-11-07). A demo session's `config.json` gains one key, written in a demo's session alone:

```json
"demo": {"gaze": "mouse", "noise_deg": 0.02, "stand_in_housings": true}
```

- `gaze`: what stood in for the eye, always `"mouse"` in this build.
- `noise_deg`: the noise added to each pointer sample, in degrees (the simulated eye's own, `simeye.NOISE_DEG`).
- `stand_in_housings`: whether the field's light sensors' housings were stand-ins (a rig whose housings nobody has
  measured) rather than measured ones.

No trial line, run row or change-log row changes: a demo writes the record any session writes, for the test
monkey `REFERENCE` alone.

**Where one is.** A record carrying `demo` is a demo, never an animal's session. The PI, 2026-11-14: a rig that
offers demos writes each one under a demo folder of its own (`wlx taskd --demo-root`), never beside its real
sessions; `wlx demo` writes into a temporary folder deleted at its end unless `--keep` copies it. So a demo reaches
you only when someone points you at one.

## The ask

1. Accept the key's name and shape, or rename it before we write it.
2. Say what wl-preproc does with a session whose `config.json` carries `demo`. Our suggestion: refuse to build an
   NWB file from it unless asked by name, with a sentence saying it is a demo, so none is ever read as an animal's
   data.

## What is deliberately not asked for

Nothing in the trial lines marks a demo, and nothing should: the session is the unit, and its `config.json` says it.

# ANSWERED 2026-11-18 — the console settings: forms, scaled sizes, a light's saturation, the training switch (new, 2026-11-16)

**Accepted by wl-preproc 2026-11-18, in full** (groups 1 to 4 and the 2026-11-18 addendum, no renames), with one change
of ours told to it first and accepted as named: **a light's saturation now scales its CAM16-UCS chroma at a fixed hue**
(the PI's answer of 2026-11-18, COL-39), so group 3's xy formula is gone and each look's `light_xy` takes its place
(below). Closed XC-513.

Opened 2026-11-16 on the PI's approved design (`docs/superpowers/specs/2026-11-16-console-settings-design.md`, §9: "Before
anything here ships, it is told the new shapes and accepts them, as with XC-491 and XC-502"), backlog XC-513, **before
any of these shapes is written**. Four groups, all shapes JSON, all read against our source on 2026-11-17
(`wl_xcon/record.py`'s `KINDS` and `STROBED`, `taskd.Session._given_by`, `taskd._color_sets` and `_realization`, the trial
line's `drawn` and the block end's `varied`). Yours to accept, rename or refuse before we write them; until your answer we
build to these names.

## What changes on our side

**1. A setting a person draws or scales, in the console.** A person may now give a timing setting a draw (a uniform, a
normal, a non-aging wait, a list, weights), or a size setting a scaling by eccentricity, where today a person gives a
value, or changes the numbers of a draw the task declared.

- **`parameter_changes.jsonl` gains kind `form`**, appended after `declined` (`KINDS` is appended only). **It strobes
  `PARAM_CHANGED`, so it carries a `sequence`** as a `set`, `hand_back`, `range` and `revert` row does; `STROBED` becomes
  exactly those five by name (today it is the first four of `KINDS` by place, which `form`'s place after `declined` no
  longer allows). A reader's rule is unchanged: the n-th row of a strobed kind joins the n-th `PARAM_CHANGE`.
- **`now` is the person's form**, written as the record writes any declared draw (`variation.recorded`), every field,
  `repeat` included, and for a person's form `repeat` is always `"fresh"`:

  ```json
  {"class": "NonAging", "fields": {"minimum": 0.75, "mean": 0.9166666666666666, "maximum": 1.25, "repeat": "fresh"}}
  ```

  **A scaling** (a size as a factor times each object's own eccentricity, its true angle from straight ahead) is `{"class": "Scaled", "fields": {"factor":
  0.3}}`.
- **`was`** follows the rule every change row's `was` follows (`taskd.Session._given_by`): null where a draw, a staircase,
  a pool or the conditions gave the setting, since no single value was held; the person's value or earlier form where one
  stood; otherwise the run's value.
- **`detail` gains `"shape"`**, one of `non_aging`, `uniform`, `normal`, `list`, `weights` or `scaled`, so a reader can
  tell the form's kind without reading its class.
- **A form ends** by a `set` row (a person gives a value), a `hand_back` row (its `was` the form), or `revert` rows (their
  `was` and `now` forms or values, as a revert's rows say today).
- **Each trial line's `drawn[name]` is the form row's `change` id**, an integer, exactly as it is for a range changed
  live (the C3 ask: "the integer `change` id of the live act that put the range in force"). Its `params[name]` is the
  value drawn, or, for a scaling, the `Scaled` object as written above.
- **A block end's `varied[name]` entry** is `{"by": "draw", "from": <that id>, "distribution": <the form's `now`>}` for a
  draw, as C3 wrote it, or **`{"by": "scaled", "from": <id>, "factor": <f>}`** for a scaling, a new `by` beside
  `condition`, `draw` and `person`.
- **A non-aging wait's mean, where a person gives one, is derived** in the console from its two ends: shortest + (longest
  - shortest) / 3, so `0.75` to `1.25` gives the `0.9166666666666666` above (a ratio of 3 between the range and the
  exponential's scale, `R/τ = 3.0`). A non-aging wait a task declares is written as declared, with the mean the task gave.

**2. A scaled size and its window.** A look's size may be a factor times its own eccentricity, and an object window's
radius a multiple of its object's radius; the record gives both in degrees, so a reader needs neither rule.

- **Each `stimuli[]` entry of a trial line gains `size_deg`**: the look's size as drawn at its place, in degrees. Null for
  an array (its objects carry theirs) and for a look with no single `size`. (This entry's existing `drawn` is a boolean
  about its appearance, unrelated to the line's `drawn` object.)
- **Each `objects[]` entry gains `size_deg` and `window_deg`**: the object's size and its object window's radius, both in
  degrees, **both keys always written**, `window_deg` null where the array has no object window.
- **An object window may be declared as a multiple of its object's radius.** Its setting's value is then that multiple, so
  the pop-out search's `object_window` is `3.0` to start where it was `1.5` degrees; `window_deg` gives the degrees, which
  is what a reader uses.

**3. A color by set, with a hue, a saturation and two levels.** Where a color set's light is drawn at a hue, a
saturation and a luminance a person may move.

- **The `ColorSetLight` form gains `"saturation"`**, always written: a number, `1.0` by default, or a setting by reference,
  beside the form's `color`, `colorset`, `fraction` and `luminance` (the set still by name alone).
- **Each realization entry gains `"macaque_row": [rX, rY, rZ]`**: the start row's `color_sets[set].realized[]` entries and a
  trial line's `color_realized[set][]` entries, beside their `luminance_cd_m2`, `desaturation`, `xy`, `xyz` and `drive`.
  It is the calibration's macaque luminance row (the weights that turn an XYZ into the light's macaque luminance).
- **Each `color_sets[set]` gains `"design"`**, `{"space": "CAM16-UCS", "gray_lightness": 65.0, "chroma": 29.49}` for a set
  generated at equal hue steps and null for a set written by hand.
- **Each `stimuli[]` entry and each `objects[]` entry of a trial line gains `light_xy`** (accepted by wl-preproc
  2026-11-18, the PI's CAM16-UCS answer; it replaces the xy formula first asked): the CIE 1931 `[x, y]` of the light
  the look is drawn in, where a color set's light draws it (`ColorSetLight`), after the saturation and any
  desaturation the realization applied; null for an array's entry (its objects carry theirs), for a look in no color
  set's light, and where it cannot be read; **both keys always written**, as `size_deg` and `window_deg` are. Computed
  as the line is written, between trials, never in a frame.
- **How a reader computes a look's light at any saturation**, from `light_xy`:
  - `u = (x/y, 1, (1 − x − y)/y)`;
  - its macaque luminance: `L = fraction × luminance`;
  - its XYZ: `XYZ = u × L / (macaque_row · u)`.

**4. The training switch.** The trainer's switch for the progression's help, beside the drumming and clear switches.

- **Change kind `shaping`**, appended after `form`, **not strobed** (no `sequence`; your clock fit times it by `at`, as
  for a `training` or `drum` row): `name` `"shaping"`, `was` and `now` each one of `"on"`, `"frozen"` or `"full"`, and
  `meaning` null.
- **Each trial line gains `"shaping"`**, the switch's state for that trial.
- **`drawn[name]` may be `"full"`**, a new source token beside `task`, `block`, `condition`, `staircase` and `pool`, for
  a value the task's full version gives.
- **A run starts `"on"`.** Nothing is added to the start row.
- **Added 2026-11-18 by the build's Task 10, sent 2026-11-18 by message** (two shapes the switch needs that the
  ask above did not name): a block end's **`ended` may be `"shaping"`**, beside `rule`, `time`,
  `fall_back`, `next`, `back`, `run_time` and `run`, for the stage the full task's start closes and
  for the full task's block as training is switched on again, `by` who switched (the full task is a
  block of its own, and so is the stage it reopens); and **a revert that takes the switch back
  writes a `shaping` row**, not a `revert` row, of the revert's `change` id, still strobing nothing
  and with no `sequence`, **with the revert's `moment`** beside it, as a revert's rows name it.

## The ask

1. Accept the names and shapes above, or rename them before we write them.
2. Say whether your reader needs anything else of a `form` or `shaping` row. Until you read `form` and `shaping`, they are
   published as written and noted as kinds it does not yet know, as `suggested` and `declined` were.

## What is deliberately not asked for

- The new warning codes: they are values in `warnings.jsonl`'s `code`, not shapes.
- Sections and limit reasons: the task's declaration, which the record hashes as before.
- Any timing claim: `form`'s mean and `size_deg` are arithmetic on declared numbers.

---

# ANSWERED 2026-11-19 — the console interface rework: a withdrawn change, and Apply all (new, 2026-11-19)

> **Accepted by wl-preproc 2026-11-19, as named, no renames. Built to the names below on 2026-11-19** (the console interface plan's Task 4:
> `record.KINDS` gains `withdrawn`, written by `taskd.Session._withdrawn`); renamed here and there if
> you rename them, (the merge no longer waits on it).

Opened 2026-11-19 on the PI's approved design (`docs/superpowers/specs/2026-11-19-console-interface-design.md`, "The
record": "wl-preproc is told first, as XC-513 was"), backlog XC-529, **before the shape is written**. One change kind and
nothing else, read against our source on 2026-11-19 (`wl_xcon/record.py`'s `KINDS`, `STROBED` and `change()`,
`taskd.Session._staged`, `_pending`, `_apply_staged`, `_apply_pending`, `_given_by`). Yours to accept, rename or refuse;
until your answer we build to these names.

## What changes on our side

The console gains **withdraw**: after a person's Apply (a card's, a group box's or Apply all) and until the next trial
starts, the change is waiting, and the person may take it back. A group box's Apply and an Apply all are each one act,
judged together, so a withdrawal takes back the whole of it. **A reward size is left out of both** (Apply all and
withdraw; XC-527), so no welfare ceiling is in a withdrawn act.

**When a change's row is written, which decides the shape.** A change is *staged* when the person sends it
(`Session._staged`, with `_pending` for a hand-back, a range and a form) and is *applied* at the next boundary,
between trials, by `_apply_staged`, which in one pass gives each its change id, strobes `PARAM_CHANGED`, takes its
`sequence` and writes its row (`SessionRecord.change`). Nothing is written or strobed while it waits. So a change
withdrawn while it waits **has no row, no `change` id and no strobe**: the record would say nothing of it, nor of who
proposed it. And a change that has applied cannot be withdrawn (the console offers withdraw only until the boundary; a
withdraw that arrives after it finds nothing waiting and is answered as refused, writing no row). That is why the
withdrawal cannot name a change id: it names the id the console's page made for the command (`cid`), which the rig
holds with the waiting change.

**1. Change kind `withdrawn`**, appended after `shaping` (`KINDS` is appended only):

```json
{"change": 14, "kind": "withdrawn", "name": "ring_radius", "was": 6.0, "now": 6.0,
 "by": {"...": "an Actor, as every row's"}, "at": 1763558712.4, "at_local": "2026-11-19T08:25:12.4-05:00",
 "trial_number": 31, "run": 1, "meaning": null, "offered": [], "odds": null, "event_code": null,
 "cid": "c-9f3a2b7e41",
 "withdrawn": {"kind": "set", "now": 8.0},
 "staged_by": {"...": "an Actor, or null"}}
```

- **One row for each setting the withdrawn act covers**, as the log writes one row for each setting an act moves, all
  rows of one withdrawal sharing one `change` id (a revert's rows do). An Apply all of three settings, withdrawn, is
  three rows, one `change` and one `cid`. A reader needs no list of the covered names beside them: they are the `name`s
  of the rows of that `change`.
- **`change`** is a fresh id from the same counter as every act's, taken when the withdrawal is made. It is not the
  withdrawn act's (it never had one). The ids stay in the order the rows are written.
- **`cid`**: the command id the console's page made for the Apply the person is taking back, a string of at most 64
  printable characters. Opaque to you; it is there so a person reading the record can tell which Apply it was.
- **`name`**: the setting, never empty. **`meaning`** null, **`offered`** `[]` and **`odds`** null, as any row of a kind
  that moves no task setting writes them.
- **`was` and `now` are equal**: the value the setting held and still holds, written by the rule every row's `was`
  follows (`taskd.Session._given_by`): null where a draw, a staircase, a pool or the conditions give the setting, since no
  single value was held. **Why equal rather than the waiting value in `now`**: nothing moved, and a reader who follows a
  setting by the `now` of its rows reads the right value after a withdrawal with no special case.
- **`withdrawn`**, the kind's own field: `{"kind": <the kind the row would have been: set, hand_back, range or
  form>, "now": <what it would have written as `now`>}`, so the record says what was taken back. For a `set` it is the
  value; for a `hand_back` it is null; for a `range` and a `form` it is the draw as written by `variation.recorded`.
- **`by` and `at`**: who withdrew, and the instant, on the session's anchored clock, written as every row's (`at`
  number and `at_local`). **`staged_by`**: who sent the change taken back, an Actor map or null, since otherwise no
  row anywhere says who proposed it. (We hold the person's name for it, not the instant it was sent, so there is no
  `staged_at`.)
- **`trial_number`**: the first trial the withdrawn change would have applied to (the next trial to start), as an
  applied row's; **`run`** the run it happened in.
- **It does not strobe, and carries no `sequence`.** It changes nothing on screen and nothing a recording could align
  to, and the strobe of the change it takes back never went out, since `_apply_staged` strobes as it applies. So
  `STROBED` is unchanged: the n-th row of a strobed kind still joins the n-th `PARAM_CHANGE`, and a withdrawal sits
  between those rows without disturbing the count. **`event_code` is null**, as for a `shaping` row; your clock fit
  times it by `at`.

**2. Apply all adds no shape, and nothing is asked for it.** Each setting it applies is its own row of its own act,
as today, one `change` id, one strobe and one `sequence` each, written in the one `_apply_staged` pass at one boundary.
We considered a marker on those rows saying they were applied together and found no reader of it: the one thing it
would join, a withdrawal to the rows it took back, cannot exist, because a withdrawn act has no applied rows and an
applied one cannot be withdrawn. The rows' `trial_number` and `at` already say they applied together, and a person who
wants to know what one Apply did reads the rows between two trials. A marker would be a field every row carried for a
join that never happens.

## The ask

1. Accept the name and shape above (kind `withdrawn`, appended after `shaping`; not strobed; `was` equal to `now`;
   `cid`, `withdrawn` and `staged_by`; one row for each covered setting), or rename them before we write them.
2. Say whether your reader needs anything else of a `withdrawn` row. Until you read it, it is published as written and
   noted as a kind it does not yet know, as `suggested`, `declined`, `form` and `shaping` were.

## What is deliberately not asked for

- Any shape for Apply all or a group box's Apply (above): their rows are the rows of today.
- A refused withdraw (one that finds nothing waiting) writes no row: it answers the console as refused, as a refused
  value does where it is not a welfare ceiling's.
- A reward size in either command: not built (XC-527).
- Any timing claim: nothing here is measured.

---

# ANSWERED 2026-11-19 — the pop-out's revision: each trial's kind, whether it stepped, the go, and seven codes (new, 2026-11-19)

> **Accepted by wl-preproc 2026-11-19 with two changes, both built (XC-543 closed).** (1) An array found by `"none"` writes
> `target: null`, and the place an odd one would hold under its own key, `odd_place` (the index among the array's
> objects); on every other array `odd_place` is absent or null. (2) The trial line's `kind` is renamed **`trial_kind`**
> (same values, always written). Accepted as written: `stepped`, the start row's `specials`, `found_by`, `objects[].drawn`,
> the looks and `go_delay` as params, the go as the fix entry's `update` with `changed: ["looks"]`, and items 6 and 8.
> Codes 4139-4145 are not theirs to name (wl-xtasks' range, ADR-0007); no objection. **A correction to item 7:**
> `correct_reject` and `false_alarm` are **not** in wl-preproc's frozen layer; they are ours (`wl_xcon/task.py`,
> allocation 4123 and 4124), strobed as `TRIAL_CORRECT` and `TRIAL_ERROR` by our `codes.py`. The text below is the ask as
> sent; read `kind` as `trial_kind` and item 3's target as above.

Opened 2026-11-19 on the PI's approved design (`docs/superpowers/specs/2026-11-16-popout-revision-design.md`), backlog
XC-543, **before any of these shapes is written**, as XC-491 and XC-513 were. Read against our source on 2026-11-19
(`tasks/allocation.py`, `wl_xcon/record.py`, the trial line's `stimuli[]` and `objects[]`). Yours to accept, rename or
refuse; until your answer we build to these names. To be sent to wl-preproc's session by message, by the controller.

**Codes 4139-4145 are free.** Checked 2026-11-19: our allocation's highest is 4138 (`TIMEOUT_ON`), and your frozen
`contracts/events.py` (wl-preproc `de004dbf`, read in source, not its README) allocates nothing in 4096-32767 (it names
the range wl-xtasks', line 25), and holds none of 4139-4145 as a decimal or a hex literal. The codes are a task's, held in
our `tasks/allocation.py` until wl-xtasks publishes its allocation (ADR-0007); they are told here so a reader may name
them.

| Code | Name | Strobed |
|---|---|---|
| 4139 | `GO_CUE` | the frame the fixation point takes its act look is decided, drawn on the next flip, normal and catch trials alike |
| 4140 | `CATCH_FIXATION_HELD` | a catch's `catch_hold` completes, before `OUTCOME_CORRECT_REJECT` and `REWARD_COMMANDED` |
| 4141 | `CATCH_FIXATION_BREAK` | gaze leaves the fixation window on a catch after the go, before `TIMEOUT_ON` |
| 4142 | `SPECIAL_TARGET_ABSENT` | on the array's frame, after `ARRAY_ON` |
| 4143 | `SPECIAL_ODD_PLACE_EMPTY` | likewise |
| 4144 | `SPECIAL_DISTRACTOR_ALONE` | likewise |
| 4145 | `SPECIAL_ODD_ONE_ALONE` | likewise |

## What changes on our side

**1. Each trial line gains `kind` (answered: `trial_kind`) and `stepped`**, always written.
- `kind`: `"normal"` or a special kind's name (`"target_absent"`, `"odd_place_empty"`, `"distractor_alone"`,
  `"odd_one_alone"`) for a task declaring special trials; `null` for one declaring none. The line's `structure` names the
  structure it played.
- `stepped`: `true` where the trial's outcome counted on its block's staircase (a success or a failure, TSK-33, on a trial
  whose value the staircase gave); `false` where it moved nothing on it (a special trial, a value a person held, or an
  outcome that is neither, an early saccade among them); `null` where the block has none. A level's move is read from the
  next line's `params`, as today.
- On a lone kind the line's `set_size` is the stage's value, which its array does not read; the objects drawn are its
  `stimuli` entry's.

**2. The start row gains `specials`**: `{"target_absent": {"share": "target_absent_percent", "structure":
"target_absent"}, ...}` in declared order, or `null`. Each trial's percentages are in its `params`.

**3. An array entry of `stimuli[]` gains `found_by`** (`"look"`, `"cue"` or `"none"`), and **each `objects[]` entry gains
`drawn`**, false for a place left empty (beside XC-513's `size_deg` and `window_deg`). An array found by `"none"` has no
target; its `target` is the index declared, the place an odd one would hold.

**4. The fixation point's two looks** add no key. They are settings in `params`: `fix_look` and `fix_act_look`,
appearances in REC-27's form; `fix_color` and `fix_act_color`, color-set lights with XC-513's `saturation`. The go is the
`fix` entry of kind `"update"`, `changed: ["looks"]`, at the go's frame.

**5. `go_delay`** is a setting in `params`, and drawn, in `drawn` as any form (XC-513).

**6. The go and reaction time.** The task's reaction time runs from `GO_CUE` to `SACCADE_ONSET` (4098), no longer from
`ARRAY_ON` (4103); with `go_delay` 0 the two are on one frame. Where a reader derives one, it starts at `GO_CUE`.

**7. Two outcomes this work now reaches**, said to be in the frozen layer (answered: they are not; they are ours, see the note at the top): `correct_reject`, a catch held;
`false_alarm`, a catch broken (reasons 4123, 4124).

**8. Told, not asked:** a state whose wait is 0 now lasts no frame, so a trial with a zero `timeout` ends on the frame of
its error, one frame sooner than before.

## The ask

1. Accept the names and shapes above, or rename them before we write them (the codes' names included).
2. Say whether your reader needs anything else of `kind`, `stepped`, `specials`, `found_by` or `drawn`.

## What is deliberately not asked for

- The new warning codes (`specials-over-100`, `fixation-hidden-at-go`): values in `warnings.jsonl`'s `code`, not shapes.
- The new settings' names: values in `params`.
- Any timing claim: nothing here is measured; the one-frame note in item 8 is a consequence of the engine's rule, not a
  figure.

## Told, not asked (added 2026-11-19, on the answer; the record's shape is unchanged by either)

- **The start row's `specials` is written with sorted keys**, not in the declared order above: `record.run_row` sorts
  every row's keys. The declared order is the task's (its hash is on the start row), so a reader reproducing the draw
  takes the order from the task, not from the row.
- **A new wire command, `choice`** (`link.SetChoice`, kind `"choice"`): the console picks a setting's choice by its
  words, a look's shape among them (`fix_look`, `fix_act_look`). It is recorded as an ordinary value set (a `set` change of
  the setting, as any other), with no new record shape.


---

# OPEN — the drawings' try-out revision: a target's place, its source token, and a position past the ring (new, 2026-11-28)

Opened 2026-11-28 on the PI's approved design (`docs/superpowers/specs/2026-11-27-drawings-tryout-revision-design.md`,
its Goal 2) and his answers of 2026-11-28 in the UI, **as the engine's half is built** (the drawings' try-out revision's
Task 1; its plan's Ruling 10). Read against your source at the git-ignored `wl-preproc` link (a snapshot of your `d8fe06b`) and at your `main`
(`bd4788f`), both on 2026-11-28:
`events/rigfields.py`'s `_source` takes any string as a `drawn` source, `nwb/conditions.py`'s `_apart` and its summary
keep `drawn` keys generic (a drawn setting's values summarized from `params`), `events/rigtrials.py` reads
`stimuli[].target` as a whole number, and `events/rigruns.py` keeps a block's `varied` as text. So nothing below breaks
your reader; it is told so a reader names it, and asked where a name is yours to choose. Yours to accept, rename or
refuse; until your answer we write these names. To be sent to wl-preproc's session by message, by the controller.

## What changes on our side

**1. An array may place its target** (`task.Array.place`): "Target position" is either "any", each trial's target placed
among that trial's own objects with equal chance, or one chosen position. Two settings say it: a place setting (the
pop-out's will be `target_place`, `"any"` or `"chosen"`) and the array's target setting (`target_position`, a whole
number, positions numbered from 0 at the first object, counterclockwise, as `stimuli[].objects` numbers them). Both are
values in `params`, as every setting is.

**2. A new `drawn` source token, `"place"`**: at "any", the index the rig drew is written into the position setting, its
`params` value that index and its `drawn` source `"place"`. A drum's try or a trial again at once keeps the index of the
trial it shows again (where the ring still holds it), so a repeat's line repeats it.

**3. A new way in a block's `varied`, `{"by": "place"}`**, on the position setting, ordered after `"draw"` and before
`"scaled"` and `"person"`.

**4. A chosen position past the ring falls back to "any"** for that trial (the PI's answer of 2026-11-28: never wrapped,
never refused): the trial's place is drawn as at "any", **its line keeps the position chosen in `params`, not in
`drawn`**, and the array's `stimuli[]` entry's `target` (or `odd_place`, on an array with no target) is the index drawn.
So **where an array's target was is `stimuli[].target` alone**; `params` says what was chosen. On every other trial the
two agree.

**5. Told, not asked:** an `Array` written as a setting's value in REC-27's every-field form gains one field, `place`,
`null` by default; and the layout warns `target-place-past-ring` (a value of `warnings.jsonl`'s `code`, not a shape).

**6. The pop-out declares them** (wl-xtasks' `tasks/popout_search.py`, the revision plan's Task 3, 2026-11-28; TSK-81),
told, not asked:
- `target_place` ("any" to start) and `target_position` (0 to 35, 0 to start), read by its three rings of `set_size`
  discs. Its two lone kinds (`distractor_alone`, `odd_one_alone`) leave their one disc unplaced, `target` 0, so their
  lines carry `target_position` as set and no `drawn` entry for it; their `stimuli[].target` (or `odd_place`) is 0.
- **`array_rotation` is still drawn by the task over the whole circle each trial**, as before (the PI's answer of
  2026-11-28 on the revision's review, "Whole circle to start", taking back the fixed turn 0° this item first told
  you of). A line's `drawn["array_rotation"]` and a block's `varied` are as today, but where a person sets a list or a
  range on its card: then its source is that change's id, as any person's draw is (TSK-83).
- **The target's look names its fraction by reference** (`target_fraction`, "Target brightness", 1.0 to start), as the
  distractors' has named `distractor_fraction`: `{"class": "P", "fields": {"name": "target_fraction"}}` in the look's
  `fraction` where `1.0` was written, the value in `params`. No module of your `main` at the link reads a look's
  `fraction` (read 2026-11-28), and a look's macaque luminance is `fraction × luminance` as REC-27's rule already says,
  so nothing breaks.

## The ask

1. Accept `"place"` as a `drawn` source and a `varied` way, or rename it before the pop-out ships with it.
2. Confirm that a reader takes an array's target from `stimuli[].target` (item 4), never from a setting in `params`.

## What is deliberately not asked for

- The new settings' names (`target_place`, `target_position`, and the pop-out's `target_fraction`, Task 3's): values in
  `params`.
- Any timing claim: nothing here is measured.
---

# ANSWERED 2026-11-28 — each look's light in cd/m², `light_xyz_cd_m2` (wl-preproc's ask, XC-562)

> **Agreed 2026-11-28, and built 2026-11-29** on branch `light-xyz` (XC-562 closed); **the commit is to be named** to
> wl-preproc when it merges, with the version note below. Its handover's console settings reader section asks for that
> commit ("Tell us the commit when you have built it; reading it is a later small piece").

**The ask was wl-preproc's.** It cannot always find which light drew a look from `light_xy` and the run's realizations,
so it asked for the light itself, first as a luminance and a set name (`light_luminance_cd_m2`, `light_colorset`). Its
requester accepted ours in their place on 2026-11-28, and wl-preproc dropped the earlier ask: neither of those two keys is
written.

## What changes on our side

- **Each `stimuli[]` entry and each `objects[]` entry of a trial line gains `light_xyz_cd_m2`**, beside `light_xy`,
  wherever `light_xy` is written, **a per-eye array's objects under `left` and `right` included**: three floats, the
  CIE 1931 XYZ in cd/m² of the light the look is drawn in, **exactly as the realization computed it** for that look (its
  color as realized on the run's panel, at its saturation and after any move into the gamut, times its fraction).
- **Null exactly where `light_xy` is null**: an array's own entry (its objects carry theirs), a look in no color set's
  light, and where it cannot be read. Both keys always written.
- **One computation.** The record and the screen take it from one function (`photometry.colorset_light`, whose XYZ
  `colorset_xyz` hands the screen), so the light a line names is the light drawn. Its chromaticity, `(X/(X+Y+Z),
  Y/(X+Y+Z))`, is `light_xy` to 1e-12 (a test holds it), and your reader no longer needs `XYZ = u × L / (macaque_row ·
  u)`, which still holds.
- **Y is CIE luminance, not the look's macaque luminance.** That is `macaque_row · XYZ`, the light's fraction of its
  set's held luminance; the two agree only at D65's chromaticity, the one the row is scaled to.

**The version note**, as `docs/design/architecture.md` and `record._stimuli` carry it: *Since 2026-11-29 (XC-562), every
`stimuli[]` and `objects[]` entry of a trial line that writes `light_xy`, an eye's own included, also writes
`light_xyz_cd_m2`, the CIE 1931 XYZ in cd/m² the rig drew that look's light with, null exactly where `light_xy` is null.*

## Told, not asked

- **Your reader of today (wl-preproc `ea7f964`, read in source 2026-11-29) is untouched by the key.**
  `events/rigtrials.py` reads each entry's and each object's fields by name (`Fields.read`, `CONSOLE_KEYS`) and ignores
  any other key, and a test here runs `read_rig_trials` over a pop-out session's lines with no problem reported. A
  per-eye entry's `left` and `right` are kept as written, JSON text in the `stimuli` table (`nwb/stimuli.py`), so a
  per-eye array's objects' new key appears inside that text until you read it.
- **A ring, an `Annulus`, writes neither key today** though it may be drawn in a color set's light (the pop-out's
  fixation point at the go): `light_xy` reads a sized look's color and a `Look`'s flat fill alone. XC-565 widens both
  together, and you will be told before their values change.
  *(Done 2026-12-01, XC-565: the section after this one.)*

---

# TOLD BEFORE THE CHANGE — a ring's and a bar's light, `light_xy` and `light_xyz_cd_m2` (XC-565, built 2026-12-01)

> **Told before the change, at wl-preproc's request**: its handover's entry of 2026-11-30, "each look's light as drawn
> (XC-562)", asks "Tell us before that changes, since the texts name it". Built 2026-12-01 on branch
> `ring-light-stranded`; **the commit is to be named** to wl-preproc when it merges. Nothing is asked: the shape is
> XC-562's, unchanged.

## What changes on our side

- **A ring (`Annulus`) drawn in a color set's light writes `light_xy` and `light_xyz_cd_m2`** on its `stimuli[]` entry,
  and on its `objects[]` entry where it is an array's object, where both were null. The pop-out's fixation point at the
  go is one: its `update` entry now carries the light of `fix_act_color`, as its `show` entry carries `fix_color`'s.
- **So does a `Bar`**, the one other named look `screen` draws as one flat light that the record left out. No task in
  wl-xtasks draws one in a color set's light today.
- **The same computation as every other look**: `photometry.colorset_light`, which the screen draws with; the
  chromaticity of the XYZ is `light_xy` to 1e-12, as before. The looks the record reads are now `task.FLAT_LOOKS`
  (`Disc`, `Square`, `Cross`, `Polygon`, `Bar`, `Annulus`) and a `Look`'s flat fill, and a test holds that tuple to
  the kinds `screen.as_look` draws flat, so the next kind cannot be left out the same way.
- **A ring or a bar in a fixed color**, no color set's light (a `Gray`, an `xyY`, a cone color), still writes both null.

**The version note**, as `docs/design/architecture.md` and `record._stimuli` carry it: *Since 2026-12-01 (XC-565), a
ring (`Annulus`) and a `Bar` drawn in a color set's light write `light_xy` and `light_xyz_cd_m2` as every other look
drawn as one flat light does, where both were null before; a ring or a bar in a fixed color, no color set's light,
still writes both null.*

## Told, not asked

- **Your reader already names this null case** (wl-preproc `main` `8506ae9`, its `603f280`, read in source
  2026-12-01): `nwb/rig_record.py`'s `light_xy` and `light_xyz_cd_m2` column texts list "a ring drawn in a color set's
  light, which the rig does not record yet" among the nulls. Records written from this change on carry those values,
  so that clause is true only of records written before it; the reader's code reads the keys by name
  (`events/rigfields.py`'s `XYZ` kind) and needs no change, and a test here still runs `read_rig_trials` over a
  pop-out session's lines, its ring's light now among them, with no problem reported.

---

# ANSWERED 2026-11-20 (by message): lab time, `words.jsonl` and `clock.jsonl` (XC-391 to XC-393, built 2026-12-03)

> **Accepted 2026-11-20 by message**, with one change, processes numbered from 0; your spec records it as amendment
> 73 (wl-preproc `c957b28`, read 2026-12-03). **Built on branch `lab-time`** (its spec
> `superpowers/specs/2026-11-29-lab-time-design.md`); **the commit is to be named** to wl-preproc when it merges.
> Nothing is asked. This answers your asks 1 to 3 of 2026-10-19 (your `pending-wl-xcon-amendments.md`, "what a session
> without the sync box is timed by") and gives the shapes exactly as the code writes them, read from a fuzzed
> session's files (`tools/fuzz_sessions.py`), with what our measurements of 2026-12-03 say about them.

## The two files

Both are in the session's `xcon/` folder, one JSON object per line, appended at boundaries (never in a trial's frames).
Every session writes them, demos included; `config.json`'s `session_kind` is on every session (your W6), and a demo's
instants are on its anchored clock, as a rig session's are.

**`xcon/words.jsonl`: every word the card sent**, escapes, payload words and checksum words included, in the order
sent, with nothing between them. Every word goes through one object (`codelog.Timed`, the session's card), the
task's marks in a trial's frames included.
- A word: `{"at": float, "n": int, "process": int, "word": int}` (written with its keys sorted, as here).
  - `process`: the process's number, from 0 (below).
  - `n`: the word's index within its process, from 0, contiguous over every word sent, a lost word included, so a
    gap in `n` is a loss even without the row below (your W3).
  - `word`: 0 to 65535, as given to the card.
  - `at`: POSIX seconds on that process's anchored clock (`Session.wall_now`), read just after the card's emit
    returned, so after the strobe. **No accuracy is stated for it**: its offset from the strobe edge waits on a
    measurement against the sync box with the real card (our XC-063 and XC-611).
- An overflow: `{"after_n": int | null, "lost": int, "process": int}`, written at the flush where the loss happened,
  after the words kept. `after_n` is the last word kept before the loss, null when none was kept since the last
  flush. Split decoding there (your W4): `decode_stream` would misframe across the gap. A log holds a trial's longest
  run of frames plus 256 words between flushes, so none is expected.
- A process that faults (an exception it raises) writes exactly the words sent up to the fault. A word whose emit
  raised is not written: it was not sent.
- **A process that is killed** (SIGKILL, an OOM, a power cut, a segfault in a native extension) **may have lost the
  words it sent after its last boundary**, with no `lost` row and no gap in `n`: a kill runs no `finally`, and the
  words are written only at boundaries, never in a trial's frames (the hot-path rule). That is at most one trial's
  words (`run.LONGEST_TRIAL_S`, 300 s) and what the boundary after it sent. **Its `clock.jsonl` has its `open` and no
  `close` row, and that is how you tell** (you read a missing `close` as this case, your answer of 2026-12-03);
  compare its `trials` rows to its words to see which trial was strobed and not logged. Our
  `test_a_killed_process_leaves_no_close_and_the_next_is_numbered` kills a process mid-trial and pins this, and that
  its next resume is numbered past it. (Corrected 2026-12-03 after our whole-build review, its I3: this note said
  only that a dying process writes no `close`.)

**`xcon/clock.jsonl`: each process's open, its pairs and its close.** Every row has one shape, its keys in this order:
`{"kind": "open" | "pair" | "close", "process": int, "at": float, "host": float, "spread": float, "sync": {"source":
"chrony" | "kernel" | "none", "synchronized": bool | null, "offset": float | null, "error": float | null,
"read_at": float}}`. An `open` row also carries `"opened": float`, last. (Where `wl-clock` is installed `sync` has
more: "TOLD 2026-12-23", the last section.)
- **`at`, `host` and `spread`** are read as one moment: `a1 = wall_now(); host = time.time(); a2 = wall_now()`, then
  `at = (a1 + a2) / 2` and `spread = a2 - a1`, in seconds. `spread` is there for your weighting (W5); no precision is
  claimed for a pair.
- **`opened`** is the `now` of that process's `session opened` or `session resumed` row in `welfare_notes.jsonl`: the
  same reading, the join you asked for (W2).
- **`sync`** is the host clock's state as of `read_at`: at an `open` and a `close` read just after (`read_at` is
  `a2`); at a `pair`, taken as the next section says, with `read_at` that reading's own instant. `null` means unknown,
  which you read as not synchronized (W5). `offset` and `error` are in seconds; `error` is a bound, never an estimate.
- **`open`** is written as the process opens, after its welfare note; **`pair`** at the first boundary at least
  `PAIR_EVERY_S` = 60 s (your "once a minute", an engineering default) on the anchored clock after the process's last
  clock row, so between trials only, and a trial runs to its end first: two rows can be as far apart as a trial is
  long, up to 300 s (`run.LONGEST_TRIAL_S`); **`close`** as the session ends, after its note. A process that dies
  writes no `close`: the missing row is the signal, as it is for `runs.jsonl`.

**A torn line.** A process killed mid-write can leave either file's last line without its newline. The next append
starts on a line of its own, so the torn line stays one line: skip it. Our own reader does, and says so.

## Processes and the open

- `Session.open` is process 0. A resume is 1 + the largest `process` in any readable row of either file, or 0 when
  neither has one: the largest, not a count, so a torn line never gives two processes one number.
- **The resume row already exists.** `session resumed` has carried each resumed process's open since our `a5959cef`
  (2026-10-01), its instant in `was` and `now`, both the same, and `open.opened` equals its `now`.
- **Two corrections are yours to make.** Your amendment 27 says the open is the `session opened` row "whose `at` is
  the session's `opened_wall_at`"; it should read "whose `now` (and `was`)": the row has no `at`. It also says "a
  resumed process writes no such row yet", which W2 corrected. Your amendment 74 records both against amendment 27;
  your `pending-wl-xcon-amendments.md`'s answer of 2026-10-19 (lines 43-50 at `c957b28`) still says "its `at`" and "a
  resumed process writes none yet".

## Where `sync` comes from, and what it is worth

- **`source`** is `chrony` at `open` and `close`, read from `chronyc -n tracking`, bounded at 1.0 s
  (`hostclock.CHRONY_TIMEOUT_S`, an engineering default), falling back to the kernel, then to `none`. A Mac reads
  `none`.
- **A `pair` row's `sync`, exactly** (changed 2026-12-03 after our whole-build review, its I1 and I2, before the
  merge; told to you before the values change, as our XC-610 planned). A pair is written where a Stop or a reward may
  be waiting, so it never runs a subprocess and never waits on one. No key is added; the shape is amendment 73's:
  `{"kind": "pair", "process": int, "at": float, "host": float, "spread": float, "sync": {"source": "chrony" |
  "kernel" | "none", "synchronized": bool | null, "offset": null, "error": float | null, "read_at": float}}`.
  - **`sync.source` says where that row's `synchronized` and `error` came from.** `"chrony"`: chrony's latest
    reading, held, taken from a background read (`wlx taskd` reads chrony on a thread of its own every 60 s between
    runs) or from the process's `open`. `"kernel"`: one `adjtimex(2)` call at the pair. `"none"`: neither said
    anything.
  - **`sync.read_at` is that reading's own instant**, on the process's anchored clock. For `"chrony"` it is earlier
    than the pair's `at` by the reading's age (the pair's `a2` less the age on the steady clock), and `error` is
    chrony's bound at that instant. For `"kernel"` it is the pair's own `a2`.
  - **A held chrony reading is too old after `HELD_CHRONY_MAX_AGE_S` = 120 s** (a design choice, an engineering
    default, not a measurement): two of the background reader's minutes. Older, the pair reads the kernel. In a run
    nothing reads chrony, so from two minutes after the last reading a run's pairs are the kernel's. A chrony read
    that answers without a state and a bound (chronyd gone) drops the held reading at once.
  - **From the kernel, `error` is `maxerror`**, the kernel's "Maximum error", a bound that grows by 500 µs a second
    once no daemon refreshes it (Linux's `second_overflow`, read at its master on 2026-12-03), and `synchronized` is
    true only when the kernel says synchronized (not `TIME_ERROR`, `STA_UNSYNC` clear) **and** `maxerror` is under
    `KERNEL_SYNC_BOUND_S` = 1.0 s (a design choice, an engineering default); false otherwise.
  - **So a chronyd that stops shows in every pair within 2,000 s of its last update** (`STOPPED_DAEMON_SHOWS_WITHIN_S`,
    from those constants, not measured; the 500 µs a second is seen in `docs/measurements/wh-dws0/2026-12-03-lab-time-2.md`): the held reading goes by 120 s, and `maxerror` reaches 1.0 s by 2,000 s.
    Before the change a pair would have read synchronized until the kernel's own 16 s limit, about nine hours.
  - **`sync.offset` is `null` on every pair.** Under chrony the kernel's offset is 0.0, which is not a measurement,
    and a held chrony offset is not the host's at the pair. The host's offset is in the `open` and `close` rows,
    chrony's.
- **chrony's `offset`** is its `System time`, positive when the host is fast: "fast of NTP time" gives a positive
  offset and "slow of NTP time" a negative one. **That mapping is measured**: a clock stepped 0.2 s ahead read "fast"
  with a positive `Last offset` on wh-dws0, 2026-12-03 (`docs/measurements/wh-dws0/2026-12-03-chrony-sign.md`). Its **`error`** is chrony's
  documented bound, `|System time| + Root dispersion + 0.5 * Root delay`.
- **The kernel's state**, wherever it is read (a pair, or an `open` or `close` whose chrony said nothing), is as
  above: `error` `maxerror`, `offset` null, synchronized only under the 1.0 s bound. On Linux, chrony leaves
  `STA_UNSYNC` set unless its `rtcsync` is configured (chrony's `sys_timex.c`), so such a host's kernel reads not
  synchronized; wh-dws0's read clear.

**Measured 2026-12-03 on wh-dws0**, a Fedora desktop running chronyd, read only, as an ordinary user
(`docs/measurements/wh-dws0/2026-12-03-lab-time.md` here; this host's own, not a rig's):
- An unprivileged user may run `chronyc tracking`, and it prints the fields read in seconds.
- **The kernel's `synchronized` agreed with chrony's on all 61 rows of ten minutes** (every 10 s), the host
  synchronized throughout, as the kernel's status read then, before the `maxerror` bound was added. The step to not
  synchronized was not seen (our XC-609).
- **Under chrony the kernel's `offset` reads 0** on every row (its PLL off), while chrony read the host 167 to 225 µs
  fast: it carries nothing, which is why a pair now writes null (above).
- Each reader's own error, as it reports it: chrony's bound 4.9 to 5.9 ms, and the kernel's `esterror`, an
  estimate, 0.82 to 0.85 ms, which pairs wrote as `error` before the change. Neither was checked against a reference.
- **The kernel's `maxerror`, which pairs write since, was recorded in a second run**
  (`docs/measurements/wh-dws0/2026-12-03-lab-time-2.md`): it grew exactly 500 µs a second between kernel updates,
  its highest row was 0.493 s, and the peak just before an update is derived (not observed) at most about 0.53 s from
  that rate and chronyc's `Update interval` of 1042.0 s, a margin of about 0.47 s under `KERNEL_SYNC_BOUND_S` = 1.0 s, on
  that host. The kernel and chrony agreed on 61 of 61 rows again, with the bound applied. Following chrony into not
  synchronized is still unobserved (the remaining part of our XC-609).
- **A pair's `spread` of 0 means "below one float step of the anchored clock"**, not "exact". `at` is POSIX seconds
  near 1.8 × 10⁹, where one step of a double is 2.38 × 10⁻⁷ s. Of 10,000 pairs there, 4,032 read 0, 5,961 one step,
  and the largest 2.62 µs; on our development Mac 8,217 of 10,000 read 0
  (`docs/measurements/dev-machine/2026-12-03-lab-time.md`). Weight a pair by its spread knowing that its floor is one
  step, not zero.

**The open warns** whenever the host clock is not confirmed synchronized, unknown included (code `host clock`,
accepted in every session kind), and the session runs. Nothing on the wire changed.

## What comes later

The other half of XC-288 §3.2, "every state the task entered and left ... and why it left", comes with our engine
build C7, in a file of its own, so the word log's reader never changes (our XC-383).

---

# TOLD, NOT ASKED — a new warning code, `pool-swaps-at-two-objects` (XC-475, 2026-12-03)

> Nothing is asked: a new value in `warnings.jsonl`'s `code`, not a new shape. Your reader carries each accepted
> warning's code as written (`AcceptedWarning`), so it needs no change; this note says what the value means.

- **`pool-swaps-at-two-objects`**: at the run's values, an array could show exactly two objects while the pool of
  pairings held two that swap (blue among red beside red among blue), so a trial of two discs, one of each color, had
  no right answer. A warning in every session kind, never a refusal (the PI, 2026-12-03, "Check the actual settings,
  warn"), accepted at a run's start (`how` `start`) or by whoever made the change that brought it about (`how` `set`).
  Its `detail` names the block, its conditions, the settings that gave two objects and the pairings.

---

# TOLD, NOT ASKED — `RESPONSE_TOUCH`, and each word's `mono` in `words.jsonl` (the kiosk plan's Task 2, 2026-12-06)

> Nothing is asked. Written 2026-12-06 and not yet delivered: it goes with the kiosk's asks (the kiosk plan's Task 20,
> [`superpowers/plans/2026-12-06-kiosk-several-animals.md`](superpowers/plans/2026-12-06-kiosk-several-animals.md)).
> The kiosk design is [`superpowers/specs/2026-12-06-kiosk-several-animals-design.md`](superpowers/specs/2026-12-06-kiosk-several-animals-design.md)
> §5.4 and §5.4a.

- **`RESPONSE_TOUCH`**, a new framework event (`codes.FRAMEWORK_EVENTS`). A kiosk strobes it each time a task's
  `Touched(window)` guard decides on a touch, once per contact. It is a `TaskEvent` (S2 §5.1), so **its number is
  asked of wl-xtasks**, not of you (ADR-0007; our `pending-wl-xtasks-amendments.md`, "OPEN — a code for
  RESPONSE_TOUCH"). No number exists yet, and no session strobes it until one does: the strobe refuses without one
  (`touch.response_touch`). It rides your existing framing, like every `TaskEvent`.
- **`mono` in every word row of `xcon/words.jsonl`.** A word row is now `{"at": float, "mono": float, "n": int,
  "process": int, "word": int}`, keys sorted. The overflow row is unchanged and has no `mono`.
  - `mono` is the host's `CLOCK_MONOTONIC` in seconds, read in the same emit just after `at`, both after the card's
    emit returned, so after the strobe and on the same side of it for every word. Like `at`, **no accuracy is stated
    for it**: its offset from the strobe edge is unmeasured.
  - It is on every session's words, rig and demo included, not only a kiosk's. On a rig nothing else is stamped on
    that clock, and you may ignore it.
  - **Why it is there.** A kiosk's touch panel stamps each touch in the kernel on `CLOCK_MONOTONIC`. wl-xcon sets that
    clock on the device (`EVIOCSCLOCKID`), as agreed with wl-touchtrain on 2026-12-06 (its interface note §6, branch
    `kiosk-design` at `f80f1b9`). On a kiosk, a linear fit of the recorder's strobe stamps against `mono`, over every
    strobe of a session, maps that clock onto the recorder's. Each touch is then placed from its own kernel stamp, and
    `RESPONSE_TOUCH`'s strobe checks the fit.
  - **No record writes a decided touch's own kernel stamp yet.** The world keeps the touch each strobe was for
    (`touch.World.decided`), but no kiosk record row carries it (our XC-657). Until one does, a kiosk's touch is timed by
    its `RESPONSE_TOUCH` strobe alone. The row's shape will be told before it is written.
  - `mono` is not `clock.jsonl`'s `host`, which is `time.time()`. A process's `mono` values have no meaning across a
    reboot.

---

# OPEN — a kiosk session's record: one session number, several animals (the kiosk plan's Task 20, 2026-12-11; XC-678)

> Opened 2026-12-11, written from wl-xcon's kiosk branch `kiosk-design` (built, not yet merged to its `main`); the
> design is [`superpowers/specs/2026-12-06-kiosk-several-animals-design.md`](superpowers/specs/2026-12-06-kiosk-several-animals-design.md)
> §5.5 to §5.7. Read against wl-xpreproc's `origin/main` at `c8c88b8e` (2026-12-11): `contracts/paths.py`,
> `contracts/manifest.py`, `ingest/discover.py`, `events/rigtrials.py`, `events/rigruns.py`, `events/rigrecords.py`,
> `events/rigsession.py` and `schema/core.py`. **No animal works at a kiosk until the branch is built and merged** (the
> PI's D18, kept by wl-touchtrain), so nothing lands before you answer. Yours to accept, amend or refuse. The
> `RESPONSE_TOUCH` note above goes with it.

## The ask

**Say how you will take in a kiosk session: one session number, from the sync box, for a cage session in which
several animals each work in their own lane and drink from one spout.** S13 §5's third candidate is a distinct record
type with `expected_systems` empty. Your `SessionManifest._known` has accepted an empty list since your part 3a (it
refuses only unknown names), and `expects_rig_record` already lands a session on the rig's `DONE` alone. What does not
fit today:

- **`SessionLayout.xcon_dir` is `<sid>/xcon/`.** A kiosk session has none. It has `<sid>/kiosk/` for the shared files,
  and `<sid>/<animal>/xcon/` for each animal that worked or drank, shaped like a one-animal record: `config.json` with
  that animal as `subject`, `trials.jsonl`, `trial_starts.jsonl`, `runs.jsonl`, `welfare_notes.jsonl`,
  `controls.jsonl`, `parameter_changes.jsonl`, `warnings.jsonl`, `refusals.jsonl` and `doses.jsonl`. An animal that
  drank with no lane has a folder holding `doses.jsonl` alone. An animal ID `kiosk` is refused, so no animal's folder
  is `kiosk/`.
- **`SessionManifest.subject` is one string.** A kiosk session has several animals, and who they are is known only
  as they come. A rig's session has had its manifest since 2026-12-13 (our XC-356); a kiosk's writes none until this is
  answered, and the smallest change that would do it is proposed in the last section here.
- **"One record is one wl-xcon session, which is one animal"** (`events/rigruns.py`). On a kiosk, one record is one
  animal's lane in a session several animals share. Each lane's `config.json` names its own animal, so your
  `config.json` check reads each animal's folder as its own.
- **Your runs-and-trials design's "one sync-box recording holds one animal"**, and wl-sync's session-identity
  anti-goal "a session folder holding two animals' records", are what a kiosk session is by the PI's decision of
  2026-12-06 (one kiosk session number; wl-xcon's kiosk design §2). wl-sync is told separately.

Asked: **which pipeline session (or sessions) a kiosk session becomes, and keyed how**; whether you read
`<sid>/<animal>/xcon/` through a layout of its own; and what the manifest names as `subject`. wl-xcon changes its
folders to your answer before any animal records.

## What a kiosk's record adds, beside a rig's

**Codes carry no subject.** So on a kiosk the card's numbers are the session's, and each lane's record maps them:

- **Trial numbers are unique across the whole kiosk session**, one counter for every lane, and equal to the stream's
  `TRIAL_NUMBER`, as on a rig. Each lane line also carries **`trial_in_animal`**, the animal's own count from 1
  (`null` for a trial ended `animal_changed`, which is no trial of that animal's).
- **Run and block numbers on the wire are session-wide counters** (our XC-685 ruling): each lane's own record keeps
  its own run and block numbers, and `kiosk/session.jsonl`'s **`numbered`** rows map them (`animal`, `level`, `own`,
  `wire`). **They have holes**: each restart of `wlx taskd` skips one run and one block number, and its `restarted` row
  says which (**`skipped`**, `{"run": 3, "block": 2}`; added 2026-12-13). **A skipped block number can be on the wire**
  (corrected 2026-12-13; this page said before that skipped numbers never reach it): a block's `BLOCK_START` goes out
  with its first trial and its `numbered` row is written only at that trial's end, so a process killed in that trial
  leaves the number on the wire, framing that trial. The restart then writes that block's `numbered` row itself, with
  the skipped number, **`by`** `{"kind": "system", "name": "taskd"}` and **`trial`**, the `TRIAL_NUMBER` it framed,
  just before its `restarted` row. A skipped run number never reaches the wire: a run's `numbered` row is written
  before its `RUN_START`. Every skipped number with no `numbered` row is a hole.
- **Run and block ends are named by the session log** (added 2026-12-13; your kiosk intake, item 5). On a kiosk
  each lane's run, and its open block, stay open across other animals' trials, so `BLOCK_END` (3) and `RUN_END` (4),
  which carry no number, interleave between lanes. **Each one has an `ended` row** in `kiosk/session.jsonl`:
  `{"kind": "ended", "at", "at_local", "animal", "level", "own", "wire", "word", "process", "n"}`. `level` is `run`
  or `block`, `own` and `wire` the run's or block's own and wire numbers (its `numbered` row's), `word` 3 or 4, and
  `process` and `n` the word's row in `kiosk/words.jsonl`: join there and check `word`. No codec change: the codec
  stays frozen. Whatever ends it has a row: a person's stop, the run's own end (at its animal's next turn), a plan's
  advance (a lone `BLOCK_END`), a person's next or back, the kiosk's End and Ctrl-C at `wlx taskd`. **The End and
  Ctrl-C now close every lane still running** with `BLOCK_END` (if a block is open) and `RUN_END`, then the
  allocation's 4136, as a person's stop does; before 2026-12-13 they sent none. A lane whose own trial Ctrl-C falls in
  sends none, as a rig, and a killed process none at all: its runs stay open on the wire, and the animal's next run
  starts with a new `RUN_START`. `n` is `null` only on a kiosk with no word log yet, which strobes nothing.
- **Each lane's start row names its own task, and the card carries that task's code** (2026-12-13, when the paradigms
  build reached the kiosk): `task` the declared name, `task_file`, `task_code`, `paradigm_home`, `paradigm_also_in` and
  `versions.paradigms` as on a rig ("the paradigms build" section, near the end), and the task word of each `RUN_START`
  and `BLOCK_START` is that lane's task's code, beside the session-wide number. Two lanes may run two tasks, so the
  code changes from one run on the card to the next. `config`, `config_settings`, `config_changed` and
  `versions.config` are always `null`: a lane starts from its animal's assignment, which names no config.
- **No eye-calibration code is ever strobed on a kiosk**: no `TARGET_POSITION` of role 0, no `FIXATION_ACQUIRED` and
  no `FIXATION_END`, whatever a lane's task is (added 2026-12-12, when the codes' build reached this branch). No eye
  tracker reads a kiosk's animal, so a kiosk session has no eye calibration to fit, and their absence is no fault.
- **Each lane line** carries, beside a rig line's fields, `trial_in_animal`, **`identity_source`** (`camera` or
  `staff_asserted`, who confirmed the animal), **`asserted_by`** (the staff member's actor map, or `null`) and
  **`lab_day`**, the Brussels date its trial started on. A rig's line carries none of the four.
- **Two new outcomes**, both ended by the framework, never by a task's edge: **`left`**, the animal walked away
  mid-trial (its own trial, counted as left, not an error); **`animal_changed`**, another animal was confirmed at the
  screen mid-trial (unpaid, and no trial of either animal's). Your `rigtrials` keeps `outcome` as text, so both read;
  your NWB `outcome` column's description names five outcomes and would not explain them.
- **`trials.jsonl` holds `gap` rows**, the one row of that file that is not a trial: `{"kind": "gap", "subject",
  "began", "ended", "began_from", "others", "idle_s", "faults", "pauses", "restarts", "lab_days", "after_trial",
  "before_trial"}`, written before the trial that ends the break: what happened between this animal's trials (other
  animals' trials by animal, idle time, faults, pauses, restarts and lab days crossed). It carries no `index`,
  `run` or `trial_number`, so today your `rigtrials` reports each as a problem line. Read a row whose `kind` is
  `gap` as a break, never a trial.
- **`trial_starts.jsonl` rows carry `at`, `at_local` and `lab_day`** on a kiosk lane; a rig's are byte-identical to
  before.
- **`doses.jsonl`**, each animal's own dose rows, one a line, `kind` and `subject` the file's:
  - **`charged`**, in its earner's file alone: `dose` (the reward's number, one counter per session), `earned_by`,
    `source` and `asserted_by` (how the earner was confirmed), `doses` (pump doses, a whole number), `ml`,
    `lab_day` (the day it was charged), `drinker` (who was seen drinking, or `null`), `at`, `at_local`, and
    **`pump_raised: true` when the pump raised giving it**;
  - **`attributed`**, who drank it, in its earner's file and, when another animal drank it, in the drinker's too:
    `dose`, `earned_by`, `received_by`, `basis` (`seen_drinking`, `credited_to_earner` or `unattributed`),
    `identity_source`, `asserted_by`, `by`, `ml`, `doses`, `lab_day`, `at`, `at_local`.
  - Earned is read from `charged` rows, received from `attributed` rows whose `received_by` is the file's animal, so
    a reward two files hold counts once in each sum. **De-duplicate on `(kind, dose)`**: a row whose write raised is
    written again.
  - **A raised dose is marked on its `charged` row only, not on its `attributed` row** (wl-xcon's Task 19 review,
    m8). A reader summing `attributed` rows alone counts water the animal did not get as received: join on `dose`
    and leave out every dose whose `charged` row says `pump_raised`. That is the PI's ruling of 2026-12-11 (*"Don't
    count it"*): a dose the pump raised on is not received water. A drinker's file that holds only the `attributed`
    row (another animal earned it) has no `charged` row to join; the earner's file and `kiosk/session.jsonl` hold
    it.
  - **A dose a kill or a power cut left uncertain** (added 2026-12-13; the PI, that day, asked in the UI) is marked
    **`uncertain: true`** on its `charged` row, beside `pump_raised: true`, and on its `attributed` row. Nobody knows
    whether it was given. The restart wrote both rows, with the dose's own instant in the `charged` row's `at` and
    the number of the trial that earned it in **`trial_number`**, which no other dose row carries. It is credited to
    its earner (`credited_to_earner`) unless staff had said who was drinking. **A reader that does not know the mark**
    and leaves out `pump_raised` doses, as asked above, still counts received water right, and misses only that this
    water may have been drunk. The trial itself may have no line in `trials.jsonl`: it died with the process.
  - A manual reward nobody was seen drinking (`unattributed`) is in no animal's file, only in the session log. **On
    a kiosk `MANUAL_REWARD` names no animal**: the strobe carries no subject, and who drank it is the session log's
    `attributed` row.
- **`kiosk/session.jsonl`**, the session log, one row a line with `kind`, `at` and `at_local`: `opened`, `closed`,
  `seen`, `unknown_face`, `swap`, `lane_opened`, `lane_refused`, `lane_paused`, `lane_resumed`, `lane_stopped`
  (`fault: true` when a fault stopped it), `assignment_edit`, `fault`, `fault_cleared`, `restarted`,
  `restart_acknowledged`, `lab_day`, `assertion`, `scale`, `calibration`, `manual_reward`, `charged`, `attributed`,
  `service_stopped`, `numbered`, `ended`, `lane_row` and `mended`. Among them:
  - **`lab_day` rows**, one at each Brussels midnight the session crosses, `day` and, after a restart whose down time
    crossed midnight, the days it `entered`;
  - **`lane_row` rows**: an animal's row its own file refused, carried in order (`animal`, `file`, `row`). **The
    reader's rule** (`record.whole_lines`): a file's rows are its own, then the log's `lane_row` rows for that animal
    and file after the last `fault_cleared` naming it, less those the file already ends with; exact where rows are
    distinct (`trials.jsonl`, `trial_starts.jsonl`, `runs.jsonl`). The `closed` row's `behind` names the files an End
    left short, and a later session's **`mended`** row (the closed session, the animal, the rows written per file)
    says the file was made whole;
  - `fault` and `fault_cleared` rows of two kinds: a **pause** of the whole kiosk (`source`, `pauses: true`), or an
    animal's own **file** that cannot be written (`animal`, `file`), which pauses nothing.
- **`kiosk/words.jsonl` and `kiosk/clock.jsonl`**, the card's words and the process's clock pairs, in the shapes you
  accepted for `xcon/` (lab time), one pair for the whole kiosk, every word's `mono` among them (the note above).
- **`kiosk/dose_intents.jsonl`** (added 2026-12-13), **each dose as it was about to be given**, one line a dose,
  synced before the pump is told: `kind` (`dose`), `dose`, `at`, `at_local`, `lab_day`, `earned_by`, `source`,
  `asserted_by`, `drinker`, `doses`, `ml`, `trial_number` (`null` for a manual reward) and, for a manual reward,
  `press`, the fields of its `manual_reward` row. **It is what a restart mends the session log from, and never a
  count of water**: nearly every dose in it has its `charged` row too, and one the pump refused is in it as well. **A
  reader that does not know it** misses nothing once the kiosk has restarted. If a kiosk was killed and never
  started again, the doses of its last trial are in this file alone, so water the animal may have had is missing
  from your figures: a `dose` here that no `charged` row of `kiosk/session.jsonl` that can be read names is uncertain,
  charged and not received. The `restarted` row carries **`uncertain`**, the doses that restart found (`dose`, `earned_by`, `ml`), only
  when there were any.
- **New `system` actors**, `{"kind": "system", "name": ...}` as build E's `display`: **`taskd`** (a restart's own
  rows: its `restarted` row, the rewards it credits, the lanes it resumes), **`kiosk`** (a fault at a kiosk's
  boundary), and **`identity`**, **`camera`**, **`touch`**, **`pump`**, **`reservoir`** and, since 2026-12-12,
  **`bridge`** (each pause by its source). Your `by_kind` and `by_name` columns take them as text, so nothing breaks; the names are told so a count
  of "the rig's own pauses" can tell them apart.

- **On a kiosk that runs on the USB bridge** (added 2026-12-12, with the kiosk plan's Task 21), two more kinds of file
  in `kiosk/`:
  - **`bridge.jsonl`**, the bridge's own log, one row a line with `kind`, `at`, `at_local`, `mono` and `process`, the
    number `words.jsonl` and `clock.jsonl` give the process that wrote it. Its `session` rows with `open: true` carry
    the `CLOCK_MONOTONIC` instant each of the bridge's sessions was opened, and `run`, that session's number **within
    its process: each process counts from 1, so after a restart only `process` and `run` together name one**. It is
    what wl-touchtrain's note §7 pairs the scale's samples with the recorder's edges by. An
    `unsent` row names a word the recorder never got though `words.jsonl` has it, an `unanswered` row a frame whose
    answer never came, and an `in_doubt` row doses the bridge acknowledged and may not have given, which the
    recorder's witness line decides (our XC-694);
  - **`scale-YYYY-MM-DD.jsonl`**, the scale's raw samples, a file per Brussels day: each line a stretch of one `run`
    of one `process` (join both to `bridge.jsonl`'s) from index `first`, its codes in `ch0` (the drip catch) and `ch1`, with no index missing inside a line. No grams:
    no scale calibration is in the session's snapshot yet (our XC-693). The session log's `scale` rows say what each
    file gained.

Nothing above is strobed differently from a rig, beyond `RESPONSE_TOUCH` and the session-wide numbering.


# OPEN — the eye maps a session puts in force, and the eyes it used (the eye-calibration block's Task 8, 2026-12-13)

> From wl-xcon, on branch `calibration-block`. The design is
> [`superpowers/specs/2026-12-12-eye-calibration-block-design.md`](superpowers/specs/2026-12-12-eye-calibration-block-design.md)
> §6 and §12. Read against your `wl_preproc/eye/xcon.py` (`read_xcon_map`) and `eye/calibration.py`
> (`OnlineCalibration`) as vendored in our tests. Yours to accept, amend or refuse.

A session with gaze now starts with a block of up to nineteen dots, played by the rig's own trial loop, and the map it
makes is put in force for the tasks after it. A day after the first, the block starts from the last session's map,
shifted on its first held center. A map may change in mid-session: a rerun of the block, a person's choice after a
poor result, a shift.

## What we write

- **`xcon/eye_calibration.yaml`, as before, by your reader's keys only**, rewritten whole through a temporary name at
  each change, so it always holds the map in force at the session's end with its shift folded in. An eye whose map is
  poor is left out unless a person started anyway; with no usable eye there is no file. It is the folder's one `.yaml`.
- **`xcon/eye_maps.jsonl` (new)**, one row per version and per decision, each with `row`, `version` (the map in force
  after it), `was`, `at` (the anchored clock), `at_local`, `trial_number`, `by`, `why`, `source`, `speed_hz` and
  `optical_setup` (`"not stated"` where the tracker does not say), and `view`. By `row`:
  - `map`: `carried` (true for the map an earlier session left, put in force as this one starts and used unshifted
    until the block runs), `carried_from` (null, or for a carried map the `session` it was judged in and each eye's word
    then, `left` and `right`; an eye refused then has no map here), and per eye under `left` and `right` (null for an eye with no map), `kind` (`affine` or `second_order`), the map's
    `x` and `y` coefficients, `offset`, `quality`, `miss_deg` for both kinds (held-out error, true degrees),
    `conditioning`, `rms_residual_deg`, `n_points`, and every hold with its `dot`, `raw`, `good`, `why`, `by_hand` and
    `trial_number`;
  - `shift`: per eye, `offset` (this shift) and `net` (the map's whole shift since it was fitted), and the `fixations`
    it was measured on. A shift for drift (the block's Task 10, the design's §8) lists each central fixation it came
    from, with its `trial_number`, `at`, `point`, `hold_s`, the eye's median `gaze` from `FIXATION_ACQUIRED` to
    `FIXATION_END` and its `offset` from the point; its `by` is the person, or `{"kind": "system", "name":
    "automatic"}` for automatic correction, and its `trial_number` the last fixation's;
  - `choice`: a person's `choice` after a poor result (`repeat`, `simpler`, `last` or `anyway`) and the `scores` it was
    made on;
  - `setting`: one of the block's settings, or drift's, changed, `name`, `was` and `now`;
  - `switch`: automatic drift correction turned on or off, `name` `"automatic"`, `was` and `now` (`"on"` or `"off"`);
  - `unused`: the run stopped while a poor map awaited a choice, or with no eye the tasks could use, so that map, `left_out`, is not used, and the map in
    force before it is put back as this row's `version`, whole as a `map` row holds it (with `anyway`, `carried` and `carried_from`;
    no eye's `kind` where no map was in force). Gaze after it is read through the map put back.
- **`xcon/eyes_used.jsonl` (new)**, between trials only: for each trial of a session with gaze, each change of the eyes
  used (`eyes` `both`, `left`, `right` or `none`, and `why`), at its `frame` of the trial (1 at its `TRIAL_START`) and
  `at` on the anchored clock (`at_from` `"frame"`, the trial's start plus the frame period per frame), then a `none` row
  as it ends; `incomplete_from` where its changes were cut short. Each row holds until the next.
- **Every trial's line gains `mapping_version`**: the map in force as the trial started, `0` while no map is in force,
  and null in a session with no gaze. A block's own trials cite the map they ran on.

## The ask

1. **Set `GAZE_CALIBRATION_TASK_CODE` to 101** (wl-xtasks' `gaze_calibration`, 2026-12-23). The session-start run's
   `RUN_START` and `BLOCK_START` carry it; a rerun's dots (ask 2) open no block, so nothing there does. With it set,
   your decoder and assembler and `is_calibration_block` read our session's first block as a calibration and its task's
   as none (`tests/test_calibration_session.py`).
2. **Accept trials between `CALIBRATION_START` (258) and `CALIBRATION_END` (259) that belong to no block of the
   running task** (built in the eye-calibration block's Task 11, 2026-12-13, against your conditions). A person may run
   the dots again in the middle of a task: the rig steps aside at a boundary inside the task's open block and comes
   back to the same place. 258 goes out just before the first rerun trial's `TRIAL_START`, 259 just after the last
   one's `TRIAL_END`, both inside the task's open block, with no `BLOCK_START` or `BLOCK_END` between: a person's
   block move sent meanwhile is held until after 259. A stop or a welfare limit in the middle still sends 259 (all but a
   dead process). The task's next trial follows in the same block.
3. **Read `eye_maps.jsonl`.** You fit one map per eye for the whole session; a rerun, a choice or a shift in
   mid-session changes the map the rig scored the trials after it through, and each trial says which.
4. **Consider choosing the kind of map by held-out error**, as the rig does (`miss_deg` in each `map` row), not by the
   fit's own residual.
5. **Know of the new trial keys, `mapping_version` and `interlude`, and the two files.** A rerun's trials (ask 2) are
   lines of `trials.jsonl` like any trial's, with every key a trial's line has, and:
   - `interlude`: `"eye_calibration"`; only such a line has the key;
   - `index`: −1, since the run's own index does not move; `run`: the run that stepped aside, never 0;
   - `block` and `condition`: null; `params`: an object, the dot's `target_x`, `target_y` and `cal_window` among it;
   - `trial_number`: the session's next, unique across it; `trial_in_task`: the calibration task's own count; every
     other place (`trial_in_run`, `trial_in_block`, `block_in_*`, `run_in_*`, `task_in_session`): 0;
   - `fluid_ml`: what the dot paid, from `reward_calibration`, counted in the session's fluid as any trial's;
   - `mapping_version`: the map in force, which a rerun does not change.

   The run's end row's `presentations` leaves them out. When the rerun ends, its new map is not put in force: the old,
   with its shift, and the new are both scored on its holds, and `eye_maps.jsonl` gets a `choice` row, `choice`
   `use_new` or `keep_old`, `why` `"a rerun's new map beside the old"`, its `scores` `{"old": {eye: {quality,
   miss_deg}}, "new": {...}}`, and no new version. Neither touches an earlier `anyway`. A `use_new` is followed by a
   `map` row, the new version, net shift zero, whose holds' `trial_number`s are the rerun's interlude trials: that is
   how a rerun's map is told from the block's passes.

## Two more facts, told 2026-12-23

- **Read a dot's gaze from the end of its hold, not from all of it.** The block's window is wide (4°), so
  `FIXATION_ACQUIRED` can come while the eye is still on the dot before, where that dot lies inside this one's window.
  The rig reads the median of the hold's last 0.3 s, and refuses a hold that is not steady. **A fixation's `at` in a
  `shift` row is the instant of the boundary after its trial**, not of the fixation: join on its `trial_number`.
- **The calibration key's presses are `controls.jsonl` rows of kind `by_hand`**: `at`, `frame` (null between trials),
  `accepted`, and `how`: `accepted`, or why it paid nothing (`before`, pressed before the dot was up; `between`,
  `paused`, `not_waiting`, `no_key`, `again`, `outside`, `unread`). A dot accepted by key has no `FIXATION_ACQUIRED` of its own to
  rely on; its trial is `correct` all the same, and its hold in `eye_maps.jsonl` says `by_hand`.

**The demo session you asked for** (your `docs/pending-wl-xcon-amendments.md`, "A 9-point calibration demo"; the block
is nineteen dots, not nine): `python3 tools/calibration_session.py OUT`, run from a wl-xcon checkout, writes a closed
session folder with its manifest and `DONE` (animal `testmonk`, `config.json`'s `demo` with `gaze` `"simulated
optics"`), holding a whole block, code 101, and a task run on its map; and beside it `optics.json`, each eye's true
optics, and `samples.jsonl`, every raw sample (both reflections of each eye, 240 a second) on the clock of
`words.jsonl`'s `at`, with where the eyes truly looked. Since 2026-12-23 `p4` lies at a plausible place in each eye's
image, never at zero, both reflections swaying with the head, so read P1 less P4; and a few 25 ms stretches are lost, in
one eye or both: `valid` false, `why` `"no P1"` or `"P4 lost"`, both reflections null. It is all simulated, and names no
person or computer. **Since 2026-12-24 it also holds a drift shift and a rerun ending in `use_new`** (your ask of that
day): the raw signal steps twice in the task, both eyes alike, and `optics.json`'s `drift` says from which sample
(`from_n`, `at`) and by how much; from there on the raw vector is the optics' of `looked` plus `total_deg`. The first is
corrected by a `shift`, the second by the rerun's `map`, after its `choice`; the task's trials cite each version in turn.

---

# ANSWERED 2026-12-03 (built and merged at wl-preproc `main` `7051ea2`) — the paradigms build: task codes 100-255, a calibration block by its code, and each run's task, paradigms, config and versions

Written 2026-12-03 by the paradigms build's Task 10, after the fact. **wl-preproc read the ask in the design itself**
(wl-xcon's `docs/superpowers/specs/2026-12-02-paradigms-design.md`, §3.2, §3.5, §5.9, §5.10 and §5.13.1, at `ec4315fc`),
built it on its branch `feat/paradigms` and merged it to its `main` as `7051ea2` ("Merge feat/paradigms: task codes 1-7
retired; each run's paradigm and config read, listed and published", 2026-12-03); its handover's section "2026-12-03:
your paradigm asks (§5.13.1), built" says what it did, and its design is its own
`docs/superpowers/specs/2026-12-03-paradigms-design.md`. **This section records the ask and wl-xcon's side as built**,
each field checked against wl-xcon's `paradigms` branch at the commit that adds this section (the record's code is
Task 8's, `60370c23`, unchanged since). The paradigms build's Task 8 checked the names and shapes it writes against
wl-preproc's `wl_preproc/events/rigruns.py` at `e94e2c3` (`_PARADIGM_START`, `_PARADIGM_VERSIONS`, `_changed`), which is
in `7051ea2`. Nothing here is open with wl-preproc except what its last subsection names.

## The asks, and what wl-preproc built

1. **`TaskTypeCode` 1-7 renumbered in place** (the PI's answer 5b). **Built**: 1-7 are retired (`contracts/events.py`,
   `TaskTypeCode`'s docstring names each); the class mirrors only codes wl-xtasks allocates, none yet; `NO_TASK_CODE` is
   0 and `TASK_CODES` is `range(100, 256)`; a code not mirrored is read and listed as its number, and a run is named by
   the record's `task`, else by its code.
2. **A calibration block by the gaze-calibration task's code**, not by the record's paradigm. **Built**:
   `GAZE_CALIBRATION_TASK_CODE`, `None` until wl-xtasks allocates it (`schema/eye.py::is_calibration_block`), so until
   then no block is a calibration block by its code; `CALIBRATION_START` and `CALIBRATION_END` (`TaskEvent` 258, 259)
   mark calibration epochs inside any task, as before.
3. **The new start-row and end-row fields read** (`events/rigruns.py`), each optional, and `task` as a declared name
   where `task_file` is present. **Built**: a start row with `task_file` is the new form; its `task_code` is
   cross-checked against the run's strobed `RUN_START` code, a difference a note in the NWB file; a malformed
   `config_changed` is read as none and reported; a field the new form should carry but omits is read as null and
   reported; a `paradigm_also_in` that is not a list of text is none, and said.
4. **Carried in the landed-session listing.** **Built**: `ListedRun` (`docs/schemas/session_listing.json`) gains
   `task_file`, `paradigm_home`, `paradigm_also_in`, `config`, `config_version`, `config_settings`,
   `config_changed_at_start`, `config_changed_at_end`, `paradigm_versions` and `part_versions`, each defaulting to
   null; `task`, `task_code` and `task_hash` stay. The names are the ones proposed, with `config_settings` added by
   wl-preproc. The NWB file's runs table carries them too.

## What wl-xcon writes

**A run's start row** (`runs.jsonl`, `record.run_row("start", ...)`, written by `taskd.Session.run`):

| Field | Value |
|---|---|
| `task` | **the task's declared name** (`Task.name`), or its file's stem for a task declaring none. Was the path given |
| `task_file` | the path the run was given, as `task` held until now: under the rig service, `--tasks`' directory joined with the file name the console sent (`str(Path)`); under `wlx run`, the path on its command line. **Written on every new start row and on no older one**, so its presence marks the new form |
| `task_code` | the code the run's `RUN_START` and each `BLOCK_START` carry (`Task.code`), 0 for a task declaring none |
| `paradigm_home` | the home paradigm's name as the version that ran declared it (`Task.home`), or null for none |
| `paradigm_also_in` | the also-in paradigms' names as declared (`Task.also_in`, in declared order), `[]` for none |
| `config` | the config's name, or null for a run started on the task's own starting values |
| `config_settings` | the config's settings as read at the start, `{setting: value}` (a number or a word), or null |
| `config_changed` | `[{"name", "config", "run"}]`, sorted by `name`: each of the task's settings (`Task.params`) whose session-level starting value, as the row's `resolved` writes it, differs from the config's own value, else from the task's start; `config` that value, `run` the run's (null where a side holds none). Compared in the record's form (`canonical(..., every_field=True)`), so a config's `1` and a run's `1.0` are no change. A condition's or block's own per-trial values are not compared. **Null with no config**; `[]` when nothing differs |
| `versions` | as before, `{"task": <content hash>, "allocation": <path>}`, plus `"config"`: the config's version (`"sha256:..."`) or null; `"paradigms"`: `{name: version or null}` for the home and each also-in, null where the rig could not read the paradigm's file (the run's `paradigm-unread` warning says why), `{}` for a task declaring none; and `"parts"`: `{name: version}` for every part the task's load read, a part only another part imported among them, `{}` for a task importing none |

A run with no config writes exactly `"config": null`, `"config_settings": null`, `"config_changed": null` and
`versions.config` null: null means "started from no config", never "unknown"; an older row has no `task_file` and
simply lacks the fields.

**A run's end row** gains **`config_changed`**, the same shape, compared at the run's values when it ended; null with no
config. A value changed and changed back is not in it; every live move stays one row of `parameter_changes.jsonl`
(`record.change`), which gains no field (its writers sit on the welfare-listed `Session.set`'s path; a change row joins
its run's config through `run`).

**Elsewhere**: each `trial_starts.jsonl` line's `task` is the declared name (the file's stem for none), as the session's
levels key on it. `RUN_START` (`0x8006`) and `BLOCK_START` (`0x8002`) carry `task.code` as their second word where they
carried `UNALLOCATED_TASK_CODE` (0); nothing else in either escape changed, and code 100 round-trips through
`decode_stream` and `assemble` (wl-xcon's `tests/test_rig_names.py`).

**Versions' forms**: a task's is `declarations.content_hash`, unchanged, a name, title, designer, design document, code or
also-in moving none and a home moving it; a part's is `"sha256:"` and the hex digest of its file's bytes; a config's
hashes `{"format": 1, "task", "settings"}` (a number as a float), a paradigm's `{"format": 1, "summary", "description",
"knowledge", "design_considerations"}`, each JSON with sorted keys, no spaces, ASCII (ADR-0014).

## What is left with wl-preproc

- **The gaze-calibration task's code: 101**, `gaze_calibration`, allocated 2026-12-23 on wl-xtasks' branch
  `calibration-block` (its handover asked: "Please send the code when it is allocated"). Until
  `GAZE_CALIBRATION_TASK_CODE` holds it no block is a calibration block by its code. Our XC-618.
- **Mirroring each code wl-xtasks allocates** in `TaskTypeCode`, the pop-out search's 100 first (at wl-xtasks' second
  migration commit, the design §5.12); a code not mirrored is listed as its number meanwhile. Our XC-618.
- **A real `runs.jsonl`** from a run of this build, which wl-preproc compares against its fixtures once our build lands
  (its handover: "Any difference is a follow-up"). Our XC-619.

---

# TOLD 2026-12-13: `session_manifest.yaml` and `xcon/DONE` are written (XC-356), and what a kiosk needs (XC-678)

> Built on wl-xcon's branch `session-manifest`, on top of `kiosk-design`; neither is on its `main` yet. Read against
> your `main` at `2bf19f91` (2026-12-13). [Our design](superpowers/specs/2026-12-13-session-manifest-design.md). The
> tests take real sessions through your own `scan_once` and verifier (`tests/test_handoff.py`), your database stood in
> for.

**What you can rely on.**

- **Both files in every session a rig runs.** The manifest is there from the session's open; `xcon/DONE` comes once,
  after the animal's return is recorded and the sync box has answered to the close, with the size and BLAKE3 of every
  file in `xcon/`. Nothing it lists changes afterward. A session stopped in mid-course has no `DONE` until it is closed.
- **`DONE` leaves out** names starting with a dot and any SQLite file (`.sqlite`, `.sqlite3`, `.db`, and their `-wal`,
  `-shm` and `-journal`): the training-records agent's file is built, and built again, after the close (XC-357).
- **`xcon/config.json` has a new key, `manifest`**, holding what the manifest says, so the file can be made again from
  the record. Your `config.json` check reads past it.
- **`rig` is `""` until a rig is named** in its rig file (our XC-741), which your lag correction reads as no rig.
  **`stimulus_calibration_id` is null** for a session on the sRGB standard, which nobody measured.
- **`xgaze` (`xeyes` before) is never listed** until your `SYSTEMS` has it.
- **A demo** writes both, `expected_systems` empty, and `config.json`'s `demo` key still marks it. **Its own ID,
  `demo-YYYYMMDD-HHMMSS`, is no session number, so you quarantine such a folder as `manifest_invalid`.** A demo meant for
  you is numbered `YYYY-MM-DD_00`, which the sync box never gives. Say if you would rather take `demo-` IDs.
- **After a repair by hand**, `wlx hand-over --again <folder>` writes `DONE` anew. You keep what you landed before it.

**The smallest change that would take in a kiosk session** (proposed; yours to accept, amend or refuse). One pipeline
session per animal, so your key, `(subject, session_datetime)`, and "one record is one animal" both stand:

1. **`SessionManifest` gains one optional field, `animal_folder: str | None = None`**: one folder name, no slash. Its
   default leaves every manifest as it is. We would write one manifest per animal, at
   `<sid>/<animal>/session_manifest.yaml`: the kiosk's one `session_id`, that animal as `subject`, and `animal_folder`
   naming its folder.
2. **The watcher looks one folder deeper** in a session folder that has a `kiosk/` and no manifest of its own. There
   `session_id` is compared with the parent folder's name, and `animal_folder` with the folder's.
3. **`SessionLayout` takes `animal_folder`**: `xcon_dir` is then `<sid>/<animal>/xcon/`, and every system's folder stays
   `<sid>/<system>/`, shared by the kiosk's animals.
4. **`expects_rig_record` then waits for two markers**: the animal's `xcon/DONE`, and one `kiosk/DONE` (`system: kiosk`)
   for the shared files, since the `numbered` rows that map the wire's numbers are in `kiosk/session.jsonl`.

An animal that drank with no lane has a folder of `doses.jsonl` alone: we would write it no manifest, unless you want
one. What stays yours: a shared recording is then landed once per animal, with that session's trials picked out by the
animal's own trial numbers. **Until this is answered a kiosk session writes neither file, and the kiosk's open form says
that the pipeline can't take it in yet.**

# TOLD 2026-12-20: a kiosk session is handed over as your kiosk intake design asks (XC-678), and one ask

> Built on wl-xcon's branch `session-manifest`, after `kiosk-design` merged to its `main`; not yet on its `main`.
> Read against your `main` at `94265e61` (2026-12-20): your design
> `docs/superpowers/specs/2026-12-13-kiosk-intake-design.md` §5, items 1, 2 and 4, `contracts/manifest.py`,
> `contracts/done.py`, `ingest/kiosk.py`, `ingest/watcher.py` and `archive/kiosk.py`. Our tests take simulated kiosk
> sessions through your own `scan_once`, `check_animal`, `unlisted_files` and `drinker_folders`
> (`tests/test_handoff.py`), your database stood in for.

**What you can rely on.**

- **One manifest per animal that had a lane**, at `<sid>/<animal>/session_manifest.yaml`: the kiosk's one `session_id`
  (the folder's name), that animal as `subject`, `animal_folder` its folder, `expects_rig_record` true. `started_at` is
  the kiosk session's open, the `opened` row's `at`, for every animal, so it agrees with the sync box's first barcode
  and with your `day_start`. Each lane's `config.json` holds it under `manifest`, as a rig's does. A rig's manifest has
  no `animal_folder` key.
- **`expected_systems` is `["syncbox"]` when the kiosk's sync module runs**, as on a rig: the rig file ticks it and the
  box is not our simulator. A demo kiosk lists none.
- **An animal's own `xcon/DONE`**, a drinker's too, since your `unlisted_files` wants every file under a marker; and
  **one `kiosk/DONE`** (`system: kiosk`), every file under `kiosk/` with its size and BLAKE3. All are written after the
  session log's `closed` row and the sync box's answer to the close, on the idle passes after the End.
- **A drinker with no lane gets no manifest.**
- **An animal whose record is behind at the End gets its manifest and no `DONE`** (your §5.7): a lane file the `closed`
  row's `behind` lists, or a `doses.jsonl` an unanswered `fault` row names that lacks a dose row of the animal's the
  session log holds (a restart rebuilds it, with no `fault_cleared` row). Its next kiosk lane mends the lane files as
  it reads its stage carry; the next End hands the old session over then. Declaring a shortfall final from the console
  is not built (our XC-660), and nothing mends a `doses.jsonl` after its close.
- **Every regular file is listed**, a name starting with a dot among them (your §5 item 4, "every file"), in a rig's
  `xcon/DONE` too, but SQLite files (the XC-288 agent's, rebuilt after the close; none is written at a kiosk yet, our
  XC-791). Our own temporary file a power cut left is removed first and said in that folder's `handoff.jsonl`, which
  is listed. A folder holding a link gets no `DONE`, and the console names the link.

**One ask (our XC-790).** Your `drinker_folders` takes an animal for a drinker only when the `opened` row's `roster`
names it. **The roster is empty by default**, meaning any enrolled face may work (our kiosk design §5.8), so at a kiosk
opened as it stands no drinker is ever one by your rule, and its folder keeps the kiosk folder from being freed (your
`archive/kiosk.py`). Would you read an empty roster as the `opened` row's `enrolled`, which it always carries?

**Done (2026-12-20):** wl-xpreproc merged it as 7e0f6f7c: `drinker_folders` takes the kiosk's group as the `opened` row's `enrolled` together with its `roster`. XC-790 is closed.

# OPEN — the reward structure: each reward's size, why and cap on the trial line (the reward structure plan's Task 9, 2026-12-19; XC-451)

> Opened 2026-12-19 (the reward structure's §14 and §20), written 2026-12-20 from wl-xcon's branch
> `reward-structure-design` (built through its Task 9, not yet merged to its `main`); the designs are
> [`superpowers/specs/2026-12-19-reward-structure-design.md`](superpowers/specs/2026-12-19-reward-structure-design.md)
> §5, §9, §11, §13 and [`superpowers/specs/2026-12-19-token-economy-design.md`](superpowers/specs/2026-12-19-token-economy-design.md)
> §10, approved by the PI 2026-12-19. Read against wl-xpreproc's `main` at `1df20ebf` (2026-12-20):
> `events/rigtrials.py` (`OPTIONAL`, `RigTrial`, `read_rig_trials`) and `nwb/trial_record.py` (`fluid_ml`'s column).
> Your reader passes over a key it does not name, so every line written today reads as before: nothing breaks while
> you decide. Yours to accept, amend or refuse.

## What changes on our side

**Every trial line gains four keys** (`SessionRecord.trial`), each optional to you, since a line written before this
build has none of them:

- **`reward_sizes`**, `"animal"` or `"task"`: whose amounts the task's sizes are, the animal's limits' or the task's
  own (§5). A task declaring nothing is `"animal"`.
- **`rewards`**, a list, one map per reward the trial paid, in the order paid, `[]` for none. Each map's keys (written
  sorted, as every map on the line):
  - `size`, the size's name (`reward_correct`, `jackpot`, ...), the one actually paid where a rule picked it;
  - `kind`, `"animal"` or `"task"`, as `reward_sizes`;
  - `why`, what chose it: `default`, `named` (a `Reward` naming that size), `condition <name>`, `chance 1 in <N>`,
    `streak of <K>`, `schedule every <N>`, `schedule every <T> s`, `schedule list`; `exchange` (tokens, since this
    build's Task 16: an exchange paid at the trial's boundary, after its outcome and before its line);
  - `ml`, the mL paid; `uncapped_ml`, the amount asked before any cap; `exact_ml`, after the cap and before rounding
    down to whole doses; `capped`, true where the size's maximum cut it;
  - `doses`, whole doses, or null where the session has no dose calibration (a chair rig until the Rust engine);
  - `form`, `"pour"` or `"pulses"`; `groups`, the doses in each group (`[]` with no calibration); `gap_s` and
    `delay_s`, in seconds (both 0 on the Python loop);
  - `at`, when it was earned, on the session's wall clock, as `last_reward_at` is.
- **`task_amounts_changed`**, `true` on every line from the first trial a person's change to a task's own amount
  applied to (§9), for the rest of the session. **Absent** on every other line, never `false`.
- **`pour_wait_s`**, how long the trial's start waited for the previous pour (§12), in seconds: `0.0` when the pump
  had nothing left to give; **null** on a kiosk lane's line, whose wait is not yet carried to the lane (its Task 12,
  2026-12-20). A wait past its bound pauses the session as the rig, `by` `{"kind": "system", "name": "pump"}` on the
  `pause` control row (as the display's pause is), with a new `warnings.jsonl` row, `code` `"pour unfinished"`, `how`
  `"pump"`, by the same system, its text the sentence the feed shows: "the pump has not finished the last reward
  after N s; nothing more is commanded until it has". A kiosk's is its `fault` row, `by` the same.
- **`run_s`** (this build's Task 13, 2026-12-20), the run clock a timed reward schedule reads (`schedule every <T>
  s`), at the trial's end, in seconds: frames at the frame period and each interval between trials since the run's
  start or, in a run that went on from one its process stopped in, since that run's start. Not a wall time; null on
  a line written without one. A resume reads it to put the clock where it was.
- **Two new `warnings.jsonl` codes** (this build's Task 13; values, not shapes): `"reward capped"`, a size its maximum
  caps, and `"reward pays no dose"`, a size below one dose at a kiosk's calibration. Each is accepted with the run's
  other warnings at its start (`how` `"start"`), by the person who set the value that caused it (`how` `"set"`), or,
  where a raised base capped a linked size between trials, at that boundary by nobody (`how` `"boundary"`, `by`
  null). A delay past 10 s set live is accepted as `"long-reward-delay"`, `how` `"set"`.
- **`tokens`** (this build's Task 15; token §10), on every line, **null for a task declaring no tokens**: `{"start":
  int, "end": int, "changes": [...]}`, the run's token balance as the trial started and as its line is written, and
  the trial's changes in order, each `{"kind", "count", "reason", "frame"}`. `kind` is `gain`, `loss`, `exchange`
  (since the build's Task 16) or `refused` (a change the maximum balance, or a task allowing no debt, did not take);
  `count` is signed, a gain above 0 and a loss below, and for `refused` the part not taken; `reason` is
  `action:<name>` for a `Token` on an edge, named by the `Token` (since Task 16; `action` before), an outcome's value
  (`correct`) or `condition:<name>` for the task's rules at the trial's end, and for an exchange what triggered it,
  `every <N> trials`, `end of block`, or both joined by ` and `; `frame` is the trial's frame it happened on (a rule's:
  the trial's last; an exchange's null, at the boundary). An exchange's change adds `spent` and `kept`, and its count
  is minus `spent`. Every change but a refused one sums to `end - start`; a hand token given between trials is
  no line's (its row will be `controls.jsonl`'s, below), so a line's `start` is the line before's `end` plus the hand
  tokens between them.
- **The run's end row** (`runs.jsonl`, this build's Task 15) of a task declaring tokens gains **`token_balance`**, the
  balance as the run ended, and **`lost_at_end`**, how many tokens were lost with it (0 when it ended at or below
  zero), no fluid paid for them; both absent from every other end row. A run that goes on from one its process
  stopped in keeps its balance (since the build's Task 16): its start row's `tokens_from`, below.
- **One more `warnings.jsonl` code** (this build's Task 15): `"token debt"`, "<animal>'s token balance has been at or
  below zero for <N> trials", accepted at the boundary by nobody (`how` `"boundary"`, `by` null), a warning only.
- **And one more** (2026-12-21, XC-871): `"exchange no room"`, on a kiosk lane whose largest reward and largest token
  exchange together pass the pump's 15-dose queue, naming both sizes, accepted with the run's other warnings at its
  start (`how` `"start"`); a warning only.

**`fluid_ml` is unchanged in meaning**: the trial's whole commanded difference. It equals the sum of its `rewards[].ml`
on every line (a 500-trial simulated test and the session fuzzer's I23 hold them equal, within 1e-9 mL). `params` never
carries a size or a reward setting.

**The run's start row** (`runs.jsonl`) gains **`rewards`**, the declaration as the run starts: `kind`; `default` (the
size a trial pays when no rule picks another); `sizes`, in the task's order, each with its `size`, the amount it pays
as the run starts (`ml`, `uncapped_ml`, `exact_ml`, `capped`, `doses`), its `maximum` and `unit` from the animal's
limits, its `base` and `multiple` (null where it is not linked to another size), `form`, `groups`, `gap_s`,
`delay_s`; and `rules`, in order, each `{"rule": name, "kind": "condition" | "chance" | "streak" | "schedule",
"size": ... (or "pays": {condition: size} for a condition rule), "settings": {field: value}}`, its settings as in force
then (`one_in`, `after`, `every`, `every_s`, `trials:<block>` as a space-separated word of places). After the token
build it gains **`tokens`**, the token declaration (token §10). **A run that goes on from one its process stopped in**
(this build's Task 13) also gains **`reward_rules_from`**, what its reward rules carried: `seed` and `run` (whose
chances it draws, the first run of a chain of restarts), `paid_in_row`, `paid_trials`, `run_s` and
`last_timed_pick_s` (null before a timed pick); absent on every other start row. **Every start row of a run of a task
declaring tokens** (this build's Task 16) gains **`tokens_from`**, `{"balance": int, "completed": int}`: the balance
its bank starts at and the completed trials its every-N exchange counts from, `0` and `0` for a fresh run, and for a
run that goes on from one its process stopped in, what that run's record left (its last line's `end`, then any
exchange or hand-token row after it).

**Change rows** (`parameter_changes.jsonl`, since this build's Task 8): one `set` row for each change to a reward
setting, named `reward:<size>:<field>` (`multiple`, `ml`, `form`, `groups`, `gap_s`, `delay_s`) or
`reward:rule:<rule>:<field>`, shaped as a bounded change's, `meaning` null. A change to a task's own amount
(`reward:<size>:ml`) carries **`departs_from_task: true`**.

**Hand rewards** (`controls.jsonl`, kind `reward`, this build's Task 10): `entry` and `ml` as today, `entry` now
any size the session uses (the button's is still `reward_correct`), plus `size_kind` (`animal` or `task`, the size's
declaration; written so because the row's own `kind` is the control's, `reward`), `uncapped_ml` and `capped`. **Exchange rows** (since this build's Task 16): kind `exchange`, written and synced
before the exchange's reward is commanded, `by` null, with `trial_number` (the triggering trial's), `spent`, `kept`,
`ml`, `doses` (null with no calibration), `size`, `completed` (the run's completed trials then), `reason` (as the
line's change), `run`, `at` and `at_local`. The trial's line holds the same exchange in `rewards` and `tokens`, and
its `fluid_ml` its mL; a row whose trial has no line is an exchange its process was stopped in, charged as given and
on no line. **Since the token build's Task 17** (a person's tokens and pay-out; the PI's ruling of 2026-12-20):

- **Hand-token rows**, kind `tokens`: `by` (the member), `trial_number` (the trial it applies before, so on no
  line), `count` (the tokens taken, signed, after the maximum balance and the debt rule), `asked` (the count the person
  sent), `balance` (after), `run`, `at`, `at_local`. No fluid.
- **Pay-out rows**, kind `payout`: a person's exchange of the balance held, written and synced before its reward is
  commanded, `by` the member, with `trial_number` (the trial it was paid before, null when paid between runs),
  `spent`, `kept`, `ml`, `doses`, `size`, `completed`, `reason` (`paid out by <name>`), `run`, `at`, `at_local`. **On no
  line**: its mL is commanded fluid beside the lines' `fluid_ml`, as a hand reward's is.
- **`payout_refused`** (a pay-out the limits or the table refused: `by`, `reason`, `balance`) and **`tokens_lost`**
  (tokens a run held, lost unpaid as the next run started or the session ended: `count`, negative, `reason`), neither
  moving fluid.
- **`exchange_owed` and `exchange_refused`** (written since the token build, told 2026-12-24; XC-955): an exchange a
  boundary was due that did not happen. **Neither moves a token or any fluid**: nothing is spent, charged or given, so
  an animal's account is the same with the row or without it, and the triggering trial's line holds no `exchange`
  change and no `exchange` reward. Both have the same ten fields and no other: `kind`, `by` (always null), `at` and
  `at_local`, `trial_index` (the triggering trial's index in its run, from 0), `event_code` (always null: nothing is
  strobed), `run`, `reason` (the trigger, as an exchange's: `every 3 trials`, `end of block`, or both joined by `and`),
  `why` (a sentence) and `balance` (the tokens held then, and still held after). **There is no `trial_number`**: join on
  `run` and `trial_index`, the line's `run` and `index`.
  - **`exchange_owed`**, a kiosk's lane only: the exchange was due and could not be poured. `why` is that its trial
    ended `animal_changed` or `left`, so the animal is not at the spout (`balance` may then be 0 or less), or that the
    pump's queue lacks room for the exchange's doses. The exchange waits, and the row is written once, as the wait
    begins, not at each boundary it goes on for. It is paid at the lane's next boundary that can pour, as an ordinary
    `exchange` row with this row's `reason` and the whole balance **of that later moment**, on that later trial's line;
    if the balance is 0 or less then, nothing is exchanged and no row says so. A run that ends first loses the tokens
    with the rest of its balance (`lost_at_end`). So an `exchange_owed` row is never a debt to add to an account.
  - **`exchange_refused`**, a rig or a lane: the exchange was due and the trial's size table pays nothing for the
    balance, or holds no entry for it. In practice a person has set the exchange's size to 0 mL, or to an amount per
    token that rounds down to no whole dose. The tokens stay the animal's. It is not owed and not tried again at the
    next boundary; the next trigger tries afresh. One row each time.
- **The end row** of a token run in a `wlx taskd` session gains **`tokens_held`**: the tokens kept for a pay-out as the
  run ended; its `lost_at_end` is then 0, the loss being the later `tokens_lost` row's.

**Since the token build's Task 18** (2026-12-20): the start row's **`tokens`** is written, the declaration in
`declarations.canonical`'s shape (`{"class": "Tokens", "fields": {...}}`, every field); the end row of a run holding
tokens gains **`held_exchange`**, a list of the last trial's exchange entry for each balance from 1 to `tokens_held`
(`balance` and the entry's fields), which a resume reads to hold them again (XC-823); and each `exchange`, `payout`
and `tokens` row carries **`event_code`**, the code strobed with it.

**Event codes are unchanged.** A size cannot ride a strobe (the codec is yours, frozen). Every dose is still a pulse
on the reward line, which the sync box counts, so doses times the calibration's volume of one dose is commanded mL,
whatever the sizes. The four token codes are wl-xtasks' to allocate, in 4096-32767, and it allocated them on
2026-12-21 (wl-xcon's XC-873; held in wl-xcon's `tasks/allocation.py` until wl-xtasks publishes its own):
**`TOKEN_GAINED` 4146, `TOKEN_LOST` 4147, `TOKEN_EXCHANGED` 4148, `HAND_TOKEN` 4149**. Since the build's Task 18 they
are strobed: a gain or loss on the frame the bank takes it (an outcome's after the outcome marker and before
`TRIAL_END`), an exchange and a hand token with their rows. One code for each `gain` or `loss` change on the line, so
the n-th strobe of each times the n-th such change.

## The ask

1. **Read the optional trial-line fields** `reward_sizes`, `rewards` (each `size`, `kind`, `why`, `ml`,
   `uncapped_ml`, `exact_ml`, `capped`, `doses`, `form`, `groups`, `gap_s`, `delay_s`, `at`), `task_amounts_changed`,
   `pour_wait_s`, `run_s` and `tokens` (your `rigtrials.py`'s `OPTIONAL`), and the end row's `token_balance`,
   `tokens_held` and `lost_at_end`.
2. **Put each reward's size, why, paid and uncapped amounts and cap in the NWB trial table** (`nwb/trial_record.py`,
   beside `fluid_ml`), in whatever columns suit a trial that paid none, one or several.
3. **Read the start row's `rewards` and, later, `tokens` declarations**, the change rows for reward settings
   (`departs_from_task`), the `controls.jsonl` hand-reward fields `size_kind`, `uncapped_ml` and `capped`, and the
   hand-token and exchange rows (`exchange_owed` and `exchange_refused` among them, which change no balance).
4. **Name the four token codes**, 4146 to 4149 above, in whatever table names the 4096-32767 codes you read.

`fluid_ml` is unchanged in meaning; nothing you read today moves.

**A sample session with tokens** (2026-12-24; XC-955): `python3 tools/token_session.py OUT`, run from a wl-xcon checkout,
writes a closed session folder with its manifest and `DONE` (animal `testmonk`, `config.json`'s `demo` with `gaze`
`"scripted"`), three runs of a task of ours that is in no library, and beside it `expected.json`: every trial's balance at
its start and end, its changes and its `fluid_ml`, and each hand token, exchange, refusal, pay-out and loss, worked out
from the script apart from the record. The tool's head says what happens in it, and what cannot: no `exchange_owed`,
which only a kiosk's lane writes. It is all simulated. Four things in it a reader can trip on:

- **A row given or paid between runs keeps the last run's `trial_index`**: a hand token given there has `run` the run
  that takes it and `trial_index` where the run before stopped. Join it on `trial_number`.
- **A `tokens_lost` row's `run` is the run that held them**, though it is written as the next run starts.
- **An exchange due at a balance of 0 or less writes nothing**, no row and no change (trial 4).
- **A `refused` change has its sign**: above 0 a gain past the maximum, below 0 a loss past zero. It is not in the
  balance.

## What is deliberately not asked for

- A size on the stream. Doses on the reward line stay the timing of each dose.
- Any change to how `fluid_ml` is read or summed.

# TOLD 2026-12-23: a kiosk session holds the camera's picture logs (XC-933)

> Built on wl-xcon's branch `kiosk-picture-logs`, not yet on its `main`; the kiosk design §5.4b
> ([`superpowers/specs/2026-12-06-kiosk-several-animals-design.md`](superpowers/specs/2026-12-06-kiosk-several-animals-design.md)),
> `wl_xcon/picturelog.py`. The format is wl-xarcade's `docs/picture-log-note.md`, 1, read at `840d79f`. Our tests take a
> session holding them through your `scan_once`, `check_animal` and `unlisted_files`.

**What you can rely on.** `kiosk/pictures/<run>.csv` for each run that overlaps the session, listed in `kiosk/DONE`, and
one row each in `kiosk/session.jsonl`:

```
{"kind": "picture_log", "at": …, "at_local": …, "file": "pictures/<run>.csv", "run": "<run>", "format": 1,
 "boot_id": "…", "start": {"mono_ns": …, "utc_ns": …}, "stop": {"mono_ns": …, "utc_ns": …}, "still_going": false,
 "rows": 5400, "copied": {"boot_id": "…", "mono_ns": …, "utc_ns": …}, "problem": null}
```

It holds what we agreed. These are the points to read it by:

- **`file` is relative to `kiosk/`**, and null where there is no copy.
- **`rows` includes broken pictures** (`complete` 0 in the log), so it is not the number of whole ones. *(New 2026-12-25;
  `format` is 2 for logs of wl-xarcade's format 2.)*
- **The rows come after the `closed` row**, which was the log's last until now.
- **`copied` has a `boot_id` of its own**, which we did not agree: the close may be finished after the computer started
  again, and then `copied.mono_ns` is of another boot than the run's.
- **`still_going` is true exactly where the log has no stop line**, and says no more: a run that was cut off reads the
  same as one still going on, also where a later run shows that it had ended. It is null where the log could not be
  opened. *(The last sentence was missing until later on 2026-12-23.)* **`stop` is null in both.** We never write a
  guessed end in its place, not even the next run's start that ended it for the overlap (below).
- **A run may have two rows**, where its copy could not be made at first or was lost in a power cut; **the last holds**.
  *(New 2026-12-23.)*
- **A run with no stop line that a later run followed ends, for the overlap, where that one starts.** Otherwise a run a
  power cut ended would be copied into every session after it.
- **The overlap is generous by 60 s**, so a run that ended just before the session may be there. `start` and `stop` say so.
- **`problem` beside a `file`** means the copy is there and something is wrong with it: it was cut at a whole line by our
  time bound, or the log grew shorter while it was copied, and in both `stop` is the run's own though the copy may have no
  stop line; or its first line is no start line.
- **A row whose `run` is null** is the folder's: none was given to the kiosk, or it or one of its days could not be read,
  or the search of it ran out of time, or logs named under another date could not be opened, so nobody knows whether
  their runs were in the session. *(The last is new later on 2026-12-23.)*
- **A row whose `run` and `problem` are both null** takes back every row with a null `run` before it: a later hand-over
  looked in the folder again and what they say no longer holds. What is still wrong follows it in rows of its own. So the
  `run`-null rows that hold are those after the last such row. *(New later on 2026-12-23.)*
- **A session with no such row** had no run of the camera in it, or is from before this, **or the computer's date was
  wrong**: a run of an earlier boot under a wrong date is missed with no row, and so may any run be where the date was set
  right between the session and a later hand-over (our XC-936). **Or its row could not be written** (a full disk), which
  only the kiosk's console says. A run of the boot that copies it is found under any date, unless its log could not be
  opened or the search ran out of time; a row with a null `run` then says so. *(Changed twice on 2026-12-23: the first
  two were all we told you, then the row not written and the two exceptions were missing.)*
- **`kiosk/DONE` comes later than before**, by the time the copying takes, and other sessions may open and close
  meanwhile. Nothing in the folder changes after it. *(New 2026-12-23.)*

**The one thing agreed that is not built:** a row for a run that the identity feed names and whose log is not there. The
feed's reader is not built yet (our XC-934).

# TOLD 2026-12-23: each clock row's `sync` carries what `wl-clock` said (XC-930)

> Agreed with you on 2026-12-23. Built on wl-xcon's branch `wl-clock-reader`; not yet on its `main`. The format is
> wl-time's `docs/wl-clock.md`, schema 1.

**Keys added to `sync` in `clock.jsonl`**, a rig's and a kiosk's, beside `synchronized`; none is renamed or removed:

| Key | Rows | Value |
|---|---|---|
| `verdict` | all | `ok`, `degraded`, `down` or `unknown`; a word wl-clock's list does not hold is `unknown` |
| `reason` | all | text for people, `<`, `>` and `&` spelled out, at most 240 characters, or null |
| `state` | all | `locked`, `holdover`, `free-run` or null |
| `offset_ns`, `bound_ns` | all | nanoseconds, or null; the offset is positive when the computer is ahead, and the bound includes it |
| `wl_clock` | all | the version of the program that wrote the report, at most 64 characters, or null |
| `wl_clock_report` | `open`, `close` | the whole report, its own names and units; null when no complete schema 1 report came in time (one over 16 KiB is none) |

- **wl-clock not installed: all seven keys are left out**, so "not judged" is never read as "judged unknown".
- **`source` may now be `"wl-clock"`**, and `synchronized`, `offset` and `error` are then its own, in seconds.
  `synchronized` is true beside `degraded` or `down` too: judge by `verdict`.
- **Installed, and late or broken:** `source`, `synchronized`, `offset` and `error` are chrony's, the kernel's or
  none's, as before; `verdict` is `unknown`, `reason` "wl-clock gave no answer", the others null. A complete report
  that knows nothing of the clock also leaves those four to the next reader, and keeps its own verdict and reason.
- **A `pair`** never asks. One that takes a held reading (at most 120 s old) carries that reading's six keys, as of
  its `read_at`; its `offset` is null as on every pair, and its `offset_ns` is the held reading's. One that reads the
  kernel was not judged then: `verdict` `unknown`, `reason` "wl-clock was not asked at this moment", the others null.
  **No run starts a reading.** One begun just before a run, the open's or the warning's, can still end within its
  first 3.5 s (by the limits, not measured). So from two minutes after the last reading a run's pairs are all of this
  kind.
- **An `open` and a `close` always ask afresh.** `read_at` is when the program that gave the row's state was asked,
  so after a wl-clock that gave no answer it is later than the row's `at` by up to its 2.5 s limit.
- **An `open` row is written at once and completed a little later**, so that no Stop or reward waits on a program:
  first with the kernel's state (or none's) and, where wl-clock is installed, `verdict` `unknown`, `reason` "wl-clock
  had not answered when this row was written" and the others null; then, at a boundary soon after the program answers,
  **that same row is replaced** by one with the reading, its other keys unchanged. There is one `open` row for each
  process at every moment, before its pairs. A process killed, or a session closed, before the answer keeps the first
  form, and so does one whose computer could start no thread to ask. **Without `wl-clock` the open row comes in the same
  two steps**, the kernel's state and then chrony's, so an `open` may say `kernel` where chrony runs. Nothing is
  replaced after the process's `close`, nor where that row could not be written. The file is replaced whole
  (`.clock.jsonl.<pid>.tmp`, renamed), so a copy taken of an open session may hold either form, and a power cut can
  leave that temporary file, as `config.json`'s.
- **A kiosk's `close` row comes after its session log's `closed` or `service_stopped` row**, not before: its reading may
  take seconds, so it is the last thing the kiosk writes. A process killed in between leaves that row and no `close`.

# TOLD 2026-12-24: the rig's own reaction time on a trial's line, `rig_rt_s` (XC-953)

> On wl-xcon's `main` since 2026-12-25 (`1d79a558`). The PI's of 2026-12-06, for a live panel. Your
> `rigtrials.py` passes over a key it does not name, so nothing breaks (`tests/test_rig_rt.py` holds it); read it
> or not as you choose. Nothing is renamed or removed.

- **`rig_rt_s`**, a number of seconds, **optional: no key where the trial had none** (no go, no response, a break
  before the answer).
- **From and to** what the task declares (`ReactionTime`): from the frame the trial entered the state named to the frame
  it left it for an ending named, the first time it did, however the trial ended after. In the pop-out search, the
  frames `GO_CUE` (4139) and `SACCADE_ONSET` (4098) are strobed on; the go's change on the screen is drawn on the frame
  after its code.
- **Its clock is the trial's frame count** at the session's frame period, not the recording's and not the tracker's; a
  refresh the display missed is not in it. The codes in the event stream time the same interval on your clock.
- **It is the rig's online estimate, unmeasured, and never the offline measure**: your saccades stay the reaction time an
  analysis reads.

**The rig's scoring moved in one place** (XC-952): a break on a catch trial (`catch_break`) now counts as a failure on a
staircase, and (the PI, 2026-12-24) as wrong in a block's own rule and in each condition's `wrong` on a run's end row.

> **Corrected 2026-12-25** (wl-xsavefile read the code and found both; the code is as the PI decided):
>
> - **`stepped` stays false on a special trial, a catch break among them**: only normal trials step a staircase (the PI,
>   2026-11-16, "Only normal trials move it"; TSK-80). A catch break steps one only in a task that declares no special
>   trials. This note said `stepped` may be true on any such trial.
> - **`wrong` on a run's end row** counts wrong answers and catch breaks; **no response too, where the condition's
>   structure makes withholding an answer** (`Counting.withholding`: `fixation_detection`, `adaptive_detection`), and not
>   in the pop-out search; and broken holds or no fixation where the open block's own table scores them
>   (`Scheduler._answer`, `_scored`). Percent correct is counted from each trial's `outcome`.

# TOLD 2026-12-24: a session says which wl-xcon made it, `software` (XC-340)

> Agreed with you on 2026-12-24. On wl-xcon's `main` with the merge of `after-calibration`.

**One new key, `software`, an object of exactly four fields:**

| Field | Value |
|---|---|
| `name` | `"wl-xcon"` |
| `version` | the package's version, or null where it cannot be read |
| `commit` | the full git commit the program ran from, or null where it cannot be known |
| `clean` | true: the files the program runs were exactly that commit's; false: they were not; null: not known |

**A null `commit`, or a `clean` that is not true, is "exact program not known".** The commit beside a `clean` of false is
the one the changed files started from, not the program. No field holds a path, a branch, a computer or a person, so
the object can be published as written.

- **Where:** in `xcon/config.json`, written at the opening; and on every run's `start` row in `xcon/runs.jsonl`, beside
  `versions`. A kiosk's lanes have both, and the kiosk's own `kiosk/session.jsonl` has it on its `opened` row and on each
  `restarted` row.
- **A session resumed by another version is told by its runs.** A resume leaves `config.json` as the opening wrote it,
  and never goes on with a run: the trials after it belong to a new run, with its own `start` row. So for a trial, read
  the `start` row of its `run`; `config.json`'s says which program opened the session.
- **It is of the process's start**, when its code was loaded: a checkout updated under a running program changes nothing
  in the record until the program is started again.
- **`clean` is about** the package `wl_xcon/`, `pyproject.toml` and the display's source, `display/`: a changed, staged or
  missing file of these is false, and so is a new module in the package. Documents, tools, tests, tasks (each run's
  `versions.task` names its task) and untracked data are not counted. It does not say that the display's built program
  is of that commit.
- **A record from before this build has no `software`**: not known. Every such record is a simulated one, and those from before
  XC-952 (above) count a break on a catch trial the old way; every record with `software` counts it the new way.

# PROPOSED 2026-12-25: the eye tracker's session in the record, `xcon/eye_tracker.jsonl` (XC-958)

> **Proposed, and not on `main`**: wl-xsavefile sees this before the merge of `gaze-session`, and may ask for other
> names. Nothing existing is renamed or removed. Written only in a session with an eye tracker; every such record is a
> simulated one until wl-xgaze's commands are built.

**One new file, `xcon/eye_tracker.jsonl`**, one JSON object a line, listed in `xcon/DONE`; nothing is added
to it after. **Every row has** `what`; `by` (who did it, as in `controls.jsonl`, or null for what no person did); `at` (the
wall clock, seconds, as a control row's); and `run`, `trial` and `during`: **`during` true: it happened during that trial**,
between its first and last frame; **false: before that trial**. After a run's last trial that is an index no trial has.
`run` and `trial` are null, and `during` false, between runs.

**These four say when the thing happened, not when its row was written:**

- **Between trials**, the session's own thread writes each row as it happens.
- **A release or an End pressed during a trial** goes at once, by threads the trial does not wait for. Its `eye_lamp` row
  (`may_be_lit` false) is written **during the trial**, beside the sending, which does not wait for it. If the disk does not
  take it, it is tried again every second; a crash meanwhile loses it.
- **The rest of it is written once the trial is over**, by the session's own thread, in this order: `head` (a release; an End
  has none), then `asked` and `answered`. `head` has the `at`, `run`, `trial` and `during` of the press, as `eye_lamp` has;
  `asked` those of the sending, and `answered` those of the answer.
- **`lamps`, `pulses`, `warnings`, `eyes`, `paused` and `mismatch` are never `during` a trial**: their `at` is when the
  session's own thread took them in. After a release in a trial, `answered` "yes" says when the tracker took it; `lamps`
  follows after the trial.
- **So the lines are not in the order of `at`: sort by it.** If wl-xcon was killed in that trial, `eye_lamp` alone is there.

**Meant for the published file: `eyes`, `lamps` and `head` alone.** `pulses` is a check; the others are for the lab. **Of
`by`, publish the kind only; `where` not at all.** A person's name is in `by` and nowhere else in what wl-xcon writes. The
sentences in `why` (but that of `eyes`), `said` of `eyes`, and `warnings` can be the eye tracker's own, which wl-xcon does
not read for names: never publish them.

**Every row has all of its kind's fields**, null where there is nothing to say.

| `what` | Its own fields | It says |
|---|---|---|
| `head` | `head` "fixed" or "free"; `how` "form", "form, not sent: asked again", "chosen again", "the head was asked for", "still fixed, after a restart" (of wl-xcon), "released" or "said to be free"; `where`, the page or the other computer it came from, "" where that is not said | What a person said of the head, and when. Never written by a program |
| `eye_lamp` | `may_be_lit` true or false; when true, `session` and `opening` (its how-manieth opening with the head fixed); when false, `why`; `where` | **Whether the lamp at the eye might be lit from here on, and by whose word**: written before the message that lights it, or as the one that darkens it goes. After a restart of wl-xcon (`joining`) none holds until a new row says true, though the lamp may be on. `why` "not said again": nobody said within the time set (10 minutes unless the rig sets another, or none) after such a restart that the head was still fixed. It is no word that the lamp was lit: `lamps` says that |
| `asked` | `command` ("open", "head", "close", "start_eye", "go_on_unmatched", "restart"); `head`, `confirmed`, `without_eyes`, `eye`, `over` | A command that left for the eye tracker; `by` is the person whose press it carries, null where wl-xcon sent it by itself |
| `answered` | `command`; `answer` "yes", "refused" or "none"; `refused` (the fixed word); `why`, a sentence; `recording`; `session_is`; `starting` | What came of it. "none": no answer, so whether it was done is not known. `apply`, sent after every trial, has a row only where it was refused, unanswered, or named an eye |
| `eyes` | `looked_for` true or false; `why`, **one of four words**: "looked_for", "head_free" (the head is not fixed), "without_eyes" (a person went on without eye tracking), "box_memory" (the eye box could not store the confirmation); `said`, a sentence beside it; `chosen`, true on the row of a person's choice to go on without eyes; `where` | **From this row on, whether the eyes were looked for.** False: read no eye position, and expect none |
| `lamps` | `eye_lamp_on`, `behavior_lamps_lit`, `behavior_video_recording`: true, false or **null**; `lamp_w_m2`; `head` as the tracker says it; `answered`; `not_before` | The lamps, a row at each change. **Null is "not known", never "off"**. After a restart of the eye box the behavior lamps come back by themselves, `head` still "unknown": that is no word on the head |
| `pulses` | `left`, `right`: "known", "unmatched", "starting", "off", another word, or null; `not_before` | Whether each eye's pictures can be matched to their pulses, a row at each change. "unmatched": a person went on with that eye's time uncertain by one or more pulses |
| `warnings` | `warnings`, `warning_codes`: two lists of one length, "" where a warning has no code | What the tracker warned of, a row at each change |
| `check` | `result` "passed", "failed" or "stopped" (a person stopped waiting: counts as failed); `why`; `waited_s` | The count check of the eye cameras before the session |
| `paused` | `why` | The rig paused for the eye tracker. The pause itself is in `controls.jsonl` |
| `joining` | `head`, `without_eyes`: as last sent, by this file | The session was taken up again after a restart of wl-xcon |
| `mismatch` | `said`, `without_eyes`: the head, and whether without eyes, as last sent; `held`, `held_without_eyes`: as the tracker held them | The tracker held the head as another than was sent, so the session is closed there and a person chooses again |

- **When a lamp, or a pulse's word, changed**: at some time after `not_before` and up to `at`. `at` is when wl-xcon heard of
  the new value; `not_before` is when it asked for the last answer that still said the former one (where the former is null
  for want of an answer, when it last asked in vain), null where the file has none before it. **A trial, or a part of one,
  between the two is uncertain.**
- **A line a crash cut short is left as it is**, and the next row starts on a line of its own: skip a line that is not JSON.
- **In `controls.jsonl`**, a pause made for the eyes has `by` `{"kind": "system", "name": "eye tracker"}`, a system name you
  have not seen before.
- **The release our own record marks at a run's or a session's end is not in this file**, and is never told to the eye
  tracker: only a person's *The head is released* is.
- **A trial whose eye samples may be mistimed has `eyes_in_doubt` on its line in `trials.jsonl`** (XC-971): a list of
  "left" and "right", each an eye of which at least one sample from the trial's start to its end was used though the eye
  tracker marked its pulse as in doubt (`pulse_mark` 2). The trial went on and was scored; that eye's positions are good
  and their times may be off by one or more pulses. **The key is absent where there was none.** No session has it yet: the
  live samples are not connected. Until they are, join the `pulses` rows to the trials.

**The session's folders and markers** (agreed between wl-xgaze, you and us on 2026-12-25; its part 7.7):

- The eye tracker writes in the session folder's own `xgaze/` (`xeyes/` before version 2 of its files), which `open` names
  from the disk's root on; wl-xcon writes nothing there.
- **`open` is refused for a session that has its `DONE`** (`already_done`): its files are complete and may have been taken
  over, so nothing is added.
- `close` always ends with the tracker's `VIDEO_DONE`, which also says when there is no video.
- **The rig's folder is cleared by a person**, by the list you give, and only after `VIDEO_DONE`. No program of ours clears
  it.
