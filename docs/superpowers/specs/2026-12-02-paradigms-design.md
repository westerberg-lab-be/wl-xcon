# Paradigms above tasks: paradigm, task and config across wl-xtasks, wl-xcon, wl.works and wl-preproc

- **Status:** built, 2026-12-03 to 2026-12-05 (wl-xcon `paradigms`, its plan's Tasks 0-14; wl-xtasks `paradigms`
  `a6ef27c`), awaiting its whole-build review and the PI; approved by the PI, 2026-12-02.
- **Date:** 2026-12-02.
- **Read at:** wl-xcon `main` `13822ba5` (this branch, `paradigms`, cut from it); wl-xtasks `main` `3de82c2` and its
  `drawings-revision` branch (`bd15a5b`), which changes the pop-out and merges first; wl.works `main` `0d5467f0`;
  wl-preproc `main` `c6a59e5`. **Every wl-xcon `file:line` re-pointed** (Task 0, 2026-12-03) to `paradigms` at
  `860bd498`, which merges `main` `b71281be`, `drawings` `73372a67` and `lab-time` `e656e371` (the PI chose to start
  before the two reach `main`); the pop-out's (§5.12) to wl-xtasks `drawings-revision` `bd15a5b`. wl.works' and
  wl-preproc's stay at the heads above.
- **Inputs:** his answers in order (`.superpowers/brainstorm/paradigms-answers-2026-12-02.md`, main checkout,
  git-ignored), the homework brief beside it (`paradigms-prep-2026-12-02.md`), his rulings of 2026-11-20 as wl.works'
  task-pages spec records them (wl.works `docs/superpowers/specs/2026-11-20-task-pages-design.md` §0, answers 9-16),
  and wl-preproc's and wl.works' answers of 2026-12-02 relayed in the answers file.
- **Where it sits:** S1 (the task model) and S10 (data and lab integration) of the spec map
  (`2026-08-31-spec-map.md`); fourth in the CHECKPOINT's order of work. It gates wl.works' stage 18d (task pages).

Where this document makes a choice the PI did not, it says **Call:**. Every call is listed again in §9.

---

## 1. Intent

A task today stands alone: a file in wl-xtasks' `tasks/`, named by its file stem (`wl_xcon/levels.py:58-61`), recorded
by the path it was given (`wl_xcon/taskd.py:8815`, `RunSpec(task=str(task))` at `wl_xcon/service.py:2043`), with no
name, code, author or paradigm of its own (`wl_xcon/task.py:3499-3541`). The PI wants a layer above it.

What a paradigm is for, in his words of 2026-11-20 (wl.works' task-pages spec §0, answer 9): all three of *"Group pages
and data"*, *"Tasks build on it"* and *"Recorded in every session"*, and *"it can house paradigm-specific functions and
knowledge and design considerations."* Below the task he added a third layer the same day: a **config** is a named setup
of one task. It adds no feature, it records which config a run started from and what changed, and it carries its own
status.

How the layers share, in his scenario of 2026-12-02 (answer 3): Search, then the pop-out, and a config with the pop-out
stimulus in one eye and the distractors in the other. *"That makes it a binocular vision task also ... Do the tools for
binocular vision now have to also live in search ...? Or is there a structure where paradigm tools can be shared. So
long as they don't interfere."* He accepted the answer, *"Yes, that's it"*: one library of **shared parts** any
paradigm's task can use, each part versioned; a paradigm file holding only what is specific to it and its knowledge;
each task with **one home** paradigm, **also in** others where it belongs; and the record naming both.

So the chain this design builds is **paradigm -> task -> config**, with **parts** beside them:

```
paradigms/search_and_attention.py     what the paradigm is, and its knowledge (no code a task runs)
parts/fixation.py, parts/ring.py ...  shared parts; a task imports them; each part versioned
tasks/popout_search.py                one Task; home search_and_attention; code 100
tasks/popout_search/standard.py       one Config of that task: a named set of starting values
```

## 2. Goals, non-goals, anti-goals

**Goals.**
1. Every lab task, paradigm and config has a **permanent name** under one rule, a **title** beside it, and who designed
   it; a task and a paradigm name their design documents.
2. A task names its **home** paradigm and the paradigms it is **also in**; wl.works lists a paradigm's tasks under both.
3. A fix to a shared part reaches every task that uses it, and **each such task's version moves with it**.
4. A config is its own small file, versioned on its own, picked on the rig console beside the plan at a run's start.
5. Every run's record names its task by declared name, its home and also-in paradigms, its config, the task's,
   config's, parts' and paradigms' versions, and every setting that differed from the config at the start and at the
   end.
6. Every task strobes **its own code**, 100-255, at its run's start and each block's start.
7. `wlx describe` writes `tasks/index.json` in the shape wl.works reads, and wl-xtasks' CI keeps it current and checks
   the names, the paradigms named and the configs.

**Non-goals.**
- Writing any new task, paradigm knowledge or config beyond the pop-out's migration (§5.12). Real tasks are written with
  the PI's serious input, one at a time.
- A config that changes structure: eye assignment of target and distractors is *"a new feature (new task or a pop-out
  feature a config then switches on), not a config today"* (answer 3).
- Codes for configs or paradigms; *"config, paradigm and versions go in the run record, not in codes"* (answer 4).
- Status as a typed field; *"ideas live only in the PI's planner"* (answer 9).
- `wlx run --config` and draw ranges in a config (§6).
- wl.works' pages themselves: its 18d designs them from this contract.

**Anti-goals: it fails even if it works when**
- **the pop-out's science changes**, or its version moves for any reason but the one §5.12 names;
- **a shared part changes a task's behavior without changing that task's version**;
- **a name is reused**, for another task, paradigm or config, or after retirement: records point at it;
- **a run's record names a config it did not start from**, or misses a setting that differed from it;
- **a welfare-listed function changes** (§3.4);
- **a number a task runs with is fixed in a part, paradigm or config** instead of being a console setting.

## 3. Constraints

### 3.1 Permanent names, one rule
Paradigm, task and config names follow one rule (answer 11, *"Yes, same rule"*): **`^[a-z][a-z0-9]*(_[a-z0-9]+)*$`,
2-48 characters**, lowercase words joined by `_`; pages show a plain title beside it. It is the rule wl.works already
enforces for a task key (`src/features/tasks/words.ts:14-17`), where it is marked as wl-xcon's proposal; it is now the
PI's ruling. A name is declared in its file, as a string literal, and **a file rename keeps it** (2026-11-20).

