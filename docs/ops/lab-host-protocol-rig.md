# Appendix B — a rig (`rig`), written by wl-xcon

wl.works copies this file byte for byte at a named wl-xcon commit.

This is the rig's appendix of the lab-host protocol. The common part is wl.works' `docs/ops/lab-host-protocol.md`:
the token, `GET /health`, the codes and the timings. A rig is a machine whose `lab_host.kind` is `rig`. Its
`GET /health` is served by `wlx serve` (`wl_xcon/health.py`). The body is wl-preproc's `HealthResponse`, schema
version 1, and wl-xcon contract-tests it against wl-preproc's own model. This appendix says what a rig's readings
mean. Where it and the common part differ for a rig, this text holds. The kiosk's appendix is a separate file,
`docs/ops/lab-host-protocol-kiosk.md` (Appendix C); how a kiosk host differs from a rig is at the end of this one.

## The readings wl.works reads by key

Five readings are a contract. Each is read by its `key`. Its `label` is for display, and every `value` is plain
text: `<`, `>` and `&` are spelled `(lt)`, `(gt)` and `(amp)`, as wl-preproc's `plain_text` does. **A key that is
absent means what its absence rule says. It is never sent with an empty value.**

| key | label | value | present | absent |
|---|---|---|---|---|
| `session` | Session | the bare session id, verbatim, e.g. `2027-01-14_01` | a session is open on the rig, from its open until it closes at the animal's return | no frame has reached the console; no session is open; the session's animal is back (`closed`); a demo |
| `subject` | ID | the animal ID (below), e.g. `ziggy` | with `session`; and with no session open, for a stranded animal (below) | whenever `session` is absent and no animal is stranded; a demo |
| `session_kind` | Kind | `training`, `piloting` or `recording` | with `session` | whenever `session` is absent |
| `task` | Task | the running task's declared name (its file's stem for a task declaring none; since the paradigms build, 2026-12-03, until then the task file's path), or `no run yet` before the session's first run | with `session` | whenever `session` is absent |
| `out_since` | Out of cage since | the recorded departure from the cage, ISO 8601 in the rig's local zone with its offset, to the second and rounded down, e.g. `2027-01-14T09:02:00+01:00` | the departure is recorded and the return is not; and with a stranded animal's `subject` | before a departure, after the return, a cage-side session (no departure is recorded), a demo, and an instant the rig cannot give (the rest of `/health` still answers) |

- **`session` is the sync box's number** (wl-xcon's XC-460, 2026-12-03). The rig asks the box for each real
  session's number at its open and never takes one typed, and it refuses a number that is not `YYYY-MM-DD_NN` with
  an index from 01 to 99. Only a session opened before then and resumed after it carries an id its operator typed,
  held only to the rig's folder-name rule; such an id that is not `YYYY-MM-DD_NN` can still reach wl.works, which
  shows it as *malformed*.
- **`out_since` is the instant that bounds the session's out-of-cage time**: an amended departure is the amended
  one. On the day the clocks go back, the same wall time occurs twice, and the offset tells the two apart
  (`2027-10-31T02:30:00+02:00`, then `+01:00`, in Brussels). `out_since` reports. It does not change how the rig
  records or limits the time out of the cage. The rig's 8-hour limit stays the rig's.
- **A demo publishes none of the five.** A demo is the test monkey's session, and its frames say `demo`.

## A stranded animal

An animal is stranded when its record has it out of the cage with no return and no session is open: the rig
software stopped, for example, with the animal still out. While one is, the rig publishes that animal's `subject`
and `out_since`, and no `session`, `session_kind` or `task`. **So nothing attaches.** wl.works can still offer the
rig's departure time for its 7-hour nudge and 8-hour warning, which are then the only clocks running for that
animal.

- **If two are out, the one that left first is published.** A tie goes to the first in the rig's own order.
- **Passed over**: a session whose record cannot be read, one whose departure cannot be given, and every demo's.
- **The verdict stays `degraded`**, and the `stranded` reading is featured while an animal is stranded.

## The animal ID and the Nickname

