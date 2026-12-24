# The session number from the sync box (XC-460)

**Status: approved by the PI, 2026-12-03, with its five welfare items (§7)** ("Approve design and items", in the UI),
and question 2 answered "Carry on, with a warning". It changes one welfare-listed function, `Service._open` (§7);
the built change returns to him for his welfare review of the code before merge.

Read at wl-xcon `main` `b71281be` (branch `jan-path`) and wl-sync `main` `d10df6c` (2026-11-22). wl-sync's session
code, its design and its MATLAB client are byte-identical there to `fc18551`, the commit wl-preproc pins
(`git diff fc18551 d10df6c`, checked 2026-12-03; only the handover's links and the unit file's comments differ).
Plan: `docs/superpowers/plans/2026-12-03-sync-box-client.md`.

## 1. What the box offers (read in wl-sync's source)

| Route | Token | Answer (200) | Source |
|---|---|---|---|
| `GET /session` | none | `{"session_id", "opened_at"}`, both `null` when none is open | `wl_sync/endpoint.py:303-307` |
| `POST /session/open` | bearer | body `{"request_id"}`; answer `{"session_id", "opened_at", "closed"}` | `endpoint.py:334-349` |
| `POST /session/close` | bearer | body `{"session_id"}`; answer `{"closed"}` | `endpoint.py:352-370` |

- **The box mints every number**, `YYYY-MM-DD_NN`: one above the day's highest folder, `_01` to `_99`
  (`wl_sync/sessions.py:173-188`). `_00` is its between-sessions stand-in and never a session (`sessions.py:62-64`).
- **An open is safe to resend.** The same `request_id` as the open session returns that session unchanged
  (`sessions.py:210-212`).
- **An open while another session is open closes the old one** and names it in `closed` (`sessions.py:213-217`;
  its handover, `HANDOVER-wl-expcontroller.md:536`). So the rig must never ask for an open while it holds a session.
- **A close names its session.** Any other is refused with 409 and the id that is open, or `null`
  (`sessions.py:220-230`, `endpoint.py:320-322`).
- **503 means nothing happened** (the box's recording loop did not take it within 5 s, its default,
  `endpoint.py:287-297, 387`). **500 means the outcome is unknown** (`endpoint.py:327-331`). 401 is a wrong token,
  403 a box with no token, which then serves `GET` only and keeps recording (`endpoint.py:206-229`,
  `wl_sync/cli.py:1814-1837`).
- Port 8740, token `/etc/wl-sync/session-token` on the box (`deploy/wl-sync.service:29`; `deploy/README.md:386-401`
  says the same token goes on the task PC).
- What the box asks of us is its design §3.6 (`docs/superpowers/specs/2026-10-18-session-identity-design.md:217-222`):
  open and use the returned id, refusing and saying why if the box cannot be reached, never typing an id; close
  with that id; on a resume, `GET /session`. Its retry rules are its handover's "Retrying"
  (`HANDOVER-wl-expcontroller.md:553-562`).

## 2. What changes on the rig

Today the person types the session id in the New session dialog (`wl_xcon/web.py:9208`, sent as
`OpenSession.session_id`). After this, **a real session's number comes only from the box**, asked by `wlx taskd`
itself; the dialog's id field is gone, and a typed id is refused. A new module, `wl_xcon/syncbox.py`, talks to the box
with Python's standard library (no new dependency) and has three forms, as the card has: **`Http`**, the real box;
**`Simulated`**, an in-process box for tests and development; **`Absent`**, which refuses, used when no box is named.

**The rig talks to the box only when no session is open in it**: before an open's session exists, after a close, before
a resume, and once at startup. Each exchange waits at most the bound in §5. No trial runs then, so no frame waits on
the box.

## 3. Each moment

