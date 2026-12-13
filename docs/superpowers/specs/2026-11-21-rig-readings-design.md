# The rig's readings on `GET /health`, and the animal ID and Nickname (XC-435, XC-434's rig half)

**Status: approved by the PI, 2026-11-21 ("Approve"), with his answers below as he gave them.** Drafted the same day
from the brainstorm draft `.superpowers/brainstorm/xc434-health-readings-draft.md` (main checkout, git-ignored), read
at wl-xcon `console-build-2026-11-17` `ec1bafe3` (the branch this build is cut from; `health.py` and `test_health.py`
are the same on `main` `27a6aeb0`) and wl.works `origin/main` **`d947a9a3`**. Corrected after approval by two facts
from the neighbors, which change wording and no decision: wl-preproc (its `main` `291bbea`) on what it quarantines,
and wl.works on its words for the two names (§5.3).

Plan: `docs/superpowers/plans/2026-11-21-rig-readings.md`. Built beside build E: a fresh builder per task, one review
at the end, the departure time (`out_since`) a numbered item in the merge ask, merged on the PI's yes by name.

## 1. Intent

wl.works' lab link (its stage 10a-1, built) polls a rig's `/health` every 60 s. For a `kind = rig` host it reads
`session`, `subject` and `session_kind` **by key**, and attaches the running session to that animal's open ELN visit,
once (`src/features/lab-hosts/attach-decision.ts:9-33`; `observe.ts:37-45, 79-115`). Today our `session` reading is
a display line, `"<id> · <subject> · <task>"` (`wl_xcon/health.py:325`). wl.works does not parse it, on the PI's
ruling there of 2026-11-20 (its `HANDOVER-wl-expcontroller.md:727-731`), so **nothing attaches at a real rig until this
ships**. wl.works' attach acts on `session` alone (wl.works, 2026-11-21): a `subject` and `out_since` with no
`session` attaches nothing.

`out_since` is stored by wl.works now and acted on in its 10c-2: when it has no open visit for the animal it offers
"At rig-3 since 09:02 (the rig's time)", and one tap records an ordinary *Out of cage* at that time and schedules the
7 h nudge and the 8 h warning. It writes nothing without a tap, compares nothing when both sides have a time, and
leaves the rig's 8 h limit to the rig (its spec `docs/superpowers/specs/2026-10-11-what-wl-works-gives-a-lab-host-and-a-workstation-design.md`
§3, lines 247-264).

Two names for one animal follow from the PI's answer to Q2 (§5): the **animal ID**, which leaves the rig, and the
**Nickname**, which stays on it and is shown beside the ID.

## 2. What `/health` gains

The readings below are the contract (the appendix, §7). Every other reading stays a display reading, unchanged:
`verdict`, the featured rule (`health.py:236-262`), `actions: []`, and the rows `state`, `refused`, `out_of_cage`,
`duration_warning`, `fluid_session`, `supplement`, `trials`, `presentations`, the outcome families, `hangs`,
`stranded`, `last_frame` and `streams`.

