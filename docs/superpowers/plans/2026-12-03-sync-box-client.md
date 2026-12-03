# The session number from the sync box (XC-460): implementation plan

> **For agentic workers:** the PI's process rule of 2026-11-07 governs: "a plan is a design and a list of tests, built
> once"; **a fresh builder per task**, no per-task review, **one whole-build review at the end**. A builder sees its
> own task, this header, Global Constraints, Review Focus and Calls, the design, and the Interfaces blocks of earlier
> tasks. No complete code is given here; the tests are the specification.

**Status: built, Tasks 1 to 6 (2026-12-03), on the design the PI approved on 2026-12-03 with its §7 welfare items 1
to 5** ("Approve design and items"; a resume the box cannot confirm: "Carry on, with a warning"). That approval is
what Task 3's manifest update names. **The built `Service._open` returns to him for his welfare review before the
merge.** As written before the approval: nothing was built before it, and Task 3 did not start until the design's
status line recorded it.

**Goal:** a real session's number comes only from the sync box, asked by `wlx taskd` at an open; the box is told at
the close and read at a resume; if it cannot be reached the open is refused, saying why; a demo never asks it.

**Architecture:** a new module `wl_xcon/syncbox.py` (standard library only: `http.client`, `json`, `uuid`) with
`Http`, `Simulated` and `Absent`; `Service` takes one (`sync_box=`) and uses it in `_open` (welfare-listed), in
`_route` and `step` after an end, in `_resume`, and at startup; the idle frame says which box; the New session dialog
loses its id field.

**Spec:** `docs/superpowers/specs/2026-12-03-sync-box-client-design.md` (§N below are its sections).

**Where:** worktree `.claude/worktrees/jan-path`, branch `jan-path`, from `main` `b71281be`. Ledger, git-ignored:
`.superpowers/sdd/2026-12-03-sync-box-client/`.

## Global Constraints

- **wl-sync's behavior is as read in its source** (§1; wl-sync `d10df6c`, session code identical to wl-preproc's pin
  `fc18551`). Never infer it from its README. The contract test (Task 1) runs its real endpoint.
- **The rig talks to the box only when no session is open in the service** (§2). Nothing in `taskd.Session`, a run or
  a trial calls `syncbox`. No timing claim: every bound is a setting, labeled "(default, unmeasured)".
- **A real open never takes a typed number.** `OpenSession.session_id` must be `""` for a real open; a demo keeps its
  own. The number's form is checked by the service, whatever the box: `^\d{4}-\d{2}-\d{2}_\d{2}$`, index 01 to 99, and
  `service._folder_name` (unchanged).
- **Never `POST /session/open` while `self.session` is set or `self.stranded` is non-empty**: the box would close
  that session (§1).
- **The token is never printed, logged, recorded or put in a message**; its path is.
- **Welfare-listed code:** only `Service._open` changes (Task 3). `Service._end`, `_unended`, `_close_stranded`,
  `_start`, `_unasked`, `_folder_name` and every other listed item stay byte-identical. No item is added to the list.
- US English; UTF-8 declared first in HTML; no text overlapping or cut in anything shown (the PI, 2026-11-20).
- Never `git stash`, never push, **never run `tools/mutate.py` or `tools/mutation_gate.py` locally** (CI's gate sweeps
  the changed modules on push; the hand sweep, `tools/mutate.py --all wl_xcon/syncbox.py`, runs before the merge ask).
- Commit only behind a passing full suite in the same chain, run from the worktree (never `-I`):
  ```bash
  cd /Users/jakewesterberg/GitHub/wl-xcon/.claude/worktrees/jan-path && set -o pipefail && \
  PY=/Users/jakewesterberg/GitHub/wl-xcon/.claude/worktrees/engine-a2/.superpowers/venv/bin/python && \
  WLX_REQUIRE_PREPROC=1 WLX_REQUIRE_BROWSER=1 WLX_REQUIRE_XTASKS=1 PYTHONDONTWRITEBYTECODE=1 \
    $PY -m pytest -q -p no:cacheprovider -n auto 2>&1 | tee .superpowers/sdd/2026-12-03-sync-box-client/suite-T<N>.log && \
  python3 tools/welfare_diff.py b71281be HEAD | tee .superpowers/sdd/2026-12-03-sync-box-client/welfare-T<N>.log && \
  git add <files> && git commit -F <msg>
  ```
  Read the suite's last line (`N passed`, none skipped or failed), and the welfare log: "nothing to read" in Tasks 1
  and 2, and from Task 3 on `service.Service._open` alone `DIFFERS`, its `approved` naming the PI's approval and date.
