# Where this build is

**Last updated 2026-12-26**, at the
commit this file was committed in (`git log -1 -- docs/CHECKPOINT.md`). **This page is the current state only, and stays one page** (the PI, 2026-11-07). Every earlier
entry, 2026-08-31 to 2026-11-07, is in `docs/CHECKPOINT-history-2026-08-31-to-2026-11-07.md`. A session ends by
updating this page (CLAUDE.md).

## Read this, and no more
1. **This page.**
2. **`docs/backlog.md`**: everything open, one line per item; a decision for the PI is asked, never filed there.
3. **`CLAUDE.md`**: the conventions every session is bound by.
4. **The spec your work names** (`docs/superpowers/specs/2026-08-31-spec-map.md` says which) and architecture.md's
   section for your modules. For the eye calibration: its design,
   `docs/superpowers/specs/2026-12-12-eye-calibration-block-design.md`, its plan
   `docs/superpowers/plans/2026-12-12-eye-calibration-block.md`, and its ledger
   `.superpowers/sdd/2026-12-12-eye-calibration-block/progress.md` (git-ignored).

## The goal, and the four day-one legs
A real animal's session on a rig, its data read by wl-xpreproc, in January 2027 (hardware is bought at KU Leuven
from then). **No NI card has been ordered** (PI, 2026-12-23).
NI quotes 8 to 9 weeks for the task card, the PCIe-6353, so no rig can run a task before about early March, and 12 to
13 for the signal card. **Hardware verified: none.** DIO out: `dio.py`'s protocol, `Simulated` and `Absent`, and the kiosk's USB
bridge, never run on a board. Gaze in: UDP ingest, replay, calibration and online saccades, no hardware. Frame on
screen: built (build E), its 120 Hz proof on the lab's workstation, to repeat on the PG32UCDM3 (XC-588). Reward out: to a simulated
pump, the day's floor accounted. **The session number** comes from the sync box (wl-sync's `/session` routes; XC-460).

## The session with the eye tracker (on `main` since 2026-12-26)
**wl-xcon's half of the contract with wl-xgaze, part 7, by its text at wl-xgaze's `2419076`** (XC-958, XC-185):
`wl_xcon/eyelamp.py`, all of the rule on when the eye lamp may be lit and all that leaves for the tracker, `xgaze.py`,
its stand-in `xgazesim.py`, `xgazelink.py` (a release or an End past the trial), `xgazelive.py` (the live samples, given
to no session yet), the calls in `service.py` and `taskd.py`, the console's lamps, questions and standing sign,
`link.SCHEMA` 34, and the record `xcon/eye_tracker.jsonl`. architecture.md's rows of those names say how it works.
`wlx taskd --eye-tracker simulated` runs it; an address is refused, for wl-xgaze's program has none of part 7's commands
yet (XC-971). No welfare-listed function changed.
**The PI's welfare review approved it as built on 2026-12-26** (`docs/design/welfare-list-proposal-eye-lamp.md`, the record):
the lamp's rules; no time limit on the pause without eyes; after a restart of `wlx taskd` with nobody answering, the lamp goes
off after 10 minutes, and each rig can set another (`--eye-lamp-limit`); any named person confirms the head, from any console;
and none of it joins the protected list. **All of it has run against the stand-in only: a real eye tracker and lamp must be
tried before the first animal (XC-1000).** Left: XC-971, XC-972, XC-974, XC-975, XC-976, and wl-xsavefile's answer on the
record's rows (`docs/pending-wl-preproc-amendments.md`, its last section).

## Which program made a record, and small follow-ups (on `main` since 2026-12-25)
**`after-calibration`**: `software` (name, version, commit, clean) in `config.json`, on every run's start row and on a
kiosk's `opened` and `restarted` rows (XC-340, `wl_xcon/software.py`); a color proposed at the rig names its proposer by
kind, `box` or `member`, never by name (XC-955); `tools/token_session.py`, a sample session with tokens and its account
worked out apart; the pipeline is imported as `wl_xsavefile`, in CI too.
**Next: the kiosk's pump, protocol 4** (branch `kiosk-pump-v4`, its design in
`docs/superpowers/specs/2026-12-24-kiosk-pump-protocol-4-design.md` there).

## The neighbors on 2026-12-25
- **Both analysis packages have their first build on `main` and their new names**: wl-xgameover (was wl-xeval; `bdf35eb`,
  its command `wlxgo`) and wl-xlivefeed (was wl-xonline; `5509078`, `wlxlf`). Dated records here keep the old names.