> **Amended 2026-12-01 (XC-564; the PI, 2026-11-29, "Use the ID, mark demos"; the whole-build review's M7).** This
> design froze the display readings, and the PI's answer changes one of them: **the `stranded` reading names each
> animal by its ID** (`animals.animal_id`), as the `subject` reading beside it does, never its folder's spelling, and
> **says "demo" for every demo**, one stranded under a rig's `--root` (`Stranded.demo`) as one in its demo folder
> (`Stranded.demo_folder`). **A demo keeps its folder's spelling, `REFERENCE`**: the test monkey is no animal of
> wl.works' and has no ID (the PI's approval of this build's merge, 2026-11-29: "The demo test monkey keeps its folder
> spelling REFERENCE"). An animal's entry is `<session> · <ID> · return not recorded`, a demo's
> `<session> · REFERENCE · demo · return not recorded`, and `record unreadable` stands in the name's place for a record
> that cannot be read: so `2027-01-14_01 · Ziggy · return not recorded` is now
> `2027-01-14_01 · ziggy · return not recorded`, and a demo under the rig's `--root`, once
> `demo-20270114-0900 · REFERENCE · return not recorded`, is now
> `demo-20270114-0900 · REFERENCE · demo · return not recorded`. It stays a display reading, no contract; the verdict,
> the featured rule and the `state` reading do not change. wl.works shows these words, so they are told there
> (`docs/pending-wl-works-amendments.md`, "The stranded line").

| key | label | value | present when |
|---|---|---|---|
| `session` | Session | the bare session id, e.g. `2027-01-14_01` (**replaces the display line**) | a `Telemetry` frame whose `phase != "closed"` and whose `demo` is false |
| `subject` | ID | the animal ID (§4): the animal's folder name lowercased, e.g. `ziggy` | with `session`; and on an `Idle` frame with a stranded animal (§3) |
| `session_kind` | Kind | `training`, `piloting` or `recording` | with `session` |
| `task` | Task | the task path, or `no run yet` | with `session` |
| `out_since` | Out of cage since | the recorded departure, ISO 8601 with its offset, to the second, e.g. `2027-01-14T09:02:00+01:00` | the departure is recorded and the return is not, not a demo, never cage-side; and with a stranded `subject` (§3) |

Sources, ours and theirs:
- `session`: `Telemetry.session_id` (`link.py:1248`). wl.works: `attach-decision.ts:12` (`^\d{4}-\d{2}-\d{2}_\d{2}$`,
  the value `.trim()`med, empty read as absent); its protocol copy `docs/ops/lab-host-protocol.md:105-109`; handover
  `:736`. The id is the one the operator gives at the open, held only to the folder-name rule (`service.py:141, 293`),
  until the sync box client lands (XC-460); one that does not match shows as *malformed* on wl.works' machine page.
- `subject`: `animals.animal_id(Telemetry.subject)` (§4). wl.works: `attach-decision.ts:28-29`, matched exactly
  against `animal.rig_name` (`src/features/lab-hosts/queries.ts:12-15`), which is held to `RIG_NAME_PATTERN =
  "^[a-z0-9]{1,8}$"` (`src/db/schema/welfare.ts:119`).
- `session_kind`: `Telemetry.session_kind` (`link.py:1436`), from `taskd.SessionSpec.session_kind`; our vocabulary
  `findings.SESSION_KINDS`. wl.works: `RIG_KIND_KEY` (`attach-decision.ts:11, 30-31`), `SESSION_KINDS`
  (`src/db/schema/welfare.ts:321`), the same three. Accepted as wl.works proposed it.
- `task`: `Telemetry.task`, today the display line's third part; suggested in wl.works' handover `:737`.
- `out_since`: the new frame field `Telemetry.left_cage_at` (§6), which is `welfare.Welfare.left_cage_wall_at`
  (`welfare.py:376`). wl.works: stored by 10a-1, read in 10c-2 (handover `:744-745`; protocol `:133-136`; its responder
  `tools/lab-host-responder/responder.mjs:95-97`).

**Absences.** With no frame, and with an `Idle` frame with no stranded animal, `session` is **absent**. Today it
carries `"none attached · …"` or `"none open · wlx taskd is idle"` (`health.py:297, 304`), which wl.works would log as
*malformed* (`attach-decision.ts:27`). The m4 endpoint sentence (no frame has arrived on ENDPOINT; a session is sending
there in a format this console cannot read) moves into `state`, which already says what it waits for. At `closed`,
`session`, `subject`, `session_kind` and `task` are absent: wl.works' "already attached" guard (`observe.ts:93-101`)
covers a session left named after its visit. **A demo publishes none of the five keys** (XC-435's rule: "neither
reading names a demo session"); its frames say `demo`, and its state line says so.

**`out_since`'s value.** The host's local zone at that instant, whole seconds, rounded down (earlier is the safe side
for a nudge): `datetime.fromtimestamp(math.floor(t), timezone.utc).astimezone(zone)` with `isoformat(timespec=
"seconds")`, the zone the host's own unless a test pins one. On the day the clocks go back the same wall time occurs
twice and the offset tells them apart (`2027-10-31T02:30:00+02:00`, then `+01:00`, in Brussels). An instant that is
not a finite number, or that the platform cannot convert (`1e20`), leaves the key absent and `/health` still answers
(XC-154's class). It is published whenever the rig's record has the animal out, not only "when the console has had to
ask" (the handover's words, `:642-643`); the two are the same today, since XC-105 is unbuilt and every departure is
typed, and wl.works offers it only when it has no open visit. An amended departure is the one published:
`welfare.amend_mark` records before `left_cage` (`welfare.py:753-775`), so the reading is the bounding instant.

## 3. A stranded animal (Q1)

While any animal's record has it out with no return and no session is open, the `Idle` frame's stranded entries
carry it (`link.Stranded`, `left_at`), and `/health` publishes that animal's `subject` (its ID) and `out_since`.
**If two are out, the one that left first**; a tie goes to the first in the frame's order. `session`,
`session_kind` and `task` stay absent then, so nothing attaches. Left out: an entry whose record cannot be read
(`left_at` is `None`), one whose `left_at` is not finite, a stranded demo in a rig's demo folder
(`Stranded.demo_folder`), a demo stranded anywhere (the new `Stranded.demo`, §6), and every entry while the service is
a demo's (`Idle.demo`). The verdict and the featured rule do not change: an animal's stranded session keeps the
verdict `degraded` and the `stranded` reading featured.

## 4. The animal ID and the Nickname (Q2)

**The animal ID** is element-animal's `subject`, wl-preproc's subject and wl.works' `rigName`: at most 8 lowercase
letters or digits.
- Its source: element-animal's `Subject` declares `subject : varchar(8)` and `subject_nickname=''  : varchar(64)`
  (`element_animal/subject.py:168-170`, at the fork commit `0d1ae24` that wl-preproc's `pyproject.toml` pins:
  `akshay-jaggi/element-animal@0d1ae2463785f19fb74f4a4b4e3710a294153e51`). wl-preproc enforces the 8 as
  `landing.SUBJECT_MAX_LEN` (`wl_preproc/ingest/landing.py:73-86`, read at `d8fe06b`) and quarantines a longer one as
  `subject_unrepresentable` (`ingest/watcher.py:427`). wl.works copied it as `RIG_NAME_PATTERN` (above; its January NWB
  spec §7). **A fixed external contract, not a setting.**
- **The rig derives it from the animal's folder name, lowercased** (A to Z only, so the result never depends on
  Unicode's case rules): `animals.animal_id("Ziggy") == "ziggy"`. Folders and paths stay as they are:
  `service._folder_name` and `_NAME` are welfare-listed and unchanged, and so is every record row that names the
  animal (§4.1).
- **Where it leaves the rig**: `/health`'s `subject` (this build), and the session manifest's `subject`, which
  wl-preproc files the session under (`SessionManifest.subject`, `wl_preproc/contracts/manifest.py`;
  `landing.manifest_session_key`). The rig does not write the manifest yet *(it does since 2026-12-13, `wl_xcon/handoff.py`)*: that is XC-356, and its backlog line
  is amended here to say its `subject` is `animals.animal_id(folder)`. wl-sync's session routes take no subject
  (its `main` `18756fd`, `git grep subject` over its Python), so the sync box client (XC-460) carries none. Nothing else
  that leaves the rig names the animal as a key.

**The warnings.** At session start the rig warns, never refuses, through the warnings list (`warnlist.py`), accepted
in every session kind:
- **`animal ID`**: the ID is not `^[a-z0-9]{1,8}$`. Two consequences, said as they are (wl-preproc, its `main`
  `291bbea`: only length quarantines; the manifest types `subject` as a plain string and no character is checked):
  - longer than 8: wl-preproc sets the session's data aside (`subject_unrepresentable`), and wl.works never finds
    the animal;
  - another character (`_`, `.`, `-`, anything else lowercasing leaves): the data lands as written, but it breaks the
    lab's ID rule, and wl.works never finds the animal.
  The sentence names the folder, the ID it gives, and what to do: name the folder at most 8 letters or digits, and
  keep the long name as the animal's Nickname.
- **`animal ID shared`**: another animal folder under `--subjects` lowercases to the same ID. wl.works matches exactly,
  and wl-preproc's database compares text without regard to case (MySQL's default collation, wl-preproc 2026-11-21),
  so `Ab1` and `ab1` would meet as one animal there even without our lowercasing.
- **`nickname not used`**: the Nickname file is there and is not used (§4.2), saying why.

"Session start" is the session's first run's pre-flight, where the stereoscope's per-animal setup warnings are asked
(`SessionSpec.setup_warnings`, built in `Service._build`, which an open and a resume both build through, and asked in
`Service._preflight`'s `warned`): the open itself (`Service._open`) is welfare-listed and does not change. A resumed
session's accepted warnings come back with it (`resume.read`), so one already accepted is not asked again. `wlx run` lists them with its other warnings (its `--accept-warnings`); it has no `--subjects`, so
it gives no `animal ID shared`. **No ID warning for a demo, or for the test monkey `REFERENCE`** in any session: it is
no animal of wl.works', its folder (`REFERENCE`, 9 characters) cannot be an ID, and a warning every simulation asks
for would teach people to accept it unread. This is the planner's call from the PI's stated principles; it is said to
him in one line in the merge ask.

### 4.1 What keeps the folder name

The session record names the animal by its folder, as now: `config.json`'s `subject`, every trial row, every
`welfare_notes.jsonl` row. `stranded.find` (welfare-listed) reads the departure row's `subject` back and
`stranded.restore` compares it with the bounded config's (`stranded.py:74, 143`), which holds the folder's name; a
lowercased row would stop a capitalized animal's session from resuming. The frame's `subject` stays the folder name
too: the console needs it to send an open, and the ID is derived wherever a name leaves the rig or is shown.

### 4.2 The Nickname

Free text, at most 64 characters (element-animal's `subject_nickname : varchar(64)`; wl.works' own `name` allows 100
and is sent nowhere, so our 64 stands). **It never leaves the rig** as a key and is not a `/health` reading; wl.works
keeps its own `name`. wl-preproc fills `subject_nickname` with the ID today (`ingest/landing.py:344`, the manifest
carrying no nickname); carrying wl.works' `name` there is wl-preproc's and wl.works' to decide, and nothing is asked of
us.

- **Where it is kept**: `nickname.txt` in the animal's folder, beside `bounds.py` and `settings.py`, **not in
  `bounds.py`**, which is welfare-listed in kind (a bounded config). UTF-8; the text with surrounding whitespace
  removed; an empty or missing file is no Nickname.
- **Not used, with the `nickname not used` warning**: longer than 64 characters; a control character inside it (a
  second line); not UTF-8; the file unreadable (permission, a folder in its place); larger than 4096 bytes, which is
  read no further. Read at a session's open and once per housekeeping pass while idle (not in a trial loop); a bad file
  never stops a listing or an open. `wlx run` reads it beside its `--bounds` file when that file's folder is named as
  its `--subject`, the animal folder's layout, and otherwise has none.
- **Shown on the console as `ziggy (Ziggy Stardust)`**, the ID then the Nickname in parentheses, wherever the
  console names the animal; with no Nickname, the ID alone. A labeled cell says *Animal*; the Configuration pane says
  *ID* and *Nickname* on two rows. These are wl.works' words: its screens say "ID" and "Nickname", its agent tools
  "animal ID" (wl.works, the PI's ruling there, 2026-11-21), and ours say the same.
- **Polish**: no text overlaps or is cut, at 1024, 1280 and 1440 px wide, with the longest names possible (a 64-character
  folder and a 64-character Nickname); the WebKit page tests measure it (the PI: "i hate unpolished elements").

## 5. The PI's answers (2026-11-21, in the UI)

The questions, as asked:

**Q1. When the rig restarts while an animal is still out, should wl.works be told when that animal left?** Example:
the rig software restarts mid-session, and the record shows the animal left at 09:02 with no return. No session is
open now, so the rig's own 8-hour clock is not ticking for it until someone resumes or ends the session.
(a) Yes: publish that animal's name and departure time, so wl.works can offer its 7-hour reminder and 8-hour warning;
if two animals are stranded, publish the one that left first (recommended, because in this case wl.works' reminder is
the only clock running). (b) No: publish only while a session is open.

**Q2. Will each animal's folder on the rig be named exactly as its rig name in wl.works (lowercase, up to 8 letters or
digits)?** (a) Yes, by lab practice, and the console warns at session start when a folder name could never match
(recommended). (b) No: add a "wl.works rig name" line to each animal's settings file. (c) Lowercase the folder name
automatically (not recommended: two folders could collide).

### 5.1 His answers

- **Q1 → (a).** While any animal's record has it out with no return, `/health` publishes its `subject` and
  `out_since`, even with no session open, from an `Idle` frame's stranded entries (`Stranded.left_at`). If two are out,
  the one that left first. `session` and `session_kind` stay absent then, so nothing attaches (§3).
- **Q2 → an ID and a nickname.** The PI: "why is it only 8 lowercase? that seems like a bad limit. i agree that we
  should auto lowercase, but the names will likely be longer than 8 char". Traced: the 8 is element-animal's own
  `Subject.subject : varchar(8)`, which wl-preproc enforces and wl.works copied; the same table has
  `subject_nickname : varchar(64)` (and SubjectLab's `subject_alias : varchar(32)`). Asked whether widening would break
  the standard: yes (wl-preproc pins element-animal, a fork it does not change). **His ruling: follow the standard, an
  ID and a nickname, "but we need to make sure that wl works, xcon, etc understand that there is an ID and a
  nickname".** The ID is derived from the folder name lowercased, automatically, as he said; the console warns, never
  refuses (§4).
- **Nickname on the console → "Show both".** Each animal may have an optional Nickname, up to 64 characters, in a small
  file of its own in its folder, not in its `bounds.py`; the console shows `ziggy (Ziggy Stardust)` wherever it names
  the animal. The Nickname never leaves the rig as a key and is not a `/health` reading (§4.2).
- **The design → "Approve".** Build beside build E: plan, fresh builder per task, one review at the end, the departure
  time (`out_since`) as a numbered item in the merge ask, merge on his yes by name.

### 5.2 Recorded

`docs/references/decisions.md` gets the ID and Nickname rule as **the PI's decision of 2026-11-21**, its basis the
external contract (element-animal, wl-preproc, wl.works) and no paper.

### 5.3 Corrections after approval (2026-11-21), wording only

- wl-preproc (`main` `291bbea`): only length quarantines (`subject_unrepresentable`, `watcher.py:427`); the manifest's
  `subject` is a plain string and no character is checked, so `Ab_1` lands as written. The `animal ID` warning says
  the two consequences apart (§4). MySQL's default collation compares without regard to case: a second reason for
  `animal ID shared`. It fills `subject_nickname` with the ID (`landing.py:344`).
- wl.works: its screens say "ID" and "Nickname", "animal ID" in prose; its `name` allows 100 characters and is sent
  nowhere; our Nickname limit stays 64. Its attach acts only on `session`.

## 6. Where each value comes from, and what must carry it

- `session_id`, `subject` (the folder), `session_kind`, `task`, `demo` and `returned_at` are already on every
  `Telemetry` frame (`link.py:1248-1249, 1436, 1532, 1430`), filled in `Telemetry.of` (`link.py:1552`).
- **New, telemetry schema 24** (after the console build's 23; a reader of 23 refuses 24 by name, and 24 refuses 23,
  for every shape, as each bump has):
  - `Telemetry.left_cage_at: float | None` = `session.welfare.left_cage_wall_at`, read, never computed: the frame's own
    rule (`link.py:1239-1245`). The departure is on the frame today only as a duration (`out_of_cage_seconds`,
    `link.py:1297`).
  - `Telemetry.nickname: str | None` = `SessionSpec.nickname` (new, default `None`), read at the open.
  - `Idle.nicknames: tuple[tuple[str, str], ...]`: `(folder, Nickname)` for each offered animal that has one.
  - `Stranded.demo: bool = False`: set where a stranded demo is marked (`service._demos_marked`,
    `service._demo_folder_split`), so `/health` never names a demo found under `--root`.
- `animals.animal_id` is a naming rule, not a quantity: deriving it in `health.py` and `web.py` does not break the
  frame's "read, never computed" rule, which is about numbers in the record.

## 7. The rig's appendix (XC-434, rig half)

New `docs/ops/lab-host-protocol-rig.md`, one page that wl.works can copy byte for byte at a named commit, as it copies
wl-preproc's (its protocol `:119-129`). The kiosk's appendix is a separate file later (XC-107). It says:
- the five readings of §2, each with its presence rule and its absence rule, and §3's stranded case;
- **the ID and the Nickname, plainly**: `subject` is the animal ID, at most 8 lowercase letters or digits, the animal's
  folder name lowercased, element-animal's `subject`, wl.works' `rigName`; the Nickname is kept on the rig, shown
  beside the ID, and never sent;
- every other reading is for display and is not a contract;
- `actions` is always empty, and a rig publishes no jobs;
- the verdict table, which refers to the P4d-2b spec §3;
- `GET /sessions?since=` is **asked and not served** (XC-394, waiting on XC-389). wl.works reads no listing at 10a-1
  (protocol `:104`).

## 8. Welfare: what this touches

- **No welfare-listed item changes.** `tests/welfare_manifest.json` lists `bounds`, `welfare`, `marks`, `stranded`,
  `preflight.out_of_cage` and `gate`, seven `service` functions (`_open`, `_end`, `_unended`, `_close_stranded`,
  `_start`, `_unasked`, `_folder_name`), three `cli` functions and one line of `main`, `taskd`'s `_ends`, `_hold`,
  `_manual_reward`, `set`, `_schedule`, `OUTSIDE_A_RUN` and two parts of `_command`, and `link._setting`. The change
  lives in a new `animals.py`, `warnlist.py`, `health.py`, `link.py`'s `Telemetry`, `Idle`, `Stranded`, `of`, `encode`
  and `decode`, `taskd.SessionSpec`, `service.py`'s `_build` (which an open and a resume both build through), a new `_nicknames`, `publish`, `_demos_marked`
  and `_demo_folder_split`, `cli.main`'s warnings list and `web.py`. None is listed, and the design adds none to the
  list (the PI's rule, 2026-09-30). `tools/welfare_diff.py 89f7b94 HEAD` reads "nothing to read" at every commit.
- **Semantics.** `out_since` *reports* the recorded departure. It does not change how the departure is recorded,
  amended or bounded, and it does not touch the 8 h limit. It is still welfare-facing data leaving the rig: a wrong
  zone or a rounding error would move wl.works' nudge. So it goes to the PI as a numbered item in the merge ask, a
  summary item, not a list change.

## 9. Approaches

1. **A new frame field `left_cage_at` (schema 24), formatted in `health.py`. Chosen.** It follows the frame's "read,
   never recomputed" rule, and the value is the bounding instant itself.
2. Derive `wall_at − out_of_cage_seconds` in `health.py`, with no schema change. Rejected: it recomputes a welfare
   instant on the console, floating-point error can cross a second boundary, and it is valid only before the return.
3. `wlx serve` reads the departure row from the session folder. Rejected: the console may not share the disk, and
   this would parse a welfare record outside the frame path.

## 10. Calls made

- `session_kind` accepted as wl.works proposed it; `task` gets its own key.
- The session id is published verbatim, never transformed or validated here.
- `session` is absent at `closed`.
- `out_since` in the host's local zone, whole seconds, rounded down.
- The featured rule is unchanged, so `out_of_cage` stays featured while a session runs normally.
- No ID warning for a demo or `REFERENCE` (§4).
- The Nickname file is `nickname.txt`; a bad one is ignored with a warning, never a refusal; it is read no further
  than 4096 bytes.
- The terminal console (`wlx console`, `cli.render`) names the animal as the page does.

## 11. Disagreements between the two repositories, as they stand

1. **Subject names**: settled by Q2 (§4). wl.works' docstring still quotes `Ziggy` from our old line
   (`attach-decision.ts:6`); ours will publish `ziggy`.
2. **When `out_since` is present**: the handover says "when your console has had to ask" (`:642-643`), the protocol
   "present only while it is out" (`:134-135`). We follow the protocol; today the two are the same (§2).
3. **Session id format**: Appendix B says `session` is "the sync box's `YYYY-MM-DD_NN`" (`:133`); ours is typed by the
   operator until XC-460, and nothing holds it to that form.

## 12. Docs changed with the build

The P4d-2b spec §3, lines 98-110 (the readings; the `session` value changed on the PI's 2026-11-20 ruling at
wl.works); `architecture.md:75` (the `labhost` row, the ID and the Nickname); the new appendix (§7);
`docs/references/decisions.md` (§5.2); `pending-wl-works-amendments.md` (the reply: the names as proposed,
`session_kind` accepted, the ID and the Nickname); the backlog: closes XC-435; narrows XC-434 to the kiosk's half and
names `session_kind`; amends XC-356 (the manifest's `subject` is the animal ID); and corrects XC-392's wording
(`Session.resume` does write a `session resumed` row to `welfare_notes.jsonl`, `taskd.py:1878-1882`; its ask stands).