| Moment | What the rig does |
|---|---|
| **Open** | All of the rig's own checks run first, as today, the far-departure question included. Only when the open would succeed does the rig ask the box, then marks the departure under the box's number. **A refused open never asks the box.** |
| Open, box cannot be reached | Resends with the same `request_id` (§5), then **refuses, saying why; nothing written** (the PI, 2026-11-07). The departure typed is the real time, so when the open succeeds later the out-of-cage limit counts from when the animal left, as after any refused open today. If the box's answer was lost, the next open resends the same `request_id` and gets that session back. |
| Open, token file missing, unreadable or empty | Refused before anything is sent, naming the file, never its contents. Re-read at every open, so fixing the file needs no restart. |
| Open, the box refuses (401, 403, the day's 100th open, anything else) | Refused, with the box's own words. |
| Open, the box's answer is not a usable number (not `YYYY-MM-DD_NN`, `_00`, or a number this rig has already used) | Refused, nothing written; for a used one the box is told to close it. *My call.* |
| Open, the box says it closed another session (`closed`) | The session opens; a warning on its feed says which session the box closed and that its close was missed. |
| Open, marking the departure is refused after the box gave a number (a welfare rule) | Refused as today; the box is told to close the unused number. That number is skipped. *Rare; my call.* |
| **Close** | After the return is recorded and the rig's session has closed, the rig tells the box. **A box that cannot be told never holds up or undoes an end.** |
| Close, box down or token unreadable | The end stands. The console warns that the box was not told and will close that session at the next open, so its recording between visits lands in that session's folder until then. *My call.* |
| Close, the box says that session is not open | The end stands; a note says so. Nothing is done to whatever is open. |
| **Resume after a crash** | The rig reads `GET /session`. The box naming this session: carry on. |
| Resume, the box names another session | **Refused**, saying which: its records would land in another visit's folder (an anti-goal of both repositories). End session stays open to the operator. *My call.* |
| Resume, the box has none open, or cannot be reached | **Resumes with a warning** saying the box cannot confirm it. The number is already the box's, so nothing is typed. *The PI, 2026-12-03: "Carry on, with a warning".* |
| A session ended without its return, or the service stopped | Nothing is told: the visit goes on, and the box keeps the session open for the resume. |
| **Startup** | One `GET /session`, said on `wlx taskd`'s first lines. A session open on the box that this rig has no record of is a warning: the next open closes it. |

## 4. The demo and the simulator

- **A demo never asks the box**, on a demo service (`wlx demo`, `wlx taskd --demo`) or on a rig's demo folder. Its
  number stays the generated `demo-YYYYMMDD-HHMMSS` (`wl_xcon/demo.py:478`). `--demo` refuses `--sync-box`. So
  **`wlx demo` keeps working with no box.**
- **`--sync-box simulated`** gives the in-process box, minting `YYYY-MM-DD_NN` one above the rig's own folders, with
  wl-sync's rules: resend by `request_id`, close by id, `closed` on a missed close, the `_99` limit. Tests make it
  fail each way (unreachable, 503, 500, 401, 403, a lost reply). The startup lines and each session's record say
  "simulated sync box". The day `wlx taskd` gains a real card or pump, `simulated` is refused beside it, as a demo
  refuses them: that waits on the DIO card's driver (pitfall P10).
- **`wlx run`** keeps `--session-id`: it runs only on the simulated card and pump (`wl_xcon/cli.py:2272-2274`) and
  never records a real animal. The backlog's "replaces `wlx run --session-id`" is read as: the typed id goes from
  every path that can open a real animal's session. *My call.*

## 5. Settings

Flags of `wlx taskd`, said on its startup lines with "(default, unmeasured)" beside each default. None is a timing
claim; the first bench day with the box measures what an open takes.

| Flag | Default | Why that default |
|---|---|---|
| `--sync-box HOST:PORT` or `simulated` | none: every real open refused (`Absent`) | A rig without a box cannot get a number. |
| `--sync-token-file PATH` | none; required beside `HOST:PORT` | The token is the box's own file, copied. |
| `--sync-connect-timeout S` | 2 s | Engineering default. |
| `--sync-reply-timeout S` | 10 s | Above the box's own 5 s wait (`endpoint.py:387`). |
| `--sync-attempts N` | 3 | Resends on no answer, 503 or 500, same `request_id`. |
| `--sync-retry-gap S` | 1 s | As wl-sync's MATLAB client (`deploy/monkeylogic/wlsync_session.m:102`). |

With the defaults, an open waits at most 8 s for a box that never connects and 38 s for one that connects and never
answers (3 x (2 + 10) + 2 x 1): arithmetic of the settings, not a measurement. **The connect timeout bounds the name's
lookup too, and is one budget across every address the lookup gives** (amended after the whole-build review, I1, the
ruling of 2026-12-03): the lookup runs on a worker thread waited on within it, so an mDNS name with the box off costs
no more than the bound. **Give the box by IP address** (`--sync-box 192.168.x.y:8740`), which needs no lookup; a name
such as `wl-rig-sync0.local` works, within the same bound. *Flags, not console settings, is my
call*: they belong to the rig's network, not to a task.

## 6. What the console shows

- **The New session dialog** shows, where the id field was, "Session number: from the sync box at
  wl-rig-sync0.local:8740". With no box named, it says "This rig names no sync box, so no session can open here", and
  Open is disabled; a demo still opens. The idle frame carries which box (a link schema bump).
  *Since 2026-12-13 (XC-356) it also has a tick for each recording system the rig's file lists, the sync box's on unless
  the box is simulated; the box's own word replaces that tick when this client can ask it (XC-740).*
- **A refusal** shows where every open refusal shows today, in plain words, for example: *"Not opened: the sync box at
  wl-rig-sync0.local:8740 did not answer (connection refused, 3 tries). The session number comes only from the box,
  so no session opens without it. Nothing was recorded. Check that the box is on and on the rig network, then open
  again."*
- **After the open**, the header shows the box's number, as it shows the typed id today. Each exchange with the box is
  one row of the session's `xcon/sync_box.jsonl` (new, informational; *my call*).

## 7. Welfare: what it touches

`Service._open` is welfare-listed (`docs/design/architecture.md`, "Welfare-critical modules"), and the box must be asked
inside it, after its refusals and before its first write. Nothing else on the list changes: the close is told from
`_end`'s callers (`Service._route`, `Service.step`) after `_end` or `_close_stranded` returns, and the
resume's check is in `Service._resume`, which is not listed. No function is added to the list. **For approval:**

1. A real open asks the box for its number only after all of `_open`'s refusals and the departure's decision (a far
   departure asked and answered), and before the departure is marked, which is the first thing written.
2. If the box gives no number, the open is refused and nothing is written; the animal's out-of-cage time is not
   tracked by the rig until an open succeeds, and then counts from the departure typed.
3. If marking the departure is refused after the box gave a number, the open is refused as today and the box is
   told to close the unused number.
4. A typed number is refused on every real open. A far departure's question stays bound to the animal, deployment
   and setup it was asked for (`_unasked`, unchanged), no longer also to a typed number.
5. The box is told of an end only after the return is recorded and the rig's session has closed; failing to tell it
   never holds up or changes the end.

## 8. Tests

On the simulated box, through the link, as the page sends (test the path, not the piece): an open gets the box's
number and its folder; a refused open (stranded, a session open, unanswered far departure, unaccepted warning) sends
nothing to the box; each box failure refuses with its sentence and writes nothing; a lost reply's resend gets the
same number; a typed id is refused; `closed` warns; a used number is refused and released; an end tells the box, a
down box leaves the end standing; a stranded session's end tells the box; each resume case of §3; a demo, and
`wlx demo` end to end, never touch the box. The client against a stub HTTP server: every status, a non-JSON answer,
a hung reply bounded by the timeout, the token never in any message. **A contract test against wl-sync's own
endpoint** (`wl_sync.endpoint.serve` in-process, at wl-preproc's pin, as CI installs it): open, resend, close, wrong
close, missed close. The page: the dialog without the id field, no text overlapping at 1024, 1280 and 1440 px. Every
new check proven able to fail with `tools/mutate.py --all wl_xcon/syncbox.py`.

## 9. My calls, in one place

The box asked last inside `_open` (§3, §7); a used or malformed number refused (§3); a missed close left to the box's
next open (§3); refusing a resume when the box names another session (§3); `wlx run` keeping `--session-id` (§4);
`--sync-box simulated` for development (§4); the six flags and their defaults (§5); `xcon/sync_box.jsonl` (§6).

## 10. Questions for the PI

1. **Approve this design, and its five welfare items (§7)?**
2. **A resume the box cannot confirm** (it cannot be reached, or holds no session): carry on with a warning, as
   proposed, since the number is already the box's; or refuse, as for an open? A refused resume leaves the
   session to be ended with its animal's return.
