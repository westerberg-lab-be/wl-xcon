# wl-xonline: each task's live analyses during a session, implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or
> superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.
>
> **The PI's process (2026-11-07), binding here:** a plan is a design and a list of tests, built once, with no
> complete code; the tests are the specification. **A fresh builder per task**, no per-task review, and **one
> whole-build review** at the end. Subagent-driven execution is already chosen. A builder sees its own task, this
> header, Global Constraints, Review Focus, Calls, The design, and the Interfaces blocks of earlier tasks.

**Goal:** a live-analysis PC that reads each trial's record line as the rig publishes it, runs the task's declared
live blocks (wl-xeval's own blocks, on the trials seen so far), labels every number with its input, and serves the
results read-only to a new "Live analysis" pane on the rig's console and to wl.works.

**Architecture:** three parts in two repositories.
- **The rig (wl-xcon, branch `trial-stream`):** a new module, `trialstream.py`, opens one PUB socket of its own. At
  the trial boundary, right after `record.trial` writes and flushes the line, it is offered the line's exact bytes
  behind a small envelope. It never blocks and never raises. The console link (`ZmqLink`), its REP socket and
  `link.SCHEMA` are untouched.
- **The live runner (new repository `wl-xonline`):** a SUB thread hands frames to a tracker, which labels late joins,
  drops, restarts and unreadable lines. The live runner builds a wl-xeval `SessionView` from the lines and runs each
  `online`/`both` block of the task's `analysis.toml` with wl-xeval's own code. A read-only HTTP server serves the
  results as JSON and PNG.
- **The console (wl-xcon, branch `live-pane`):** a reader thread in `wlx serve` fetches the live PC's views, and
  `web.py` renders them as a pane, from numbers only.

**Tech Stack:**
- Python >= 3.11 (CI on 3.11 and 3.13);
- pyzmq >= 26.4 (PUB on the rig, SUB on the live PC);
- wl-xeval (blocks, `Table`, `SessionView`, report models, PNG rendering), with pydantic 2 from it;
- stdlib `ThreadingHTTPServer` and `http.client`;
- pytest, coverage, Playwright (wl-xcon's browser tests).

**Spec:** `docs/superpowers/specs/2026-12-06-wl-xonline-design.md`, approved by the PI 2026-12-06. Read especially
its "Decided after the builder check" section. Beside it:
- `2026-12-06-base-analyses-design.md` (wl-xeval);
- `2026-12-06-integration-gate-design.md` (check 10).

wl-xeval's plan is `docs/superpowers/plans/2026-12-06-wl-xeval.md` (committed `ef8be52b`). The spec and this plan sit
in wl-xcon's `base-analyses` worktree until T0 moves them into the new repository.

## Global Constraints

- **Names:**
  - the repository is `westerberg-lab-be/wl-xonline`, **public** (the PI, 2026-12-06), and its distribution is
    `wl-xonline`;
  - the import is `wl_xonline` and the CLI is `wlxo`;
  - environment variables start with `WLXO_`;
  - the backlog's IDs are `XO-NNN`.

  US English everywhere. Apache-2.0, the same `LICENSE` text as wl-xcon's.
- **Only show** (the PI): nothing in wl-xonline raises an alert, connects to the rig's REP or mark socket, or sends
  anything to the rig. Its HTTP server answers `GET` and `HEAD` only.
- **No trial waits on the stream.** The rig offers a line only at the boundary, after `record.trial` returns, and
  never in a frame. `offer` never blocks: it sends with `DONTWAIT`, PUB drops at its high-water mark, and `zmq.Again`
  and `zmq.ZMQError` are counted, never raised. Hot-path discipline is unchanged: nothing new runs per frame.
- **The command (REP) socket stays loopback-only, and this work never opens it.** `--trial-stream` binds one PUB and
  nothing else. `ZmqLink`'s remote-bind refusal and `--link-allow-remote` behave exactly as before.
- **Welfare-listed code is untouched.** Run `python3 tools/welfare_diff.py <base> HEAD` at every wl-xcon commit, and
  its log must say there is nothing to read. Session wiring goes in `Service._build` and `Session.run`, which are not
  listed. `Service._open`, `Service._start`, `cli._load_bounds`, `_settle_*`, `Session._command` and every other
  listed item stay byte-identical, and no item is added to the list.
- **The record does not move.** `trials.jsonl` is byte-identical with the stream on or off, and the stream's line is
  the file's line, byte for byte, without its `\n`. `link.SCHEMA` (26 on main, with 27 and 28 taken by drawings and
  paradigms) is not bumped.
- **Math lives once, in wl-xeval.** wl-xonline defines no analysis of its own. A live block is a wl-xeval block
  (`wl_xeval.blocks.BLOCKS[name]`) run on the live `TaskSlice`. A test asserts with `ast` that no module under
  `wl_xonline/` computes a statistic. Allowed calls are `len`, counters of lines and labels, and wl-xeval's own
  functions.
- **Every number is a setting.** A block's numbers are its declaration's settings, in wl-xeval's `analysis.toml`.
  They are analysis settings, not console settings (wl-xeval call 5), since a live view changes nothing in a session.
  Every process number is a flag whose default is labeled "(default, a choice, unmeasured)" in its help. No number is
  fixed in code without its flag.
- **No timing claim without a measurement.** No document, help text or view states a latency, a lag, a "how live",
  or a cost unless a script under `tools/` measured it and the result is committed under `docs/measurements/`. The
  views carry facts, not claims: the age of the last line on the live PC's own monotonic clock, and the number of
  lines seen.
- **Sim first.** Every block runs in the tests on streams from wl-xcon's simulated sessions: the pop-out's simulated
  eye session, and the fuzzer's and reference sessions that wl-xeval's tests copy. Neural streams are phase 2.
- **Prove a test can fail.** Before trusting a new module, run `python3 tools/mutate.py --all <module>` and read the
  output, not the exit code. `N failed` is a catch, and `N errors in 0.8s` is not.
  - In wl-xcon, do not run the harness locally. CI's gate sweeps the changed modules on push, and the hand sweep of
    `wl_xcon/trialstream.py` and `wl_xcon/liveview.py` runs before each merge ask.
  - Add the new module to `tools/mutation_gate.py`'s `RETURNS`, or its `undeclared()` fails CI.
  - Never run the suite, edit a test or `git add` while a sweep is in flight.
- **Polished visuals** (the PI, 2026-11-20): no overlapping or cut text in the pane or the mock-up. The pane is tested
  in Chromium and WebKit at 1024, 1280 and 1440 px wide by 800 px tall. Figures go through wl-xeval's
  `polish_problems`. UTF-8 is declared first in any HTML, and SVG or PNG responses carry `charset` where it applies
  (the PI uses Safari).
- **Lab colors by hex, never by word:**
  - `#030711` navy, `#C9187B` magenta (one per surface), `#12A5A1` teal (`#0A6E6B` on paper);
  - `#FAF8F3` paper, `#16202E` ink, `#55606F` quiet gray, `#8894A6` hairline (rules only);
  - figure series `#030711, #C9187B, #12A5A1, #452D81, #67B2EA, #6F809A`.

  Never write `#050C19` or `#0D1B33`. The pane uses the console's existing CSS variables.
- **Read the neighbor's source before specifying against it.** Read wl-xcon's source at the pinned commit and
  wl-xeval's code (not its README). Cite pyzmq's and libzmq's behavior from their own docs with an as-of date. For
  example, zmq_socket(3) on PUB at the high-water mark: messages dropped, send never blocks. Mark anything else
  UNVERIFIED.
- **Dependencies:** each one has a one-line reason in `pyproject.toml`, a `third_party` entry in `wl.yaml`, and a
  license line in `docs/dependencies.md`, read from the project's own source with a date.
- **Commit chains.** Commit only behind passing tests in the same `&&` chain, with `set -o pipefail`. Repo dates use
  `TZ=America/New_York date +%F`. Every commit ends with:
  ```
  Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
  Claude-Session: https://claude.ai/code/session_01HzkMmvhnrGCZn6jXSGvmtR
  ```
  - **wl-xcon** (worktree `.claude/worktrees/trial-stream`, later `.claude/worktrees/live-pane`):
    ```bash
    cd <worktree> && set -o pipefail && \
    PY=/Users/jakewesterberg/GitHub/wl-xcon/.claude/worktrees/engine-a2/.superpowers/venv/bin/python && \
    WLX_REQUIRE_PREPROC=1 WLX_REQUIRE_BROWSER=1 WLX_REQUIRE_XTASKS=1 PYTHONDONTWRITEBYTECODE=1 \
      $PY -m pytest -q -p no:cacheprovider -n auto 2>&1 | tee .superpowers/sdd/2026-12-06-wl-xonline/suite-T<N>.log && \
    python3 tools/welfare_diff.py <BASE> HEAD | tee .superpowers/sdd/2026-12-06-wl-xonline/welfare-T<N>.log && \
    git add <files> && git commit -F <msg>
    ```
    `<BASE>` is the `main` commit the branch was cut from. Read the suite's last line: `N passed`, with nothing
    failed and nothing skipped that the `REQUIRE` variables cover.
  - **wl-xonline** (`/Users/jakewesterberg/GitHub/wl-xonline`, branch `build-1` after T0):
    ```bash
    cd /Users/jakewesterberg/GitHub/wl-xonline && set -o pipefail && \
    WLXO_REQUIRE_XCON=1 WLXO_REQUIRE_XTASKS=1 WLXO_REQUIRE_PREPROC=1 PYTHONDONTWRITEBYTECODE=1 \
      .venv/bin/python -m pytest -q -p no:cacheprovider 2>&1 | tee .superpowers/suite-T<N>.log && \
    git add <files> && git commit -F <msg>
    ```
- **Branches.** T0 commits the skeleton to wl-xonline's `main`, which the PI approved ("Approve and create the
  repo"). Every later wl-xonline task builds on `build-1`. wl-xcon's work goes on `trial-stream` (T2, T3) and
  `live-pane` (T8), each cut from wl-xcon `main`. No `main` moves except on the PI's merge, by name, after review and
  clean CI. Never `git stash`. Push only what the PI approved by name.

## Review Focus

Five conditions the spec implies that a person meets first, each pinned by a test in the task that owns the code:

1. **The live PC joins late or restarts mid-session.** The view says which trials it did not see ("joined at trial
   41; trials 1-40 not seen"), and every number covers only what was seen. It never reads as if the session started
   there. Test: `test_a_late_join_names_the_trials_not_seen` (T4).
2. **A line lost in transit against a trial with no line.** A gap in `seq` is "dropped on the network". A gap in
   `trial_number` with `seq` unbroken is "no line written": a trial cut short by a crash, or a resume. Neither is
   hidden, and they are never confused. Test: `test_a_seq_gap_is_dropped_and_a_trial_number_gap_is_no_line` (T4).
3. **One `wlx taskd` service across sessions, tasks and a resume.** The runner keys its state by session id and task
   name. A second task gets its own blocks. A resume, from a new publisher with the same session id, continues the
   counts and says "the rig's stream restarted". Tests:
   - `test_a_second_task_gets_its_own_blocks`;
   - `test_a_resume_continues_the_counts_and_says_the_stream_restarted` (T5).
4. **The live PC down, slow, or speaking a views schema the console does not read.** The pane says so in words, with
   the time it last answered. No page request waits on the live PC, and the rest of the console is unaffected. Tests:
   - `test_an_unreachable_live_pc_is_said_and_the_page_still_serves`;
   - `test_a_slow_live_pc_never_holds_a_page_request`;
   - `test_a_views_schema_this_console_does_not_read_is_said_not_guessed` (T8).
5. **A record line missing a key the live table needs, and a task with no declaration or no live block.** The line
   is counted unreadable, with the key named. The task's view says why nothing runs, and the other blocks and tasks
   run. Tests:
   - `test_a_line_missing_a_used_key_is_unreadable_and_named`;
   - `test_a_task_without_live_blocks_says_so` (T5).

## Calls taken in this plan (the PI may overrule)

1. **The schema question, ruled.**
   - The stream has its own version, `trialstream.SCHEMA = 1`. It covers the framing and the envelope's keys only,
     and rises when either changes.
   - The line inside is the record's line, byte for byte. It carries no version, as `trials.jsonl` carries none, and
     none is added: the line is wl-preproc's contract, and a key added to every line for another reader would be a
     record change for the wrong reason.
   - The line's shape is versioned with the record. A change that renames or removes a key is already told to
     wl-preproc, and from now on it is told to wl-xonline as well. A sentence in `record.trial`'s docstring and
     architecture.md's record section says so. wl-xonline's contract test reads wl-xcon's own simulated lines in CI,
     so a rename fails there.
   - The live runner reads lines tolerantly: unknown keys are ignored, and a used key that is missing makes the line
     unreadable, labeled with the key's name.
   - A runner that sees a `SCHEMA` it does not know reads nothing from that publisher and says which number it saw.
2. **The framing.** Each line is one two-part ZeroMQ message. The PUB socket sends multipart messages atomically
   (cite zmq_send(3), as of the build date).
   - **Part 0, the envelope:** compact JSON, keys sorted:
     - `schema` (1);
     - `publisher`: 16 hex characters from `secrets.token_hex(8)`, fixed for the stream's life;
     - `seq`: from 0, rising by 1 per line offered, **sent or dropped**;
     - `session`: the record folder's session id;
     - `task`: exactly what `trial_starts.jsonl` writes for the trial's run, `run.task`;
     - `run`: `Session.run_index`;
     - `demo`: bool.
   - **Part 1:** the line's UTF-8 bytes as written, without `\n`.

   No heartbeat is sent, since one would need a timer on the rig. A quiet stream shows only as the age of its last
   line.
3. **The stream rides beside the link, not inside it.** `Session` gains a field
   `trial_stream: object = field(default_factory=trialstream.Off)`. `ZmqLink`, `_Routed`, the `Link` protocol and
   `link.SCHEMA` do not change.
4. **A live block is wl-xeval's block, run on the live session.** After each `every_trials`-th new line, the runner
   rebuilds the task's `TaskSlice` from every line seen and calls wl-xeval's single-block run. This recomputes
   rather than folding incrementally, so the live numbers are the offline function's output on the rows seen, by
   construction. Its cost is measured by `tools/measure_live.py` (T6) before anything is said about it.
5. **The pane renders numbers only.** `wlx serve` fetches the views server-side. The page never loads markup, script
   or images from the live PC, and the CSP does not change. Figures (PNG) are for wl.works. The PI may change this at
   the look STOP.
6. **A bearer token on the live PC's routes,** as on `GET /health`. It is read from `--token-file`, never printed,
   logged or put in a view, and compared with `hmac.compare_digest`.
7. **The stream is readable by any host that can reach its port.** It carries every trial's full line: subject, outcome,
   `fluid_ml`, `last_reward_at`. It is read-only and off by default, and the flag's help says what it exposes. The
   spec chose a network-reachable socket, and there is no authentication on it in v1.

## Cross-references to settle with wl-xeval (its plan does not carry them yet)

wl-xeval's plan (`ef8be52b`) was written without the online marker. These six go to it as asks in T1. T5 does not
start until each is in wl-xeval's plan and built on its `build-1` at a commit wl-xonline can pin. If wl-xeval settles
a name differently, this plan's T5-T7 Interfaces are edited to match before T5 starts.

- **XE1, the marker.** `BlockUse.when: Literal["online", "offline", "both"] = "offline"`:
  - it is part of `version_of`'s hashed content;
  - wl-xeval's runner runs `offline` and `both` only;
  - `check` refuses any other value, and refuses `online`/`both` on a block whose `needs` include anything but
    `"trials"` and `"conditions"`, saying "no live source carries <need> (wl-xonline phase 2)".

  Every block name, live or not, stays in `BLOCKS`, so the math lives once.
- **XE2, the array columns.** In `TaskSlice.trials`:
  - `trial_number` (the line's, for joining live and offline rows);
  - `target_place` (the index into the array's `objects` that the line's `target` names; null when there is no array
    or no target);
  - `target_direction_deg` and `target_eccentricity_deg` (that object's true angles, as written);
  - `set_size` (the count of the array's `objects`).

  On the rig-record path they come from `stimuli[]` (the `show` entry with `objects`). On the NWB path they come from
  wl-preproc's `stimulus_objects` (its ask P1).
- **XE3, the pop-out's first block.** `outcome_grid`, with `needs = {"trials"}`:
  - setting `by: tuple[str, ...] = ("condition", "target_place")`;
  - table `cells`: the `by` columns, `n`, one `n_<outcome>` column per outcome seen, and `percent_correct` under
    `behavior_summary`'s `correct` and `answered` defaults;
  - metrics `n_trials` and `n_cells`;
  - a figure `grid`.

  It is "outcomes by target position and condition" (the PI, 2026-12-06).
- **XE4, a live identity.** `Identity.source` gains `"live_stream"`; `Past.empty()` exists; and `SessionView`,
  `Table.from_rows` and `SessionView.for_task` are public and need no wl-preproc import.
- **XE5, one block, isolated as the runner isolates it.**
  `runner.run_block(block: type[Block], task: TaskSlice, settings: Mapping, past: Past) -> tuple[BlockEntry,
  BlockNumbers | None, tuple[Figure, ...]]`. Unmet `needs`, `Skip` and exceptions are handled as `runner.run` handles
  them, and `runner.run` is rebuilt on top of it.
- **XE6, the declaration.** `declaration.declaration_path(xtasks_root, task) -> Path` and
  `declaration.load(path, library_keys=None) -> Loaded`, where `library_keys=None` skips the citation check. The live
  PC holds no `library.bib`, and wl-xtasks' CI runs the full check.

## The design

### Files

```
wl-xcon (branch trial-stream):
  wl_xcon/trialstream.py     SCHEMA, Off, ZmqTrialStream, frames()            NEW
  wl_xcon/record.py          SessionRecord.last_line                          (not welfare-listed)
  wl_xcon/taskd.py           Session.trial_stream; Session.run offers the line (Session.run is not listed)
  wl_xcon/service.py         Service(trial_stream=...); _build passes it; _serve builds it (none listed)
  wl_xcon/cli.py             --trial-stream, --trial-stream-hwm on `wlx run` and `wlx taskd`
  tools/measure_trial_stream.py, tools/mutation_gate.py (RETURNS)
  tests/test_trial_stream.py, tests/test_trial_stream_cli.py, tests/test_no_transport_leak.py (one module more)
  docs/design/architecture.md, wl.yaml (publishes trial-stream), docs/backlog.md

wl-xonline (new; flat package, so wl-xcon's mutation tools copy over with constants changed):
  pyproject.toml LICENSE README.md CLAUDE.md wl.yaml
  .github/workflows/ci.yml manifest.yml
  docs/CHECKPOINT.md docs/backlog.md docs/dependencies.md docs/pitfalls.md docs/schemas/views.json
  docs/pending-wl-works-amendments.md docs/pending-wl-xcon-amendments.md docs/pending-wl-xeval-amendments.md
  docs/fixtures/views/        sample views for wl.works' and wl-xcon's contract tests
  docs/measurements/          tools/measure_live.py's results
  docs/superpowers/specs/2026-12-06-wl-xonline-design.md  docs/superpowers/plans/2026-12-06-wl-xonline.md
  tools/mutate.py tools/mutation_gate.py tools/measure_live.py
  wl_xonline/
    __init__.py   labels.py   stream.py   tracker.py   lines.py   live.py   views.py   httpd.py   gate.py   cli.py
  tests/conftest.py, tests/fixtures/, tests/test_<module>.py

wl-xcon (branch live-pane):
  wl_xcon/liveview.py        LIVE_SCHEMA, parse(), the pane's data              NEW
  wl_xcon/serve.py           LiveReader; Hub.snapshot passes View.live; --live flags
  wl_xcon/web.py             View.live, _live(view), fragment "rt-live", the section, CSS
  tests/test_live_pane.py, tests/test_serve.py, tests/test_page_browser.py, tests/test_live_contract.py
  tests/fixtures/live/
```

### Labels (`wl_xonline/labels.py`)

`Label(kind: str, text: str, trials: tuple[int, ...] = (), count: int = 0)`, frozen. Its `text` is a plain sentence
the pane shows as given. The kinds are these, and the `LABEL_KINDS` frozenset is pinned by a test:

| kind | When |
|---|---|
| `rig_scored` | always, on every task: "outcomes are the rig's online scoring" |
| `late_join` | the first line of a session seen has `trial_number > 1`, with no earlier line of it seen |
| `dropped` | a `seq` gap from one publisher: "N lines lost on the network" |
| `no_line` | a `trial_number` gap with `seq` unbroken: "trials N-M wrote no line" |
| `restarted` | a new `publisher` for a session already seen |
| `unreadable` | a frame or line that cannot be read, with why (a missing key, by name; bad JSON; wrong parts) |
| `fell_behind` | the live PC's own queue overflowed: "N lines dropped on this PC: its analysis fell behind" |
| `stream_schema` | an envelope `schema` this runner does not read, by number |
| `no_declaration`, `declaration_refused`, `no_live_blocks` | the task's declaration is missing, refused (with its lines), or declares no `online`/`both` block |
| `demo` | the envelope says `demo` |

### The views (`wl_xonline/views.py`), published for wl.works and the console

`VIEWS_SCHEMA = 1`. Pydantic models with `extra="forbid"`, exported to `docs/schemas/views.json`. CI diffs the
export.

- `Views(schema: Literal[1], runner: RunnerInfo, stream: StreamState, session: SessionInfo | None, labels:
  list[Label], tasks: list[TaskView])`.
- `RunnerInfo(wl_xonline_version, wl_xeval_version, xtasks_commit: str | None)`.
- `StreamState(endpoint, receiving: bool, publisher: str | None, stream_schema: int | None, lines: int,
  last_line_age_s: float | None)`. The age is on the live PC's monotonic clock and is a fact, not a latency.
- `SessionInfo(id, subject, demo: bool)`.
- `TaskView(task, declaration_version: str | None, trials_seen: int, labels: list[Label], blocks: list[LiveBlock])`.
- `LiveBlock(entry: wl_xeval.report.BlockEntry, numbers: wl_xeval.report.BlockNumbers | None, inputs: list[Label],
  figures: list[FigureRef], pane: PaneHint | None)`.
- `FigureRef(name, title, alt, href)`, where `href = "/views/<task>/<block>/<figure>.png"`.
- `PaneHint(table, rows, columns, value, n)`, from `PANE_HINTS: Mapping[str, PaneHint]`. Its first entry is
  `outcome_grid` → `cells`, `condition`, `target_place`, `percent_correct`, `n`. A block without a hint shows its
  metrics only.

### Threads on the live PC

- The **stream** thread owns the SUB socket (`RCVHWM` from `--rcvhwm`). It puts each two-part message on a bounded
  queue of `--queue` items. When the queue is full it counts `fell_behind` and drops the message, and it never
  blocks.
- The **analysis** thread owns the tracker and the live runner. It swaps in a new immutable `Views` (one reference
  assignment) after each update.
- The **HTTP** threads read the current `Views` and render PNGs on request, cached by
  `(session, task, block, trials_seen)`.

---

## Tasks

### Task 0: The repository, its skeleton, its registry entry, and the documents moved

**Files:**
- Create (`/Users/jakewesterberg/GitHub/wl-xonline`):
  - `pyproject.toml`, `LICENSE`, `README.md`, `CLAUDE.md`, `wl.yaml`;
  - `.github/workflows/ci.yml`, `.github/workflows/manifest.yml`;
  - `docs/CHECKPOINT.md`, `docs/backlog.md`, `docs/dependencies.md`, `docs/pitfalls.md`;
  - `wl_xonline/__init__.py`, `tools/mutate.py`, `tools/mutation_gate.py`;
  - `tests/conftest.py`, `tests/test_skeleton.py`, `tests/test_backlog.py`.
- Move: the spec and this plan from wl-xcon's `base-analyses` worktree into `docs/superpowers/{specs,plans}/`, then
  `git rm` them there.
- Create (wl-orchestrator): `registry/packages/wl-xonline.yaml`. Modify (wl-orchestrator):
  `tests/test_real_registry.py`'s `_REGISTERED_BEYOND_THE_SPEC`, as wl-xeval's T0 does.

**Interfaces (produces):**
- `wl_xonline.__version__ = "0.0.1"`.
- The test environment, from `tests/conftest.py`:
  - it finds `wl-xcon`, `wl-xtasks` and `wl-preproc` checkouts beside the repository, or by `WLXO_XCON`,
    `WLXO_XTASKS` and `WLXO_PREPROC`;
  - it puts wl-xcon and wl-preproc on `sys.path`, as wl-xeval's tests do;
  - its fixtures are `xcon_root`, `xtasks_root` and `preproc_root`;
  - each skips when its checkout is missing, and fails instead under `WLXO_REQUIRE_<NAME>=1`.

- [ ] **Step 1: Create the repository** (the PI, 2026-12-06: "Approve and create the repo"). Run
  `gh repo create westerberg-lab-be/wl-xonline --public --description "Each task's live analyses during a session:
  wl-xeval's blocks on the rig's trial stream, read-only" --clone=false && git clone
  https://github.com/westerberg-lab-be/wl-xonline.git /Users/jakewesterberg/GitHub/wl-xonline`. Expected: an empty
  clone on `main`.
- [ ] **Step 2: Write the failing tests** in `tests/test_skeleton.py`:
  - `test_the_package_imports`: `wl_xonline.__version__ == "0.0.1"`.
  - `test_the_license_is_wl_xcons`: byte-equal to `xcon_root / "LICENSE"`.
  - `test_no_retired_navy_and_no_color_words`: wl-xeval's T0 test, with `wl_xonline/` in place of `wl_xeval/`.
  - `test_the_manifest_names_this_package`: `wl.yaml` has `slug == "wl-xonline"`, `lifecycle == "scaffolded"`,
    `visibility == "public"` and `class == "application"`.
  - `test_the_mutation_tools_differ_from_wl_xcons_only_in_their_constants`: diff each copied tool against
    `xcon_root/tools/<same>` at the commit its provenance comment names. Only the lines assigning `PACKAGE_DIR`,
    `PACKAGE`, `MAP_DIRS` and `RETURNS`/`EXEMPT` differ.

  `tests/test_backlog.py` is wl-xcon's, with the prefix `XO-`.
- [ ] **Step 3: Run them to see them fail.** Run `.venv/bin/python -m pytest -q tests/test_skeleton.py`. Expected:
  FAIL, `No module named wl_xonline`.
- [ ] **Step 4: Write the skeleton.**
  - `pyproject.toml`: setuptools; `license = "Apache-2.0"`; `requires-python = ">=3.11"`;
    `dependencies = ["pyzmq>=26.4"]` (reason: the SUB end of wl-xcon's trial stream; the floor is wl-xcon's
    `console` extra's). wl-xeval joins in T5, when it can be pinned. Extras: `dev = ["pytest>=8", "coverage>=7.10"]`
    and `test = ["pyyaml>=6"]` (wl-preproc's readers need it, as for wl-xeval). `[project.scripts] wlxo =
    "wl_xonline.cli:main"`.
  - `wl.yaml` (`schema: 1`):
    - `class: application`, `lifecycle: scaffolded`, `visibility: public`, the remote, and a summary from the spec's
      Goals;
    - `builds_on: [dws, mws]`;
    - **no `runs_on`**, with the comment: `# not yet: the live-analysis PC has no machine class in wl-stack;
      procurement is the PI's (spec, Goal 3). Grep XO-001.` XO-001 is the backlog line for it.
    - `third_party`: python and pyzmq;
    - `requires`: `wl-xcon` ("its trial stream; its simulated sessions in tests") and `wl-xtasks` ("each task's
      analysis declaration");
    - `consumes: [trial-stream]`. If `wl-check` refuses a name no package publishes yet, leave it out until T3 lands
      wl-xcon's `publishes` entry, and record that in XO-002.
  - `CLAUDE.md` carries wl-xcon's conventions as they apply here:
    - the read order (CHECKPOINT, then backlog);
    - US English;
    - no timing claim without a measurement;
    - sim first;
    - mutation-proven tests;
    - the dependency policy with `docs/dependencies.md`;
    - read the neighbor's source;
    - registry over README;
    - ask, do not file;
    - the backlog (`XO-NNN`);
    - leave the repository resumable;
    - "not yet" comments name what they wait for;
    - the lab colors by hex;
    - polished visuals.

    Plus this repository's own two rules:
    - **only show**: no route but `GET`/`HEAD`, nothing sent to the rig, no alerts;
    - **math lives in wl-xeval**.

    Add the `wl.yaml` edit table from wl-xtasks' `CLAUDE.md`, and the commit style.
  - `tools/mutate.py`, `tools/mutation_gate.py`: copied from wl-xcon `main`, naming the commit in a provenance
    comment. `PACKAGE_DIR`, `PACKAGE` and `MAP_DIRS` are `wl_xonline`, and `RETURNS`/`EXEMPT` are emptied.
  - `ci.yml`, modeled on wl-xeval's:
    - check out wl-xcon `main`, wl-xtasks `main` and wl-preproc at wl-xcon's pin, into the workspace;
    - set `WLXO_REQUIRE_XCON=1`, `WLXO_REQUIRE_XTASKS=1` and `WLXO_REQUIRE_PREPROC=1`;
    - run pytest on 3.11 and 3.13;
    - run the mutation gate on changed modules;
    - add a "views schema is current" step from T6.
  - `manifest.yml`: wl-xtasks' file, at its wl-manifest pin.
  - `docs/backlog.md`: XO-001 (`runs_on`), and XO-002 if Step 4's `consumes` was deferred.
- [ ] **Step 5: Move the documents.** Copy the spec and this plan in. In the spec's status line, "its repository
  westerberg-lab-be/wl-xonline is created and registered when its plan's first task starts" becomes "created and
  registered at T0, <date>".
- [ ] **Step 6: Run the tests.** Run `python3.13 -m venv .venv && .venv/bin/pip install -e ".[dev,test]" &&
  .venv/bin/python -m pytest -q`, then `pip install "wl-manifest @
  git+https://github.com/westerberg-lab-be/wl-manifest.git@fe624111bbba385c418ece46aecb7aa726f7f8a4" && wl-check .`.
  Expected: PASS, and exit 0.
- [ ] **Step 7: Commit and push `main`** with the message "Scaffold wl-xonline: the package, its manifest, CI, and its
  design and plan". Read the first CI run to its end.
- [ ] **Step 8: The registry.** In wl-orchestrator on `main`, add `registry/packages/wl-xonline.yaml`:
  `slug: wl-xonline`, `lifecycle: scaffolded`, the remote, and a comment. The comment says: registered 2026-12-06 on
  the PI's "Approve and create the repo"; the live analyses during a session, beside wl-xeval (offline) and wl-xviz
  (renditions). Add `"wl-xonline"` to `_REGISTERED_BEYOND_THE_SPEC`. Run the orchestrator's suite, then
  `wlo validate`. Chain the commit "Register wl-xonline" after both, and push.
- [ ] **Step 9: Leave wl-xcon's branch clean.** In the `base-analyses` worktree, `git rm` the spec and this plan.
  Commit "Move the wl-xonline design and plan to wl-xonline" behind `tests/test_references.py tests/test_backlog.py`.

### Task 1: The asks (documents only)

**Files** (wl-xonline, `build-1`):
- `docs/pending-wl-xeval-amendments.md`: XE1 to XE6 as written above, each with what wl-xonline does with it and the
  test that will read it.
- `docs/pending-wl-works-amendments.md`:
  - **W1, pull the live views:** `GET http://<live PC>:<port>/views` with `Authorization: Bearer <token>`, as wl.works
    pulls `GET /health`. Lab hosts never push (wl-xcon's architecture.md, "Data outputs"). It is shown live on the
    session's page while one is open. `docs/schemas/views.json` and `docs/fixtures/views/` are the contract.
  - **W2:** figures at each `FigureRef.href`, under the same token.
  - **W3:** a live view is labeled as live, never as the session's report. The report is wl-xeval's.
  - **W4:** where the live PC's address and token live in wl.works' rig configuration (a question).
- `docs/pending-wl-xcon-amendments.md`:
  - **N1, a neural live format, for whoever builds `neurofeatd` and `rhxfeatd`:**
    - The closed-loop feature contract (architecture.md, "Message contracts": latest-wins, newest value only) cannot
      build a trial-by-trial map.
    - wl-xonline asks for a second, trial-aligned output: per trial, per channel or unit, spike counts in windows
      aligned to the trial's events, with the channel-map hash and source sample indices. It would be published on
      its own PUB with its own schema.
    - **It is designed only after a measurement of the recording PCs' headroom** with that output running (spec,
      call 4). No load on a recording PC is accepted unmeasured.
  - **N2, the chosen object:** a later record addition, routed through wl-preproc's amendments as every record key
    is. The line does not say which array object the eye landed on, so "target versus distractor at each location"
    can be read by target place but not by the distractor chosen.
- wl-xcon (on `trial-stream`, folded into T3's commit): `docs/backlog.md` lines for N1 and N2, each naming
  wl-xonline's file.

**Tests:** wl-xonline's `tests/test_backlog.py` and suite. **Commit** "Write wl-xonline's asks of wl-xeval, wl.works
and wl-xcon".

### Task 2: The rig publishes each trial's line (wl-xcon, branch `trial-stream`)

**Files:**
- Create: `wl_xcon/trialstream.py`, `tests/test_trial_stream.py`, `tools/measure_trial_stream.py`.
- Modify:
  - `wl_xcon/record.py`: `SessionRecord.last_line: str | None = None`, set in `trial()` to the string written
    before its `\n`, and a docstring sentence naming wl-xonline as the line's second reader;
  - `wl_xcon/taskd.py`: the `Session.trial_stream` field, and one call in `Session.run` right after
    `stimuli = record.trial(...)`;
  - `tools/mutation_gate.py`: `RETURNS` for the new module;
  - `tests/test_no_transport_leak.py`: `trialstream` imported with `zmq` blocked.

**Interfaces (produces):**
- `trialstream.SCHEMA: int = 1`.
- `trialstream.frames(line: str, *, publisher: str, seq: int, session: str, task: str, run: int, demo: bool) ->
  tuple[bytes, bytes]`. It is pure: the envelope is `json.dumps(..., sort_keys=True, separators=(",", ":"))`, and the
  second part is `line.encode("utf-8")`.
- `class Off`: `endpoint = None`, and `offer(...)` returns `None`.
- `class ZmqTrialStream(endpoint: str, *, hwm: int)`:
  - it imports `zmq` lazily and opens one `zmq.PUB` with `LINGER` 0 and `SNDHWM` `hwm`, then binds;
  - `.endpoint` is the read-back `LAST_ENDPOINT`;
  - `.publisher`, `.seq`, `.dropped` (`zmq.Again`) and `.failed` (`zmq.ZMQError`) are its counters;
  - `offer(line: str, *, session: str, task: str, run: int, demo: bool) -> None` never blocks or raises, and
    `seq += 1` always;
  - it has `close()` and is a context manager.
- `Session.trial_stream`, default `Off()`.

- [ ] **Step 1: Write the failing tests** (`tests/test_trial_stream.py`):
  - `test_the_line_on_the_wire_is_the_line_in_the_file`: a simulated pop-out session of 30 trials, with a
    `ZmqTrialStream` on `tcp://127.0.0.1:0` and a SUB reading on a thread. Each message's part 1 equals the
    corresponding `trials.jsonl` line's bytes without `\n`, in order. Each envelope's keys are exactly the seven of
    Call 2, with `seq` 0..29, `session` the folder's id, and `task` equal to that trial's `trial_starts.jsonl` row's
    `task`.
  - `test_the_record_is_byte_identical_with_the_stream_on_or_off`: one seed, three runs (`Off`; a stream with no
    subscriber; a stream whose SUB connects and never reads, `hwm=1`). The three `trials.jsonl` files are
    byte-identical, every other file in the record folder is byte-identical apart from wall-clock stamps (compare
    with those keys removed), and the trial counts are equal.
  - `test_no_trial_waits_on_a_subscriber_that_never_reads`: `hwm=1`, a SUB that never reads, and 10,000 `offer`
    calls on a worker thread joined with a 30 s timeout. The thread has finished, `seq == 10000`, and
    `dropped + sent == 10000`. A blocking send fails the test by timeout and never hangs the suite.
  - `test_a_broken_socket_never_reaches_the_trial_loop`: monkeypatch the socket's `send_multipart` to raise
    `zmq.ZMQError`. A simulated session runs to its trial count, `failed` equals the trial count, and its record
    equals the `Off` run's.
  - `test_the_offer_is_at_the_boundary_and_nowhere_else`, by `ast` over `wl_xcon/`:
    - `.offer(` on a `trial_stream` attribute occurs once, in `Session.run`, in the statement right after the
      assignment from `record.trial(...)`;
    - `trialstream` is imported by no module the frame loop imports (`run.py`, `gaze.py`, `display.py`, `shm.py`,
      `pointer.py`, `simeye.py`).
  - `test_the_stream_opens_one_pub_socket_and_no_other`: by `ast`, the only `.socket(` call in `trialstream.py`
    passes `zmq.PUB`. At run time, a spy on `zmq.Context.socket` records exactly one call, with `zmq.PUB`.
  - `test_seq_rises_on_every_offer_sent_or_dropped`
  - `test_the_envelope_is_pinned`: `frames(...)` on a fixed input equals a committed bytes literal, and changing a
    key's name fails it.
  - `test_last_line_is_the_written_line`: after `trial()`, `last_line + "\n"` equals the file's last line.
  - In `test_no_transport_leak.py`: `trialstream` imports with `zmq` and `msgpack` blocked, and `Off` works.
- [ ] **Step 2: Run them to see them fail.** Run `$PY -m pytest -q tests/test_trial_stream.py`. Expected:
  `N failed`, `No module named wl_xcon.trialstream`. Read `failed`, not `errors`.
- [ ] **Step 3: Implement** `trialstream.py`, `SessionRecord.last_line` and the `Session.run` call, with
  `task=run.task`, `run=self.run_index`, `session=self.spec.session_id` and `demo=self.spec.demo is not None`. Cite
  zmq_socket(3) for PUB's drop-at-high-water-mark behavior and zmq_send(3) for multipart atomicity, each with the
  date read.
- [ ] **Step 4: The measurement tool.** `tools/measure_trial_stream.py --trials N --host-label L` runs a simulated
  pop-out session with the stream on, and times each `offer` with `perf_counter_ns`, with no subscriber and with a
  reading subscriber. It writes `docs/measurements/<host>/<date>-trial-stream.md`: the distribution, the machine,
  Python, pyzmq, libzmq and the command. Run it once on the development machine and commit the result. This is the
  only place a number about the stream's cost may appear.
- [ ] **Step 5: Run the suite.** Run the wl-xcon chain. Expected: `N passed`, and the welfare log has nothing to
  read.
- [ ] **Step 6: Commit** "Publish each trial's record line on a stream of its own, at the boundary".

### Task 3: The flag, off by default, and the REP socket never opened by it (wl-xcon, `trial-stream`)

**Files:**
- Modify `wl_xcon/cli.py`:
  - `wlx run` and `wlx taskd` gain `--trial-stream ENDPOINT` and `--trial-stream-hwm N`. The HWM defaults to 1000,
    "(default, a choice, unmeasured)".
  - The help says what the stream exposes (Call 7): read-only; every trial's line, with subject, outcome and fluid;
    no authentication.
  - The run prints the bound endpoint.
- Modify `wl_xcon/service.py`: `Service.__init__(..., trial_stream=trialstream.Off())`; `_build` passes it to
  `Session`; and `_serve` builds `ZmqTrialStream` inside the `with`.
- Modify `docs/design/architecture.md`:
  - topology: the live-analysis PC, reading the trial stream;
  - "Message contracts": a **Trial stream** entry with Call 2's framing and Call 1's ruling;
  - Components: `trialstream`;
  - "Data outputs": wl.works pulls the live PC's views.
- Modify `wl.yaml`: `publishes`, `trial-stream`, `kind: wire-protocol`, `stability: provisional`, and a `what`.
- Modify `docs/backlog.md`: T1's N1 and N2.
- Create `tests/test_trial_stream_cli.py`.

**Interfaces:** consumes T2. Produces the CLI flags and `Service.trial_stream`.

**Tests (failing first):**
- `test_the_flag_is_off_by_default`: `wlx run` without it opens no PUB beyond `--link`'s, by a spy on
  `zmq.Context.socket`, and its session's `trial_stream` is `Off`.
- `test_the_rep_socket_is_never_opened_by_this_flag`:
  - `wlx run --trial-stream tcp://127.0.0.1:0` without `--link` creates exactly one socket, a `zmq.PUB`;
  - with `--link` on loopback as well, `ZmqLink` is constructed with `allow_remote=False` and its `rep_endpoint`
    reads back `127.0.0.1`;
  - the same for `wlx taskd`.
- `test_a_remote_stream_does_not_unlock_a_remote_link`: `--trial-stream tcp://0.0.0.0:0` with `--link
  tcp://0.0.0.0:...` and no `--link-allow-remote` is refused with `RemoteBindRefused`'s sentence, as today.
- `test_a_stream_on_a_link_endpoint_is_refused`: the same endpoint string as any of `--link`'s is refused before
  anything binds, naming both flags.
- `test_only_tcp_is_taken`: `ipc://`, `inproc://` and garbage are each refused with a sentence.
- `test_taskd_streams_every_session_it_holds`: a service opens two simulated sessions in turn. A SUB sees both
  sessions' lines, with `seq` unbroken across them, one `publisher`, and two `session` values.
- `test_the_started_line_names_the_stream`: stdout names the read-back endpoint.

**Steps:**
1. Write the failing tests, run them, and see `N failed`.
2. Implement.
3. Run the wl-xcon chain, and check the welfare log: "nothing to read". Then run `$PY tools/welfare_diff.py <BASE>
   HEAD` by hand and keep its output for the merge ask.
4. Commit "Add --trial-stream to wlx run and wlx taskd, off by default".
5. Push `trial-stream` and read CI's every job to its close. CI logs truncate at a >64 KiB line, so a shard counts as
   read only when it ends with the gate's closing line.
6. Run the hand sweep, `tools/mutate.py --all wl_xcon/trialstream.py`, and read it line by line.

**STOP S1: the merge.** Ask the PI to merge `trial-stream` into wl-xcon `main`, by name. Give him:
- the welfare diff, with nothing to read;
- the measurement's file;
- Call 7's exposure in one sentence.

### Task 4: The stream and its labels (wl-xonline, `build-1`)

**Files:** create `wl_xonline/labels.py`, `wl_xonline/stream.py`, `wl_xonline/tracker.py`, and
`tests/test_tracker.py`, `tests/test_stream.py`, `tests/test_stream_contract.py`.

**Interfaces (produces):**
- `Label`, `LABEL_KINDS` (see "Labels").
- `Frame(envelope: Envelope, line: bytes, received_s: float)`.
- `Envelope(schema: int, publisher: str, seq: int, session: str, task: str, run: int, demo: bool)`.
- `parse(parts: list[bytes], received_s: float) -> Frame | Label`, where the `Label` is `unreadable` or
  `stream_schema`.
- `Tracker()`:
  - `see(frame: Frame) -> Accepted | None`;
  - `labels(session: str) -> tuple[Label, ...]`;
  - `.lines: int`, `.last_received_s: float | None`, `.current_session: str | None`.
- `Accepted(frame, line: dict)`, where `line` is the JSON-decoded part 1 and the decode failure is labeled.
- `Subscriber(endpoint: str, *, rcvhwm: int, queue: int, clock=time.monotonic)`:
  - `start()`, `close()`;
  - `get(timeout: float) -> Frame | Label | None`;
  - `.fell_behind: int`.

**Tests (failing first):**
- `test_tracker.py`, built by hand from `trialstream.frames` (imported from `xcon_root`):
  - `test_a_late_join_names_the_trials_not_seen` (Review Focus 1): the first line seen has `trial_number` 41. The
    label is `late_join` with `trials == (1, ..., 40)` and the text "joined at trial 41; trials 1-40 not seen".
  - `test_a_seq_gap_is_dropped_and_a_trial_number_gap_is_no_line` (Review Focus 2):
    - `seq` 5→8 gives `dropped`, `count == 2`;
    - `trial_number` 10→12 with `seq` 9→10 gives `no_line`, `trials == (11,)`;
    - both in one stream give both labels and nothing else.
  - `test_a_new_publisher_for_a_known_session_is_a_restart`: no `dropped` label across the change.
  - `test_a_new_session_resets_the_expectation`: no late join when its first `trial_number` is 1.
  - `test_unknown_stream_schema_is_said_with_its_number_and_nothing_read`.
  - `test_unreadable_frames_are_counted_by_why`: one part, three parts, bad JSON envelope, missing envelope key, part
    1 not UTF-8, part 1 not JSON. Each is a `Label` with its reason, and `see` is never called with it.
  - `test_demo_is_labeled`.
- `test_stream.py`:
  - `test_the_subscriber_never_blocks_on_a_full_queue`: `queue=2`, 50 frames published, never drained. `fell_behind
    == 48`, and `get` returns the first two.
  - `test_close_ends_the_thread`: joined within 2 s.
- `test_stream_contract.py` (needs `xcon_root` with `trialstream`; skips until T3 is on wl-xcon `main`, then CI sets
  `WLXO_REQUIRE_XCON=1`): a real `ZmqTrialStream` and a simulated pop-out session of 60 trials, with the SUB connected
  first. Every line arrives, the labels are `rig_scored` only, and each decoded line equals the file's.

**Steps:** failing tests, implement, pass, mutation sweep each module (read the output), then commit "Subscribe to the
rig's trial stream and label what was not seen".

### Task 5: Live blocks, from the declaration, on wl-xeval's code (wl-xonline, `build-1`)

**Starts only when XE1-XE6 are built on wl-xeval at a commit that can be pinned, along with wl-xeval's T2-T4 and T7.**
Then: `pyproject.toml` gains `wl-xeval @ git+https://github.com/westerberg-lab-be/wl-xeval.git@<commit>`, and
`wl.yaml` gains `requires: wl-xeval` with `pinned_at` and a `why`. Before wl-xonline's merge the pin must be on
wl-xeval's `main`.

**Files:** create `wl_xonline/lines.py`, `wl_xonline/live.py`, `wl_xonline/views.py` (the models of "The views"
only; T6 adds their dump, export and `PANE_HINTS`), `tests/test_lines.py`, `tests/test_live.py`, and
`tests/fixtures/declarations/`.

**Interfaces:**
- Consumes:
  - T4's `Accepted` and `Tracker.labels`;
  - wl-xeval's `Table`, `SessionView`, `Identity` (`source="live_stream"`), `Past.empty()`;
  - `declaration.declaration_path`/`load(..., library_keys=None)`;
  - `BLOCKS`, `runner.run_block`, `report.BlockEntry`/`BlockNumbers`.
- Produces:
  - `lines.USED: frozenset[str]`: the line keys read. They are `trial_number`, `run`, `run_in_session`,
    `block_in_session`, `block`, `condition`, `outcome`, `trial_kind`, `stepped`, `fluid_ml`, `shaping`, `params`
    and `stimuli`.
  - `lines.trial_row(line: dict, *, run_number: int) -> dict`: one row of wl-xeval's `TaskSlice.trials` columns.
    `rig_outcome` equals `outcome`. `stepped` maps true/false/null to 1/0/-1. `start_s` and `stop_s` are NaN, because
    the line carries no trial times. The `setting_<name>` columns come from `params` where values vary. XE2's columns
    come from `stimuli`. A missing used key raises `Unreadable(key)`.
  - `lines.session_view(rows_by_run, *, session, subject, task, demo) -> SessionView`: `events` is empty and `eye` is
    `None`.
  - `live.LiveRunner(xtasks_root: Path, *, every_trials: int)`:
    - `add(accepted: Accepted) -> None`;
    - `snapshot() -> tuple[SessionInfo | None, list[TaskView]]`;
    - the declaration is read once per (session, task) and its version kept.
  - `live.Unreadable(Exception)`.

**Tests (failing first):**
- `test_lines.py`:
  - `test_the_live_rows_equal_wl_xevals_rig_record_rows`: on each of wl-xeval's copied fixture sessions (fuzz,
    `popout-standard`, the reference sessions), `trial_row` over `trials.jsonl` equals
    `wl_xeval.preproc.read_rig_session(...).trials` in every column the two share. The shared columns are listed in
    the test, and NaN equals NaN. **This is "identical inputs", asserted.**
  - `test_a_line_missing_a_used_key_is_unreadable_and_named` (Review Focus 5): each key of `USED` removed in turn
    raises `Unreadable` naming it. The runner labels it, and the next line is read.
  - `test_unknown_keys_are_ignored`.
  - `test_target_place_follows_the_array_target`: a pop-out line's `target: 2` gives `target_place == 2`. Its
    direction and eccentricity are that object's, and `set_size == len(objects)`. A fixation-only task gives nulls.
- `test_live.py`:
  - `test_only_online_and_both_blocks_run_live`: a declaration with one block of each `when`. A spy on `run_block`
    sees two names.
  - `test_the_live_numbers_equal_the_offline_numbers_on_the_same_rows`: after the last line of `popout-standard`,
    each live block's `BlockNumbers` equals `runner.run_block` on wl-xeval's `read_rig_session` slice of the same
    folder.
  - `test_numbers_build_up_trial_by_trial`: `outcome_grid`'s `n_trials` after line k equals k for k in 1..30.
  - `test_every_trials_is_honored`: `every_trials=10` and 25 lines give 2 runs.
  - `test_a_failing_block_fails_alone`: a test block raising `ZeroDivisionError` is `failed`, and `outcome_grid`
    ran.
  - `test_a_block_needing_events_is_said_not_run`: `reaction_times` declared `both` is skipped live with "no live
    source carries events", never failed. XE1's check already refuses it as `online`.
  - `test_a_task_without_live_blocks_says_so` (Review Focus 5): `no_declaration`, `declaration_refused` (its lines)
    and `no_live_blocks`, each a label on the task's view, with no blocks run.
  - `test_a_second_task_gets_its_own_blocks` (Review Focus 3).
  - `test_a_resume_continues_the_counts_and_says_the_stream_restarted` (Review Focus 3): lines 1-20 from publisher A
    and 21-40 from B, same session. `n_trials == 40`, with one `restarted` label.
  - `test_every_block_carries_rig_scored`: and `late_join` where it applies, in `inputs`.
  - `test_no_math_here`: `ast` over `wl_xonline/*.py`. No call to `sum`, `statistics`, `numpy`/`np` functions,
    `mean` or `median`, and no arithmetic division, outside `labels.py` counters and `tracker.py` sequence
    arithmetic, which is allow-listed by function name in the test.

**Steps:** failing tests, implement, pass, mutation sweep, then commit "Run each task's live blocks with wl-xeval's
own code".

### Task 6: Serving the views read-only, and `wlxo run`, end to end (wl-xonline, `build-1`)

**Files:** modify `wl_xonline/views.py` (dump, export, `PANE_HINTS`); create `wl_xonline/httpd.py`,
`wl_xonline/cli.py`, `docs/schemas/views.json`,
`docs/fixtures/views/` (pop-out samples), `tools/measure_live.py`, and `tests/test_views.py`, `tests/test_httpd.py`,
`tests/test_cli.py`, `tests/test_end_to_end.py`. Modify `ci.yml`: `wlxo schemas export docs/schemas && git diff
--exit-code docs/schemas`.

**Interfaces:**
- Consumes: T4 and T5.
- Produces:
  - `views.dump(Views) -> bytes` (strict JSON: NaN and inf become `null`);
    `views.export_schema(dir) -> Path`; `PANE_HINTS`;
  - `httpd.serve(views: Callable[[], Views], *, host: str, port: int, token: str, render) -> Server`. Its routes
    are `GET /views` and `GET /views/<task>/<block>/<figure>.png`. Every other path is a JSON 404, and every other
    method a JSON 405.
  - `wlxo run --stream ENDPOINT --xtasks DIR --http HOST:PORT --token-file PATH [--queue N] [--rcvhwm N]
    [--every-trials N]`. The defaults are 10000, 10000 and 1, each "(default, a choice, unmeasured)".
  - `wlxo schemas export DIR`.
  - Exit codes: 0, 2 (usage), 1 (cannot bind or read the token).

**Tests (failing first):**
- `test_views.py`:
  - `test_views_are_strict_json`;
  - `test_the_exported_schema_matches_the_models`;
  - `test_the_sample_views_validate`.
- `test_httpd.py`:
  - `test_no_token_or_a_wrong_one_is_401_and_the_token_is_never_echoed`;
  - `test_only_get_and_head`: POST, PUT, DELETE and PATCH on every route give 405, and nothing in the runner
    changed;
  - `test_a_figure_is_png_and_cached_by_trials_seen`;
  - `test_an_unknown_block_or_figure_is_404`;
  - `test_the_token_is_in_no_log_line` (captured stderr).
- `test_cli.py`:
  - `test_run_refuses_a_missing_token_file_naming_the_path`;
  - `test_every_default_is_labeled_in_help`.
- `test_end_to_end.py` (needs `xcon_root` and `xtasks_root`):
  - `wlxo run` in a subprocess, with a simulated pop-out session in `wlx run --trial-stream`, and the pop-out's test
    declaration (`tests/fixtures/declarations/popout_live.toml`: `outcome_grid` `online`, `behavior_summary`
    `both`).
  - `GET /views` after the session's last trial: `trials_seen` equals the `trials.jsonl` line count minus those
    labeled `late_join`.
  - `outcome_grid`'s cells sum to `trials_seen`, and its labels hold `rig_scored`.
  - A figure fetched passes wl-xeval's `polish_problems`.
  - The rig never sees a connection on its REP: run `wlx run` without `--link`, so it has none, and the runner still
    works.
- `tools/measure_live.py`: times `LiveRunner.add` per line over a simulated session of N trials, on this machine. It
  writes `docs/measurements/<host>/<date>-live-runner.md`. Run it once and commit the result.

**Steps:** failing tests, implement, export the schema, pass, mutation sweep, then commit "Serve the live views
read-only, and run the live PC with wlxo run".

### Task 7: Check 10's runner, and the pop-out's live blocks (wl-xonline, `build-1`; wl-xtasks)

**Files:** create `wl_xonline/gate.py` and `tests/test_gate.py`. Modify `wl_xonline/cli.py` (`wlxo check`). In
wl-xtasks, on a branch from the one holding wl-xeval's T13 declaration, modify `tasks/popout_search/analysis.toml`:
the `when` markers and the `outcome_grid` entry.

**Interfaces:**
- Produces:
  - `gate.GateLine(check: int = 10, passed: bool, reason: str)`;
  - `gate.check_live(task: str, *, xtasks_root: Path, xcon_root: Path, sessions: Sequence[Path]) -> GateLine`,
    where `sessions` are simulated session folders the gate already made;
  - `wlxo check TASK --xtasks DIR --xcon DIR --sessions DIR...`, which prints one line and exits 0 on a pass, 1 on a
    fail.

  **What it does:**
  1. **The declaration.** It loads, and declares at least one `online` or `both` block (the PI: "Yes, at least
     one"). Every live block's `needs` are met live.
  2. **The replay.** Each session's `trials.jsonl` goes through `trialstream.frames` into `Tracker` and `LiveRunner`.
     No block may fail.
  3. **The equality.** Live and offline must agree where the inputs are identical. First `lines.trial_row` equals
     wl-xeval's `read_rig_session` rows on the shared columns. Then each live block's `BlockNumbers` equals wl-xeval's
     `run_block` on the same slice.
  4. **The socket.** One session runs over a real `ZmqTrialStream` on loopback. Labels are allowed, but no block may
     fail.
  5. **Neural.** A task whose declaration marks a neural block `online` fails, with "neural live blocks have no
     source yet (wl-xonline phase 2)". It never passes silently.

  The time bound is the gate plan's. `tools/measure_live.py --gate` times one check, and nothing is said about it
  before then.

**Tests (failing first):**
- `test_the_popout_passes_check_10`.
- `test_a_task_with_no_live_block_fails_with_the_pis_rule`: the reason quotes "at least one live block (the PI,
  2026-12-06)".
- `test_a_live_block_that_raises_fails_the_check_naming_it`.
- `test_disagreeing_rows_fail_the_check_naming_the_column`: monkeypatch `trial_row` to drop a column's value. The
  check names the column.
- `test_disagreeing_numbers_fail_the_check_naming_the_metric`.
- `test_a_neural_live_block_fails_until_phase_2`.
- `test_one_line_per_check`: stdout is exactly one line.

**Steps:**
1. Write the failing tests, implement, run them to pass, and sweep `gate.py`.
2. **STOP S3: the pop-out's live blocks, put to the PI** through the question tool, in plain words, with one concrete
   session as the example (his rule for such questions). Ask about:
   - `outcome_grid`, live during the session: rows are the condition, columns the target's place in the array (by
     place, or by direction), and each cell shows percent correct with its trial count;
   - `behavior_summary` as `both`: its last-50 percent correct, live;
   - whether any other pop-out block should be live.

   Combine this with wl-xeval's T13 STOP if both are due together.
3. Write his answer into `analysis.toml`, each value with a comment giving its reason.
4. Run `wlxe check` on the file, and wl-xcon's `wlx describe --check` to confirm the task's hash did not move.
5. Run `wlxo check popout_search`.
6. Commit in wl-xonline: "Run check 10: the live blocks on a simulated session, equal to wl-xeval where the inputs
   are". Commit in wl-xtasks: "Mark the pop-out's live blocks (the PI's answer of <date>)".

### Task 8: The "Live analysis" pane on the console (wl-xcon, branch `live-pane`)

**Starts after S1 (the rig change merged) and after T6 (sample views exist).**

- [ ] **Step 1: STOP S4: the look, shown to the PI before anything is built.**
  - **The mock-up.** Build `.superpowers/live-pane/mock.html` from the page's own CSS and markup classes, filled
    from `docs/fixtures/views/popout-*.json`. It shows four states: running, joined late, live PC unreachable, and no
    live PC named. Render it at 1024, 1280 and 1440 px in Chromium and WebKit, and run the overrun check on it, since
    the PI dislikes unpolished elements, mock-ups included.
  - **Showing it.** Show it in the browser tab, and ask in the UI:
    - placement: on the Training tab beside the trainer's panel (the spec), or also on Runtime;
    - what a grid cell shows;
    - how labels read;
    - whether figures appear.
  - **After.** Build only his answer, and write it into this task as a dated line.
- [ ] **Step 2: Write the failing tests.**
  - `tests/test_live_pane.py` (pure):
    - `test_parse_reads_the_sample_views`;
    - `test_a_views_schema_this_console_does_not_read_is_said_not_guessed` (Review Focus 4);
    - `test_parse_refuses_malformed_with_LiveRefused_only`: a table of bad payloads. No other exception escapes.
    - `test_every_live_string_is_escaped`: a task named `<script>`, and a label text with quotes;
    - `test_each_label_is_shown_in_words`;
    - `test_a_percent_is_never_shown_without_its_n`;
    - `test_unknown_is_a_word_never_zero`: a cell with `n == 0` reads "—";
    - `test_no_live_flag_no_pane`: the fragment is empty and the section is hidden by `:empty`;
    - `test_wl_xcon_never_imports_wl_xonline`: `ast` over `wl_xcon/`.
  - `tests/test_serve.py`:
    - `test_live_reader_sends_the_token_and_never_logs_it`;
    - `test_an_unreachable_live_pc_is_said_and_the_page_still_serves` (Review Focus 4): the pane says "not
      reachable since HH:MM", and `/`, `/events` and `/health` answer as before;
    - `test_a_slow_live_pc_never_holds_a_page_request` (Review Focus 4): a stub that sleeps past `--live-timeout`.
      Page requests are answered meanwhile, and the reader records a timeout.
    - `test_the_csp_is_unchanged_by_live`.
  - `tests/test_page_browser.py`:
    - `test_the_live_pane_never_cuts_or_overlaps_at_three_widths`, with `_LINE_OVERRUNS`'s method, on the pop-out
      sample with the longest condition names. Also run it under `WLX_BROWSER=webkit`.
    - `test_the_live_pane_updates_without_a_reload`: the stub's views change, and the pane shows the new count after
      the next frame or keepalive.
  - `tests/test_live_contract.py`: with a wl-xonline checkout beside the repository, its `docs/fixtures/views/*.json`
    parse. It skips without one, and fails under `WLX_REQUIRE_XONLINE=1`, which CI sets once wl-xonline `main` holds
    T6.
- [ ] **Step 3: Run them to see them fail.**
- [ ] **Step 4: Implement.**
  - `wl_xcon/liveview.py`:
    - `LIVE_SCHEMA = 1`;
    - `parse(payload: bytes) -> LiveView`, raising `LiveRefused(why)`;
    - frozen dataclasses `LiveView`, `LiveTask`, `LiveBlockView` (`name`, `status`, `reason`, `labels`, `metrics`,
      `grid: Grid | None`) and `Grid` (rows × columns of `(value, n)`, built from `PaneHint`).
  - `serve.LiveReader(url: str, token_file: Path, *, every_s: float, timeout_s: float, clock)`:
    - its own thread, `http.client` with `timeout_s`;
    - `latest() -> LiveState(view: LiveView | None, error: str | None, answered_at: float | None)`.
  - `wlx serve --live URL --live-token-file PATH --live-every S --live-timeout S`. The defaults are 2.0 and 1.0,
    "(default, a choice, unmeasured)".
  - `View.live: LiveState | None = None`, and `Hub.snapshot` passes it.
  - `web._live(view) -> str`, fragment id `"rt-live"`, and the section placed per the PI's answer.
  - The CSS uses existing variables only.
- [ ] **Step 5: Run the wl-xcon chain**, with the browser tests also run once under `WLX_BROWSER=webkit` (log kept).
  The welfare log has nothing to read.
- [ ] **Step 6: Commit** "Show the live PC's analysis in a pane beside the trainer's panel". Sweep
  `wl_xcon/liveview.py` by hand before the merge ask.

### Task 9: The documents, the measurements, the whole-build review, and the merge asks

**Files:**
- wl-xonline: `docs/CHECKPOINT.md`, `docs/backlog.md`, `docs/pitfalls.md` (only for a lesson that would cost the
  next session), `README.md`, `wl.yaml` (`status`).
- wl-xcon (`live-pane`):
  - `docs/design/architecture.md`: the pane, and `wlx serve`'s fourth reader thread;
  - `docs/backlog.md`;
  - `docs/pending-wl-works-amendments.md`: one line pointing to wl-xonline's W1-W4;
  - `docs/CHECKPOINT.md`, rewritten in place.

**Steps:**
1. Run both measurement tools once more on the development machine (and on wh-dws0 if the PI wants it), and commit
   the results.
2. Run the whole-build review: one fresh reviewer over the three diffs, wl-xcon `trial-stream` (if not yet merged),
   wl-xcon `live-pane` and wl-xonline `build-1`, with the spec and this plan. Fix the findings, and re-review the
   fixes.
3. Read CI to every job's close in both repositories, and the hand sweeps line by line.
4. **STOP S5: the merges, each by the PI's name:**
   - wl-xonline `build-1` into `main`, with the wl-xeval pin on wl-xeval's `main`;
   - wl-xcon `live-pane`, with the welfare diff saying there is nothing to read;
   - the wl-xtasks branch of T7, after wl-xeval's T13 branch;
   - wl-orchestrator's lifecycle moved to `active` once the live PC runs a real session. That needs a machine and is
     the PI's to say.

**Commit:** "Close the first wl-xonline build: documents, measurements, checkpoint".

---

## STOP points for the PI

1. **S1 (T3):** merge wl-xcon `trial-stream`. The welfare diff has nothing to read, the cost is measured, and the
   exposure is said in one sentence (Call 7).
2. **S3 (T7):** the pop-out's live blocks and what their cells show, asked in plain words.
3. **S4 (T8, Step 1):** the pane's look, as a polished mock-up in the browser, before it is built.
4. **S5 (T9):** each merge by name.

**Gates, not questions:**
- T5 waits on XE1-XE6 being built in wl-xeval.
- T4's contract test turns required once S1 has merged.
- T8 waits on S1 and T6.
- Phase 2 waits on everything below.

## Phase 2: neural and eye live blocks (out of this plan; gated, do not start)

- **Neural blocks** (for example, a receptive-field map building up trial by trial, or MUA per channel since session
  start) start only when all of these hold:
  1. **A measurement of the recording PCs' headroom** (SpikeGLX's acquisition PC, the Intan host). It is taken with a
     candidate trial-aligned output running, committed under `docs/measurements/`, and read by the PI. No load on a
     recording PC is accepted unmeasured (spec, call 4; the anti-goals).
  2. **N1 is designed and built** with `neurofeatd`/`rhxfeatd` in wl-xcon. Before that output is specified, read
     SpikeGLX's remote-interface documentation and Intan RHX's spike-output and TCP documentation, and cite each with
     its date.
  3. **wl-xeval's neural blocks exist** (its phase 2, N1-N4), so the math is shared, and their `needs` gain a live
     source in XE1's check.
  4. **Check 10's neural part:** simulated neural features from the rig's simulated session, a format and a
     simulator beside wl-xcon's simulated eye, with T7's equality on the units both see.

  Labels carry the source: "MUA, not sorted units"; "SpikeGLX filtered AP"; "Intan spike output".
- **Eye blocks** (microsaccades, pupil, eye-based reaction time) start only when one of these is chosen by the PI
  from a measurement:
  1. a stream of eye samples off the task PC whose cost to the trial loop is measured, and shown to add nothing to a
     frame;
  2. a second client on OpenIris whose effect on the rig's own client is measured.

  The offline reaction time stays wl-preproc's detection (wl-xeval, the PI's "Offline for everything"). A live RT is
  always labeled as the rig's online scoring.

## What the spec asks that cannot be built as written

- **"Shared in shape with wl-xeval's" declaration marking blocks online/offline/both.** wl-xeval's committed plan
  (`ef8be52b`) has no marker. Its `BlockUse` is `extra="forbid"`, so the marker would be refused today. XE1 must
  amend it before T5.
- **"Outcomes and accuracy by array position".** wl-xeval's trials table has no target or array column, and no block
  splits outcomes by group and outcome together (XE2, XE3). On the NWB path the columns also need wl-preproc's
  `stimulus_objects` (its ask P1). The rig-record path, which check 10 uses, has them.
- **"Event times" in the trial stream.** The record line holds no trial or event times; those are in `words.jsonl`.
  Blocks needing `events` (reaction times) cannot run live. They are skipped live with that reason, and XE1's check
  refuses them as `online`.
- **"t vs d at each location"** (the PI's pop-out example). The line records the target's place and the outcome, not
  which object the eye landed on, so live blocks give outcomes by target place but not the distractor chosen (N2).
- **wl.works showing it live.** Only an ask (W1-W4). Nothing is built in wl.works here.
- **The live PC's `runs_on`.** No machine class exists for it, and procurement is the PI's (XO-001).
- **How live the views are.** Unknown until measured. The views state the age of the last line, never a latency.