**A name never changes** (answer 12, *"Retire yes, rename no"*: the name never changes, the title can). **Duplicates are
refused** (2026-11-20, *"the rig refuses a duplicate"*): within a level, a name equal to another live, designing or
retired one, compared as wl.works compares them (`normaliseTaskName`, `words.ts:21`: case, whitespace, `_` and `-`
ignored), so `popout_search` and `popoutsearch` cannot both exist. **Call:** task names are unique among tasks,
paradigm names among paradigms, and config names **within their task** (every task may have a `standard`); a config is
identified by its task and its name together, which the record always carries.

**Part names** follow the same rule, applied by CI to each part's file stem (**call:** a part has no page and no declared
name; its file stem is its name).

### 3.2 Codes 100-255, against wl-preproc's frozen codec
One code per task (answer 4, *"Each task"*), 100-255 (2026-11-20). Checked against wl-preproc's
`wl_preproc/contracts/events.py`:
- A task code is a **payload word**, not a strobed marker: it rides inside `RUN_START` (`0x8006`) and `BLOCK_START`
  (`0x8002`) as their second word (`PAYLOAD_WORD_COUNTS`, `events.py:165-172`), in the `TaskTypeCode` namespace, *"a
  separate 1-255 namespace carried inside a BLOCK_START payload"* (`events.py:9-11`). The module assigns *"TaskTypeCode
  100+, lab-defined task identities"* to wl-xtasks (`events.py:24`).
