# Rig readings: implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (chosen) to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking. **The PI's process rule of 2026-11-07 governs where it and the skill differ:** "a plan is a design and a list of tests, built once"; a fresh builder per task, **no per-task review**, **one whole-build review at the end**. A builder sees its own task, this plan's header, Global Constraints, Review Focus and Calls, the design, and the Interfaces blocks of earlier tasks.

**Goal:** wl.works can attach a rig's running session to the animal's ELN visit and offer the rig's departure time, from `GET /health` readings read by key (`session`, `subject`, `session_kind`, `task`, `out_since`), with the animal ID (the folder lowercased) leaving the rig and the Nickname shown beside it on the console.

**Architecture:** A new pure module `wl_xcon/animals.py` holds the ID and Nickname rule; `warnlist.py` gains the three warnings, built into each session's setup warnings in `Service._build` and `wlx run`'s list. Telemetry schema 24 carries the departure instant, the Nickname, the idle frame's Nicknames and a stranded demo's flag; `health.py` turns a frame into the five contract readings; `web.py` and `cli.render` show `ziggy (Ziggy Stardust)`.

**Tech Stack:** Python 3.11+, pytest with xdist, Playwright (Chromium on CI, WebKit by hand for Safari), wl-preproc's `HealthResponse` model as the contract test.

**Spec:** `docs/superpowers/specs/2026-11-21-rig-readings-design.md` (approved by the PI 2026-11-21, binding). Section numbers below (§N) are the spec's.

**Where:** worktree `.claude/worktrees/rig-readings`, branch `rig-readings`, cut from `console-build-2026-11-17` at `ec1bafe3` (unmerged; rebased onto `main` after that merges). Ledger, git-ignored: `.superpowers/sdd/2026-11-21-rig-readings/` (`progress.md`, a report per task, the suite logs).

## Global Constraints

From the design, verbatim where quoted:
- The five keys and labels: `session` "Session", `subject` "ID", `session_kind` "Kind", `task` "Task", `out_since` "Out of cage since" (§2). Every other reading, `verdict`, the featured rule and `actions: []` unchanged.
- `session` is "the bare session id, e.g. `2027-01-14_01`", published verbatim. Absent with no frame, on an `Idle` frame, at `closed`, and for a demo. "A demo publishes none of the five keys."
- `out_since`: "the host's local zone at that instant, whole seconds, rounded down"; ISO 8601 with its offset; absent for an instant that is not finite or cannot be converted, "and `/health` still answers".
- Stranded (§3): "If two are out, the one that left first"; "a tie goes to the first in the frame's order"; `session`, `session_kind`, `task` absent then.
- The animal ID: "at most 8 lowercase letters or digits" (`^[a-z0-9]{1,8}$`), "the animal's folder name, lowercased (A to Z only)". **The 8 is a fixed external contract, not a setting**: element-animal's `subject : varchar(8)` (`element_animal/subject.py:168-170` at the fork commit `0d1ae24` wl-preproc pins), wl-preproc's `landing.SUBJECT_MAX_LEN`, wl.works' `RIG_NAME_PATTERN`. Cite it where it is defined. Likewise the Nickname's 64 (`subject_nickname : varchar(64)`, same file and lines).
- "Folders and paths stay as they are": `service._folder_name` and `_NAME` unchanged, and every record row keeps the folder name (§4.1).
- Warnings, never refusals, through `warnlist.Entry`, `accepted_in=SESSION_KINDS`: codes `animal ID`, `animal ID shared`, `nickname not used` (§4). None for a demo or for `REFERENCE`.
- The Nickname: `nickname.txt` in the animal's folder, UTF-8, stripped; "never leaves the rig as a key and is not a `/health` reading"; not used, with a warning, past 64 characters, with a control character, not UTF-8, unreadable, or past 4096 bytes (read no further).
- The console's words: "ID" and "Nickname", "animal ID" in prose; a labeled cell says *Animal*; the Configuration pane *ID* and *Nickname* on two rows; elsewhere `ziggy (Ziggy Stardust)`, or the ID alone.
- "No text overlaps or is cut, at 1024, 1280 and 1440 px wide, with the longest names possible (a 64-character folder and a 64-character Nickname)." No ellipsis on a name.
- Telemetry `SCHEMA = 24`; "a reader of 23 refuses 24 by name, and 24 refuses 23, for every shape".
- No welfare-listed item changes; none is added to the list.

