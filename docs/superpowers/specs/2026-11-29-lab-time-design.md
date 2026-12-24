# Lab time: every word with its instant, each process's open, and clock pairs (XC-391, XC-392, XC-393)

**Status: approved by the PI.** He approved the direction of the draft this spec comes from (`.superpowers/brainstorm/lab-time-draft.md`
in the main checkout, git-ignored, written 2026-11-20 against `console-build-2026-11-17` `08beec89`). His rulings, given in the UI on
2026-11-20 and 2026-11-21, are folded into the body:
- **"Own small build"**: lab time is built on its own; the rest of engine build C7 stays paused (§8).
- **"Only between trials"**: clock pairs are written between trials only, never inside a trial (§3.3).
- **"chrony"**: chrony runs on every rig. The rig reads chrony's tracking report, with the kernel's `adjtimex` status as the fallback that works under any daemon (§3.4).
- **"Warn" and then "Warn for unknown too"**: the rig warns at the open whenever its clock is not confirmed synchronized, an unknown state included. The warning is accepted in every session kind, and the session runs (§4).
- **"Approve the sentence"** (a welfare review, 2026-11-20): one comment sentence in `welfare.steady_seconds` may change to say that the anchored clock is also read once per code sent, inside a trial. Comment only (§5).

wl-preproc accepted the two files, `words.jsonl` and `clock.jsonl`, and their row shapes on 2026-11-20, by message (draft §8). It made one change: **processes are numbered from 0**. Its files at the commit read here, `ea7f964`, do not record that acceptance yet. Its amendment 27 and its `pending-wl-xcon-amendments.md` still say that a resumed process writes no open row (§7 corrects this).