- So 100-255 meets no allocated value: `Marker` holds 1-38 (`events.py:67-83`) in the strobed-word space; `TaskEvent`
  holds 256-259 (`events.py:209-212`); 4096-32767 is unallocated in the codec and wl-xtasks' to allocate
  (`events.py:6, 25`; wl-xcon's provisional event codes 4096-4145 live in `tasks/allocation.py`). `TaskTypeCode` itself
  holds 1-7 (`events.py:107-113`), which the PI rules are renumbered in place (answer 5b; §5.13.1).
- wl.works refuses a code outside 100-255 and makes a code write-once (its task-pages spec §3).
- **wl-xcon has never strobed a code but 0.** `UNALLOCATED_TASK_CODE` (`wl_xcon/encode.py:43`) is the only value ever
  passed to `words_for_run` and `words_for_block` (`taskd.py:8718, 9311`; `git log -S` over `taskd.py` finds no other
  argument in either call's history). That answers wl.works' ask to confirm no shipped task ran under a low code.

### 3.3 Every setting a console setting
The PI, 2026-11-07: *"everything should be adjustable in the console"*. Here that means:
- A part exports **settings (`Param`s) and declarations built from them**, never a fixed number a trial runs with,
  unless the number's reason is written beside it, as in a task (wl-xtasks' `CLAUDE.md`, "Where things go").
- A **paradigm file runs nothing**: it holds its declaration and its knowledge (§5.1).
- A **config sets starting values only**, each one the trainer may change before and during the run. It adds no
  setting and locks none.

### 3.4 No welfare-listed code changes
**Since 2026-12-23** `Service._route` is welfare-listed too (it was not when this was written), so the config is
attached in `Service._start_from_config`, called from the unlisted `Service._routed`, which then calls `_route`
unchanged; read `_routed` for `_route` here and in §5.8.
Nothing in `tests/welfare_manifest.json` changes; `tools/welfare_diff.py` reads `SAME` for every item at the merge.
The welfare-listed code this design passes near, and how it stays untouched:
- **`service.Service._start`** (`service.py:1988-2052`) builds the run's `RunSpec` from the task path and the values
  sent. It stays byte-identical: the config is checked before it is called and attached to the `RunSpec` it built after
  it returns, in `Service._route` (`service.py:923`, the `StartRun` branch at `:951-952`), which is not listed (§5.8).
- **`service._folder_name`** (`service.py:328-334`) gates task file names arriving over the wire (`_task`,
  `service.py:1808-1828`). Unchanged: a task is still sent by its file name. Config names are held to §3.1's rule by
  new code before any path is built.
- **`taskd.Session.set`** and **`taskd.Session._schedule`** hold the values a run starts and changes with. Unchanged: a
  config's values reach the run as ordinary starting values in `StartRun.values`.
- **`link._setting`** (`link.py:3946`) decides what one value may be (a finite number or a word), called by `_values`
  (`link.py:4104-4121`). Unchanged; a config's values must be ones it accepts (§5.6).
- **`cli._load_bounds`** shares `cli._from_source` (`cli.py:82-97`). `_from_source` is **not changed**; parts are
  loaded by new code that calls it (§5.4).
- **Bounded settings** (`declarations.BOUNDED`, `declarations.py:102`): **call:** a config may not set one. Reward size
  stays the trainer's and the animal's bounds'; reward size by condition is already queued as a welfare-reviewed
  feature (the PI, 2026-11-06), and configs do not open a second way in.

### 3.5 Record versioning
`runs.jsonl` and `config.json` carry no format version (the brief §5). This design adds **optional fields** to a run's
start and end rows and changes the **meaning of one**, `task`, from a path to the declared name (§5.9). A reader tells a
new row from an old one by **`task_file`, which every new start row writes and no old one has**. The change is told to
wl-preproc in `docs/pending-wl-preproc-amendments.md` and accepted by it **before** wl-xcon's build merges, as XC-543's
fields were. `link.SCHEMA` (26 after Task 0 merged main, `drawings` and `lab-time`; `link.py:332`) takes the next
free number at the merge (`StartRun.config`, `Preflight.configs`, the offered tasks' titles).

### 3.6 Warnings over refusals, except duplicate names
The PI, 2026-10-11: warn with an explanation, refuse rarely. This design refuses at the rig only:
1. **a duplicate name** (ruled, 2026-11-20);
2. **a start naming a config the rig cannot read or that belongs to another task**, which would put a false config in
   the record (**call**; the console offers only configs the rig listed, so it happens only when files change between
   the pick and the start, and one click picks again).

Everything else is a warning or nothing: a task with no declared name runs, recorded by its file stem; a home
paradigm whose file the rig cannot read is a warning; two task files declaring one code is a warning. wl-xtasks' CI
refuses freely: it guards the library, not the experimenter's control.

## 4. Approaches considered, and what he picked

| Fork | Offered | His pick, in his words |
|---|---|---|
| Shared parts | one shared copy, or each task its own frozen copy | **"Shared, versioned"** (answer 1): one copy; a fix reaches every task using it; each task's version changes with it, and the record shows which ran |
| Where a config lives | inside the task file, or its own file | **"Separate config files"** (answer 2): each config its own small file next to its task; adding one leaves the task's version untouched; configs reviewed on their own |
| Membership | one paradigm per task, or several; paradigm tools copied or shared | **"Yes, that's it"** (answer 3): a shared parts library; one home, also-in others; the record names both |
| What gets a code | each task, each config, each paradigm | **"Each task"** (answer 4) |
| The old low codes 1-7 | keep them for their tasks, keep them reserved, or renumber | first: *"i dont want legacy event codes for certain tasks"* (answer 5); after wl-preproc's facts: **"Renumber in place"** (answer 5b), older test recordings accepted as test data |
| Run start and the record | record only, codes too, config and changes | **"Pick on console, record all"** (answers 6, 8) |
| Pages | paradigm page, config row | **"Both declared, both get pages"** (answer 7) |
| Status | typed, or derived | **"Derived, not typed"** (answer 9) |
| Names | "Simple" or "Basics", and two more | **"Basics"**, **"Perceptual organization"**, **"Temporal processing"**; the others as the planner (answer 10) |
| Name rule | confirm or amend | **"Yes, same rule"** for all three levels (answer 11) |
| Rename or retire a paradigm | | **"Retire yes, rename no"** (answer 12) |
| A task's home changing | | **"Yes, as a new version"**: a reviewed change, a new task version; each run records the home it ran under (answer 13) |
| Config ownership | | **"Exactly one task"** (answer 14) |

The engineering forks this document settled, each marked as a call where it is made:
- **Config format**: data (JSON or TOML) or a Python declaration like a task. Python, for one format the PI reviews,
  comments beside values, and a docstring; values held to what the console can send (§5.2).
- **How a task reaches a part**: a normal `import` (which caches modules for the service's lifetime and writes
  `__pycache__` into the library, the two things `_from_source` exists to avoid, `cli.py:82-92`), or an import scoped to
  one load that reads every part from source (§5.4). Scoped.
- **How the config reaches the record without touching `_start`**: through `_start` (a welfare review), through the
  starting values (a fake setting), or attached in `_route` (§5.8). `_route`.
- **What a part's version is**: a hash of its file's bytes (§5.3).

## 5. The design

### 5.1 wl-xtasks' layout

```
wl-xtasks/
  paradigms/<paradigm name>.py           one Paradigm each; its text in declared fields (§5.2)
  parts/<part name>.py                   the shared parts library: any task may import parts.<name>
  tasks/<file>.py                        one Task each, flat, as the rig's --tasks reads them today
  tasks/<task name>/<config name>.py     one Config each, in a folder named by its task's declared name
  tasks/index.json                       generated by `wlx describe`; never edited by hand
  designing.py                           DESIGNING: what has a design document and no file yet
  stimuli/                               as now
```

- **Tasks stay flat in `tasks/`.** The rig offers `*.py` directly under `--tasks` (`service.py:1232-1238`) and accepts
  a task by one file name (`_task`, `service.py:1808-1828`); a subfolder of tasks would need `_folder_name`'s rule
  widened, which is welfare-listed. A folder in `tasks/` is invisible to both, so the config folders cost nothing.
- **A config folder is named by its task's declared name**, not its file stem, so renaming the task's file orphans
  nothing. *"Next to its task"* (answer 2).
- **Paradigm files run nothing a task uses.** **Call:** they are declarations plus text; anything a task imports is a
  part. A part made for one paradigm still lives in `parts/`, so it can be shared later without moving (a move would
  change every importing file). The PI's *"paradigm-specific functions"* (2026-11-20) are parts that one paradigm's
  tasks happen to use.
- **`designing.py`** sits at the root so the rig never offers it as a task. **Call** (wl.works asked for the
  `designing` list; where it is written is this design's).

### 5.2 The declared fields

**On `Task`** (`wl_xcon/task.py:3499`), new fields, each with a default so that every existing task's hash is
unchanged (`canonical` writes only fields away from their defaults, `declarations.py:175-220`):

| Field (Python) | Index name | What | In the task's version |
|---|---|---|---|
| `name: str = ""` | `name` | the permanent name, §3.1 | no |
| `title: str = ""` | `title` | the plain title | no |
| `designed_by: tuple[str, ...] = ()` | `designedBy` | who designed it, free-text names | no |
| `design_documents: tuple[str, ...] = ()` | `designDocuments` | each `"<repository>:<path>"`, written in the index as `{repository, path}` | no |
| `code: int = 0` | `taskCode` | 100-255; 0 is "not allocated" (`encode.py:39-43`) | no (write-once, §5.6) |
| `home: str = ""` | `paradigm.home` | its one home paradigm, by name | **yes** (answer 13) |
| `also_in: tuple[str, ...] = ()` | `paradigm.alsoIn` | the other paradigms it belongs to | no |

`Task` refuses, as it is built (its shape is refused as it is built, `task.py:3501-3507`): a `name`, `home` or
`also_in` entry that breaks §3.1's rule; `home` repeated in `also_in`; a `code` not 0 and not 100-255. These are values
that cannot be, not limits on the experimenter. **Call:** the summary and description stay the module docstring, as
wl.works' contract already reads them (task-pages spec §2).

**`Paradigm`** (new, `wl_xcon/library.py`, **call:** one new module for the library's declarations, loaders, name rule,
versions and `describe`). **A paradigm's file is `paradigms/<paradigm name>.py` in wl-xtasks** (§5.1), and it
defines exactly one `Paradigm`, no `Task` and no `Param`. **Call: its text is separate declared fields, not one
docstring**, because wl.works' index takes each as its own field and nothing in the code argues the other way (a
paradigm runs nothing, so no reader needs its text in a docstring as a task's purpose sits in its module's):

| Field (Python) | Index name | What |
|---|---|---|
| `name` | `name` | the permanent name, §3.1 |
| `title` | `title` | the plain title; may change (answer 12) |
| `summary` | `summary` | one line |
| `description` | `description` | what the paradigm is and what its tasks share, Markdown |
| `knowledge` | `knowledge` | what the lab knows from it, Markdown; may be empty until written |
| `design_considerations` | `designConsiderations` | what a task in it must respect, Markdown; may be empty until written |
| `designed_by` | `designedBy` | free-text names |
| `design_documents` | `designDocuments` | each `"<repository>:<path>"`, written as `{repository, path}` |

The PI's phrase was *"knowledge and design considerations"* (2026-11-20; answer 7): **call:** two fields, since a
reader looking for what a new task must respect should not have to read the lab's findings to find it. Long text is
written as module constants passed in (`knowledge=KNOWLEDGE`); the module may carry a docstring for its reader, which
`describe` does not publish. Citation keys in any text field are resolved into `references` as a task's are.

**`Config`** (new, same module): `name`, `task` (the declared name of the one task it belongs to, answer 14), `title`,
`designed_by`, `purpose` (one or more sentences), `settings: dict[str, float | str]`. **Call: Python, like a task**,
loaded with `_from_source`; its values are restricted to what `link._setting` accepts, a finite number that is not a
`bool` or a word, because they become the run's starting values exactly as the console sends them (`link.py:4104-4121`).
A config **lists only the settings it sets**; every other setting starts at the task's own start. **Call:** a config
sets starting values only; a draw's range set on a card is not part of a config (§6).

**`Designing`** (new): `level` (`"paradigm"`, `"task"` or `"config"`), `name`, `designed_by`, `design_documents` (at
least one), `task` (for a config, the task it will belong to), `home` (for a task, optional, the paradigm it is planned
under), and, **added 2026-12-03 at wl.works' ask**, `title` (required, on every level: the page needs a name to show before
the file exists) and `also_in` (a task only, optional: the other paradigms it is planned under; held to the name rule, `home`
not among them). `designing.py` defines one tuple, `DESIGNING`.

All declared names, and a task's `code`, are **literals in the declaring call** (a string, an integer), so the rig
and CI read them with the parser (`ast`), without running a file (§5.7). **Call.**

### 5.3 Hashing and versions

**A task's version is its `content_hash`, as today** (`declarations.py:312-317`), carried as `versions.task` and read by
wl-preproc as `task_hash` (`events/rigruns.py:293-294`). `content()` (`declarations.py:293-309`) hashes the task with
`name`, `title`, `designed_by`, `design_documents`, `code` and `also_in` **reset to their defaults first**, so none of
them moves it. `home` is hashed: the PI ruled a change of home a new version (answer 13).

**It covers the shared parts a task uses, by construction.** A part delivers declarations (stimuli, states, settings,
looks) into the built `Task`, and `content_hash` hashes the built `Task`, not its file. `canonical` refuses anything that
is not a declaration (`declarations.py:217-220`), so nothing a part contributes to how a task runs can sit outside the
hash. A fix to a part that changes what a task declares changes that task's version; each task using it moves, each by
what it takes from the part. An edit to a part that changes nothing a task declares (a comment, a docstring, a branch
of a builder that task never takes) leaves that task's version as it is: the declared task is unchanged, which is the
PI's hash rule of 2026-11-20. That edit still shows, as the **part's own version**, in the index and in every record.

| Version | Computed over | Not over |
|---|---|---|
| task | `content(task)`, as today, with `home` | `name`, `title`, `designed_by`, `design_documents`, `code`, `also_in`; the file, its path, its docstring |
| part | `"sha256:"` + hex of the part file's bytes | (**call:** the bytes, so any change is visible) |
| config | `"sha256:"` + hex of `{"format": 1, "task": <task name>, "settings": {...}}` as `content_hash` writes JSON | `name`, `title`, `designed_by`, `purpose` |
| paradigm | `"sha256:"` + hex of `{"format": 1, "summary", "description", "knowledge", "design_considerations"}` | `name`, `title`, `designed_by`, `design_documents` |

The config and paradigm rows mirror the task's rule (identity and authorship out, content in): **call**. A paradigm's
content is its text, so its text is what versions it. Adding a config moves no task version (answer 2).

### 5.4 Loading: parts, paradigms and configs

**The library root** of a task file is the folder above its `tasks/` folder, after resolving links:
`Path(task).resolve().parent.parent`. Its `parts/` and `paradigms/` sit there. wl-xcon's own `tasks/` fixtures have
neither, and import no part.

**A task imports a part as `from parts.<name> import ...`** and nothing else of the library (**call:** CI checks, with
the parser, that a task or part imports only from `wl_xcon`, `parts` and the standard library). `_load_task`
(`cli.py:99-123`) runs the task's code with a **load-scoped `__import__`** in the module's builtins: `parts` and
`parts.<name>` resolve to `<root>/parts/<name>.py`, each compiled from source by `_from_source` (unchanged) into a
fresh module once per load, shared within that load, never put in `sys.modules`, never cached on disk; every other
import goes to the normal machinery. A part that imports another part goes through the same scoped import. The load
returns the task **and the parts it loaded, each with its version**; `_load_task`'s callers that need only the task
keep getting the task (**left to the builder:** a `LoadedTask` beside it, or a second function).

**A paradigm or config file** is loaded the same way (`_from_source`, exactly one `Paradigm` or `Config`). A config is
found at `<root>/tasks/<task name>/<config name>.py`, both names held to §3.1's rule **before** the path is built.

### 5.5 `wlx describe` and `tasks/index.json`

`wlx describe <library>` (new subcommand in `wl_xcon/cli.py`, beside `check` at `cli.py:1345`) loads every task, part,
config, paradigm and `DESIGNING` entry under the library root and writes `<library>/tasks/index.json`.
`wlx describe <library> --check --against <index>` builds the same index in memory, runs every check in §5.6 against
it and against the earlier index given (main's), and exits 1 with one line per failure, or 0. **Call:** JSON with
sorted keys, two-space indent, lists sorted by name, a final newline, and no timestamp, so the CI's comparison is
byte-exact; references resolved from wl-xcon's `docs/references/library.bib`, whose path the CI passes
(`--references`), since wl-xtasks' CI checks wl-xcon out.

```json
{
  "schema": 1,
  "paradigms": [
    {"name": "search_and_attention", "title": "Search and attention", "summary": "...", "description": "...",
     "references": [], "designedBy": ["..."], "designDocuments": [{"repository": "...", "path": "..."}],
     "knowledge": "...", "designConsiderations": "...", "version": "sha256:...",
     "file": "paradigms/search_and_attention.py"}
  ],
  "tasks": [
    {"name": "popout_search", "title": "Pop-out search", "summary": "...", "description": "...",
     "references": [], "designedBy": ["..."], "designDocuments": [{"repository": "wl-xcon", "path": "docs/..."}],
     "paradigm": {"home": "search_and_attention", "alsoIn": []},
     "version": "sha256:...", "taskCode": 100, "review": "...",
     "settings": [], "eventCodes": [], "structure": {}, "allocation": "...",
     "file": "tasks/popout_search.py",
     "parts": [{"name": "fixation", "version": "sha256:..."}],
     "configs": [{"name": "standard", "title": "Standard", "designedBy": ["..."], "purpose": "...",
                  "references": [], "version": "sha256:...", "file": "tasks/popout_search/standard.py", "settings": {}}]}
  ],
  "designing": [
    {"level": "task", "name": "...", "title": "...", "designedBy": ["..."],
     "designDocuments": [{"repository": "...", "path": "..."}],
     "home": "search_and_attention", "alsoIn": ["..."]}
  ],
  "retired": [{"level": "config", "name": "...", "task": "..."}]
}
```

- **The task fields wl.works' contract already fixes are kept as it fixes them** (task-pages spec §2: `name`, `title`,
  `summary`, `description`, `references`, `designedBy`, `designDocuments`, `version`, `taskCode`, `review`, `settings`,
  `eventCodes`, `structure`, `allocation`); `paradigm` takes the shape wl.works reserved for it.
- **New, as wl.works asked:** top-level `paradigms`; per task `paradigm {home, alsoIn}`, `configs`, `parts`;
  top-level `designing`. **New, this design's calls:** `designConsiderations` on a paradigm (§5.2);
  `file` on tasks and paradigms (the page's link to the file);
  `task` on a designing config and `home` on a designing task (a config's name is unique only within its task);
  top-level **`retired`**, carried forward by `describe` from the earlier index, so CI can refuse a retired name
  without reading git history. wl.works may derive retirement from its own read history instead, as its spec does
  (§5); the list is a guard for wl-xtasks first.
- **Added 2026-12-03, at wl.works' ask, accepted by wl-xcon** (wl.works' paradigm-pages design §11): (c) each config has
  `references`, resolved from citation keys in its `purpose` and its file's module docstring, as a task's and a paradigm's
  are; (d) every `designing` entry has `title`, and a designing task may carry `alsoIn` (absent when empty); (1) each
  resolved reference, wherever it sits, is `{key, authors, year, title, venue, doi (when the entry has one), bibtex}`, `key`
  the citation key and `bibtex` the entry's raw text from `library.bib`. A key the bib does not hold is left out and
  reported by `describe` as one problem line, which check 2 fails on.
- `taskCode` is absent when 0. `schema` is 1, the index's first published shape; wl.works publishes its JSON Schema
  (its spec §2).

### 5.6 wl-xtasks' CI checks

A workflow in wl-xtasks (beside its `manifest.yml`), on every push and pull request, checks out wl-xcon's `main`
(unpinned, as wl-xtasks' `wl.yaml` says a task is read by the wl-xcon that runs it), installs it, and runs
`wlx describe . --check --against <main's tasks/index.json>` (on `main` itself, against the parent commit's). It fails
on any of:
1. **The index is not current**: the file differs from what `describe` writes.
2. **Names**: a citation key in a task's, paradigm's or config's text that `library.bib` does not hold (added 2026-12-03); a paradigm, task, config or part name breaks §3.1's rule; a task or paradigm declares no name, title or
   `designed_by`; a task declares no design document; a paradigm declares no summary or description; a name equals another at its level, live,
   designing or retired, under wl.works' normalisation.
3. **Paradigms named**: a task's `home` is missing, or its `home` or an `also_in` entry names no paradigm file, or a
   retired one. So a paradigm still named by a task cannot be removed: *"a paradigm with no tasks left can be retired"*
   (answer 12), and none other.
4. **Configs**: a config's `task` names no task, or a task other than the one its folder is named for (*"exactly one
   task"*, answer 14); a setting it names is not among that task's settings (`Task.params`, `task.py:3620-3636`); a value
   `link._setting` would refuse; a bounded setting (§3.4); a value the pre-flight's starting-values item would refuse
   (`preflight.values`, `preflight.py:419`), run on `preflight.starting(task, config.settings)`
   (`preflight.py:208-212`), the task's starts with the config's values over them, for the plain run and each plan.
   Checks that need a rig's geometry or calibration are not run here; the rig's pre-flight takes them as for any
   value.
5. **Codes**: a code outside 100-255; a code equal to another task's, live or retired; a code that differs from the
   same task's code in the earlier index (write-once, as wl.works holds it, task-pages spec §3); a task with no code.
6. **History**: a name in the earlier index (live or retired) missing from this one, live or retired; so names never
   vanish, and a removed file's name moves to `retired`.
7. **Designing**: an entry with no design document or no `title`, a designing task whose `alsoIn` names no paradigm or a retired one (added 2026-12-03), or an entry whose name is now built (remove it from `designing.py` in the
   commit that adds the file).
8. **Imports**: a task or part importing anything but `wl_xcon`, `parts` and the standard library (parser-checked).

wl-xtasks' `wl.yaml` gains the index under `publishes` (wl.works reads it), and its `CLAUDE.md` "Where things go" gains
the four folders; both are wl-xtasks' edits, made with the migration.

### 5.7 The rig: names, duplicates and codes

All in the pre-flight's task checks item (`preflight.task`, which loads the task at `preflight.py:105`; not
welfare-listed) and in `Session.run` (`taskd.py:8505`; not welfare-listed):
- **A duplicate name fails the task checks item**, so the run is refused, naming both files: the task's declared name
  equals another task file's under `--tasks`, read with the parser. A duplicate config name within a task's folder
  fails it likewise.
- **A task with no declared name is not warned**: wl-xtasks' CI requires one; wl-xcon's fixtures and any local file
  run as today, recorded by file stem. **Call** (a warning there would sit on every fixture's run).
- **Two task files declaring one code** is a warning (`task-code-shared`), naming both. **Call:** only names were ruled
  a refusal; the record's declared name tells the runs apart.
- **A home or also-in paradigm whose file the rig cannot read** is a warning (`paradigm-unread`), and the record
  writes its name with a null version.

### 5.8 The console: picking a config at run start

- **The task picker** shows each offered task's title with its declared name beside it, read by the parser from each
  file (the frame's `offered_tasks`, `link.py:1197`, gains name and title; the value sent stays the file name, so
  `_task` and `_folder_name` are unchanged).
- **The pre-flight offers the task's configs** beside its plans: `Preflight` (`link.py:911`, `plans` at `:921`) gains
  `configs`, each `{name, title, purpose, version, settings}`, filled by `Service._start_offers` (`service.py:1952`; not
  welfare-listed) from `<root>/tasks/<loaded.name>/`, the loaded task's declared name; a task declaring none offers
  no configs. A config file that does not load is left out of the offer and named in a line under the select, never
  a pre-flight item (`_start_offers` already fails nothing, `service.py:1961-1963`).
- **New run shows a Config select beside Plan**, first option *None: the task's own starting values*. Picking one
  loads its settings into the run's starting values on the Task parameters tab, the pre-flight is taken again for them
  (`CheckRun`, as any edit does), and each value that then differs from the config's shows a small *changed from
  <config title>* mark. Every value stays editable (§3.3). Polished per the PI's rule of 2026-11-20: no clipped or
  overlapping text, tested in the build.
- **A run that goes on from an interrupted one** preselects the config that run recorded. **Call.**
- **`StartRun` gains `config: str | None = None`** (`link.py:3186-3203`, parsed in `_command_from`, `link.py:4212`,
  and written in its payload at `:3760-3767`). `Service._route` (`service.py:923`), on a `StartRun` naming a config:
  1. reads the config and refuses the start, saying why, if it cannot be read or names another task (§3.6);
  2. calls `self._start(command)`, unchanged;
  3. if `_start` set `self._starting` in this call (it is `None` before, `_between_runs`, `service.py:1803-1805`),
     replaces its `RunSpec` with one carrying the config read in step 1: `RunSpec` (`taskd.py:685-701`) gains
     `config: RunConfig | None = None` (name, version, settings).
  `step` then runs it as today (`service.py:861-865`). `_start` decides exactly what it decided before; the config is a
  label it never sees, and the values it judged are the values that run.

### 5.9 The run record

**A run's start row** (`record.run_row("start", ...)`, `taskd.py:8810-8898`) changes one field and gains these:

| Field | Value |
|---|---|
| `task` | **the task's declared name** (was the path given; `taskd.py:8815`); the file stem when it declares none |
| `task_file` | the path given, as `task` held until now (**call:** kept, and its presence marks the new form, §3.5) |
| `task_code` | the code strobed, 0 when none (**call:** the record says it without the neural stream) |
| `paradigm_home` | **the home paradigm the task declared in the version that ran, at run time**, or null |
| `paradigm_also_in` | the also-in paradigms it declared then, `[]` when none |
| `config` | the config's name, or null |
| `config_settings` | the config's settings as read at the start (**call:** so the record needs no wl-xtasks file to know them), or null |
| `config_changed` | `[{"name", "config", "run"}]`: each of the task's settings (`Task.params`) whose session-level starting value, as the row's `resolved` writes it (`taskd.py:8875`), differs from the config's (the config's own value, else the task's start), with both values, sorted by name; null with no config. A condition's or block's own per-trial values are not settings changes and are not compared |
| `versions` | as today, `{"task": content_hash, "allocation": ...}`, plus `"config"` (its version or null), `"paradigms"` (`{name: version}` for the home and each also-in, null where unread) and `"parts"` (`{name: version}` for every part the task loaded) |

**A run's end row** gains **`config_changed`**, the same shape, with the run's values at its end; null with no
config. Values are compared in the record's form (`canonical(..., every_field=True)`), as the record writes them.

**Not every run has a config.** **Call:** a run may start on the task's own starting values with no config (the
console's first option, *None*), as every run does today; the pop-out's `standard` config is offered, never imposed.
Such a run's start row writes, exactly: `"config": null`, `"config_settings": null`, `"config_changed": null`, and
`"versions"` with `"config": null`; its end row writes `"config_changed": null`. Null means "started from no config",
never "unknown": an older row, which has no `task_file`, simply lacks the fields.

**Where the changed settings sit: both, per change and per run.** **Call:**
- **Per change, as it happens: the existing change log, unchanged.** Each live change is one row of
  `parameter_changes.jsonl` (`record.change`, `record.py:820-889`): `change` (the act's id), `kind`, `name`, `was`,
  `now`, `by`, `at`, `at_local`, `trial_number` (the first trial it applies to) and `run`. It gains no field: its
  writers sit on the path from the welfare-listed `Session.set`, and the run's config is already on the run's start
  row, joined by `run`. A value changed and changed back is here, and only here.
- **Per run, two summaries on `runs.jsonl`**: the **start row's `config_changed`** (what the trainer changed from the
  config before the run began, and what the animal's settings file moved) and the **end row's `config_changed`** (what
  still differed from the config when the run ended). Each item is `{"name": <setting>, "config": <the config's value,
  else the task's start>, "run": <the run's value then>}`.

So "every setting changed from the config's values during the run" (answers 6, 8) is the end row's list for where the
run finished, and `parameter_changes.jsonl`'s rows for that run for every move in between.

**Where `Session.run` gets them** (`taskd.py:8505`, not welfare-listed): the task and its parts' versions from the
load at `taskd.py:8554`; the home's and each also-in's version by loading `<root>/paradigms/<name>.py` then; the
config from `RunSpec.config`, read once in `_route` (§5.8) and never re-read.

**`paradigm_home` is the home at run time.** A task's home may change in a later version (answer 13); the record keeps
the home that version declared, and **wl.works shows a run under that recorded home**, never under the task's current
one (§5.13.2).

**Elsewhere in the record:** each `trial_starts.jsonl` line's `task` (`record.py:767-775`, called at `taskd.py:9318`)
is the declared name. The session's levels key on it (`levels.start_run`, `levels.py:96-104`; `task_name` of a declared
name is the name). `/health`'s task reading shows it. **The previous-session lookup** (`resume._last`,
`resume.py:189-196`, which matches `Path(row["task"]).name` to the task's file name) matches the start row's `task` to
the declared name, and an old row (one with no `task_file`) by its file name as now. The resume check
(`taskd.py:7395`) still compares `versions.task`, unchanged.

### 5.10 The run-start code

`Session.run` strobes **`task.code`** where it strobes `UNALLOCATED_TASK_CODE` today, in both places:
- **the run's escape**, wl-preproc's `RUN_START` (`0x8006`), `words_for_run(levels.runs, task.code)` at
  `taskd.py:8718`, before anything of the run is strobed or written; wl-preproc lists it as the run's `task_code`
  (`listing/entry.py:179`);
- **each block's escape**, `BLOCK_START` (`0x8002`), `words_for_block(position.block_in_session, task.code)` at
  `taskd.py:9311`, which wl-preproc reads as the block's task type (`schema/eye.py:505-506`, `current_task_type`).

A task declaring no code strobes 0, as today. Nothing else about the escapes changes (`encode.py:113-128`).

### 5.11 Status, derived

For each level, from wl-xtasks' `main` (answer 9):
- **built**: its file is on `main` (the index lists it live);
- **designing**: a `DESIGNING` entry with a design document and no file (the index's `designing`);
- **retired**: it was listed and its file is removed (the index's `retired`, or wl.works' read history). **A retired
  name is kept**: in records, on wl.works as retired, and refused for reuse (§5.6). A paradigm is retired only when no
  task names it.

Ideas live only in the PI's planner and appear nowhere here. A config's status is derived the same way.

### 5.12 The migration of `popout_search`

After `drawings-revision` merges into wl-xtasks' `main` and wl-xcon's build (§8) is on wl-xcon's `main`, in three
commits, each behind wl-xtasks' CI and wl-xcon's full suite:

1. **The parts move; the hash does not.** A test pins the pop-out's `content_hash` as `main` holds it after
   `drawings-revision`, and its `render_task` review byte for byte; both stay identical through this commit. Into
   `parts/`: **`fixation`** (the two looks and their hues, `_looks` and `_hues`, and the fixation point, `FIX`;
   `tasks/popout_search.py:212-241` at `bd15a5b`), **`ring`** (`_ring`, `:244`) and **`next_saccade`** (the answer
   rule `SEARCHED`, `:757`). **Call:** the catch answer `CAUGHT` (`:810`) and the four `Special`s (`:1082-1085`) stay in
   the task, *"maybe special trials"* (2026-11-20) until a second task needs them. Each part exports its settings for
   the task to splice into `params` at the place they hold now, so the order, and the hash, are kept; the exact cut of
   each part's code is the builder's, held by the two pins. The science is unchanged by construction: the built `Task`
   is the same object.
2. **The identity fields; the hash does not move.** `name="popout_search"`, `title="Pop-out search"`,
   `designed_by` ("Jake Westerberg", the PI's answer of 2026-12-06), `design_documents` (wl-xcon's
   `docs/superpowers/specs/2026-11-07-popout-search-design.md` and `2026-11-16-popout-revision-design.md`), `code=100`
   (**call:** the first code, to the first task). Same pins.
3. **The home; the hash moves once.** `home="search_and_attention"` and `paradigms/search_and_attention.py` (title
   *"Search and attention"*, answer 10). The pop-out's version moves here, and only here, because its home is now part
   of what it declares (answer 13); the new value is pinned. **Call:** `also_in` stays empty until a Basics paradigm
   file exists (the PI's planner lists the pop-out under Basics too, the brief §4 question 3); adding it then moves no
   version. The paradigm's text fields are the PI's words: its summary and description from his planner and approved
   in the build's review; its knowledge and design considerations may start empty.
   In the same commit: **`tasks/popout_search/standard.py`**, `Config(name="standard", task="popout_search",
   title="Standard", ..., settings={})`, the pop-out as designed, every setting at the task's own start (the planner's
   *Standard* config); `designing.py` with whatever has a design document then; and the index.

### 5.13 The other repositories' asks

#### 5.13.1 wl-preproc (sent through `docs/pending-wl-preproc-amendments.md`)
1. **Renumber `TaskTypeCode` 1-7 in place** (answer 5b; `contracts/events.py:86-113`): 1-7 name no task; every lab task
   takes 100-255 from wl-xtasks, named by the run record's `task` (`nwb/describe.py:27-38` already prefers the rig's
   name). Whether to version its reading of older recordings, and what its synthetic recipes (`synth/recipe.py:731-844`,
   `RF_MAP`) use instead, are its calls; the PI accepted that older recordings are test data.
2. **Move `schema/eye.py`'s calibration-block rule** (`eye.py:523-536`, `current_task_type == CALIBRATION`) **to the
   new code**: a block whose `BLOCK_START` carries the gaze-calibration task's code is a calibration block. **Call:**
   the code, not the record's paradigm, because the stream stays self-describing, wl-preproc's own reason for the code
   (`events.py:9-11`), and a paradigm groups many tasks, so it cannot say "calibration". That code is allocated when the
   gaze-calibration task is written in wl-xtasks, and mirrored in wl-preproc as `TaskEvent` is. Until then no block is
   a calibration block by its code, and `CALIBRATION_START`/`END` epochs (`TaskEvent` 258, 259) mark calibration points
   inside any task, as today.
3. **Read the new start-row and end-row fields** (§5.9) in `events/rigruns.py` (`:288-305`), each optional, and `task`
   as a declared name where `task_file` is present.
4. **Carry them in the landed-session listing**: `ListedRun` (`docs/schemas/session_listing.json`, which refuses
   unknown properties) gains, proposed: `task_file`, `paradigm_home`, `paradigm_also_in`, `config`, `config_version`,
   `config_changed_at_start`, `config_changed_at_end`, `paradigm_versions`, `part_versions`; `task`, `task_code` and
   `task_hash` stay. The exact listing names are wl-preproc's.

#### 5.13.2 wl.works (sent through `docs/pending-wl-works-amendments.md`)
1. **Read the new index** (§5.5): `paradigms`; per task `paradigm {home, alsoIn}`, `configs`, `parts`, `file`;
   `designing`; `retired`; `schema` 1. Publish its JSON Schema (task-pages spec §2).
2. **A paradigm page** listing its tasks, home and also-in (answer 7); **config rows with their status** on a task's
   page (answer 7); status derived as §5.11.
3. **Read the run fields** wl-preproc's listing carries (§5.13.1 item 4), and **show each run under its recorded
   `paradigm_home`** and also-in, not under its task's current home (answer 13).
4. **`taskForRun`** (`src/features/recording/decide.ts:86-95`) now finds the declared name in `task`, so it matches
   `task_type.key` (task-pages spec §0 answer 13) instead of never matching a path (the brief §6).
5. **The name rule is ruled** (answer 11): `words.ts:11-13`'s "PROPOSED" note becomes the PI's, for paradigm and
   config names too.
6. The repository is public (its `wl.yaml`), so no token is needed to read it (task-pages spec §4.2, as amended).

#### 5.13.3 wl-xtasks (sent through `docs/pending-wl-xtasks-amendments.md`)
The layout (§5.1), the migration (§5.12), the CI workflow (§5.6), the `wl.yaml` and `CLAUDE.md` edits. Written with the
PI, as every change to the library is.

### 5.14 Tests that matter
- **The pop-out's hash and review are pinned** through steps 1 and 2 of §5.12, and move exactly once at step 3.
- **A part's fix moves each user's version**: two fixture tasks import one part; changing a value the part declares
  moves both hashes; changing only its comment moves neither and moves the part's version.
- **A name, title, designer, design document, code or also-in moves no hash**; a home does.
- **The scoped import reads a part from source each load**: a part rewritten at the same size within the second loads
  as rewritten (the case `_from_source` exists for, `cli.py:85-90`); nothing lands in `sys.modules` or `__pycache__`.
- **A duplicate name refuses the run** at the rig and fails CI, including `popout_search` against `popoutsearch`.
- **A config's start is recorded**: the record's `config`, `config_settings`, `config_changed` (at start and end) and
  every version, for a run with a value edited before the start and another during it; `_start`'s bytes unchanged
  (`tests/test_welfare_manifest.py`).
- **A config naming another task, or unreadable, refuses the start** before `_start` runs, with a sentence.
- **The code is strobed** in `RUN_START` and every `BLOCK_START`, round-tripped through wl-preproc's `decode_stream`.
- **Every CI check in §5.6 fails on its fixture**, each proved by `tools/mutate.py`.

## 6. Left to the builder
- The split of each pop-out part's code (§5.12), held by the two pins.
- `LoadedTask` or a second loader function (§5.4); where `RunConfig` lives.
- The console's layout of the Config select and the *changed from* mark; the exact sentences of the refusals and the
  two warnings (`task-code-shared`, `paradigm-unread`).
- Warning names' registration in the warnings list, and `link.SCHEMA`'s number at merge.
- The CI workflow's file and steps, and how it fetches main's index.
- The `retired` list's carry-forward on the first index (empty).
- **Deferred, not in this build:** `wlx run --config` and `wlx demo --config` (the console covers a demo); a config
  that sets a draw's range; a part whose own page wl.works shows. Each goes into `docs/backlog.md` when the plan
  defers it.

## 7. The dropped 2026-11-20 asks
On 2026-11-20 wl.works asked wl-xcon for `wlx describe` writing `tasks/index.json`, the declared `name`, `designedBy`
and `designDocuments` in `Task(...)`, and the rig refusing a duplicate name (task-pages spec §11); and wl.works' name
match needs the run's task by name rather than path (the brief §6). **No wl-xcon backlog line or pending file recorded
them** (the brief §6). This design delivers all of them: `wlx describe` (§5.5), the declared fields (§5.2), the
duplicate refusal at the rig and in CI (§5.6, §5.7), and the run's `task` as the declared name with the path kept as
`task_file` (§5.9).

## 8. Build order
1. **wl-xcon**, one build behind a full suite: `Task`'s fields and `content()`'s exclusions; `library.py`; the scoped
   part import; `wlx describe`; the pre-flight's checks; `StartRun.config`, `Preflight.configs`, the offered titles and
   `_route`'s attach; the record's fields and the strobed code; levels, resume and `/health` by declared name; the
   console's Config select; wl-xcon's fixtures declaring names (their stems; no home, no code); architecture.md's task
   model section; the pending amendments to wl-preproc, wl.works and wl-xtasks. Tested against a fixture library
   tree in `tests/`, not wl-xtasks.
2. **wl-preproc accepts** the record's fields before that build merges (§3.5).
3. **wl-xtasks' migration** (§5.12) and CI (§5.6), after `drawings-revision` and wl-xcon's merge.
4. **wl.works' 18d** reads the index and the listing.

## 9. The calls this document makes
1. Config names are unique within their task; paradigm and task names within their level; all under wl.works'
   normalisation.
2. Part names are their file stems, held to the name rule; parts have no page.
3. Configs may not set bounded settings.
4. A start naming an unreadable or wrong config is refused (the one refusal besides duplicates).
5. Configs are Python declarations, values restricted to what `link._setting` accepts.
6. Tasks import parts through a load-scoped import, compiled from source each load.
7. The config is attached to the `RunSpec` in `_route`, after `_start`, so `_start` is unchanged.
8. A part's version is its file's bytes hashed; a config's and a paradigm's versions mirror the task's rule.
9. `home` is in the task's hash; `also_in` and `code` are not.
10. Paradigm files hold declarations and text only; all importable code is a part; `designing.py` at the root.
11. Declared names are string literals, read by the parser at the rig and in CI.
12. `tasks/index.json` adds `file`, `retired`, a designing config's `task` and a designing task's `home`; `schema` 1.
13. An undeclared name is not warned; a shared code and an unreadable paradigm are warnings.
14. The record keeps the path as `task_file`, and adds `task_code` and `config_settings`.
15. eye.py's calibration rule moves to the new code, not the paradigm.
16. The pop-out's migration: three commits; `CAUGHT` and the specials stay; code 100; `also_in` empty until Basics
    exists; one `standard` config with no settings.
17. An interrupted run's config is preselected when a run goes on from it.
18. A paradigm's file is `paradigms/<name>.py`; its text is separate declared fields, `knowledge` and
    `design_considerations` apart, not a docstring.
19. A run may start with no config; its record writes `config`, `config_settings`, `config_changed` and
    `versions.config` as null.
20. Changed settings sit in both places: each change in `parameter_changes.jsonl`, unchanged, and `config_changed` on
    the run's start and end rows.