- Commit trailer: `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`. Repo dates: `TZ=America/New_York date +%F`.
- Docs a task touches change in its commit; the backlog's shape is held by `tests/test_backlog.py`.

## Review Focus

1. **A refused open never reaches the box** (stranded, a session open, a far departure unanswered, warnings not
   accepted, a bad animal): Task 3's `test_a_refused_open_sends_nothing_to_the_box`.
2. **A lost reply**: the box opened, the rig never heard; the next open gets the same number and the box closes
   nothing: Task 3's `test_an_open_whose_answer_was_lost_gets_the_same_number_next_time`.
3. **An end never waits on or is changed by the box**: Task 4's `test_a_box_that_cannot_be_told_leaves_the_end_standing`.
4. **The token in no message, row or log**: Task 1's `test_the_token_appears_in_no_message`, Task 3's
   `test_no_sync_box_row_holds_the_token`.
5. **`wlx demo` with no box at all**: Task 2's `test_wlx_demo_runs_with_no_sync_box`.

## Calls taken in this plan

1. The box is asked inside `_open`, after `_marks.page_departure` returns and before `_marks.depart` (design §7 item 1);
   the session is built before it on a stand-in number, `PENDING = "pending-sync-box"`, which is never written
   (nothing is written before `depart`: `Session.left_cage` writes the first row, `taskd.py:2064-2098`), and its
   `spec.session_id` is set to the box's number before `depart`.
2. The `request_id` of an open whose outcome is unknown is kept on the service (`Service._sync_request`) and reused
   by the next real open; cleared on any definite answer. A service restart forgets it; the box then closes that
   session at the next open and the rig warns (§3). **Amended after the whole-build review (I2, the ruling of
   2026-12-03):** kept until an open succeeds, whatever refuses it, since a refusal says nothing of an earlier
   request's outcome; clearing it on a refusal that never reached the box made the next open mint a second session.
