# Appendix C — the cage-side kiosk (`kiosk`), written by wl-xcon

wl.works copies this file byte for byte at a named wl-xcon commit.

This is the kiosk's appendix of the lab-host protocol. The common part is wl.works' `docs/ops/lab-host-protocol.md`:
the token, `GET /health`, listings by `?since=`, the codes and the timings. A kiosk is a machine whose
`lab_host.kind` is `kiosk`: one cage-side session with several face-identified animals, each working in its own
lane, and a source of their water. Its `GET /health` and `GET /sessions` are served by `wlx serve --kiosk-root DIR`
(`wl_xcon/health.py`, `wl_xcon/listing.py`, `wl_xcon/serve.py`). The `/health` body is wl-xpreproc's
`HealthResponse`, schema version 1, and gains no field. Where this text and the common part differ for a kiosk, this
text holds. A rig's appendix is `docs/ops/lab-host-protocol-rig.md` (Appendix B).

**Where it comes from.** It states as built the field draft of wl-xcon's kiosk plan, Task 19, which wl.works accepted
as a whole on 2026-12-11, with yes to its five questions (wl.works' kiosk design
`docs/superpowers/specs/2026-12-07-one-kiosk-session-several-animals-design.md` §9, read at its `origin/main`
`2a1e1bc7` on 2026-12-11). Where the build differs from the draft, the build is written here. **Two rows are
wl-xcon's own, added after that acceptance.** Verdict row 7 below, the kiosk's water unread, with its absence rule, was
sent to wl.works on 2026-12-11 and accepted the same day on the PI's word: wl.works' kiosk spec §9, "Amended the same
day", at its `origin/main` `119c0a5a`. **Verdict row 0, a kiosk open on disk that no frame names, was added after
that (wl-xcon's XC-679) and accepted by wl.works the same day on the PI's word: its kiosk spec §9, "Amended again the
same day", at its `origin/main` `c710b8b8`. That commit accepted the row without its grace, the stale wait: wl-xcon
added the grace after it, and it was accepted by wl.works 2026-12-12 on the PI's word: its kiosk spec §9, "Row 0
narrowed 2026-12-12", at its `1bfbea2a`.**

## Conventions

- **Instants** are ISO 8601 in `Europe/Brussels` with their offset, to the second and rounded down, whatever the
  host's own zone, e.g. `2027-01-12T15:02:11+01:00`.
- **A lab day** is `YYYY-MM-DD`, the date in `Europe/Brussels`. **A dose belongs to the lab day it was charged on**,
  whenever it is attributed.
- **Volumes** are mL, each a sum of rows rounded to 0.001 mL (1 µL). Rounding cannot make a growing sum fall.
- **A reward and its doses.** A reward is one numbered charge: a trial's reward, or one press of the manual reward.
  It is `doses` pump doses, a whole number. `rewards` counts rewards; `doses` counts pump doses.
- **A subject** is the animal ID: at most 8 lowercase letters or digits (`^[a-z0-9]{1,8}$`), wl.works' `rigName`.
  **The Nickname is never sent**, as on a rig.
- **Every `value` is plain text**: `<`, `>` and `&` are spelled `(lt)`, `(gt)` and `(amp)`, as on a rig.

## `GET /health`

### The readings wl.works reads by key

These apply while the idle frame `wlx taskd` publishes carries an open kiosk session that is not a demo. **A key that
is absent means what its absence rule says. It is never sent with an empty value.**

| key | label | value | present | absent |
|---|---|---|---|---|
| `session` | Session | the kiosk session's number, the sync box's bare `YYYY-MM-DD_NN`, e.g. `2027-01-12_01`; one number for the whole kiosk session, every animal in it | a kiosk session is open | no kiosk session is open; a demo |
| `kind` | Machine | always `kiosk` | with `session` | with `session` |
| `cage` | Cage | the cage's name as the console opened the session | with `session`, when the open named one | with `session`; and when the open's name was empty |
| `group` | Group | the social group's name | with `session`, when the open named one | as `cage` |
| `subjects` | Animals | each animal-day not yet closed, `<id> <lab day>`, joined by ` · `, sorted by day and then ID, e.g. `bambi 2027-01-12 · mango 2027-01-12`; `none yet` while no animal-day is open: before any animal has worked or drunk, and after every day so far has closed (overnight, once the earlier day has closed), until an animal works or drinks again | with `session`, **while this `wlx serve` reads the kiosk's water** | with `session`; **and while the kiosk's water is unread (verdict row 7): then it means "unknown", never "no animals" or "every day closed"** |
| `subject` | At the kiosk | the animal confirmed at the screen now, by the camera or by a staff assertion | someone is confirmed | nobody is confirmed; a demo |
| `state` | State | the kiosk's own words: `running · 3 lanes open`, or, while the verdict is `down`, why (the verdict table) | always | never |
| `paused_since` | Paused since | an instant: when the open pause began | while the whole kiosk is paused | no pause is open |
| `resumes_at` | Trials resume at | an instant: when trials resume after a pump that failed a dose | while a pause is open and its retry wait holds | otherwise |
| `restarted_at` | Restarted at | an instant: the latest restart of `wlx taskd` | from a restart until a person acknowledges it on the kiosk page | no restart waits to be acknowledged |

- **A kiosk never sends a rig's contract keys** `session_kind`, `task` or `out_since`. None of a kiosk's animals
  leaves its cage, so a kiosk session never counts as time out of the cage.
- **A demo publishes none of these.** A demo kiosk is the test monkeys', and its `state` says `idle · a demo kiosk
  is open, no animal's`.
- **With no kiosk session open** on a kiosk host, the readings are `state` (`idle · no kiosk session open`) and
  `last_frame`, and the verdict follows a rig's idle rule: `ok`, or `degraded` while a frame is refused or the stream
  from `wlx taskd` has gone quiet. **Unless `--kiosk-root` holds a kiosk session open on disk** that no frame has named
  for the stale wait: then it is verdict row 0, `down`, and the readings are `state`, `refused` when a frame was
  refused, `last_frame` and `streams`, with `state` featured. No contract key is sent: only a frame names them.

### The readings for display

These are not a contract. wl.works shows them as text and files nothing from them.

| key | label | value | present |
|---|---|---|---|
| `water:<id>:<lab day>` | `<id> · <lab day>` | e.g. `seen drinking 142.350 mL · credited to earner 18.050 mL · earned 171.000 mL · 1 reward pending · day open`; ` · pump raised 0.050 mL, not received` before the pending count when the pump raised on a dose that animal drank, and ` · uncertain 0.050 mL, not received` there when a stop of `wlx taskd` left doses uncertain (the listing's rule 3a), which the pump-raised figure in this text then leaves out | one for each animal-day `subjects` names |
| `unattributed` | Unattributed today | e.g. `2 rewards · 6 doses · 0.300 mL`: the kiosk's current lab day's unattributed rewards | with `subjects`, once the listing holds that day |
| `water` | Water | **no colon in the key.** Why this `wlx serve` cannot read the kiosk's water: the same sentence as row 7's `state`, so it is still shown when a more urgent row owns `state` | only while the kiosk's water is unread (verdict row 7) |
| `refused` | Refused | as on a rig: why a frame was refused | a frame was refused |
| `last_frame`, `streams` | as on a rig | as on a rig | as on a rig |

**A key parser must not take `water` for a `water:` reading.** The `water:` readings and `unattributed` come from the
same reader of the written rows as the listing, and never show a figure the listing does not have. **wl.works files a
kiosk's water from `GET /sessions` alone.** wl.works reads at most 64 KB of a `/health` answer; a kiosk's stays small
because it lists only the animal-days not yet closed. **`GET /sessions` has no such bound without `limit`** (a relist
after a restart holds every kiosk session the host has kept), so a reader with a size cap pages it with `limit`.

**Exactly one reading is featured**: `state` while the verdict is `down`; otherwise `restarted_at` while it is sent;
otherwise `state`.

### The verdict, first match wins

| # | condition | verdict | `state` says |
|---|---|---|---|
| **0** | **this `wlx serve`'s `--kiosk-root` holds a kiosk session open on disk (its listing entry's `end` is `null`; a demo's is never listed), and no frame from `wlx taskd` has named an open kiosk of animals (a demo kiosk's frame names none) for `wlx serve`'s stale wait (`--stale-after`), counted from this `wlx serve`'s start while it has received no frame, and otherwise from its first answer that saw the session unnamed. wl-xcon's own row (XC-679); accepted by wl.works 2026-12-11 without the stale wait (their kiosk spec §9, at `c710b8b8`), which was added after and accepted by wl.works 2026-12-12 (at `1bfbea2a`)** | **`down`** | **`kiosk session <session> is open on this host, and no frame from wlx taskd has named it for <age>: no animal can be said to be getting water from it`; several open sessions are named together, joined by `, `, and the sentence is put in the plural** |
| 1 | the kiosk session is open and no frame has come from `wlx taskd` for `wlx serve`'s stale wait (`--stale-after`) | `down` | that kiosk session `<session>` has sent nothing for that long, and that no animal can be said to be getting water from it |
| 2 | `wlx taskd` restarted and holds the kiosk, not resumed | `down` | `held after a restart, not resumed:` and why |
| 3 | **a pause is open**: identity, the camera, the touch panel, the pump or the reservoir stopped the whole kiosk | `down` | the pause's own sentence: what stopped first, then when, why, and until when |
| 4 | **a pause opened since the previous answer and has already cleared** | `down`, for that one answer | what stopped, that the kiosk resumed and at what instant, and that it paused and resumed since the last answer |
| 5 | trials stopped because the session log cannot be written | `down` | `trials stopped: the session log cannot be written:` and the cause, with the path |
| **5a** | **the open kiosk has no pump calibration: none was given as it opened, or its copy in the session folder cannot be read after a restart. No lane opens and no reward is given. Added 2026-12-12, wl.works to be told** | **`down`** | **`no animal can earn water at the kiosk:` and why, which names the file where one cannot be read, a path on the host** |
| 6 | a fault stopped an animal's lane (not a person, and not the lane's own stop), **before a restart or since; or, added 2026-12-12, wl.works to be told, a lane that ran before a restart, or that a person had paused, could not be rebuilt after it** | `down` | `<id> can no longer earn water at the kiosk: a fault stopped its lane (<reason>)`, **or `<id> can no longer earn water at the kiosk: its lane could not be rebuilt after the restart (<reason>)`**, for each such lane, joined by ` · `; `<reason>` is the one its `lane_stopped` row gives, or who stopped it where that row gives none, **or for a lane not rebuilt the one its `lane_refused` row gives, which may name a path on the host**. A note the console page shows of its own figures is never sent |
| **7** | **this `wlx serve` cannot read the kiosk's water: it was started without `--kiosk-root`, or its `--kiosk-root` holds no log of the open session. wl-xcon's own row; accepted by wl.works 2026-12-11 (their kiosk spec §9, at `119c0a5a`)** | **`down`** | **`the kiosk's water is not read:` and which of the two, naming the session; the second names the folder, a path on the host** |
| 8 | a frame this console refused | `degraded` | `running · N lanes open` |
| 9 | a restart no person has acknowledged, the kiosk resumed | `degraded` | `running · N lanes open · restarted, not yet acknowledged at the console`, with `restarted_at` featured |
| 10 | an animal's own file is behind (its record could not be written; the rows wait in the session log) | `degraded` | `running · N lanes open · <id>'s <file> is behind`, for each |
| 11 | otherwise | `ok` | `running · N lanes open` |

- **Row 0 comes before every other row**, and is numbered 0 so that rows 1 to 11 keep the numbers wl.works accepted.
  Rows 1 to 11 apply while a frame names an open kiosk; row 0 while none does. `wlx taskd` resumes every kiosk session
  it finds open before it opens anything else, under the same number, so a kiosk session open on disk that no frame has
  named for the stale wait is one nothing runs: `wlx taskd` is down, or was started where it cannot see that folder.
  **This is the state after a reboot or a `wlx serve` restart when `wlx taskd` does not come back**: no frame has
  arrived, so row 1 cannot fire, and without row 0 the answer would be the `ok` of a host with no session attached.
  **Row 0 has row 1's grace.** A `wlx serve` restarted beside a kiosk that runs has no frame until `wlx taskd`'s next
  pass, which can take a whole trial, and a kiosk's `opened` row reaches the disk before the pass that names it; within
  the stale wait neither is `down`, and the answer is the one row 0 would replace. A frame naming a kiosk ends the count
  when it arrives, whether or not `/health` is asked while it is held. A session that was ended (its `closed` row
  written) is not open, and a host whose sessions are all ended answers as before. Only a `wlx serve` given
  `--kiosk-root` reads the folder, so a rig never takes this row.
- **Row 4 is how a pause shorter than wl.works' poll still raises one alert.** `wlx serve` keeps the count of the
  kiosk's pauses that its last answer for this session saw, and answers `down` once when the frame's count is
  higher. "The previous answer" is the previous authorized `/health` answer of any kind, a member's *Ask now*
  included. Before its first answer for a session, it compares with the count in the first frame of that session
  it received, which is 0 for a session opened while it ran. **An answer's count is kept only once the answer has
  been sent**, so an answer that could not be sent spends no `down`. "Sent" means handed to the host's kernel.
- **Row 5a and row 6's second cause (added 2026-12-12, wl.works to be told).** In both an animal that was to get its
  water at the kiosk can get none, and `/health` read `ok` once the restart was acknowledged. Neither is cleared by
  acknowledging a restart. Row 5a holds until the session is ended and the kiosk opened again with a calibration
  record. A lane is rebuilt as its animal next arrives, so row 6's second cause shows at that arrival, holds through
  later restarts, and clears when the lane is rebuilt or the session ends. An animal refused a lane it never had this
  session is said on the console and is not `down`. Row 5a is numbered so that rows 1 to 11 keep the numbers wl.works
  accepted; the answer's readings and `HealthResponse` are as they were.
- **Rows 0, 1, 5, 5a, 6 and 7 are wl-xcon's own calls**, made for the animals' water. Row 1 can alert when only the link
  between `wlx taskd` and `wlx serve` is broken while the kiosk still runs; the people then check the cage.
- **Row 7 (accepted by wl.works 2026-12-11, their kiosk spec §9, at `119c0a5a`).** Animals working and drinking while
  `wlx serve` reads none of it would be filed as not watered, while `/health` read `ok`. So it is `down`, and its
  `state` says why. Its sentence may carry the host's `--kiosk-root` path. **In row 7's state, `session`, `kind`,
  `cage`, `group`, `subject`, `state` and the pause and restart instants are sent as usual. `subjects`, every
  `water:<id>:<lab day>` reading and `unattributed` are not.** `subjects` is not sent because only the listing can name
  the animals, and a sentence in a contract key would break wl.works' parse. **wl.works reads their absence as
  "unknown": not "no animals" and not "the day is closed", and files nothing from it.** The display reading `water`
  repeats the cause. `GET /sessions` is `404` without `--kiosk-root`, and with a folder that holds no log of the session
  it lists no entry for it. A more urgent row (1 to 6, 5a included) owns `state` first; the `water` reading still names the wiring.
- **wl.works' alert names the animals without `subjects`.** When a kiosk starts answering `down`, wl.works tells the
  people of every animal with a kiosk session it already holds for that kiosk and day, and its message names them
  (wl.works' kiosk design §6). Those names come from what it has already filed from the listing, not from `/health`,
  so an alert in row 7's state, where `subjects` is not sent, still names them.
- **Not `down`**: a lane a person paused or stopped; a lane that reached its own stop; an End (the session closes,
  and the host reads idle); a day that cannot be counted. A kiosk has no read of an animal's earlier water that day
  (wl-xcon's XC-438), so every kiosk day is uncountable, and the kiosk refuses nothing on that ground. The old
  Appendix C's "a refusal because it cannot count the day's water" therefore never happens on a kiosk.
- **A missing reconciliation figure is never `down`, `degraded` or a message** (the listing's "not measured", below).

### A restart is held until a person acknowledges it

A kiosk session found open with no `closed` row is resumed under its own number, and `wlx taskd` writes a `restarted`
row in its session log. **`restarted_at` is published from that row until a person acknowledges the restart on the
kiosk page**, which writes a `restart_acknowledged` row naming who (a member or the box) and the restart it covers.
A second restart before that moves `restarted_at` to the later instant, and one acknowledgement covers every restart
up to its own instant. **It is read from the session log, not from memory**, so a `wlx taskd` or a `wlx serve`
restarted again still publishes it. A held restart is `down` (row 2); a resumed one is `degraded` (row 9), and alerts
no one, on the PI's answer to wl.works of 2026-12-11 (*"No alert if it resumed"*).

## `GET /sessions?since=<cursor>&limit=<n>`

Served behind the `/health` token only by a `wlx serve` given `--kiosk-root`. Without it, as on a rig, the path is
`404` with a JSON body.

### Paging

- **Both parameters are optional**, each a whole number at most once: `since` from 0, `limit` from 1. Any other key,
  a repeated key, or a value that is not a whole number is a `422`, `{"error": "unprocessable query", "said": ...}`.
- **The body is `{"cursor": <int>, "sessions": [...]}`**, wl-xpreproc's listing shape. **Each session is listed as
  it stands now.** Sessions are ordered by their latest change, `change_seq`. `cursor` is the last `change_seq` on
  the page, or `since` (0 without it) when the page is empty. The cursor only increases. A page shorter than `limit`
  means wl.works is caught up.
- **A session is listed again whenever any figure in it changes**: a received or earned total, an as-of, a first or
  last activity (in practice every trial), `day_closed`, `pending_rewards`, an unattributed or commanded figure,
  `end`, or a new animal-day. Nothing is throttled on wl-xcon's side; wl.works throttles its filing (its kiosk design
  §5.1).
- **A `since` is honored only if this `wlx serve` gave it**, among the last 64 cursors it gave. **Any other `since`
  lists every session again**, each numbered past both that `since` and this process's own counter. **So the first
  `GET /sessions` after a `wlx serve` restart relists every kiosk session on the host**: the restarted process gave
  no cursor yet. **wl.works accepts this** (2026-12-11): it upserts each entry and files only the difference from
  what it has already filed, so a relisted session files nothing twice. A cursor older than the last 64 distinct
  cursors this process gave lists everything again, the same way.
- **Demo sessions are never listed.** Without `since`, every kiosk session on the host is listed.

### One entry per kiosk session

| field | type | meaning |
|---|---|---|
| `session` | string `YYYY-MM-DD_NN` | the kiosk session's number, unique on the host, the sync box's |
| `kind` | string `kiosk` | constant |
| `cage`, `group` | string | as the console opened the session; `""` when it named none |
| `start` | instant | the session's open |
| `end` | instant or `null` | the End; `null` while the session is open |
| `change_seq` | integer | the cursor value of this entry's latest change |
| `subjects` | list | **one entry per (animal, lab day)** (below): wl.works files one ELN session per (kiosk session, animal, lab day) |
| `days` | list | **one entry per lab day** of the session (below) |

**An ended session never changes again.** Nothing is written to a session's log after its `closed` row, so its entry
is final, `day_closed` true on every day. (A closed session whose animal files were left behind is made whole when
that animal's next kiosk lane opens; that rewrites its files, never its figures.)

### `subjects[]`: one per (animal, lab day)

An animal has an entry for a lab day once it has any activity that day: a trial its lane started, a reward it earned,
or a reward attributed to it as its drinker. An enrolled animal that did nothing that day has none.

| field | type | meaning |
|---|---|---|
| `subject` | string | the animal ID |
| `lab_day` | `YYYY-MM-DD` | the day this entry counts |
| `first_activity`, `last_activity` | instant | the earliest and latest of the animal's trial starts that day, the charge instant of each reward it earned that day, and the charge instant of each reward attributed to it that day. **Charge instants, never attribution instants**, so both fall inside the lab day |
| `received.seen_drinking`, `received.credited_to_earner` | object `{"ml", "doses", "staff_asserted_ml", "as_of"}` | the water this animal received that day under each mark: `ml`, `doses`, the part of `ml` whose drinker a staff member asserted (`staff_asserted_ml`, part of `ml`, never added to it), and `as_of`, the instant of the latest attribution counted (`null` while the total is 0). **A reward charged before midnight and attributed after it counts toward the earlier day, and its `as_of` falls after that day's midnight**; wl.works keeps the filed instant within the day |
| `asserted_by` | list of actor objects | who asserted a drinker for any of it: `{"kind": "member", "account", "issuer", "token_id"}` or `{"kind": "box", "name"}`. **A member's display name is not sent** |
| `pump_raised` | object `{"ml", "doses"}` | rewards attributed to this animal that day on which the pump raised. **Never in `received`; shown, never filed** (the PI's ruling below). The uncertain ones (next row) are among them |
| `uncertain` | object `{"ml", "doses"}` | **the part of `pump_raised` nobody knows was given or not**: `wlx taskd` was killed, or lost its power, as it gave them (added 2026-12-13; rule 3a). Shown, never filed |
| `earned` | object `{"ml", "doses"}` | everything this animal's trials earned that day, whoever drank it, the pump-raised included. Shown, never filed |
| `day_closed` | boolean | the rule below |
| `pending_rewards` | integer | rewards charged that lab day, anywhere in the session, still waiting for an answer on who drank them; the same for every animal of the session-day |

**The marks.** `seen_drinking`: the camera, or a staff member, saw this animal drink it. `credited_to_earner`: nobody
confirmed was seen drinking it, so it is credited to the animal whose trial earned it. **That second mark is the PI's
decision of 2026-12-06** (wl-xcon's kiosk design §2), told to wl.works, which counts both marks toward the day.

**`day_closed`.** An animal's lab day D is closed when **both** hold:

1. **D has passed for the session**: its log holds a `lab_day` row entering a later day, or a `closed` row. Every
   reward charged on D is written before the row that says D has passed.
2. **No reward charged on D is pending anywhere in the session**: every reward of D has its attribution written.
   That covers every earner, because a pending reward, a manual one or another animal's, can still be attributed to
   this animal as `seen_drinking`.

So `day_closed` is the same for every animal of one session-day, and **once true it never turns false, and the entry
never changes again**. A reward charged before midnight and attributed after it keeps D open until it is answered. An
identity source that never answers keeps D open until the End, which credits every pending reward to its earner or
records it unattributed; a restart does the same. If `wlx taskd` dies and is not restarted, D stays open, and wl.works
leaves the animal's session unended, which is the honest reading.

### `days[]`: one per lab day of the session

One entry for each lab day the session was open on: the day of its open, each day a `lab_day` row entered (a restart
whose down time crossed midnight enters each), and each day a reward was charged or a trial started.

| field | type | meaning |
|---|---|---|
| `lab_day` | `YYYY-MM-DD` | the day |
| `commanded_ml`, `commanded_doses` | number, integer | every reward charged that day, each lane's and each manual one, **those the pump raised on included**: fluid commanded, never fluid received |
| `pump_raised_ml` | number | **the part of `commanded_ml` the pump raised on**, the uncertain among it (below) |
| `uncertain_ml` | number | **the part of `pump_raised_ml` nobody knows was given or not** (added 2026-12-13; rule 3a) |
| `delivered_ml` | `null` | the sync box's delivered line, a count of reward commands. **Not measured** (wl-xcon's XC-384, XC-671) |
| `reservoir_start_ml`, `reservoir_end_ml` | `null` | the shared reservoir's readings, for the whole session, never per animal. **Not measured** (XC-389) |
| `verdict` | `null` | the reservoir's drop against commanded, by XC-389's threshold once designed. `"agree"` or `"disagree"` then; **`null` whenever `not_measured` is not empty** |
| `not_measured` | list of strings | which of `delivered`, `reservoir_start` and `reservoir_end` were not measured: **today always all three** |
| `delivered_note` | string or `null` | the reconciliation's sentence when a measured delivered figure disagrees with commanded; `null` when it agrees or is not measured, so today always `null` |
| `unattributed` | object `{"rewards", "doses", "ml"}` | manual rewards nobody earned and nobody was seen drinking, recorded for no animal. **In no animal's figures.** Attributions are final in wl-xcon: no reward is assigned to an animal afterwards |
| `day_closed` | boolean | as in `subjects[]` |
| `pending_rewards` | integer | as in `subjects[]` |

**Not measured is never a fault.** Until the delivered line (XC-384) and the reservoir readings (XC-389) exist, a
day's figures are `null`, its `verdict` `null` and `not_measured` names all three. wl-xcon never compares commanded
with a figure that was not given, never says *delivered below commanded* for one, never sends a message for one, and
never makes `/health` anything but `ok` because of one. wl.works shows such a day as *Reservoir — no verdict yet* and
holds nothing.

## The rules wl.works may rely on

1. **A received total never falls.** The listing counts only rows written in the kiosk's session log, never `wlx
   taskd`'s memory. A reward counts as received **only once both its `charged` and its `attributed` rows are
   written**; its volume, its mark and whether the pump raised on it are then final. Rows are only appended, and an
   attribution is final. A charge whose rows a crash kept from being written was never
   listed; the restart writes them, marked uncertain (rule 3a), so the next listing gains it and nothing falls. Earned, commanded, pump-raised and unattributed figures come from rows never rewritten, and
   cannot fall either. A fall would be a wl-xcon defect.
2. **The marks are closed.** Received water arrives under `seen_drinking` or `credited_to_earner` only. A reward is
   in at most one animal's `received`. A reward drunk by another animal is in its earner's `earned` and its drinker's
   `received`, so it is counted once in each sum.
3. **A dose the pump raised on is not received water.** The PI's ruling of 2026-12-11, asked in the UI (*"Don't
   count it"*): such a reward stays charged and recorded, is in its earner's `earned` and its day's `commanded_ml`,
   and is listed apart as `pump_raised` under the animal it was attributed to. **It is never in `received`**, on the
   console and in the listing alike.
   **3a. A dose a crash left uncertain is listed the same way, and said apart** (added 2026-12-13; the PI, that day,
   asked in the UI). Each dose is on the kiosk's disk before its pump is told. Where `wlx taskd` then died before it
   wrote what became of the dose, the restart lists it as `pump_raised` and, within that, as `uncertain`: earned and
   commanded, never received, though the animal may have drunk it. It is under the animal that **earned** it unless
   staff had said who was drinking: nobody was asked who drank it. **A reader that does not know `uncertain` still
   counts right**: it sees a dose the pump raised on, and misses only that the water may have been drunk.
4. **Every reward charged on a day is in exactly one of four places**: pending (no attribution written yet), the day's
   `unattributed`, one animal's `pump_raised`, or one animal's `received` under one mark. So, up to the 1 µL rounding,
   `commanded_ml` is the sum of the pending rewards' volume, `unattributed.ml`, every animal's `pump_raised.ml` and
   every animal's `received` under both marks. **The day's `pump_raised_ml` is an "of which" figure across all four:
   it overlaps `unattributed` and the pending rewards by design.** A manual reward nobody was seen drinking, on which
   the pump raised, is counted in `unattributed` and in `pump_raised_ml`, and in no animal's figures. **So
   `unattributed` counts rewards recorded for no animal, not water known to have been given**; its raised part is in
   `pump_raised_ml`. If wl.works ever lets a person assign an unattributed reward to an animal, that reward's raised
   part must be told apart first, or an animal is recorded as watered with water it did not get.
5. **`/health` and the listing agree**: both come from one reader of the written rows. The kiosk page's own figures
   can run one trial ahead; they are for staff and are never published.
6. **A closed day never changes**, and **an ended session never changes**.

## What this cannot report

- **An unreachable kiosk looks idle.** wl.works opens every connection. When `wlx serve` cannot be reached, its
  answer never comes: wl.works records no observation, the kiosk ages into *not heard from*, and **nothing alerts**,
  because a kiosk's alert opens only on an answer of `down` (wl.works' lab-host spec
  `docs/superpowers/specs/2026-10-11-what-wl-works-gives-a-lab-host-and-a-workstation-design.md` §5.3, and its
  protocol copy's Part 1, item 4, read at its `origin/main` `2a1e1bc7` on 2026-12-11). A dead kiosk host or a broken
  network is silence, which reads the same as a kiosk nobody uses (S13 §4.1's residual, stated rather than solved).
  Only a light at the cage can report it, and that is wl-touchtrain's status light.
- **A second kiosk session open on disk waits behind the first.** `wlx taskd` resumes the sessions it finds open one
  at a time, and while a frame names the first, row 0 is not asked, so a second that nothing runs is not reported
  until the first ends (XC-682).
- **A pause wholly inside a restart of `wlx serve` is never answered `down`.** Row 4's count is kept in that
  process's memory; a restarted `wlx serve` compares with the count in the first frame it receives (XC-672).
- **A pause that opened before the session's first frame reached `wlx serve` and cleared before its first answer**
  is not answered `down` either: the first frame already carries it (XC-674).

## A rig is unchanged

Every branch above is taken only while the idle frame carries a kiosk, or, for row 0, by a `wlx serve` given
`--kiosk-root`, which a rig's never is. **A rig's `/health` is the same, byte for byte**, as before the kiosk was built
(`tests/fixtures/rig_health_a5f1b819.json` holds it), and a rig's `GET /sessions` stays `404` (wl-xcon's XC-394).