- **wl-xmultitap's hub reads the booth's temperature, humidity, door and a spare switch**, on link format v1.3 (its `main`,
  `b5bdb7a`; in simulation only, nothing ordered). Nothing here saves them yet (XC-967).

## The pop-out search's analysis and scoring (on `main` since 2026-12-25)
**`popout-analysis`**, with wl-xtasks' branch of that name: the task states how it is analyzed
(`tasks/popout_search/analysis.toml`, read by wl-xgameover's first build), and the rig scores it as the analysis does.
- **A break on a catch trial is wrong in every count on the rig** (XC-952; the PI, 2026-12-07 and 2026-12-24): the
  staircase, the bars, a block's percent correct and the console's right and wrong. Every other break stays out unless
  the block scores it. What a trial pays, and whether it is shown again, still follow the task's own table.
- **Each trial's line has the rig's own reaction time**, `rig_rt_s` (XC-953): the rig's estimate, not the analysis's.

## The eye calibration (on `main` since 2026-12-24)
**`calibration-block`: the eye calibration at session start, drift, and reruns** (XC-001's build; the design above).
**Tasks 1 to 13, the plan's last, are built.** The whole-build review's findings are fixed, and the PI approved
its three welfare items ("Approve all three", 2026-12-23). Swept by hand before the merge (run 51614660497, its changes
only): what it found unheld has tests, each proved to fail.
- **`paradigms` was merged in on 2026-12-23.** What the merge joined: a calibration dot pays from a size table of its own,
  `reward_calibration` alone, no rule and no token; a rerun's dots move no token, streak or schedule of the run they
  interrupt, live or on a resume; the calibration's missing entry is the one `reward sizes` refusal, with the line it
  starts from; and the lifted boundary and trial leave byte for byte what `paradigms`' loop leaves
  (`tests/test_play_one_trial.py`). **`link.SCHEMA` is 33.** This branch's XC-743 is XC-906.
- **The block's task is wl-xtasks' `gaze_calibration`, code 101** (on its `main` with this one; the PI approved its `calibration` paradigm's title and one line). `tasks/calibration.py`
  is the same block with no code, the engine's fixture. wl-xpreproc is to mirror 101 (XC-618), and
  `tools/calibration_session.py` makes the demo session it asked for, with a drift shift and a rerun's `use_new` in it.
- **The mutation check is cut down here** (the PI, 2026-12-24, "Only changes, full monthly"): the CI paragraph below.
- **What the review changed**: a map is in force however its pass ends; a task with no eye in use is warned of; an eye
  refused when last judged is not carried to another day; *Repeat* keeps the holds. Before a live tracker: XC-918.

## Paradigms (on `main` since 2026-12-24)
**`paradigms`: every task declares its name, title, designer, paradigm and code; configs; the library's index**
(`library.py`, ADR-0014). Built and reviewed 2026-12-05, swept clean then (47539866157, on `f9be72dd`) and again before its merge.
- **`reward-structure-design` was merged in on 2026-12-23**, before both reached `main`. What the merge
  joined (`tests/test_rewards_paradigms.py`): a resumed session finds its sizes by the start row's `task_file`; a
  config may set a token setting, never a reward setting or a size; a config is attached in `Service._routed`,
  `Service._route` being welfare-listed now; and a kiosk's approval page checks a lane's sizes at the kiosk's
  calibration (on `reward-structure-design` too since `5e15ba47`), kept while the library beside its task stands.
- **Merged again the same day** (`8075cc54`, `b4f5e855`): the sweep's shards and their weights (`sweep-weights`), 45
  since the PI's choice of 2026-12-23, with an estimate for each of this branch's functions no weight named (the
  weights' README; predicted 3.97 h for the heaviest shard, against the test's 4 h). The join
  review's minor findings m1 to m4 are fixed; m5 is the animal-settings design's (its §6 and §9).
- **Numbers taken at the merge**: `link.SCHEMA` is 32 (the rewards' 31 over the session manifest's 30). This branch's
  XC-705 is XC-880 and its pitfall P46 is P53; commits before the merge use the old numbers.
- **wl-xtasks `paradigms` merges right after ours**, that repository's `reward-structure-design` already merged into
  it; its index is current by this branch's `wlx describe`. Then its index check is made required on its `main` (the PI,
  2026-12-06), and XC-880, XC-618 and XC-619 follow.
- **Codes**: a task's is the literal `code=` in its file in wl-xtasks, the next free of 100-255, held by `wlx describe
  --check`; the pop-out has 100; the gaze calibration 101.
- **On `main` since 2026-12-24**, swept clean at `16c87940` (run 51481926874), with wl-xtasks' `paradigms`.
- **The clock rows and the open's warning read wl-time's `wl-clock` where it is installed** (XC-930, `hostclock.wl_clock`);
  the first rig's check is XC-940.

## Rewards and tokens (on `main` since 2026-12-23)
**Named reward sizes, the rules that pick them, and tokens** (XC-451 and XC-289, both
closed; the designs above, approved by the PI 2026-12-19). **Stages A to D built, Tasks 1-20: the PI's welfare review
approved 2026-12-21** (items 1-12 of the ledger's `pi-summary.md`; `welfare-summary.md` items 1-65), and the
manifest holds it: seven listed items changed, and `sizes.py`, `pour.py` and `exchange.py` (whole),
`preflight.missing_sizes`, `taskd.Session._size_table`, `_await_pour`, `_exchange_after`, `_block_ending` and
`_pay_out`, and `kiosk.Kiosk._pays` and `_room` joined the list. A trial pays from its size table, every amount capped
twice; a hand reward is given any time but while the pump still pours, after a "stop after X mL" too; the pour wait's
margin, `pour.MARGIN_S`, is 18.78 s, unmeasured (XC-806); tokens move fluid only through an exchange, charged as a
reward; a kiosk lane whose largest reward and exchange pass the pump's queue is warned as it opens (XC-871, closed).
The four token codes are numbered (XC-873, closed): wl-xtasks records
4146-4149, written in `tasks/allocation.py`. **Tasks 21-22, Stage E, wait on `rust-engine-build`'s merge** (XC-872). That branch's `link.SCHEMA` is 31 (the
session manifest took 30 on `main`). wl-xsavefile reads the rewards and tokens since 2026-12-24 (XC-802, closed). Open: XC-804, XC-805, XC-807, XC-822,
XC-824, XC-870.

**The session manifest is on `main`** (XC-356, XC-678; `wl_xcon/handoff.py`): `session_manifest.yaml` as a session
opens and `xcon/DONE` once it has closed, a kiosk's per animal. Left: XC-740, XC-741, XC-742, XC-791, XC-660.
**`blake3` is a dependency**: install it into each environment (`pip install -e .`).
**Picture logs, on `main` with the calibration**: a closed kiosk session's folder gets its camera's
picture logs before `kiosk/DONE` (`wl_xcon/picturelog.py`, the kiosk design §5.4b). The copying is a
process of its own (`handoff.Apart`). Left: XC-934 to XC-937; XC-937, its cost beside trials, before an animal uses it.

## The kiosk (on `main` since 2026-12-19)
One kiosk session, several face-identified animals, each in its own lane, and a source of their water (the kiosk
design, `docs/superpowers/specs/2026-12-06-kiosk-several-animals-design.md`). Every dose is on the disk before the
pump is told (`dosing.py`, welfare-listed whole); a kiosk on its real pump is refused until wl-xarcade's protocol 2
is built in (XC-746). **XC-704 is needed before the first real night.** Open with other repositories: XC-677 (wl.works'
Appendix C), XC-680 (wl-sync), XC-681 (wl-xarcade).

## What exists
- **Tasks**: the task object and its load check (`task.py`, `check.py`), engine builds A1 to C3; five reference
  tasks in `tasks/` are engine fixtures, each declaring its stem as its name; real tasks come from wl-xtasks, written with the PI. **The first real task,
  the pop-out search**, is wl-xtasks' `tasks/popout_search.py` (its main, `64929fe`), tested here by path
  (`tests/test_popout_search.py`, `tests/test_popout_paradigm.py`); its design `docs/superpowers/specs/2026-11-07-popout-search-design.md`. Two facts
  a session gets wrong: a crashed session's first run goes on from the run its process stopped in
  (`Session._going_on`), the previous session's end only *shown* at a start; a value held at a staircase's hardest
  level counts toward moving up.
- **Running**: the trial loop, daemon and CLI (`run.py`, `taskd.py`, `cli.py`); the simulated animal and eye.
- **The console**: a page on the LAN (`serve.py`, `web.py`, `link.py`), writes from the box only; wl.works sign-in
  waits on the rig's https page (XC-151, XC-152).
- **Demo mode** (`wlx demo <task>`; XC-013): the mouse as the eye (`pointer.py`), the exact drawer's frames on the
  page (`demoscreen.py`), and a demo from a live rig's page. Open: XC-506 (fidelity), XC-509 (the rig lock on macOS),
  XC-515 (Ctrl-C raised where it lands in `wlx taskd` and `wlx serve`).
- **Welfare** (`bounds.py`, `welfare.py`, `marks.py`, `stranded.py` and the functions architecture.md lists, held to
  `tests/welfare_manifest.json`): one limit, out of the cage to back in, eight hours (the institution's); the day's
  fluid is a floor; each delivery's size is a ceiling; a task names how reward is configured, never how much. **The
  record**: the session folder `xcon/` that wl-preproc reads (`record.py`), and the two files that hand it over
  (`handoff.py`).
- **The kiosk** (on `main`): `kiosk.py`, `identity.py`, `touch.py`, `assignment.py`, `bridge.py`, `dosing.py`, the kiosk page
  (`web.py`), `/health`'s kiosk readings and `GET /sessions` (`health.py`, `listing.py`, `wlx serve --kiosk-root`); a
  session folder of `kiosk/` and one `<animal>/xcon/` per animal. A lane strobes no eye-calibration code and its trials
  are not on the trial stream (XC-690). `wlx taskd --kiosk --bridge PATH` is refused today for its camera: identity's
  hardware form and the panel's mapping wait on wl-xarcade (XC-681).

## What is next
1. **The kiosk's pump, protocol 4** (XC-749, XC-746, XC-894): the branch `kiosk-pump-v4`, its design approved by the PI on
   2026-12-24, 13 tasks, each welfare-listed function's new code shown to the PI before its hash changes.
2. **The settings of one animal** (`animal-settings-design`).
3. **Stage E** of the rewards (XC-872), and the Rust trial engine's Tasks 6 to 16, on `rust-engine-build`. Merging finished
   work needs no question to the PI since 2026-12-24; anything on welfare still does.
4. **Paused until the pop-out search has run on a rig**: engine builds C4 to C9 and the rig-edit build.

**How the work is run** (the PI, 2026-11-07): a plan is a design and a list of tests, built once; one review of the
whole build, and his welfare review of any welfare-listed change; a merge waits for clean checks (the PI's standing approval, 2026-12-24).

## Working here
- **Suite**: `WLX_REQUIRE_PREPROC=1 WLX_REQUIRE_BROWSER=1 WLX_REQUIRE_XTASKS=1 PYTHONDONTWRITEBYTECODE=1 python -m pytest -q -p
  no:cacheprovider -n auto` (a `wl-preproc` checkout or link at the root, at `d8fe06b` or later, and a `wl-xtasks`
  one, git-ignored at `/wl-xtasks`; wl-sync at the commit `wl-preproc/pyproject.toml` pins). **10324 passed** with
  the calibration review's fixes (2026-12-23), 179 display tests deselected off Linux; none skipped. Under `-n auto` a browser
  test now and then times out on a busy machine and passes alone.
- **CI**: Python 3.13 only (since 2026-12-20); a branch's pushes run the suite and no mutation (the PI, 2026-12-08). **Mutation checks only
  what changed** (the PI, 2026-12-24, "Only changes, full monthly"): a branch is swept once by hand before its merge
  (`gh workflow run ci.yml --ref <branch>`), what it changed since it left `main` (`tools/mutation_gate.py`'s
  `narrow`), in 16 parts, whatever shared file changed. The push to `main` that follows mutates nothing when that
  sweep passed its tree (`tools/sweep_passed.py --push`), else its own diff in 12, as a pull request does. Everything is swept on
  the first Saturday's night, or by hand with `-f scope=full`, in 54 parts; the other nights run the suite and the map.
  The accepted risk: a test weakened elsewhere can go unnoticed for up to a month. One coverage map a run, kept in the Actions cache (`tools/mutate.py --map`;
  the CI-time design §11). Read every shard's log to its closing line, and its `SELECTION NOT INDEPENDENT` and
  `QUICK AND FULL DISAGREE` lists; the run's summary can be wrong. Where the job-hours go: `tools/ci_usage.py`
  (`docs/measurements/github-actions/`).
- **The neighbors** are read weekly, by their handover files (the PI, 2026-11-07): wl-preproc, wl-sync, wl-works,
  wl-xtasks. Last read: 2026-11-07, by the audit; wl-preproc's again at `d8fe06b`, 2026-11-14. Open asks of each:
  `docs/pending-*-amendments.md`.
- **The welfare diff**: `tools/welfare_diff.py BASE HEAD`, item by item (`SAME`/`DIFFERS`), at every merge. **The
  session fuzzer**: `tools/fuzz_sessions.py`, read back by wl-preproc; `tests/test_fuzz_sessions.py` runs a little.