3. Resends: on a transport failure, 503 or 500, up to `--sync-attempts`, `--sync-retry-gap` apart, same `request_id`
   for an open, same id for a close (a 409 on a resent close whose `open` is not ours means the first closed it:
   wl-sync's handover, "Retrying"). Every other status is final.
4. `xcon/sync_box.jsonl`: one row per exchange, `{"at", "asked", "address", "request_id"?, "status"?, "answer"?,
   "said"?}`; a refused open's exchange goes to the refusal only, since no folder exists.
5. The idle frame's new field `sync_box: str`, `"none"`, `"simulated"` or `"HOST:PORT"`; `link.SCHEMA` takes the next
   number free at merge (main holds 25; `drawings` takes 26 at its merge).

---

### Task 1: The client, `wl_xcon/syncbox.py`

**Files:** create `wl_xcon/syncbox.py`, `tests/test_syncbox.py`, `tests/test_syncbox_contract.py`; modify
`docs/design/architecture.md` (an interface row: the sync box client, its three forms).

**Interfaces (produces):**
- `Opened(session_id: str, opened_at: str, closed: str | None)`, `Current(session_id: str | None, opened_at: str | None)`,
  `Closed(session_id: str, already: str | None)` (`already`: the box said it was not open; the `open` it named, or `"none"`).
- `class Refused(Exception)`: `.sentence` (plain, for the console), `.status: int | None`, `.unknown: bool` (true
  when the box may have acted: a transport failure after sending, a timeout, a 500).
- `Http(host, port, token_file, *, connect_s=2.0, reply_s=10.0, attempts=3, gap_s=1.0, sleep=time.sleep)`;
  `Simulated(root: Path, wall_clock, *, faults: list | None = None)`; `Absent()`. Each has `.address: str`,
  `open(request_id) -> Opened`, `close(session_id) -> Closed`, `current() -> Current`, raising `Refused`.
  `Absent` raises on every call, saying no box is named.
- `NUMBER = re.compile(r"\d{4}-\d{2}-\d{2}_\d{2}")` and `usable(text) -> str | None` (why not, or `None`).

**Tests, failing first:**
- `test_syncbox.py`, `Http` against a stdlib `ThreadingHTTPServer` stub in the test: each status of wl-sync's table
  (200, 400, 401, 403, 404, 405, 409 with and without `open`, 413, 500, 503) gives its `Opened`/`Closed` or a
  `Refused` whose sentence quotes the box's `error`; a non-JSON and an HTML answer; connection refused; a stub that
  accepts and never answers is bounded by `reply_s` (a fake `sleep` and a short timeout, no real wait over 1 s);
  resends happen on 503, 500 and transport failure only, with the **same `request_id`**, `attempts` times; the token
  file missing, a folder, unreadable (skipped as root), empty, not UTF-8: refused before any request, naming the path;
  `test_the_token_appears_in_no_message` (a distinctive token; every `Refused.sentence` and `repr` in this file's
  cases is free of it); the `Authorization: Bearer` header sent on POSTs only; `usable` refuses `"s1"`,
  `"2026-12-03_00"`, `"2026-12-03_100"`, `"../x"` and takes `"2026-12-03_01"`.
- `Simulated`: mints one above the highest `<date>_NN` folder under `root`; the same `request_id` returns the same
  number; an open while one is open reports `closed`; a wrong close gives `already`; `_99` refused; each fault in
  `faults` taken in order (`"unreachable"`, `503`, `500`, `401`, `403`, `"lost"`: acts, then raises `unknown`).
- `test_syncbox_contract.py`, gated as `tests/test_c3_path.py` is on `WLX_REQUIRE_PREPROC=1` (wl-sync is installed
  with wl-preproc at its pin; ADR-0004's inventory): start `wl_sync.endpoint.serve(tmp, queue, token, "127.0.0.1", 0)`
  and a thread that answers its `SessionRequest`s with `wl_sync.sessions.open_session`/`close_session`; then through
  `Http`: open, resend the same `request_id` (same number), close, a wrong close, an open over an open (`closed`),
  `current()` before and after, a wrong token (401), no token (403). And `NUMBER` agrees with
  `wl_sync.session.SessionId.parse` on a table of good and bad strings.

**Steps:** failing tests (read `N failed`, not `N errors`); implement; pass; commit
`Add the sync box client: the real box, a simulated one, and none`.

### Task 2: Wiring it into `wlx taskd`

**Files:** modify `wl_xcon/cli.py` (the six flags of §5 on `wlx taskd`), `wl_xcon/service.py` (`Service.__init__`'s
`sync_box=syncbox.Absent()`; `run`/`_serve` build it; `--demo` refuses `--sync-box` and its other flags; `simulated`
refuses `--sync-token-file`; `HOST:PORT` requires it; `_say_started` says the box, each setting with "(default,
unmeasured)" where defaulted, and one `current()`), `wl_xcon/link.py` (`Idle.sync_box`, `SCHEMA` bump, encode and
decode), `tests/_sync.py` (a helper giving a `Simulated` box for test services), the test files that build a
`Service`.

**Interfaces:** consumes Task 1. Produces `Service.sync_box`; `Idle.sync_box: str`.

**Tests:** `test_taskd_refuses_a_sync_box_beside_demo`; `test_taskd_requires_a_token_file_beside_a_real_box`;
`test_startup_says_the_box_and_its_settings` (the defaults labeled); `test_startup_warns_of_a_session_the_box_holds_that_this_rig_does_not`;
`test_startup_never_fails_on_a_box_that_cannot_be_reached` (a warning line; the service serves, so a stranded
return can be recorded); `test_the_idle_frame_says_which_box` and the schema round trip and refusal by name;
`test_wlx_demo_runs_with_no_sync_box` (the existing `wlx demo` end-to-end, with a box that raises if asked).

**Steps:** as Task 1; commit `Name the sync box on wlx taskd's command line and its idle frame`.

### Task 3: The open (welfare-listed `Service._open`)

**Starts only after the PI's welfare approval is recorded in the design.**

**Files:** modify `wl_xcon/service.py` (`_open`, `_session_for`, a new `_sync_open`, `_sync_row`), `wl_xcon/web.py`
(the dialog: no id field on a rig service, the box line of §6, Open disabled with `"none"`, a question's empty
session shown as "new session"), `tests/welfare_manifest.json`
(`service.Service._open`'s hash, `approved` naming the PI's approval and its date), the tests that open a real session
(they send `""` and expect the simulated box's number), `docs/design/architecture.md` (`_open`'s paragraph).

**What `_open` does** (design §3, §7): its refusals as today; `_session_for` for a real open requires `""` (a typed
number is refused: "the session number comes from the sync box; this open named one, so nothing was recorded") and
builds on `PENDING`; warnings; `page_departure`; then `_sync_open` (the box, or a refusal); the number checked
(`usable`, free under `--root` and `--demo-root`; a used one closed on the box, then refused); `spec.session_id` set;
`depart`, and if it refuses, the box told to close the number, then refused as today; the rest unchanged. A demo
skips the box entirely. `closed` from the box: a warning on the session's feed. One `sync_box.jsonl` row after the
departure row.

**Tests (through the link, the simulated box, the page's commands):**
`test_an_open_takes_the_box_number_and_its_folder`; `test_a_refused_open_sends_nothing_to_the_box` (each refusal
of Review Focus 1, the box's request log empty); `test_a_typed_number_is_refused_and_nothing_written`;
`test_each_box_failure_refuses_with_its_sentence_and_writes_nothing` (unreachable, 503 x attempts, 500, 401, 403,
`_99`, token missing; no folder, `self.session is None`, the departure question untouched);
`test_an_open_whose_answer_was_lost_gets_the_same_number_next_time`; `test_a_far_departure_asked_then_answered_asks_the_box_once`;
`test_a_number_already_used_is_refused_and_released`; `test_a_malformed_number_is_refused`;
`test_a_missed_close_is_warned_of_at_the_next_open`; `test_a_departure_refused_after_the_number_releases_it`;
`test_a_demo_on_a_rig_service_never_asks_the_box`; `test_no_sync_box_row_holds_the_token`; browser:
`test_the_new_session_dialog_has_no_number_field_on_a_rig` and `..._says_when_no_box_is_named` (Open disabled), no
text overlapping at 1024, 1280 and 1440 px.

**Steps:** as Task 1; the welfare log shows `service.Service._open` alone `DIFFERS`; commit
`Take a session's number from the sync box at the open (the PI's welfare approval of <date>)`.

### Task 4: The close

**Files:** modify `wl_xcon/service.py` (a helper `_ended(command)` used by `_route`'s `EndSession` branch and by `step`'s
deferred end: it notes the open session's number and the real stranded numbers, calls `_end` or the existing branch
unchanged, then `close()`s each that closed; demos skipped; warnings to `self.controls`), tests.

**Tests:** `test_an_end_with_its_return_tells_the_box`; `test_an_end_awaiting_its_return_tells_the_box_nothing`;
`test_a_box_that_cannot_be_told_leaves_the_end_standing` (down, 503 x attempts, token missing: the record, the
`closed` frame and `self.session is None` as with a working box; the warning names the next open);
`test_a_box_that_says_the_session_is_not_open_is_noted`; `test_a_stranded_sessions_end_tells_the_box` (and one in
the demo folder astray); `test_an_end_deferred_during_a_run_tells_the_box_after_the_run`;
`test_shutdown_tells_the_box_nothing`.

**Steps:** as Task 1; welfare log unchanged from Task 3; commit `Tell the sync box when a session closes`.

### Task 5: The resume

**Files:** modify `wl_xcon/service.py` (`_resume`: after its refusals, before `Session.resume` writes, `current()`;
another number: refused; none or unreachable: resumed with a warning on its feed, per the PI's answer to the design's
question 2, which may turn it into a refusal), tests.

**Tests:** `test_a_resume_the_box_confirms_carries_on`; `test_a_resume_the_box_holds_another_session_for_is_refused`
(End session still offered); `test_a_resume_the_box_cannot_confirm_...` (none open; unreachable) as the PI rules;
`test_a_resume_writes_a_sync_box_row`.

**Steps:** as Task 1; commit `Check the sync box at a resume`.

### Task 6: The documents, and closing XC-460

**Files:** `docs/design/architecture.md` (the client's row, the "no session open" rule, the welfare section's sentence
that `_open` asks the box), `docs/pitfalls.md` (if a build found one), `docs/pending-wl-sync-amendments.md` (a dated
note: §3.6 built), `docs/backlog.md` (XC-460's line removed, "closes XC-460"; a line for the bench measurement of an
open against the real box), `docs/CHECKPOINT.md` (the session-number paragraph).

**Tests:** the docs-only tests and the full suite; commit `Close XC-460: the session number comes from the sync box`.

Then the whole-build review, the hand mutation sweep of `wl_xcon/syncbox.py` read line by line, and the merge ask with
the welfare diff's one `DIFFERS` as a numbered item.