From the controller, for every task:
- US English. UTF-8 declared first in any HTML (the page already does; keep it). No timing claim.
- Never `git stash`; set work aside with a WIP commit. Never push. **Never run `tools/mutate.py` or `tools/mutation_gate.py` locally**: CI's gate sweeps the changed modules on push, and the hand sweep runs before the merge ask.
- Commit only behind a passing full suite in the same chain, run from the worktree (`cd` into it; never `-I`: the venv may import main's `wl_xcon`):
  ```bash
  cd /Users/jakewesterberg/GitHub/wl-xcon/.claude/worktrees/rig-readings && set -o pipefail && \
  PY=/Users/jakewesterberg/GitHub/wl-xcon/.claude/worktrees/engine-a2/.superpowers/venv/bin/python && \
  WLX_REQUIRE_PREPROC=1 WLX_REQUIRE_BROWSER=1 WLX_REQUIRE_XTASKS=1 PYTHONDONTWRITEBYTECODE=1 \
    $PY -m pytest -q -p no:cacheprovider -n auto 2>&1 | tee .superpowers/sdd/2026-11-21-rig-readings/suite-T<N>.log && \
  python3 tools/welfare_diff.py 89f7b94 HEAD | tee .superpowers/sdd/2026-11-21-rig-readings/welfare-T<N>.log | grep -q "nothing to read" && \
  git add <files> && git commit -F <msg>
  ```
  Read the suite's last line (`N passed`, none skipped, none failed), not only the exit code.
- Commit trailers exactly:
  `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`
  `Claude-Session: https://claude.ai/code/session_01EjdwgmafzML1LaZtW4Lob5`
- Repo dates by the lab's day: `TZ=America/New_York date +%F`.
- Hot path: nothing here runs in a trial's frames; the Nickname is read at an open and in the idle housekeeping pass only, never per frame.
- A test that pins a zone sets `TZ` with `monkeypatch.setenv` and calls `time.tzset()`, and calls it again after `monkeypatch.undo()` (as `tests/test_service.py:368-372` does).
- Docs a task touches change in its commit. The backlog's shape is held by `tests/test_backlog.py`; decisions.md by `tests/test_references.py`.

## Review Focus

1. **A Nickname file that is huge, a folder, unreadable or not UTF-8**: the idle frame still lists every animal, an open still opens, and the first run's pre-flight lists `nickname not used` naming why. Task 1's `test_a_bad_nickname_file_never_stops_a_listing_or_an_open`.
2. **Markup in a Nickname** (`<b>&"`): escaped at every place the page names the animal, and printable in `wlx console`. Task 4's `test_markup_in_a_nickname_is_escaped_wherever_it_is_shown`.
3. **A stranded record whose departure is not finite, beside a good one, and two with the same departure**: the good one is published, the tie goes to the first, `/health` answers. Task 3's `test_a_stranded_entry_that_cannot_be_published_is_passed_over`.
4. **A resumed session**: an ID warning accepted before its process stopped is not asked again; a Nickname changed meanwhile is the new one on its frames. Task 1's `test_a_resumed_session_is_not_asked_an_accepted_id_warning_again`.
5. **A schema-23 rig service reaching a schema-24 `wlx serve`** (an upgrade half done): refused by name; `/health` is `degraded` with its `refused` reading, and none of the five keys appears. Task 3's `test_a_refused_older_frame_publishes_no_contract_reading`.

## Calls taken in this plan

1. **The ID warnings are setup warnings** (`SessionSpec.setup_warnings`, built in `Service._build`), asked with the first run's pre-flight, because `Service._open` is welfare-listed (§4).
2. **`Stranded.demo`** is a new field set where a demo is marked (`_demos_marked`, `_demo_folder_split`), rather than `health.py` reading `why == DEMO_UNRESUMED`.
3. **wl.works' `decideAttach` is ported into the test file**, checked first against its own seven cases (`tests/unit/lab-host-attach-decision.test.ts` at `d947a9a3`), then fed our bodies. It is test code: no runtime dependency on wl.works.
4. **`animals.animal_id` lowercases A to Z only** (`str.translate`), so a non-ASCII `wlx run --subject` is never folded by Unicode's rules; the warning then catches it.
5. **A name never takes an ellipsis**: it wraps inside its cell, banner or line.
6. **XC-356's manifest writer does not exist**; its backlog line is amended to name `animals.animal_id` as the subject's source, and `animals.py`'s docstring names XC-356 as the second consumer it waits for.

---

### Task 1: The animal ID, the Nickname and their warnings

**Files:**
- Create: `wl_xcon/animals.py`, `tests/test_animals.py`
- Modify: `wl_xcon/warnlist.py` (three codes, `of_animal`, the module docstring's list), `wl_xcon/taskd.py` (`SessionSpec.nickname`), `wl_xcon/service.py` (`Service._build`, a new `Service._nicknames`), `wl_xcon/cli.py` (`main`'s warnings list and its `SessionSpec`), `tests/test_warnlist.py`, `tests/test_service.py`, `tests/test_cli.py`, `docs/references/decisions.md` (REC-29), `docs/design/architecture.md` (the `taskd` row: the ID and the Nickname, in a sentence), `docs/backlog.md` (XC-356 amended)

**Interfaces:**
- Produces (`wl_xcon/animals.py`, pure but for `read_nickname`):
  - `ID_MAX_LEN = 8`, `ID_RULE = re.compile(r"[a-z0-9]{1,8}")` (used with `fullmatch`), `NICKNAME_MAX_LEN = 64`, `NICKNAME_FILE = "nickname.txt"`, `NICKNAME_READ_BYTES = 4096`; the first and third each with the element-animal citation.
  - `animal_id(folder: str) -> str`
  - `is_id(text: str) -> bool`
  - `@dataclass(frozen=True, slots=True) class Nickname: text: str | None; why: str | None` (`why` set only when a file is there and not used)
  - `read_nickname(folder: Path) -> Nickname` (never raises)
  - `shown(folder: str, nickname: str | None) -> str` (`"ziggy (Ziggy Stardust)"`, or `"ziggy"`)
- Produces (`warnlist.py`): `ANIMAL_ID = "animal ID"`, `ANIMAL_ID_SHARED = "animal ID shared"`, `NICKNAME_NOT_USED = "nickname not used"`; `of_animal(folder: str, others: Iterable[str] | None, nickname: animals.Nickname) -> list[Entry]` (`others`: every animal folder under `--subjects`, or `None` where there is no such folder, `wlx run`).
- Produces: `taskd.SessionSpec.nickname: str | None = None`; `Service._nicknames(animals: tuple[str, ...]) -> tuple[tuple[str, str], ...]` (Task 2 publishes it).

- [ ] **Step 1: failing tests**
  - `tests/test_animals.py`:
    - `test_the_id_is_the_folder_lowercased_a_to_z_only`: `animal_id("Ziggy") == "ziggy"`, `animal_id("AB12") == "ab12"`, `animal_id("Ab_1") == "ab_1"`, `animal_id("ÄB") == "Äb"`.
    - `test_an_id_is_at_most_8_lowercase_letters_or_digits`: `is_id` true for `"a"`, `"ziggy"`, `"abcd1234"`; false for `""`, `"abcd12345"`, `"ab_1"`, `"ab.1"`, `"ab-1"`, `"Ziggy"`, `"zíggy"`.
    - `test_the_limits_are_element_animals`: `ID_MAX_LEN == 8`, `NICKNAME_MAX_LEN == 64`; and, when the pinned element-animal is importable (`WLX_REQUIRE_PREPROC`), its `subject.py` source holds `subject                 : varchar(8)` and `subject_nickname=''     : varchar(64)` (found with `importlib.util.find_spec("element_animal")` and read as text, never imported or activated, so no database is needed; skipped only when not required).
    - `test_a_nickname_is_read_stripped_and_absent_when_empty` (`"  Ziggy Stardust\n"` gives `"Ziggy Stardust"`; no file and an empty file give `Nickname(None, None)`).
    - `test_a_nickname_is_not_used_past_64_characters_or_with_a_control_character` (65 characters; `"Ziggy\nStardust"`; `"Zig\tgy"`: `text is None`, `why` names the cause; exactly 64 is used).
    - `test_a_bad_nickname_file_never_raises` (bytes `b"\xff\xfe"`; a folder named `nickname.txt`; a file with mode `0o000` (skipped when run as root); 1 MB of `a`: each `Nickname(None, why)`, the last read no further than `NICKNAME_READ_BYTES`, checked by wrapping `open` to count bytes read).
    - `test_shown_puts_the_nickname_after_the_id`: `shown("Ziggy", "Ziggy Stardust") == "ziggy (Ziggy Stardust)"`, `shown("Ziggy", None) == "ziggy"`.
  - `tests/test_warnlist.py`:
    - `test_a_folder_too_long_for_an_id_is_warned_of_never_refused`: `of_animal("ZiggyStardust", ["ZiggyStardust"], Nickname(None, None))` is one `Entry`, code `ANIMAL_ID`, `accepted_in == SESSION_KINDS`, detail containing `"ziggystardust"`, `"ZiggyStardust"`, `"subject_unrepresentable"`, `"wl.works"`, `"Nickname"`.
    - `test_a_folder_with_other_characters_is_warned_its_data_lands_but_wl_works_never_finds_it`: `"Ab_1"` gives one `ANIMAL_ID` whose detail contains `"ab_1"`, `"lands"` and `"wl.works"`, and not `"subject_unrepresentable"`.
    - `test_two_folders_with_one_id_are_warned_of`: `of_animal("Ziggy", ["Ziggy", "ziggy", "nala"], ...)` holds one `ANIMAL_ID_SHARED` naming both folders and `"ziggy"`; `of_animal("nala", ...)` holds none; with `others=None`, none.
    - `test_a_good_folder_and_nickname_give_no_warning`: `of_animal("ziggy", ["ziggy"], Nickname("Ziggy Stardust", None)) == []`.
    - `test_a_nickname_not_used_is_warned_of_with_why`: `Nickname(None, "it is 70 characters, past 64")` gives one `NICKNAME_NOT_USED` carrying that why.
    - `test_every_animal_warning_fits_the_note_limit_and_its_code_is_listable`: for a 64-character folder, every entry's `detail` is at most `link.NOTE_LIMIT` and its code holds nothing in `CODE_REFUSES` (`Entry` itself refuses those).
  - `tests/test_service.py` (the path, not the piece; the existing service fixtures):
    - `test_an_open_animal_with_a_bad_id_is_asked_to_accept_it_at_its_first_run`: subjects `ZiggyStardust/` with `bounds.py` (its `subject` the folder's name): the open succeeds, the session's `spec.setup_warnings` holds `ANIMAL_ID`, and the first run's pre-flight item `warnings` lists it until it is accepted, after which the run starts.
    - `test_two_folders_with_one_id_warn_at_either_animals_first_run` (`Ab1/` and `ab1/`).
    - `test_the_nickname_reaches_the_session` (`nickname.txt` holds `"Ziggy Stardust"`: `session.spec.nickname == "Ziggy Stardust"`); and `Service._nicknames(("Ziggy", "nala")) == (("Ziggy", "Ziggy Stardust"),)` when only `Ziggy/` has one.
    - `test_a_demo_and_the_test_monkey_are_never_asked_about_an_id` (a demo open of `REFERENCE`, and a non-demo `REFERENCE` session: no `ANIMAL_ID` in `setup_warnings`).
    - `test_a_bad_nickname_file_never_stops_a_listing_or_an_open` (Review Focus 1: each bad file of `test_a_bad_nickname_file_never_raises` in turn; `Service._animals()` still lists the animal, `_nicknames` leaves it out, the open opens, `NICKNAME_NOT_USED` is in `setup_warnings`).
    - `test_a_resumed_session_is_not_asked_an_accepted_id_warning_again` (Review Focus 4: accept `ANIMAL_ID` at the first run, strand the session as the existing resume tests do, resume it: the next run's pre-flight does not owe it; `nickname.txt` changed before the resume gives the new `spec.nickname`).
  - `tests/test_cli.py`: `test_wlx_run_lists_a_bad_id_with_its_warnings` (`--subject ZiggyStardust` without `--accept-warnings`: refused, the message names `animal ID`; with it, the session runs and `warnings.jsonl` records it) and `test_wlx_run_reads_the_nickname_beside_bounds_named_as_its_subject` (`subjects/Ziggy/bounds.py` with `nickname.txt` beside it: the spec's `nickname`; a `--bounds` in a folder named otherwise: `None`).
- [ ] **Step 2: run them; each fails on its assertion** (read the log: `N failed`, not `N errors`).
- [ ] **Step 3: implement**
  - `animals.py` as the Interfaces say; its module docstring states the two names plainly (§4), why record rows keep the folder name (§4.1), and the consumers: `/health` (Task 3) and XC-356's manifest writer, not yet written.
  - `warnlist.of_animal`: the sentences of §4, one `ANIMAL_ID` per animal (past 8 takes the set-aside sentence; a clause adds other characters when both hold), one `ANIMAL_ID_SHARED` naming every other folder with the same ID, one `NICKNAME_NOT_USED`.
  - `Service._build`: unless `demo` or `animal == REFERENCE`, `setup += warnlist.of_animal(animal, self._animals(), animals.read_nickname(folder))`; the spec's `nickname=` from the same read. `Service._nicknames`: `read_nickname` per animal, the ones with text.
  - `cli.main`: `warnlist.of_animal(args.subject, None, nickname)` into `warnings` beside `setup`, unless `args.subject == REFERENCE`; `nickname` read from `Path(args.bounds).parent` when its name is `args.subject`, else `Nickname(None, None)`. Do not touch the line `_marks.depart(session, departure)` (welfare-listed).
  - `docs/references/decisions.md`: `### REC-29 — An animal has an ID and a Nickname: the ID, at most 8 lowercase letters or digits, is its folder's name lowercased and is what leaves the rig; the Nickname, up to 64 characters, is kept on the rig in nickname.txt and shown beside the ID`, under *Recording and events*, with **Decided:** 2026-11-21, the PI (Q2's answer and "Show both", quoted from §5.1); **Where:** the spec §4, `wl_xcon/animals.py`, `wl_xcon/warnlist.py`; **Basis:** the PI's decision on an external contract, no paper: element-animal's `subject : varchar(8)` and `subject_nickname : varchar(64)` (the fork commit and lines), wl-preproc's `SUBJECT_MAX_LEN` and its `subject_unrepresentable`, wl.works' `RIG_NAME_PATTERN`; **Caveat:** warnings, never refusals (his rule of 2026-10-11); record rows keep the folder name (§4.1).
  - `docs/backlog.md`: XC-356's line gains "its `subject` is the animal ID, `animals.animal_id(<folder>)`, the folder's name lowercased (the PI, 2026-11-21; [the rig readings design §4](superpowers/specs/2026-11-21-rig-readings-design.md#4-the-animal-id-and-the-nickname-q2))".
- [ ] **Step 4: run the tests; they pass.**
- [ ] **Step 5: commit** behind the full chain (Global Constraints). Message: `Give each animal an ID and a Nickname, warned of at its first run`.

### Task 2: Telemetry schema 24

**Files:**
- Modify: `wl_xcon/link.py` (`SCHEMA = 24` and its history paragraph; `Telemetry.left_cage_at`, `Telemetry.nickname`; `Idle.nicknames`; `Stranded.demo`; `Telemetry.of`, `Idle.of`, `encode`, `decode`), `wl_xcon/service.py` (`publish` passes `nicknames=self._nicknames(animals)`; `_demos_marked` and `_demo_folder_split` set `demo=True`), `tests/_frames.py` (defaults for the new fields), `tests/test_link.py`, `tests/test_service.py`, every test that pins `schema 23` in a sentence

**Interfaces:**
- Consumes: Task 1's `SessionSpec.nickname`, `Service._nicknames`.
- Produces:
  - `Telemetry.left_cage_at: float | None` (= `session.welfare.left_cage_wall_at`), `Telemetry.nickname: str | None` (= `session.spec.nickname`); both defaulted to `None` in the dataclass only if the field order requires it, filled by `Telemetry.of` always.
  - `Idle.nicknames: tuple = ()`, pairs `(folder, Nickname)`; `Idle.of(..., nicknames=())`.
  - `Stranded.demo: bool = False`.
  - Wire keys `left_cage_at`, `nickname`, `nicknames` (a list of two-item lists), and `demo` in each stranded map.

- [ ] **Step 1: failing tests** (`tests/test_link.py` unless named):
  - `test_schema_24_carries_the_departure_and_the_nickname_across_the_wire`: a frame with `left_cage_at=1799913720.5`, `nickname="Ziggy Stardust"`, and an idle frame with `nicknames=(("Ziggy", "Ziggy Stardust"),)` and a stranded entry with `demo=True`: `decode(encode(x)) == x`; and with each `None` or empty, the same.
  - `test_a_schema_23_frame_is_refused_by_a_schema_24_reader`: for a `Telemetry`, an `Idle` and a `Drawn` encoded with `schema=23`, `SchemaMismatch` matching `"carried schema 23 and this console reads schema 24"`.
  - `test_the_frames_departure_is_the_welfare_records_own`: a `Session` (a rig deployment) after its departure: `Telemetry.of(...).left_cage_at == session.welfare.left_cage_wall_at`; after an amended departure (the path `marks.page_departure(..., amend_to=...)` takes), the amended instant; a cage-side session's frame: `None`; after the return: still the departure (`health` decides absence by `returned_at`).
  - `test_the_frames_nickname_is_the_sessions` (`spec.nickname` in, `Telemetry.nickname` out; `None` when none).
  - `tests/test_service.py::test_the_idle_frame_carries_the_offered_animals_nicknames` (through `Service.publish` and the link the existing tests read frames from).
  - `tests/test_service.py::test_a_stranded_demo_is_marked_a_demo_wherever_it_was_found` (a demo stranded under a demo service's `--root`, and one in a rig service's `--demo-root`: `demo is True` on the published idle frame; a real session astray in `--demo-root` and a real one under `--root`: `False`).
- [ ] **Step 2: run them; each fails on its assertion.**
- [ ] **Step 3: implement.** `decode` holds each new key to its type as its neighbors are (a float or null; a string or null; a list of `[str, str]`; a bool), refusing a frame that breaks one as it refuses others. The history paragraph says what 24 adds and for what (this design), in the style of 23's.
- [ ] **Step 4: run the tests; they pass.** Then the whole suite: sentences that name schema 23 move to 24.
- [ ] **Step 5: commit** behind the full chain. Message: `Carry the departure instant and the Nickname on the frames: telemetry schema 24`.

### Task 3: The readings on `/health`, and the rig's appendix

**Files:**
- Create: `docs/ops/lab-host-protocol-rig.md`
- Modify: `wl_xcon/health.py` (`readings`, a new `iso_local`, a new `_stranded_first`, the module docstring), `tests/test_health.py` (new tests; rewrite `test_the_readings_come_in_the_specs_order`, `test_the_readings_say_what_a_person_needs_to_know`, `test_with_no_session_it_says_so`, `test_with_no_frame_the_session_reading_names_the_endpoint_it_reads`, `test_with_a_refusal_and_no_frame_it_never_says_nothing_arrived`, `test_markup_in_a_value_is_spelled_out_as_wl_preproc_does`, `test_readings_survive_a_non_finite_reward_instant_and_frame_age`, `test_the_readings_say_no_session_is_open_and_which_animal_is_stranded` to the new values), `tests/test_serve.py` (`test_health_over_http_is_wl_preprocs_health_response` still passes; `test_the_wl_works_sees_pane_shows_the_readings_health_sends_streams_included` shows the new rows), `docs/superpowers/specs/2026-09-26-P4d2b-browser-console-design.md` §3 (lines 98-110), `docs/design/architecture.md` (the `labhost` row), `docs/pending-wl-works-amendments.md` (the reply), `docs/backlog.md` (closes XC-435; XC-434; XC-392)

**Interfaces:**
- Consumes: Task 1's `animals.animal_id`; Task 2's `Telemetry.left_cage_at`, `Stranded.demo`.
- Produces: `health.iso_local(instant: float, zone: datetime.tzinfo | None = None) -> str | None` (`None` for an instant it cannot give); `health._stranded_first(frame: Idle) -> Stranded | None`; the readings of §2 and §3.

- [ ] **Step 1: failing tests** (`tests/test_health.py`; `_keys(body)` maps key to value):
  - `test_session_is_the_bare_id_and_subject_kind_and_task_are_readings_of_their_own`: `frame(session_id="2027-01-14_01", subject="Ziggy", session_kind="piloting", task="tasks/popout_search.py")` gives `session == "2027-01-14_01"`, `subject == "ziggy"`, `session_kind == "piloting"`, `task == "tasks/popout_search.py"`; with `task=None`, `task == "no run yet"`; labels `Session`, `ID`, `Kind`, `Task`.
  - `test_no_frame_an_idle_frame_and_a_closed_session_publish_no_session`: for `None`, `idle()`, and `frame(phase="closed")`, none of `session`, `subject`, `session_kind`, `task` is a key; with `None`, `state` holds the endpoint sentence (and, with `rejected`, the "in a format this console cannot read" sentence).
  - `test_a_demo_publishes_none_of_the_five_keys`: `frame(demo=True, left_cage_at=…)` and `idle(demo=True, stranded=(…,))`.
  - `test_out_since_is_the_departure_in_iso_8601_with_its_offset`: `iso_local(1799913720.0, ZoneInfo("Europe/Brussels")) == "2027-01-14T09:02:00+01:00"`; `1799913720.9` gives the same (rounded down); and `datetime.fromisoformat(v).timestamp() == math.floor(t)` for each case below.
  - `test_out_since_on_the_days_the_clocks_change`: Brussels, `1806193800.0` gives `"2027-03-28T01:30:00+01:00"` and `1806197400.0` gives `"2027-03-28T03:30:00+02:00"`; `1824942600.0` gives `"2027-10-31T02:30:00+02:00"` and `1824946200.0` gives `"2027-10-31T02:30:00+01:00"` (one wall time, two offsets).
  - `test_out_since_uses_the_hosts_zone`: `TZ=Europe/Brussels` pinned (Global Constraints), `readings(frame(left_cage_at=1799913720.0, returned_at=None), ...)` gives `out_since == "2027-01-14T09:02:00+01:00"`.
  - `test_out_since_absent_after_the_return_cage_side_and_before_a_departure`: `returned_at` set; `left_cage_at=None` (cage-side, as Task 2 shows a cage-side frame carries); each with no `out_since` key.
  - `test_out_since_never_raises_on_a_bad_instant`: for `nan`, `inf`, `-inf`, `1e20`: no `out_since` key, and `response(...)` returns a body `HealthResponse` accepts (the contract model, as `test_the_body_is_wl_preprocs_health_response` uses it).
  - `test_a_stranded_animal_is_published_by_its_id_and_departure_and_nothing_attaches`: `idle(stranded=(Stranded("2027-01-14_01", "Ziggy", 1799913720.0),))` gives `subject == "ziggy"` and `out_since` (zone pinned), no `session`; the verdict and the featured `stranded` reading as today.
  - `test_of_two_stranded_animals_the_first_to_leave_is_published`: `Nala` left at `1799913000.0`, `Ziggy` at `1799913720.0`, in either order in the frame: `subject == "nala"`.
  - `test_a_stranded_entry_that_cannot_be_published_is_passed_over` (Review Focus 3): an unreadable record (`left_at=None`), one with `left_at=nan`, a `demo_folder` one and a `demo=True` one, beside `Ziggy`'s good one: `subject == "ziggy"`; with only the unpublishable ones, no `subject`; two at the same instant: the first in frame order.
  - `test_a_stranded_animal_after_a_restart_reaches_health_through_the_service`: the path: a `--root` holding a session whose `welfare_notes.jsonl` has a departure and no return (as `tests/test_service.py`'s stranded tests write one), a `Service` started over it, its published idle frame decoded from the wire, then `health.response`: `subject` is the folder lowercased and `out_since` is the departure row's instant, formatted.
  - `test_wl_works_attach_reads_our_body` (Call 3): `_decide_attach`, a port of `decideAttach` at `d947a9a3`:
    ```python
    _SESSION_NAME = re.compile(r"\d{4}-\d{2}-\d{2}_\d{2}")

    def _decide_attach(readings, kinds_known=("training", "piloting", "recording")):
        def get(key):
            value = next((r["value"].strip() for r in readings if r["key"] == key), None)
            return None if value in (None, "") else value
        name = get("session")
        if name is None:
            return {"act": "none"}
        if not _SESSION_NAME.fullmatch(name):
            return {"act": "say", "outcome": "malformed", "raw": name}
        subject = get("subject")
        if subject is None:
            return {"act": "say", "outcome": "no-subject", "name": name}
        raw_kind = get("session_kind")
        kind = raw_kind if raw_kind in kinds_known else None
        return {"act": "attach", "name": name, "subject": subject, "kind": kind, "rawKind": raw_kind}
    ```
    First its seven cases from `tests/unit/lab-host-attach-decision.test.ts:10-36` (no session reading; today's line `"2026-11-20_01 · Ziggy · fixation"` malformed; a name and no subject; name, `nala`, `piloting` attach; an unknown kind `pilot`; no kind; surrounding spaces trimmed), each its expected dict; then our bodies: a running `frame(subject="Ziggy", session_kind="recording")` gives `{"act": "attach", "name": "2027-01-14_01", "subject": "ziggy", "kind": "recording", "rawKind": "recording"}`; `None`, `idle()`, an idle frame with a stranded animal, `frame(phase="closed")` and `frame(demo=True)` each give `{"act": "none"}`.
  - `test_a_refused_older_frame_publishes_no_contract_reading` (Review Focus 5): `rejected` set by a schema-23 frame's `SchemaMismatch` sentence, with no frame and with a held schema-24 idle frame: verdict `degraded`, a `refused` reading, none of the five keys.
- [ ] **Step 2: run them; each fails on its assertion.**
- [ ] **Step 3: implement.** Order of the readings: `session`, `subject`, `session_kind`, `task`, `state`, `refused`, `out_of_cage`, `out_since`, then today's order; on an idle frame `state`, `refused`, `stranded`, `subject`, `out_since`, `last_frame`. Every value through `plain_text`, as now. `iso_local` per §2 (catch `OverflowError`, `OSError`, `ValueError`; refuse non-finite first). `_featured` and `verdict` unchanged.
- [ ] **Step 4: the docs.**
  - `docs/ops/lab-host-protocol-rig.md` per §7: titled as wl.works' Appendix B, the five readings in a table with presence and absence rules, the stranded case, the ID and the Nickname in plain words (the ID leaves the rig, at most 8 lowercase letters or digits, the folder lowercased, element-animal's `subject` and wl.works' `rigName`; the Nickname stays on the rig, shown beside the ID, never sent), display readings are no contract, `actions` empty and no jobs, the verdict table by reference to the P4d-2b spec §3, `GET /sessions?since=` asked and not served (XC-394). A header line: "wl.works copies this file byte for byte at a named wl-xcon commit."
  - P4d-2b spec §3: the readings sentence rewritten to the five keys and the m4 sentence now in `state`, marked "amended 2026-11-21 (the rig readings design; the PI's 2026-11-20 ruling at wl.works)".
  - `architecture.md`'s `labhost` row: the five keys by name, read by key, and the appendix's path.
  - `pending-wl-works-amendments.md`: a dated section, "Our reply (2026-11-21)": the keys as proposed, `session_kind` accepted, `task` its own key, `subject` the animal ID and the Nickname never sent, the appendix's path and the commit to copy at (the merge's).
  - `docs/backlog.md`: remove XC-435 ("closes XC-435" in the message); XC-434 becomes the kiosk's appendix alone: its `state` reading and verdict (XC-436), its sessions as a listing (XC-395), and whether it publishes `session`, `subject` and `session_kind` as the rig's appendix (`docs/ops/lab-host-protocol-rig.md`) does, wl.works reading `session_kind` by key since 2026-11-20; waits on the kiosk (S13, XC-107). XC-392: replace "but `Session.resume` writes no row and its process's anchored clock starts afresh" with "and `Session.resume` writes a `session resumed` row there (`taskd.py`, `Session.resume`), but its process's anchored clock starts afresh, so that row is not the resumed process's open on its own anchored clock"; the rest of the line, its ask and its "waits on", unchanged.
- [ ] **Step 5: run the tests; they pass.**
- [ ] **Step 6: commit** behind the full chain. Message: `Publish the session, the animal ID, the kind, the task and the departure on /health by key`, its body ending "Closes XC-435."

### Task 4: The Nickname on the console

**Files:**
- Modify: `wl_xcon/web.py` (`_head`, the Configuration pane's rows, `_idle_banners`, `_stranded_demo`, `_idle_setup`, `_closed_actions`, the `dn-subject` options, and any other place a frame's animal is named: `grep -n "subject\|animals" wl_xcon/web.py`), the page's CSS for those places (wrapping, Call 5), `wl_xcon/cli.py` (`render` and `_render_idle`: the stranded line and the animals line), `tests/test_web.py`, `tests/test_page_browser.py`, `tests/test_cli.py`

**Interfaces:**
- Consumes: Task 1's `animals.shown`, `animals.animal_id`; Task 2's `Telemetry.nickname`, `Idle.nicknames`.
- Produces: `web._animal(folder: str, frame: Telemetry | Idle) -> str` (escaped; the Nickname from `frame.nickname` or `dict(frame.nicknames)`); the dialog's options keep the folder as `value` and show `animals.shown(...)` as text.

- [ ] **Step 1: failing tests**
  - `tests/test_web.py`:
    - `test_the_animal_is_named_by_its_id_and_nickname_wherever_the_page_names_it`: a running frame `subject="Ziggy", nickname="Ziggy Stardust"`: the head's *Animal* cell reads `ziggy (Ziggy Stardust)`; the Configuration pane has rows *ID* `ziggy` and *Nickname* `Ziggy Stardust`; a closed frame's pill names `ziggy (Ziggy Stardust)`; an idle frame with `animals=("Ziggy", "nala")`, `nicknames=(("Ziggy", "Ziggy Stardust"),)`, a stranded `Ziggy`: the banner, the Setup tab's animals and the dialog's options read `ziggy (Ziggy Stardust)` and `nala`, each option's `value` the folder (`Ziggy`, `nala`).
    - `test_with_no_nickname_the_page_names_the_id_alone` (and the Configuration pane's *Nickname* row says none, in the page's `nm` style).
    - `test_markup_in_a_nickname_is_escaped_wherever_it_is_shown` (Review Focus 2: `nickname='<b>&"'` appears only escaped at each place above; no `<b>` element is produced).
  - `tests/test_page_browser.py` (through the wire, `rig.hub.offer(decode(encode(...)))`, run with `WLX_BROWSER=webkit` too, for Safari):
    - `test_the_longest_names_are_never_cut_or_overlapping`: a 64-character folder of letters and a 64-character Nickname with spaces, on a running frame (the head and the Configuration pane), a closed summary, and an idle frame (a stranded banner for that animal, the Setup tab, the *New session* dialog open): at each of `WIDTHS` and `LAPTOP_H`, for each place, no descendant's right edge passes its container's, no element's `scrollWidth` exceeds its `clientWidth` by more than 1 px, no element showing the name has `text-overflow: ellipsis`, the head's cells do not overlap one another (`getBoundingClientRect` pairwise), and the dialog's select stays inside the dialog. The check is one JS function in the style of `_OVERRUNS`, taking the container selectors.
  - `tests/test_cli.py`: `test_wlx_console_names_the_animal_by_its_id_and_nickname` (`render(idle(...))` with a stranded `Ziggy` and `nicknames`: the stranded line and the animals line read `ziggy (Ziggy Stardust)`; markup through `_printable` as now).
- [ ] **Step 2: run them; each fails on its assertion.**
- [ ] **Step 3: implement.** Labels per Global Constraints. A name wraps (`overflow-wrap: anywhere` where it sits in a fixed cell), never an ellipsis.
- [ ] **Step 4: run the tests; they pass**, in Chromium and once by hand with `WLX_BROWSER=webkit` (the file's tests by name, its output in the task's report).
- [ ] **Step 5: commit** behind the full chain. Message: `Show each animal as its ID and Nickname on the console`.

---

## After the last task (the controller)

- One whole-build review (fresh reviewer, the spec and this plan, the branch's diff from `ec1bafe3`), its fix wave, `docs/CHECKPOINT.md` rewritten in place.
- The merge ask, in the UI, after a clean CI and the hand sweep: numbered items, the first **`out_since`** (§8: what it reports, the zone, rounding down, a stranded animal's, absent for a demo); then the `REFERENCE` exemption from the ID warnings in one line (§4); merge on his yes by name.