**Read at:** wl-xcon `main` `c418b8db`; wl-preproc `ea7f964` (through the worktree's git-ignored `wl-preproc` link, at origin/main);
wl-xtasks `3de82c2`. All line numbers are at those commits. "wpp:" marks a path in wl-preproc. Each reference also names its
function, so a reader at a later commit can find it by name.

Plan: `docs/superpowers/plans/2026-11-29-lab-time.md`.

## 1. What wl-preproc asked, and what it will do with it

**The three asks** (wpp:`docs/pending-wl-xcon-amendments.md:29-39`, opened 2026-10-19):
1. "The timed event log holds every word the card sent, escapes and payload words included, in the order sent, each with its instant on the anchored clock ... a log of named codes alone cannot be decoded." (:29-32)
2. "The session's open instant, on the anchored clock, written into the session's record, and each resumed process's: t = 0 is the open." (:33-34)
3. "Clock pairs: at each process's open, at least once a minute, and at its close, one row with the anchored instant, the computer's own clock read at the same moment, and that computer's synchronisation state as its time daemon reports it (synchronised or not, and its estimated offset)." (:35-39)

"Nothing on the wire changes" (:41).

**What it does with them.** Its spec is wpp:`docs/superpowers/specs/2026-10-18-training-records-and-backup-clock-design.md`, amendments 21-27:
- **t = 0 is the rig's open.** A rig instant's session time is "the instant less the open, at rate 1" (:628-630). The wall time of t = 0 counts as `lab_time` when the pairs show the rig synchronized at the open, and as `rig_clock` otherwise (:631-632).
- **The events come from our log.** It reads the log through `codes()` and decodes it as it decodes the sync box's codes (:633-644).
- **It fits one map per process.** From each process's pairs it fits a map from the rig's clock to lab time: a rate and an offset, with the residuals kept. A step in the host clock leaves that process with no map, and the problem names it (:645-651).
- **Other devices are placed by their host stamps** (:652-656). The eye tracker and the cameras are placed on lab time by their host stamps. One whose computer was not synchronized is left out and named.
- **"Nothing is built against row shapes wl-xcon has not sent"** (:683).
- **Pairs between trials are enough.** It accepted them: "a map's fit takes them as they come" (:696-697).
- **It has made lab time a priority**, "so that data can be synced in a pinch" (amendment 51, :858-868). wl.works told it that ordinary NTP (chrony) on the rig and eye-tracker computers is enough until its row 60 appliance exists (:866-868).

**How it decodes** (wpp:`wl_preproc/contracts/events.py:302-332`, `decode_stream`):
- It takes `(time_s, word)` pairs in order.
- An escape takes the next `count + 1` words: the payload, then the checksum (:319-325). The event gets the escape word's time.
- So the log must hold every word, the checksum words included, with nothing inserted between them.

## 2. What already exists, and what that changes

- **XC-392 is mostly done already.** The open is the `session opened` row of `welfare_notes.jsonl`, written by `Session.open` (`wl_xcon/taskd.py:1827-1828`). `Session.resume` writes a `session resumed` row there (:1884-1899). Both rows hold that process's open as read by `wall_now()` on its own anchored clock, in the row's `was` and `now` fields (`record.welfare_note`, `wl_xcon/record.py:175-232`). The resume row has existed since `a5959cef` (2026-10-01). So both opens are already on record. XC-392 shrinks to two things: telling wl-preproc this, and the `open` row of §3.3, which ties each process to its pairs.
- **A field name to correct.** wl-preproc's amendment 27 (wpp spec :691-694) and our backlog line XC-392 both call that field `at`. The row has no `at`: its instant is `was` and `now`, which hold the same value for these rows. §7 sends the correction.
- **Every word goes through one object.**
  - 23 `self.card.emit` sites in `taskd.py` (:1907 to :8493) and `welfare.Rig.mark` (`welfare.py:1261-1262`) all call `Session.card`. Nothing else calls `emit` (`grep -n '\.emit(' wl_xcon/*.py`). `demo.py` and `service.py` build sessions with a card but never strobe.
  - `welfare.Rig` is built on `Session.card` in `Session.__post_init__` (`taskd.py:1682`). A card wrapped before that line therefore sees every word, the task's marks in a trial's frames included. Neither `Rig` nor any welfare-listed function changes (XC-288 §3.2: "`welfare.Rig` is not wrapped").
- **The anchored clock exists.** It is `Session.wall_now` (`taskd.py:1697-1720`), backed by `welfare.SessionClock` (`welfare.py:272-313`), or by an injected `wall_clock` in tests.
- **Every boundary already goes through `Session._publish`** (`taskd.py:7549-7555`). That covers the run's `publish` closure (:7940-7958), and so every pass of the paused loop, which calls that closure inside `_hold` (`taskd.py:5305-5344`, welfare-listed, unchanged). It also covers `Session.publish` between runs (:7480-7482, called by `Service.publish`, `service.py:783-787`) and `await_return` (:8645 on). No frame of a trial calls it: `each_frame` only checks the mark signal (:7928-7931).
- **Every emit is on one thread except one, and they cannot overlap.**
  - The loop, `wlx taskd`'s service loop and the terminal prompts strobe on the main thread.
  - The exception is `wlx run`'s `await_return`, which runs on a waiter thread (`cli.py:672-681`). It can release the head (`taskd.py:8713`) while the main thread later calls `Session.end`.
  - So the word log is guarded by one lock (§3.1).

## 3. The design

### 3.1 XC-391: every word, with its instant (`xcon/words.jsonl`)

**The wrapper.** The wrapper is `codelog.Timed`, in a new module `wl_xcon/codelog.py`. `Session.__post_init__` installs it before `Rig` is built: `self.card = Timed(self.card, clock=self.wall_now, capacity=...)`, just before `taskd.py:1682`.
- `emit`, `reward`, `stim_trigger` and `read` are forwarded. Only `emit` is timed.
- Any other attribute is forwarded to the inner card (`__getattr__`), so the 141 test reads of `session.card.codes` and `.log` keep working.
- The inner card is `Timed.inner`.

**`emit(code)`.**
- It calls `inner.emit(code)` first. If that raises, nothing is logged, because the word was not sent.
- Then, under the log's lock, it does one `clock()` read, two stores into arrays allocated ahead of time, and one counter increment. The arrays are `array('H')` for words and `array('d')` for instants.
- **Capacity** is `run.longest_trial_frames(spec.frame_period) + 256`, allocated once, in `__post_init__`. This follows XC-288 §3 ("sized from the trial's `max_frames`").
- **On overflow** the word is still strobed. Its `n` is still taken (below), and it is counted as lost.
- **Nothing else is added to a frame:** no file I/O, no list growth, no logging. The float a clock read returns is the one allocation per word, the same as `Rig.reward`'s one per reward (`welfare.py:1264-1265`). The cost is not stated until a `tools/` measurement shows it (§6).

**The instant.** It is read just after the card's `emit` returned, which is after the strobe. Its offset from the strobe edge is not claimed until a `tools/` script has measured it against the sync box on the bench. That needs the real card (XC-063, waiting on XC-062): `dio.py` has only `Simulated` and `Absent` (`dio.py:68`, :108).

**Rows are written at boundaries only**, through `Timed.flush(directory, process)`, which appends what has accrued. It runs in four places:
1. First in `Session._publish`. This covers each trial boundary, each paused pass, each between-runs pass and each `await_return` heartbeat.
2. In `run()`'s `finally` (`taskd.py:8536` on), beside `_settle_stamps`. A trial that faulted or was interrupted therefore keeps its words on every way out.
3. In `Session.end`, before `_record.close()` (:1988-1990).
4. Nowhere else.

A flush with nothing new opens no file.

**A killed process loses the words since its last boundary** (the whole-build review's I3, 2026-12-03). A kill (SIGKILL, an OOM, a power cut, a segfault in a native extension) runs no `finally`, so the words held since the last flush are never written: at most one trial's (`run.LONGEST_TRIAL_S`) and what the boundary after it sent. No overflow row is written and no gap in `n` follows, because nothing comes after in that process. This cannot be avoided without writing in a trial's frames, which the hot-path rule forbids. **The process's `clock.jsonl` has no `close` row, and that is how a reader tells** (§3.3): a process with an `open` and no `close` may have lost its last boundary's worth of words, and its `trials` rows against its words show which. A fault that raises is not a kill: `run()`'s `finally` flushes, and the words stop at the last word sent. Pinned by `test_a_killed_process_leaves_no_close_and_the_next_is_numbered`, a subprocess that `os._exit`s mid-trial; its next resume is numbered past it.

**Row, one per word:** `{"process": int, "n": int, "word": int, "at": float}`.
- **`process`:** the process's number from 0 (§3.3).
- **`n`:** the word's index within its process, counted from 0 over every word sent, a lost one included. So a gap in `n` is evidence of loss even without the row below (wl-preproc's W3).
- **`word`:** 0 to 65535, as given to the card.
- **`at`:** POSIX seconds on that process's anchored clock.
- **No `_local` text.** No person reads this file, and the file grows with every word.

**Overflow row:** `{"process": int, "lost": int, "after_n": int | null}`.
- It is written at the flush where the loss happened, after the words that were kept.
- `after_n` is the last word kept before the loss, or null when none was kept since the last flush.
- wl-preproc splits the stream there (W4), because `decode_stream` would misframe across the gap.

**Every session gets the log**, sync box or not, demos included. XC-288 §3.2 (approved) makes the log universal. In a recording session it also feeds build F's check against the sync box (XC-288 §7).

**A faulted session** writes exactly the words sent up to the fault, and nothing more (W4).

**The file name** is `codelog.WORDS = "words.jsonl"`, defined in the new module. `record.py` is not edited (§9).

### 3.2 Which process: the number

- **`Session.open`:** process 0. A session opened afresh has a new folder (`service._folder_name`, `wlx run`'s session id).
- **`Session.resume`:** 1 + the largest `process` in any readable row of `clock.jsonl` or `words.jsonl`, or 0 when neither has one. The largest number, not a count, because a torn line must never give two processes one number.
  - **It never refuses a resume.** A line that does not parse is skipped, and the resume says so on the changes feed as a `warning`, naming the file and the line, counted from the file's end. Lab time must never block bringing an animal's session back.
  - **Each file is read from its end** (the whole-build review's M6), in blocks, until a line parses as a row. Rows are appended in process order, so a file's last readable row holds its largest `process`, and the resume, on `wlx taskd`'s thread where the Stop is taken, reads a line or two rather than an 8 h session's whole word log. A torn line is said by the resume that follows it.
  - **It does not read `welfare_notes.jsonl`:** `stranded.find` is "the one reader" of that file (`resume.py:4-6`).
- The number is fixed before the resume's first strobe (`SESSION_RESUMED`, `taskd.py:1905-1907`). Words strobed before `open` or `resume` (none today) are flushed under the number fixed there.

### 3.3 XC-392 and XC-393: the open, the pairs and the close (`xcon/clock.jsonl`)

**All rows have one shape:** `{"kind": "open" | "pair" | "close", "process": int, "at": float, "host": float, "spread": float, "sync": {...}}`.
- **`at` and `host` are read as one moment.** The rig reads `a1 = wall_now(); host = host_time(); a2 = wall_now()`, then writes `at = (a1 + a2) / 2` and `spread = a2 - a1`, in seconds.
  - `host_time` is `time.time` unless a test injects one.
  - Only the public `wall_now` is used. There is no second clock and no reach into `welfare.SessionClock`'s private state.
  - No precision is claimed for a pair. `spread` is recorded so that wl-preproc can weight each pair (W5), not so that anything can be said about it.
- **`open` rows also carry `"opened": float`.** That is the `now` of that process's `session opened` or `session resumed` row in `welfare_notes.jsonl`: the same reading, `opened_wall_at`. This is the join wl-preproc asked for. It checks the two against each other and refuses that process's map when they disagree (W2).
- **`sync`** is `{"source": "chrony" | "kernel" | "none", "synchronized": bool | null, "offset": float | null, "error": float | null, "read_at": float}`, as accepted.
  - `null` means unknown, which wl-preproc reads as not synchronized (W5).
  - `offset` and `error` are in seconds. `error` is a bound, never an estimate, as of `read_at`. `read_at` is the anchored instant the state was read.
  - **On a `pair` row** (the whole-build review's I1 and I2, 2026-12-03; wl-preproc told before the change):
    - `offset` is `null`, always. Under chrony the kernel's offset is 0.0, which is not a measurement, and a held chrony offset is not the host's at the pair. The host's offset is in the `open` and `close` rows, chrony's.
    - `source` says where `synchronized` and `error` came from: `"chrony"` when the pair took chrony's latest reading, held (§3.4); `"kernel"` when it read the kernel; `"none"` when neither said anything.
    - `read_at` is that reading's own instant on the process's anchored clock. For `"chrony"` it is earlier than the pair's `at`, by the reading's age, at most `HELD_CHRONY_MAX_AGE_S` = 120 s (a design choice, an engineering default, not a measurement), and `error` is chrony's bound at `read_at`. For `"kernel"` it is the pair's own `a2`.

- **Since 2026-12-23 (XC-930), what wl-time's `wl-clock` said, in the same `sync` map** (`hostclock.Judged`), under its own names and in its own units, as agreed with wl-xpreproc that day:
  - **every row:** `verdict` (`ok`, `degraded`, `down`, `unknown`), `reason` (plain text, at most 240 characters), `state` (`locked`, `holdover`, `free-run`, or null), `offset_ns` and `bound_ns` (nanoseconds, or null), and `wl_clock` (the version of the program that wrote the report, at most 64 characters);
  - **`open` and `close` also:** `wl_clock_report`, the whole report as parsed, null when no complete schema 1 report came in time. One over 16 KiB is no report. A `pair` never has this key.
  - **All seven are left out where wl-clock is not installed**, never null, so a reader tells a clock not judged from one judged unknown. (`WLX_HOST_CLOCK=unread` leaves them out too: nothing was asked.)
  - **wl-clock installed and giving no complete report:** chrony, the kernel or none gives `source`, `synchronized`, `offset` and `error` as before; `verdict` is `unknown`, `reason` "wl-clock gave no answer", the rest null.
  - **A pair** that takes a held reading carries that reading's judgment; one that reads the kernel was not judged at its moment, and says `unknown`, "wl-clock was not asked at this moment", the rest null.
  - `source` is `"wl-clock"` when its report gave the state. `synchronized` then says only that something is followed; the time is judged by `verdict`.

**When each row is written:**
- **`open`:** in `Session.open`, after its note and the record's open (:1828-1834). In `Session.resume`, after its note (:1894-1899).
- **`pair`:** at the same boundaries as §3.1's flush, when `PAIR_EVERY_S = 60.0` s have passed on the anchored clock since the process's last row. 60 s is wl-preproc's "once a minute", not a timing claim.
  - A trial runs to its end, up to `run.LONGEST_TRIAL_S` (300 s, `run.py:491`), so the gap can reach a trial's length. The PI chose this ("Only between trials"), and wl-preproc accepted it (W1).
  - A pair is never written inside a trial.
- **`close`:** in `Session.end`, after its note (:1986-1987).
  - A process that dies writes no `close`. The missing row is the signal, as it is for `runs.jsonl`. It is also the signal that the process may have lost the words it sent since its last boundary (§3.1, I3).
  - The resumed process's `open` follows.

**Which reader each row uses.** The aim is to keep chrony's subprocess off every path a Stop or a reward can wait on.
- **`open` and `close`** read chrony (§3.4). They fall back to the kernel, then to `none`.
  - They are written outside any run: before the first run exists, and after the session's end. No trial, Stop or reward waits on them.
  - The read is bounded by `CHRONY_TIMEOUT_S = 1.0`, an engineering default, not a measurement.
- **Every `pair`** takes chrony's latest reading, held, while it is at most `HELD_CHRONY_MAX_AGE_S` = 120 s old on the steady clock, and otherwise reads the kernel's `adjtimex` status (§3.4), one system call, falling back to `none`. It never runs chrony and never waits on a chrony read under way. This holds in a run, while paused and between runs.
  - **The held reading** is the latest that `for_row("open")`, `for_row("close")` or `for_warning` took from chrony: `wlx taskd`'s background reader takes one every `service.HOST_CLOCK_EVERY_S` = 60 s between runs, so between runs a pair always finds one; in a run nothing reads chrony, so from two minutes after the last reading the pairs read the kernel. `wlx run` reads it once, for its warning. A chrony read that answers without a state and a bound drops the one held, at once.
  - **When the kernel is read** its `error` is `maxerror`, and it is not synchronized unless the kernel says synchronized and `maxerror` is under `KERNEL_SYNC_BOUND_S` = 1.0 s (§3.4).
  - **So a chronyd that stops answering shows in every pair within `STOPPED_DAEMON_SHOWS_WITHIN_S` = 2,000 s of its last update**, from the two sources' constants (§3.4), not measured: the held reading goes by 120 s, and the kernel's `maxerror` reaches 1.0 s by 2,000 s. (The 500 µs a second rate is also seen in wh-dws0's second run, `docs/measurements/wh-dws0/2026-12-03-lab-time-2.md`; the 2,000 s remains derived.) The kernel's own `STA_UNSYNC` would take 32,000 s, about nine hours, which is what a pair read before the review.
  - The PI's rule for the drawings build (2026-11-25) was that a check must never delay a Stop or a reward while paused. A manual reward can come in a paused pass or between runs (`Session._manual_reward`), so no pair ever waits on a subprocess.
  - **Measured 2026-12-03** (§6, `docs/measurements/wh-dws0/2026-12-03-lab-time.md`): on wh-dws0, a chronyd host, the kernel's `synchronized` agreed with chrony's on all 61 rows of ten minutes, the host synchronized throughout. The step to not synchronized was not seen.

**Why the pairs get a file of their own, not `welfare_notes.jsonl`:**
- `stranded.find` reads every row's `row["kind"]`, and it fails closed on any line that does not parse (`stranded.py:47-82`).
- A row written every minute there would raise the odds of a torn write. A torn write marks an animal's session "cannot be read" and blocks its return until someone repairs the file by hand (`stranded.restore`, :134-136).
- So `welfare_notes.jsonl` gains nothing, and `stranded.py` is untouched.

**The file name** is `hostclock.CLOCK = "clock.jsonl"`, defined in the new module.

### 3.4 Reading the host clock's state (`wl_xcon/hostclock.py`)

**`Reading`** is a frozen dataclass: `source`, `synchronized`, `offset`, `error` and `read_at`. It is the `sync` map of §3.3.

The module has four readers. None of them ever raises: a fault is an unknown reading (`synchronized: null`) with its source named.

**`wl_clock()`** (2026-12-23, XC-930) runs wl-time's `wl-clock` where it is on the `PATH`, and is asked first; where it is not, chrony is asked first, as the rest of this section says. Its format is wl-time's `docs/wl-clock.md`, schema 1, read at `945477f` on 2026-12-23.
- **The output is read and the exit code is not**: 0 to 3 all come with a complete report. Late, missing, over 16 KiB, not JSON, another schema, or without a verdict or a clock is no report.
- **Its limit is `WL_CLOCK_TIMEOUT_S` = 2.5 s**, a little over the 2 s it promises; an engineering default. chrony keeps its 1.0 s.
- **No more than the 16 KiB and one byte is read** (`_first_bytes`), its error output goes nowhere, and it runs in a session of its own whose whole group is killed once it has been read or its time is up. So a program that writes without end costs no memory beside an open session, and no child of it is left (one that leaves the group for a session of its own is not found).
- **Signs and units:** its `offset_ns` is positive when this computer is ahead, as `offset` is positive when the host is fast, so nanoseconds become seconds and the sign stays. `bound_ns` includes the offset, as `error` does.
- **A word outside its closed lists is not known**; a field this reader does not know is kept in the report and otherwise ignored.
- **A report that knows nothing of the clock** (its state, offset and bound all null) gives way to chrony, as a chrony that knows nothing gives way to the kernel, and keeps its own verdict and reason. `read_at` for the readers after it is moved on by the time it took.
- **The longest wait** is `LONGEST_WAIT_S` = 3.5 s, wl-clock hanging and then chronyc, by the two limits and not measured. **No command waits on it while a session is open**: an open's reading, a resume's included, is taken on a thread of its own (`hostclock.Opening`, below), and so are the warning's. What waits is a `close`, at most once, since nothing of the session follows it: a rig's after its `session ended` note is on disk, a kiosk's after its session log's `closed` or `service_stopped` row is written and its pump closed (`kiosk.Kiosk._close_lab_time`); `wlx taskd` as it starts, before it takes a command or reopens a kiosk; and `wlx run`'s warning, before its open. A pair waits on neither.
- **An `open` row's reading comes after its row** (`Opening`; 2026-12-23, after the PI's rule of 2026-11-25 that a Stop or a manual reward is never noticeably delayed). The row is written at once, whole, with the kernel's state and, where wl-clock is installed, `verdict` `unknown` and `reason` "wl-clock had not answered when this row was written". The first boundary after the reading comes puts it in that same row: the file is replaced whole, so there is one `open` row at every moment, in its place before the process's pairs, its `at`, `host`, `spread` and `opened` unchanged, and `read_at` is when the reading was taken. A process killed before that, or a session closed before it, keeps the row as first written, and so does one whose thread cannot start: lab time never refuses a session. So the row is the kernel's until then where wl-clock is not installed too. A close takes its own reading first, which gives the open's the same time to come, and then writes both; nothing is replaced after it, nor where its own row could not be written.
- **Checked once against the released program** (`wl-clock` 0.1.0, 2026-12-23, in a container, with stand-ins for chronyc and pmc): exit codes 0 to 3, each read as it was meant.

**`chrony(timeout)`** runs `chronyc tracking` with `LC_ALL=C` and parses it by label, as chronyc 4.6's documentation names the fields. The source is chrony's `chronyc.html`, "Last updated 2024-08-29", read at chrony-project.org/doc/4.6 on 2026-11-29.
- **`synchronized`:**
  - The documentation says `Leap status` "can be Normal, Insert second, Delete second or Not synchronised".
  - The first three read as true, and `Not synchronised` as false.
  - Anything else, a missing binary, a timeout or a non-zero exit reads as unknown.
- **`offset`** comes from `System time`, "the current offset between the NTP clock and system clock". Its words, "slow of NTP time" or "fast", give the sign.
  - We record the host clock's offset from chrony's clock as positive when the host is fast.
  - **Settled on wh-dws0, 2026-12-03** (`docs/measurements/wh-dws0/2026-12-03-chrony-sign.md`): with the clock stepped 0.2 s ahead, chronyc read "fast of NTP time" and a positive `Last offset`, so "fast" is the host clock ahead of true time and the offset is positive. "Slow" is read as the negative mirror.
- **`error`** is chrony's own documented bound: "An absolute bound on the computer's clock accuracy (assuming the stratum-1 computer is correct) is given by: clock_error <= |system_time_offset| + root_dispersion + (0.5 * root_delay)". These are its `System time`, `Root dispersion` and `Root delay`.
- **Settled on wh-dws0, 2026-12-03** (§6, `docs/measurements/wh-dws0/2026-12-03-lab-time.md`): chronyc prints each field read here in seconds, and an unprivileged user (uid 1000) ran `chronyc tracking`, exit status 0. The measurement records chronyc's raw output.

**`kernel()`** makes one read-only call to Linux's `adjtimex(2)`, through `ctypes` from the standard library: `modes` = 0, which "Ordinary users" may make.
- **`synchronized`** is false when the call returns `TIME_ERROR`, `status` has `STA_UNSYNC` set, or `maxerror` is at or past `KERNEL_SYNC_BOUND_S` = 1.0 s, and true otherwise (the whole-build review's I1).
- **`error`** is `maxerror` ("Maximum error (microseconds)"), converted to seconds: the bound, not `esterror`'s estimate, which read 0.82 to 0.85 ms on wh-dws0 while chrony's bound read 4.9 to 5.9 ms.
- **`offset`** is never read, and is `null` on every kernel reading (I2, XC-610): under chrony it is 0, which carries nothing, and under a kernel PLL it is the phase still being slewed (UNVERIFIED). Neither is the host's offset from its source.
- **Why 1.0 s, a design choice, an engineering default, not a measurement.** chronyd writes `maxerror` at each update from a source it may select (chrony's `sys_timex.c` `set_sync_status`, `reference.c` `update_sync_status`, `sources.c` `SRC_UpdateStatus`), and between updates the kernel adds 500 µs a second (`KERNEL_MAXERROR_GROWTH`: Linux's `kernel/time/ntp.c` `second_overflow`, `time_maxerror += MAXFREQ / NSEC_PER_USEC`, `MAXFREQ 500000`), setting `STA_UNSYNC` only past `NTP_PHASE_LIMIT`, 16 s. chrony's default longest poll is 1024 s (`doc/chrony.conf.adoc`), so a healthy chronyd at its default adds at most 0.512 s between updates. Each read at its source's master on 2026-12-03 (chrony `372462ca`, Linux `d06ce6f1`). **Measured on wh-dws0, 2026-12-03** (`docs/measurements/wh-dws0/2026-12-03-lab-time-2.md`, the first run to record `maxerror`): it grew exactly 5,000 µs every 10 s between kernel updates and its highest row was 0.493 s; the peak just before an update, derived from that rate and chronyc's stated `Update interval` of 1042.0 s, is at most about 0.53 s, a margin of about 0.47 s under the bound, on that one host. Whether a rig's chronyd keeps the same margin is not measured.
- **chrony on Linux leaves `STA_UNSYNC` set unless `rtcsync` is configured** (`sys_timex.c`: "On Linux clear the UNSYNC flag only if rtcsync is enabled"). On such a host the kernel reads not synchronized while chrony is; wh-dws0 read it clear.
- **The source** is Linux man-pages 6.19, adjtimex(2), dated 2026-02-08, read at man7.org on 2026-11-29.
- **The buffer** is zeroed and larger than the kernel's `struct timex`. Only its leading fields are read, laid out as the man page and `<sys/timex.h>` give them.
- **Off Linux**, or when the call fails, the reading is `none`.
- **Measured on wh-dws0, 2026-12-03** (§6, `docs/measurements/wh-dws0/2026-12-03-lab-time.md`):
  - chronyd keeps `STA_UNSYNC` and `esterror` current: this reading's `synchronized` (then without the `maxerror` rule) agreed with chrony's on all 61 rows, state `TIME_OK` and `STA_UNSYNC` clear throughout, and `esterror` moved. The second run (`2026-12-03-lab-time-2.md`) agreed on 61 of 61 again with `maxerror` recorded, at most 0.493 s, so the agreement holds under the rule too. The step to not synchronized was not seen on either run (the remaining part of XC-609);
  - under chrony the kernel's `offset` reads 0 (its PLL off, `STA_PLL` clear): it carries nothing, so it is no longer read.

**`unread()`** returns `source: "none"`, everything unknown.

**Two entry points name the order:**
- `for_row(where)` uses chrony, then the kernel, then none, for `open` and `close`. For `pair` it takes chrony's held reading while it is at most `HELD_CHRONY_MAX_AGE_S` = 120 s old, then the kernel, then none (§3.3).
- `for_warning()` uses chrony, then the kernel, then none.
- Both ask `wl-clock` before chrony where it is installed (XC-930). Its reading is held for the pairs as chrony's is, by the same 120 s, and needs only a state: its verdict says what a bound it does not know means.
- **Every chrony read the two make is held** for the pairs, with the steady clock's instant it was asked at. One with a state and a bound replaces the held reading whole; any other drops it. A pair reads the held reading without a lock and calls no reader for it.

**Tests are seamed in two ways.**
- **The environment:** `WLX_HOST_CLOCK=unread` makes every entry point return `unread()`. It can only make a reading *less* certain. No setting anywhere makes an unread clock read as synchronized.
- **In the suite's own process,** `tests/conftest.py` replaces both entry points with a fixed synchronized `Reading` whose source is `"test"`. No row on a rig can carry that source. The tests that test the readers or the warning call them directly or inject a reading.
- **For the suite's subprocesses**, `tests/conftest.py` sets `WLX_HOST_CLOCK=unread`. So every `wlx` that a test launches warns, deterministically, on every host, and each such test accepts or expects the warning (§4).

### 3.5 What `Session` gains

- **`host_time`:** a field, default `time.time`, so a test can inject the host clock (§3.3).
- **`_words`:** the `Timed`. **`_process`:** its number. **`_last_clock_row_at`:** the instant of the last clock row.
- **`_lab_time()`:** the boundary step. It flushes the words, then writes a pair if one is due. It is called first in `_publish`.
- `open`, `resume` and `end` each gain their row, as §3.3 says.
- `__post_init__` gains the wrap.

**None of these is welfare-listed (§5).**

## 4. The open's warning (the PI: "Warn for unknown too")

**`warnlist.HOST_CLOCK = "host clock"`** and **`warnlist.of_host_clock(reading) -> list[Entry]`** are pure.
- They give no entry for a synchronized reading. Otherwise they give one entry, accepted in every kind (`SESSION_KINDS`).
- **Its sentence depends only on the source and on whether the state is false or unknown, never on a number.** An `Entry`'s key is its code and its sentence, and the idle frame and the open must offer the same key for the same state. The page's dialog and `wlx demo` accept what the idle frame lists.
- **Its sentences**, in plain terms. The builder may shorten them, keeping their meaning:
  - unknown, nothing read: "this computer's clock could not be confirmed synchronized: no time daemon could be read. If the sync box fails, the eye tracker and cameras cannot be placed on this session's clock";
  - chrony or the kernel says not synchronized: "this computer's clock is not synchronized (as chrony reports it). If the sync box fails, the eye tracker and cameras cannot be placed on this session's clock"; for the kernel, "(as the kernel reports it)";
  - chrony or the kernel answers but its state is unknown: "this computer's clock could not be confirmed synchronized (chrony answered without a state). If the sync box fails, ...".
  - nothing read because `WLX_HOST_CLOCK=unread` is set (the whole-build review's M5): "this computer's clock could not be confirmed synchronized: WLX_HOST_CLOCK=unread is set, so no time daemon was asked. If the sync box fails, ...", so a person diagnosing a rig is not told that no daemon answered. The row is unchanged (`source` `none`).
- **Where wl-clock judged the clock, its `verdict` alone decides** (2026-12-23, XC-930): none for `ok`; for `degraded`, `down` and `unknown` one entry, never a refusal, whatever `synchronized` says, so a short holdover at an open warns. It gives wl-clock's reason: "this computer's clock is not fully confirmed: ..." (`degraded`), "this computer's clock is not good enough for lab time: ..." (`down`), "this computer's clock could not be confirmed synchronized: ..." or "... is not synchronized: ..." (`unknown`), each ending as above. **The reason's figures are put as "…"**: many count seconds or nanoseconds, and a key that changes at each reading would have the open refuse what the idle frame just offered. The clock row holds the reason with its figures. For up to 60 s after chrony starts wl-clock says `degraded`; the warning goes at the next reading that says `ok`.
- No sentence contains `,`, `(`, `)` or `×` in its code (`warnlist.CODE_REFUSES`). The code is `host clock`.

**Where it is asked:**
- **`Service.open_warnings`** (`service.py:722-725`, not listed) adds `of_host_clock` of a reading taken through `for_warning()`.
  - That reading is cached on the service for `HOST_CLOCK_EVERY_S = 60.0` s on its wall, an engineering default.
  - **`_idle_warnings`** (:727-753) keeps its once-a-day cache for the rest but takes the host-clock entry from that 60 s reading on every pass. So the idle list follows the clock within a minute, and an open taken from it offers the same key.
  - `Service._open` (welfare-listed) is **unchanged**. It already lists `open_warnings` and refuses until what it lists is accepted (:1435-1506).
- **A resumed session** adds the entry to `session.spec.setup_warnings`, in `Service._resume` beside the changed calibration's (:1636). It is asked with that session's first run, as every warning a resume finds is. A session resumed waiting for its return runs nothing, so it is never asked. Its rows still record the state.
- **`wlx run`** adds it to the open's list (`cli.py:2101-2110`). `--accept-warnings` accepts it.
- **Demos.** A demo does not skip host-clock matters. `wlx demo` accepts each warning the idle frame lists, as a person would on the page (`demo.py:474-490`), and prints it. On a host without chrony, every demo's open prints and accepts this warning. The PI asked to be told this.

**A click at nearly every open** until the lab's time server exists (XC-103): the PI accepted that cost in his ruling.

## 5. Welfare-listed code

**No listed function, module or line changes its code.** The list is `tests/welfare_manifest.json`'s 26 items:
- the whole modules `bounds.py`, `welfare.py`, `marks.py` and `stranded.py`;
- `preflight.out_of_cage` and `.gate`;
- `Service._open`, `._end`, `._unended`, `._close_stranded` and `._start`; `service._unasked` and `_folder_name`;
- `cli._load_bounds`, `_settle_departure` and `_settle_return`, and `cli.main`'s depart line;
- `Session._ends`, `._hold`, `._manual_reward`, `.set` and `._schedule`; `OUTSIDE_A_RUN`; the two parts of `Session._command`;
- `link._setting`.

This build edits only these, none of them listed:
- `Session.__post_init__`, `open`, `resume`, `end` and `_publish`, and `run()`'s `finally`;
- `Service.open_warnings`, `_idle_warnings` and `_resume`;
- `cli.main`'s warning list (not its listed line);
- `warnlist.py`;
- the new `codelog.py` and `hostclock.py`.

**The one welfare-listed change: the approved sentence.** `welfare.steady_seconds`' docstring lists where the anchored clock is read. It ends with "never per frame of a trial" (`welfare.py:258-262`). Reading `wall_now` once per word in a trial's frames makes that false, and docs stay in sync.
- **The PI approved changing it, 2026-11-20, in the UI ("Approve the sentence"):** comment only.
- The text the build writes in place of `welfare.py:259-262`'s "the cost is one attribute lookup, and this / is read at trial boundaries, for each published frame, at each mark and, since / P4d-2b spec §4.1, once per reward -- the last of these inside a trial rather / than at one of its boundaries -- never per frame of a trial." is:

  > the cost is one attribute lookup, and this is read at trial boundaries, for each published frame, at each mark,
  > since P4d-2b spec §4.1 once per reward and, since the lab-time build, once per code the card sends
  > (`codelog.Timed`), in a trial's frames too -- the last two inside a trial rather than at one of its boundaries.

  It is re-wrapped to the docstring's width. Nothing else in `welfare.py` changes, not even whitespace outside those lines.
- **The proof that it is a comment only:** the module's AST, its docstrings removed, is identical to `c418b8db`'s (`ast.dump` of both). The output goes in the build's ledger.
- **The manifest.** `tests/welfare_manifest.json`'s `welfare.py` item takes its new `sha256`, and its `approved` reads: "the PI, 2026-11-20, asked in the UI: 'Approve the sentence' (lab time: welfare.steady_seconds' docstring says the anchored clock is also read once per code the card sends, in a trial's frames too; comment only)".
  - The change goes in a commit of its own, whose message names that approval.
  - No other item changes.
- **At the merge**, `tools/welfare_diff.py c418b8db HEAD` shows `welfare.py DIFFERS` with `manifest changed` and that `approved`, and every other item `SAME`, ending "nothing to read".
- **Another sentence made false.** If the builder finds another sentence in `welfare.py` that lab time makes false, it stops and reports it. It does not edit it, because only the approved sentence may change. `Rig`'s "one clock read ... per reward and never per frame" (`welfare.py:1238-1243`) stays true: that sentence is about `Rig`'s own `wall_clock`, and `Rig` is not wrapped.

**Indirect effects, for the PI's welfare summary at the merge.** Nothing listed changed in these, but each behaves a little differently:
1. **Paused passes write a little.** `_hold`, unchanged, calls the run's `publish`, which calls `_publish`. Each paused pass now flushes the words strobed since the last pass, and writes a pair at most once a minute. The pair takes chrony's held reading or reads the kernel, never running chrony.
2. **A small cost between a reward's code and its pump command.** `_manual_reward`, unchanged, strobes through `Timed`. A manual reward's code is now followed by one clock read and two stores under a lock before its pump command. The same holds between a task's reward `Mark` and its `Reward` in a trial. The cost is measured, not stated (§6).
3. **The open lists one more warning.** `Service._open`, unchanged, lists `open_warnings`, which now includes the host clock. An open whose state is not confirmed lists one more warning to accept. That is the PI's ruling, and the refusal rule is the one he approved earlier.
4. **The open and the close each gain a chrony read.** `Session.open` and `Session.end`, called by `Service._open`, `_start` and `_end` (all unchanged), each gain a row with a bounded chrony read (`CHRONY_TIMEOUT_S`). It comes after the welfare note, so no welfare row is delayed.

## 6. Measurement first: `tools/measure_lab_time.py`

No timing number is written anywhere until this script has run and its results are committed under `docs/measurements/<host>/<date>-lab-time/`, with a `.md` beside them. The `.md` says what was timed, the machine, the commit and the command, and "not a rig measurement" where that is true.

The script measures:
- `Timed.emit`'s cost above the inner card's, per word;
- the spread of 10,000 clock pairs;
- a boundary flush of a trial's words;
- `hostclock.kernel()` and `hostclock.chrony()`, each 1,000 times, or as many as the timeout allows. It records chronyc's raw output once.

It also writes an **agreement table**: for 10 minutes, every 10 s, both readers side by side.

**Two runs:**
1. **The builder's machine, during the build.** The parts that run there. On macOS both readers are `none`, recorded as such.
2. **A host running chronyd, before the merge.** The PI named his desktop (Fedora, chronyd) as the place to measure the reader's cost (draft §9). A person runs it there.
   - If the table shows the kernel's `synchronized` disagreeing with chrony's, the pairs' reader (§3.3) is decided again before the merge, and the PI is told in one line.

## 7. Sent to wl-preproc (XC-383), in `docs/pending-wl-preproc-amendments.md`

A new section, "**ANSWERED 2026-11-20 (by message): lab time, `words.jsonl` and `clock.jsonl`**". It records:
- **The shapes as accepted.** The two file names; both row shapes and the overflow row, as §3.1 and §3.3 give them; processes from 0; `n` from 0 within each process, with a lost word taking its `n`; the checksum words included.
- **The instant.** It is read just after the emit returned, and no accuracy is stated until measured.
- **The sources.** `source` is `chrony` at `open` and `close`, falling back to the kernel, then `none`. The sign of `offset` is positive when the host is fast. chrony's `error` is its documented bound.
- **A pair's `sync`, since the whole-build review (I1, I2; told before the values changed, as XC-610 planned)**, stated explicitly as wl-preproc asked on 2026-12-03:
  - `sync.source` says where the row's `synchronized` and `error` came from: `"chrony"`, chrony's latest reading, held from a background read (or the open's), or `"kernel"`, the kernel read at the pair; `"none"` when neither said anything.
  - `sync.read_at` is that reading's own instant on the process's anchored clock: for `"chrony"`, the pair's instant less the reading's age; for `"kernel"`, the pair's own.
  - A held chrony reading older than `HELD_CHRONY_MAX_AGE_S` = **120 s** (a design choice, an engineering default, not a measurement) is not taken: the pair reads the kernel, which is synchronized only when the kernel says so and its `maxerror`, the pair's `error`, is under `KERNEL_SYNC_BOUND_S` = **1.0 s** (a design choice too), and false otherwise.
  - `sync.offset` is `null` on every pair.
  - No key was added; the shape is amendment 73's.
- **A killed process** (§3.1, I3): no `close` row, and the words it sent since its last boundary may be lost, with no `lost` row and no gap in `n`. wl-preproc reads a missing `close` as that case (its answer of 2026-12-03).
- **The resume row already exists.** `session resumed` has carried each resumed process's open since `a5959cef`, and `open.opened` equals its `now`. Their amendment 27's "whose `at`" should read "whose `now` (and `was`)". Their `pending-wl-xcon-amendments.md:43-50` and amendment 27 still say that a resumed process writes none, which W2 corrected. Both edits are theirs.
- **What comes later.** The states half of XC-288 §3.2 comes later, in a file of its own.
- **The demo case.** `config.json`'s `session_kind` is present on every session (W6). A demo's instants are on the anchored clock, as a rig session's are.

XC-383's line is amended so that its C7 part names only the states.

**To wl.works** (`docs/pending-wl-works-amendments.md`), one line: every rig runs chrony (the PI, 2026-11-20), NTP to `time.wl.works` once XC-103 lands. Its S0 hosts design and wl-orchestrator's machine stacks configure it (wpp spec :866-868).

## 8. The C7 dependency is cut

- **The dependency rests on an old plan.** XC-391 to XC-393 say "waits on: engine build C7". C7 is "stages across sessions" (`docs/superpowers/specs/2026-10-30-engine-c3-design.md:47`). Only the older C1 plan's list put the timed event log there too.
- **Nothing from C4 to C7 is needed.** The word log needs the card's emit path, the record folder and the anchored clock, which all exist. It needs none of C4 to C7: no reasons, presets, programs, stages, or C1's reaction-time declarations. The opens and the pairs need only `Session.open`, `resume` and `end`.
- **The PI's rulings settle it.** He put lab time ahead of the pause on C4 to C9 (`docs/CHECKPOINT.md`, "What is next", item 2) and ruled "Own small build".
- **What the build does about it:** it closes XC-391 to XC-393, amends XC-383, and leaves §3.2's states half in C7.

## 9. Other branches building at the same time

- **`light-xyz`** is changing `record.py`'s `_stimuli` (`record.py:344-530`).
  - This build does **not** edit `record.py` or `tests/test_record.py`: both file names live in the new modules.
  - The files both may touch are `taskd.py` (this build: `__post_init__`, `open`, `resume`, `end`, `_publish`, `run()`'s `finally`), `tests/test_taskd.py` and `tools/fuzz_sessions.py`. Their hunks are far from `_stimuli`'s callers in `record.SessionRecord.trial`.
- **`build-e` and `drawings`** are both to merge before this build (`docs/CHECKPOINT.md`, "What is next").
  - Both change `taskd.py`, `service.py` and `link.py`. `drawings` also answers its judge in `Session._publish` (its plan's Call 4), where this build's `_lab_time()` also goes, and `build-e` changes `warnlist.py`.
  - This build takes no `link.SCHEMA` number: nothing new goes on the wire or into telemetry.
  - Before its first task, the build merges whatever `main` then holds.

## 10. Tests (sim first), and the merge

**Paths, not pieces:** every claim is tested through `Session.run`, `wlx taskd` (an in-process `Service` on `link.Simulated`) and `wlx run`, not through `Timed` alone.

**The word log:**
- **The decode test.** A simulated session's `words.jsonl`, fed to wl-preproc's own `decode_stream` (through the required link), decodes to the same events as `dio.Simulated.codes` decoded with stand-in times.
  - The session covers: a block start; a trial number; a run escape; an abort mid-payload; a manual reward while paused; a mark stamped in a frame; a resume.
- **Instants:** an injected `wall_clock` gives exact `at` values; `at` never decreases within a process.
- **Overflow and faults:**
  - a capacity forced small writes `lost` and `after_n`, and `n` skips by `lost`;
  - a faulted trial keeps every word sent up to the fault;
  - a card whose `emit` raises leaves no row for that word.
- **The hot path:** no file is opened while a trial's frames run (`run.run_trial` wrapped to set a flag; `open` patched to assert it unset).

**The clock log:**
- **Opens and resumes:**
  - a resume gives `process: 1`, with its `open.opened` equal to the `session resumed` row's `now`;
  - a resume over a torn `clock.jsonl` or `words.jsonl` is not refused, and says so on the feed;
  - two resumes give 1 and 2.
- **Pairs:**
  - a fake wall that crosses 60 s inside a trial gives exactly one pair, at the next boundary;
  - paused passes write pairs;
  - no chrony read happens during a run or a paused pass (a spy on `hostclock.chrony`);
  - `close` comes at the end; a process killed before its end writes no `close`.
- **Readers:** chronyc's output fixtures (synchronized, not synchronised, leap insert, a missing binary, a timeout, garbage) give the stated readings and never raise. The kernel reader gives a reading on Linux and `none` elsewhere, both asserted with no skip. `WLX_HOST_CLOCK=unread` gives `none`.
- **The warning:** it is offered at the open for unknown and for false, and not for true, in every kind. The idle list and the open offer the same key. `wlx run` lists it. A resumed session asks it with its first run. `wlx demo` prints and accepts it.

**Welfare:**
- `tests/test_welfare_manifest.py` is green.
- After every commit, `tools/welfare_diff.py c418b8db HEAD` ends "nothing to read". Up to the welfare task it lists nothing changed; after it, `welfare.py` alone, with its approval.

**Other checks:**
- `tools/fuzz_sessions.py` writes both files in the sessions it makes for wl-preproc, and `tests/test_fuzz_sessions.py` decodes their words.
- CI's mutation gate covers `codelog.py`, `hostclock.py`, `warnlist.py` and the changed `taskd.py` and `service.py` functions. Its shards are read to their closing lines.

**The merge** waits on four things:
1. clean CI;
2. the chronyd host's measurement (§6);
3. the PI's yes by name;
4. his welfare summary: §5's four indirect items and the sentence, numbered.

## 11. Not in this build

- **The other half of XC-288 §3.2**, "every state the task entered and left ... and why it left". It stays in C7, in its own file, so wl-preproc's word reader never changes.
- **A reading while a trial runs.** Pairs are between trials only, by the PI's ruling.
- **A stated accuracy for any instant or pair.** That waits on XC-063 for the strobe edge, and on the measurement of §6.
- **A reader for macOS's clock state.** A Mac reads `none`, and its sessions warn.
- **The lab's time server** (XC-103) and the clock-skew check (XC-017).
