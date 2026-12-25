# ADR-0014: The task library: paradigm, task, config and parts, permanent names, and the record's `task`

- Status: Accepted 2026-12-02. Its basis is the PI's approval of the paradigms design on 2026-12-02
  ("Approve it", in the UI), including its three flagged calls (configs never set a bounded or welfare-capped
  setting; the pop-out's version changes once, when it declares its home; a run may start with no config), and
  his answers in its brainstorm (the design's §4 and §9). What the design left to the builder (§6) is stated
  below as the builder's.
- Date: 2026-12-03
- Deciders: PI (the levels, the name rule, the code range, the record's `task` as the declared name, the
  migration's version rule); the paradigms build's builders (the index's exact shapes, `leftOut`, the
  carry-forward of a file that did not load)

## Context

Until this build a lab task was a file under the rig's `--tasks` directory and nothing else: a run's record named
it by the path it was given (`runs.jsonl`'s `task`), every task strobed the task code 0, and nothing held the
lab's knowledge of why a task exists, which tasks belong together, or which starting values a trainer meant by
"the standard version". wl.works could not match a run to a task (its `taskForRun` compared a declared key with a
path, which never matched; the design §5.13.2 item 4), and wl-preproc's `TaskTypeCode` held seven codes (1-7)
that named no task the lab runs (the design §3.2).

The PI asked for a layer above tasks on 2026-11-20 and settled it in the paradigms brainstorm (2026-12-02;
`docs/superpowers/specs/2026-12-02-paradigms-design.md`, §1 and §4): *"paradigm -> task -> config"*, with
**shared parts** beside them, each versioned, any paradigm's task able to use them.

Four things in that design are irreversible once a recording or a published page holds them, so this ADR records
them (CLAUDE.md: "ADRs for irreversible choices", file formats among them):
1. **wl-xtasks' layout and the index format** wl.works reads, published from a public repository;
2. **names**, which a recording, a wl.works page and wl-preproc's NWB file keep for good;
3. **task codes**, strobed into the neural stream, which no later reading can rename;
4. **the record's `task` changing meaning** from a path to a declared name.

Read against the neighbors' sources (CLAUDE.md, "Read the neighbouring repository's source"): wl.works'
`src/features/tasks/words.ts` (`TASK_KEY_RE`, `TASK_KEY_MAX`, `normaliseTaskName`) and its paradigm-pages design
(`docs/superpowers/specs/2026-12-03-paradigm-pages-design.md`, read at its `main` `22232593`, 2026-12-03);
wl-preproc's `wl_preproc/contracts/events.py`, `wl_preproc/events/rigruns.py` and
`docs/schemas/session_listing.json` at its `main` `7051ea2` (2026-12-03, its merge of `feat/paradigms`).

## Decision

**1. The library's layout (wl-xtasks; the design §5.1).**
```
paradigms/<paradigm name>.py           one Paradigm each; its text in declared fields
parts/<part name>.py                   shared code any task imports as parts.<name>
tasks/<file>.py                        one Task each, flat, as the rig's --tasks reads them
tasks/<task name>/<config name>.py     one Config each, in a folder named by the task's declared name
designing.py                           DESIGNING: names with a design document and no file yet
tasks/index.json                       the index, written by `wlx describe`, checked by `wlx describe --check`
```
A paradigm file runs nothing; every piece of importable code is a part. A task imports a part through a
load-scoped `__import__`, each part compiled from its source at every load and never put in `sys.modules` or a
bytecode cache (`library.scoped_import`). Status is derived, never declared: **built** (its file is on `main`),
**designing** (an entry in `designing.py`), **retired** (it was listed and its file is gone).

**2. Versions (the design §5.3).** A task's version stays `declarations.content_hash` of what it declares,
`declarations.FORMAT` 1 unchanged; six identity fields are reset before hashing (`declarations.IDENTITY`:
`name`, `title`, `designed_by`, `design_documents`, `code`, `also_in`), so a name, title, designer, document,
code or also-in moves no version, and **`home` moves it** (the PI's answer 13: a task moved to another paradigm
is a new version). A part's version is the SHA-256 of its file's bytes; a change to a value it declares moves each
importing task's version through that task's content. A config's version hashes `{"format": 1, "task",
"settings"}`, a number written as a float as the run receives it; a paradigm's hashes `{"format": 1, "summary",
"description", "knowledge", "design_considerations"}`. Each is `"sha256:"` and the hex digest.

**3. Permanent names (the design §3.1).** One rule for paradigms, tasks, configs and part stems,
`^[a-z][a-z0-9]*(_[a-z0-9]+)*$`, 2-48 characters (`task.NAME_RULE`, applied with `fullmatch`), compared for
duplicates as wl.works' `normaliseTaskName` compares them (lowercase, `[\s_-]+` removed; `library.normalise`),
paradigm and task names within their level and config names within their task. **A name never changes and is
never reused**: a retired name stays in the index's `retired` for good, and CI refuses it. A declared `name` and
`code` are literals in the declaring call, read by the parser (`library.declared`) at the rig and in CI, never
by running the file.

**4. Task codes (the design §3.2).** A task's own code is 0 (none) or 100-255, allocated in wl-xtasks, the first
(100) to the pop-out search. It is strobed in the run's `RUN_START` and every block's `BLOCK_START`, where 0 was
strobed before. wl-preproc retired its `TaskTypeCode` 1-7 in place on the PI's ruling (answer 5b; its `main`
`7051ea2`), and a calibration block is one whose `BLOCK_START` carries the gaze-calibration task's code, 101
(`gaze_calibration`, allocated 2026-12-23).

**5. The index (`tasks/index.json`, `schema` 1; the design §5.5).** Written by `wlx describe LIBRARY
--references BIB [--allocation PATH] [--against INDEX]` as JSON with sorted keys, a two-space indent, ASCII only
and one final newline, every list sorted by name, no timestamp and no path on the machine that wrote it, so two
writes of one library are the same bytes. Top level: `schema`, `paradigms`, `tasks`, `designing`, `retired` and
`leftOut`. Each field, as built, is listed in `docs/pending-wl-works-amendments.md`'s paradigms section; wl.works
reads it and is to publish its JSON Schema. A new field may be added under `schema` 1; a field's meaning changing
or a field going takes `schema` 2.

**6. The record's `task` is the declared name (the design §3.5, §5.9).** A run's start row writes `task` as the
task's declared name (its file's stem for a task declaring none) and `task_file` as the path given, which every
new start row writes and no older one has, so a reader tells the forms apart by `task_file`'s presence. Beside
them: `task_code`, `paradigm_home`, `paradigm_also_in`, `config`, `config_settings`, `config_changed`, and
`versions`' `config`, `paradigms` and `parts`; the end row gains `config_changed`. Each new field is optional to a
reader. `trial_starts.jsonl`'s `task`, the session's levels and `/health`'s task reading use the declared name.
wl-preproc reads, lists and publishes them since its `main` `7051ea2`.

## Alternatives considered

The PI's forks are the design's §4 table; the engineering forks are its calls (§9).
- **Each task its own frozen copy of shared code.** Lost to **"Shared, versioned"** (answer 1): one copy, a fix
  reaches every task using it, and each such task's version moves with it, which the record shows.
- **A config inside its task's file.** Lost to **"Separate config files"** (answer 2): adding a config would have
  moved the task's version, and configs are reviewed on their own.
- **One paradigm per task.** Lost to one home and also-in others (answer 3, *"Yes, that's it"*); the record names
  both.
- **Codes per config or per paradigm, or keeping 1-7 for their tasks.** Lost to **"Each task"** (answer 4) and
  **"Renumber in place"** (answer 5b), older test recordings accepted as test data.
- **Renaming a name.** Lost to **"Retire yes, rename no"** (answer 12): the title can change, the name never; a
  declared literal also survives a file's rename (2026-11-20), which a file stem would not.
- **Configs as data (JSON or TOML)** (call 5). Lost: a second format; a Python declaration is refused as it is
  built by the rule the wire uses (`link._setting`), and diffs, comments and reviews as a task does.
- **A normal `import` of a part** (call 6). Lost: it caches modules for the service's lifetime and writes
  `__pycache__` into the library, the two things `cli._from_source` exists to avoid.
- **The config through the welfare-listed `Service._start`, or as a fake starting value** (call 7). Lost to
  attaching it in `Service._route` after `_start` returns, so `_start` is unchanged.
- **A record whose `task` stays a path** (call 14). Lost: wl.works' `taskForRun` compares `task` with a declared
  key and never matched a path (the design §5.13.2 item 4); the path is kept as `task_file`, whose presence marks
  the new form, with `task_code` and `config_settings` beside it, so the record says them without the stream or a
  wl-xtasks file.

## Consequences

- **Easier**: a run says which task, config, paradigms, parts and versions it ran and what was changed from the
  config, without any other repository's files; wl.works lists runs under the home they ran under; a fix to a
  shared part reaches every task that uses it with a visible version change.
- **Harder**: a name, once merged, can never be taken back, so a typo is retired, not fixed; the index's shapes
  are a contract with wl.works; the pop-out's version moves once, at its home (the design §5.12).
- **Committed to**: the levels, the rule, the code range and the record's form above. A rig refuses only a
  duplicate name and a start naming a config it cannot read (the PI, 2026-10-11: warnings over refusals);
  wl-xtasks' CI refuses freely.
- **Follow-ups** (`docs/backlog.md`): `wlx run --config` (XC-614); a config that sets a draw's range (XC-615); a
  page for a part (XC-622); the asks of wl.works, wl-preproc and wl-xtasks (`docs/pending-wl-*-amendments.md`,
  their paradigms sections).