An animal has two names on a rig.

- **The animal ID leaves the rig.** It is at most 8 lowercase letters or digits (`^[a-z0-9]{1,8}$`). It is
  element-animal's `subject`, wl-preproc's subject and wl.works' `rigName`, and the 8 is that fixed contract,
  not a setting. **The rig derives it from the animal's folder name, lowercased** (A to Z only): the folder
  `Ziggy` is the animal `ziggy`. At a session's first run the rig warns when a folder gives no ID, or gives the
  same ID as another animal's folder. It never refuses.
- **The Nickname stays on the rig.** It is free text of up to 64 characters, in `nickname.txt` in the animal's
  folder. The console shows it beside the ID, `ziggy (Ziggy Stardust)`. **It is never sent**: no reading carries
  it, and wl.works keeps its own name for the animal.

## Everything else

- **Every other reading is for display and is not a contract.** This covers `state`, `refused`, `out_of_cage`,
  `duration_warning`, `fluid_session`, `supplement`, `trials`, `presentations`, the outcome families, `hangs`,
  `stranded`, `last_frame` and `streams`. wl.works shows them as text and does not read them by key.
  With no frame received, `state` names the endpoint the console reads and says that nothing has arrived there, or
  that something sending there cannot be read.
- **Exactly one reading is featured, the most urgent.** The featured reading and the verdict are wl-xcon's P4d-2b
  browser console design, §3 (`docs/superpowers/specs/2026-09-26-P4d2b-browser-console-design.md` in wl-xcon),
  which holds the verdict table. `unknown` is never emitted.
- **`actions` is always empty, and a rig publishes no jobs.** No welfare action goes through wl.works.
- **`GET /sessions?since=<cursor>` is asked and not served.** wl.works asked for it on 2026-10-19. It is
  wl-xcon's XC-394, which waits on the reservoir readings (XC-389). Until then a rig answers that path `404`,
  with a JSON body.

## A kiosk host is not a rig

A kiosk host (`lab_host.kind` `kiosk`) runs the same `wlx serve`, given `--kiosk-root`. Its fields are wl-xcon's
kiosk plan's Task 19 field draft, which wl.works accepted as a whole on 2026-12-11, as built and written in the
kiosk's appendix, `docs/ops/lab-host-protocol-kiosk.md`, which holds where the two differ. Nothing in it changes a
rig's answer: **a rig's `/health` is the same, byte for byte**, and a rig's `GET /sessions` stays `404`. In short:

- **`/health` while a kiosk session is open** carries no rig contract key (`session_kind`, `task`, `out_since`).
  Its contract keys are `session`, `kind` (always `kiosk`), `cage`, `group`, `subjects` (each animal-day not yet
  closed, `<id> <lab day>` joined by ` · `), `subject` (the animal confirmed at the kiosk now), `state`,
  `paused_since`, `resumes_at` and `restarted_at`; instants are in `Europe/Brussels` with their offset, whatever
  the host's zone. `water:<id>:<lab day>` and `unattributed` are for display only. The verdict is `down` while the
  kiosk is quiet, held after a restart, paused, or was paused and resumed since the previous answer (for that one
  answer, the first answer for a session included), when its session log cannot be written, when a fault stopped
  a lane, or when this `wlx serve` cannot read the kiosk's water (started without `--kiosk-root`, or given a folder
  with no log of the open session: `state` says which, and `subjects` is not sent); `degraded` for a refused frame,
  a restart no person has acknowledged at the console, or an animal's own file behind. With no kiosk open, `state`
  is `idle · no kiosk session open` and the verdict a rig's idle one: `ok`, or `degraded` for a refused frame or a
  quiet stream; but `down` when `--kiosk-root` holds a kiosk session open on disk that no frame has named for the
  stale wait (Appendix C's row 0).
- **`GET /sessions?since=&limit=`** is served, behind the `/health` token: wl-xpreproc's `{"cursor", "sessions"}`
  paging, one entry per kiosk session with a `subjects` entry per (animal, lab day) and a `days` entry per lab
  day. wl.works files kiosk water from it alone.
