"""**Whose reward sizes a session pays, and every cap, on the console** (XC-451; the reward structure
plan's Task 13; its design's §5, §7, §9 and §10, approved by the PI 2026-12-19).

- **The label** (§5: "label in task file, console start page, session header, every trial
  record"): the start page, before a run, says "Reward sizes: the animal's (from <animal>'s
  limits)" or "Reward sizes: set by the task" over a table of each size with its amount, its
  maximum and any cap, a capped one in the warnings' color and a linked size's own value marked
  unused, and on a chair rig one line saying its rewards are in mL until the Rust engine (the
  plan's Call 3); the session header says the label beside the fluid figures, all session, and once
  a task's own amount has changed "set by the task, changed from trial <N>" (§9); the start row and
  every trial line say it too (the plan's Task 9).
- **Every cap is a warning on the warnings list** (§7, §9; the PI's warnings over refusals): each
  of `sizes.warnings` -- a linked size's cap, naming the contrast it pays; a task's own amount over
  the animal's maximum, loudly; a size paying no dose -- and the design's delay past 10 s
  (`check.LONG_REWARD_DELAY`), asked in the run's pre-flight and accepted like any other before the
  run starts (`warnings.jsonl`). One appearing between trials -- a person raising a multiple, or a
  base, past a cap -- is accepted as it appears, by whoever set the value, as a live value outside
  its range is.
- **The polish rule** (the PI, 2026-11-20): the sizes table and the header fit, uncut and
  overlapping nothing, at 1024, 1280 and 1440 px.

Each session runs `wlx taskd`'s service on the simulators (`tests/test_start_block.py`'s), its task
the reference search task with a reward declaration added: engine test material, run only in the
simulator. The new names are imported inside each test, so that before they exist a test fails
rather than erroring at collection.
"""

from __future__ import annotations

import re
from pathlib import Path

from _frames import view
from test_start_block import (
    JAKE, UNKNOWN, VALUES, _folders, _jsonl, _open, _plays, _service, _source, _stage, _start,
    _step, _xcon,
)
from wl_xcon.link import CheckRun, SetParameter
from wl_xcon.web import fragments

#: The animal's limits these sessions read (`subjects/testmonk/bounds.py`): its usual size, a big
#: one whose own value a linked `reward_big` does not use, a small one, a jackpot, and the sizes the
#: long session's rules pick, each in mL with its maximum; the eight-hour out-of-cage ceiling and a
#: daily floor, as `tasks/eight_hour_bounds.py` has them. Placeholder numbers for the test monkey.
LIMITS = '''from wl_xcon.bounds import Bounds, Ceiling, Floor

BOUNDS = Bounds(
    subject="testmonk",
    ceilings={
        "reward_correct": Ceiling(value=0.35, maximum=0.80, unit="mL"),
        "reward_big": Ceiling(value=0.25, maximum=0.60, unit="mL"),
        "reward_small": Ceiling(value=0.05, maximum=0.10, unit="mL"),
        "jackpot": Ceiling(value=0.30, maximum=0.50, unit="mL"),
        "reward_listed": Ceiling(value=0.20, maximum=0.50, unit="mL"),
        "reward_streak": Ceiling(value=0.15, maximum=0.50, unit="mL"),
        "reward_fifth": Ceiling(value=0.25, maximum=0.50, unit="mL"),
        "reward_timed": Ceiling(value=0.40, maximum=0.50, unit="mL"),
        "out_of_cage": Ceiling(value=28_800.0, maximum=28_800.0, unit="s"),
    },
    minima={"daily_fluid": Floor(value=20.0, unit="mL")},
)
'''
#: The animal's sizes: `reward_big` twice `reward_correct`, so 0.70 mL capped at its 0.60 mL.
ANIMAL = ("Rewards('animal', (Size('reward_correct'), Size('reward_big', base='reward_correct', "
          "multiple=2.0), Size('jackpot')), 'reward_correct', (ByChance('lucky', 'jackpot', 4),))")
#: The task's own sizes: `reward_correct` 0.30 mL, and `reward_small` 0.20 mL, past its 0.10 mL.
OWN = ("Rewards('task', (Size('reward_correct', ml=0.30), Size('reward_small', ml=0.20)), "
       "'reward_correct')")


def _long(trials: int) -> str:
    """One stage, Long, of `trials` trials of one object."""
    return _stage("Long", set_size=1, extra=f", trials={trials}")


CAPPED = "reward_big is capped at its maximum, 0.60 mL: 1.7 times reward_correct, not the 2 times set."
LOUD = ("reward_small is set by the task at 0.20 mL; this animal's maximum is 0.10 mL; it will pay "
        "0.10 mL")


def _declaring(tmp_path: Path, rewards: str, stages: list[str], order: str = "ByCriterion()"):
    """`--subjects`, `--tasks` and `--root` for a service whose `search.py` plays `stages` in
    plan `train` and declares `rewards`, its animal's limits `LIMITS`."""
    folders = _folders(tmp_path, stages, order)
    subjects, tasks, _ = folders
    (subjects / "testmonk" / "bounds.py").write_text(LIMITS)
    (tasks / "search.py").write_text(
        _source(stages, order) + (
            "from wl_xcon.task import (ByChance, ByCondition, BySchedule, ByStreak, Rewards, "
            "Size)\n"
            f"TASK = _dataclasses.replace(TASK, rewards={rewards})\n"))
    return folders


def _opened(folders):
    service = _service(folders)
    _step(service, _open())
    return service


def _text(html: str) -> str:
    """A fragment's words, its tags dropped and its spaces run together."""
    import html as _html

    return " ".join(_html.unescape(re.sub(r"<[^>]+>", " ", html)).split())


def _header(frame) -> str:
    return _text(fragments(frame, view())["strip"])


def _start_page(frame) -> str:
    return _text(fragments(frame, view())["preflight"])


def _checked(service, **over):
    fields = dict(by=JAKE, task="search.py", values=dict(VALUES), plan="train")
    fields.update(over)
    return _step(service, CheckRun(**fields))


# --- the label, everywhere ------------------------------------------------------------------------


def test_the_label_shows_on_the_start_page_the_header_the_start_row_and_every_line_for_each_kind(
        tmp_path):
    """§5's four places, for each kind. The animal's: the start page says "Reward sizes: the
    animal's (from testmonk's limits)" over each size with its amount and maximum, `reward_big` 0.60
    mL capped from 0.70 mL and its own 0.25 mL in the limits marked unused, and, on this chair rig,
    that its rewards are in mL until the Rust engine; the header says "the animal's" before, during
    and after the run; the start row's declaration and every line say `animal`. The task's: "Reward
    sizes: set by the task", `reward_small` capped from 0.20 mL, the header "set by the task", and
    `task` on the start row and every line."""
    for kind, rewards, said, header in (
            ("animal", ANIMAL, "Reward sizes: the animal's (from testmonk's limits)",
             "reward sizes the animal's"),
            ("task", OWN, "Reward sizes: set by the task", "reward sizes set by the task")):
        folders = _declaring(tmp_path / kind, rewards, [_long(3)])
        service = _opened(folders)
        frame = _checked(service)
        rows = {row.name: row for row in frame.preflight.sizes}
        page = _start_page(frame)
        assert frame.preflight.reward_sizes == kind
        assert said in page, page
        assert "in mL until the Rust trial engine" in page, page
        assert header in _header(frame), _header(frame)
        if kind == "animal":
            assert list(rows) == ["reward_correct", "reward_big", "jackpot"]
            big = rows["reward_big"]
            assert (big.ml, big.maximum, big.unit, big.capped, big.uncapped_ml) == (
                0.6, 0.6, "mL", True, 0.7)
            assert (big.base, big.multiple, big.unused) == ("reward_correct", 2.0, 0.25)
            assert rows["reward_correct"].unused is None and not rows["reward_correct"].capped
            assert "reward_big 0.60 mL maximum 0.60 mL" in page, page
            assert "capped: asked 0.70 mL" in page, page
            assert "2 × reward_correct; its own 0.25 mL in the limits is unused" in page, page
            assert 'class="sz warn"' in fragments(frame, view())["preflight"]
        else:
            assert list(rows) == ["reward_correct", "reward_small"]
            assert (rows["reward_small"].ml, rows["reward_small"].capped,
                    rows["reward_small"].uncapped_ml) == (0.1, True, 0.2)
            assert "reward_correct 0.30 mL maximum 0.80 mL" in page, page

        _plays(service, ["right"] * 3)
        service.link.published.clear()
        _step(service, _start(acknowledged=(*UNKNOWN,)))
        frames = [f for f in service.link.published if getattr(f, "phase", None) == "running"]
        assert frames, "the run published its frames"
        for running in frames:
            assert running.reward_sizes == kind
            assert header in _header(running), _header(running)
        after = _step(service)
        assert after.reward_sizes == kind and header in _header(after)

        xcon = _xcon(folders)
        (start,) = [row for row in _jsonl(xcon / "runs.jsonl") if row["event"] == "start"]
        assert start["rewards"]["kind"] == kind
        lines = _jsonl(xcon / "trials.jsonl")
        assert len(lines) == 3 and {line["reward_sizes"] for line in lines} == {kind}


def test_the_header_says_changed_from_trial_n_after_a_task_amount_change(tmp_path):
    """§9: a person's change to a task's own amount marks the session from the first trial it
    applies to. Offered as trial 2 is built, it is staged at the boundary after it and applies from
    trial 4 (the lines say so): the header says "set by the task" before that and "set by the task,
    changed from trial 4" from that trial's frame on, between runs and in the next run too, though the
    amount is set back (the mark never clears)."""
    folders = _declaring(tmp_path, OWN, [_long(5)])
    service = _opened(folders)
    _checked(service)
    raised = SetParameter(by=JAKE, name="reward:reward_correct:ml", value=0.25)
    _plays(service, ["right"] * 5, {1: [raised]})
    service.link.published.clear()
    _step(service, _start(acknowledged=(*UNKNOWN,)))

    running = [f for f in service.link.published if getattr(f, "phase", None) == "running"]
    marked = [f.trial_index for f in running if f.task_amounts_changed_from is not None]
    assert marked and {f.task_amounts_changed_from for f in running
                       if f.task_amounts_changed_from is not None} == {4}
    for frame in running:
        words = _header(frame)
        if frame.task_amounts_changed_from is None:
            assert "reward sizes set by the task" in words and "changed" not in words, words
        else:
            assert "set by the task, changed from trial 4" in words, words
    after = _step(service)
    assert "set by the task, changed from trial 4" in _header(after)

    back = SetParameter(by=JAKE, name="reward:reward_correct:ml", value=0.30)
    _plays(service, ["right"] * 2, {0: [back]})
    _step(service, _start(acknowledged=(*UNKNOWN,)))
    assert "set by the task, changed from trial 4" in _header(_step(service))
    lines = _jsonl(_xcon(folders) / "trials.jsonl")
    assert [line.get("task_amounts_changed", False) for line in lines] == [False] * 3 + [True] * 4


# --- every cap on the warnings list -----------------------------------------------------------------


def _warnings_item(frame):
    (item,) = [item for item in frame.preflight.items if item.name == "warnings"]
    return item


def test_the_cap_warning_is_on_the_list_and_accepted_before_the_run(tmp_path):
    """§7 and §9: a capped size is a warning of the run's, asked in its pre-flight's `warnings`
    item -- the linked size naming the contrast it pays, a task's own amount loudly -- which a start
    that does not acknowledge the item is refused on, and a start that does writes into
    `warnings.jsonl` as accepted by the person, at the start, before the run's first trial; the
    frame's warnings list carries it. The design's delay past 10 s is on the list too (Task 2's
    `long-reward-delay`), though on the Python loop the delay itself fails the task checks."""
    from wl_xcon import warnlist

    for rewards, code, said in (
            (ANIMAL, warnlist.REWARD_CAPPED, CAPPED),
            (OWN, warnlist.REWARD_CAPPED, LOUD)):
        folders = _declaring(tmp_path / code.replace(" ", "-") / rewards[9:13], rewards,
                             [_long(2)])
        service = _opened(folders)
        item = _warnings_item(_checked(service))
        assert item.result == "unknown" and f"{code}: {said}" in item.said, item.said

        refused = _step(service, _start(acknowledged=tuple(
            name for name in UNKNOWN if name != "warnings")))
        assert refused.phase == "between_runs" and not _jsonl(_xcon(folders) / "trials.jsonl")
        assert not [row for row in _jsonl(_xcon(folders) / "warnings.jsonl")
                    if row["code"] == code]

        _plays(service, ["right"] * 2)
        after = _step(service, _start(acknowledged=(*UNKNOWN,)))
        rows = [row for row in _jsonl(_xcon(folders) / "warnings.jsonl") if row["code"] == code]
        assert [(row["detail"], row["how"], row["by"]["name"], row["run"]) for row in rows] == [
            (said, "start", "jake", 0)]
        assert (code, said) in {(row.code, row.detail) for row in after.warnings}
        assert len(_jsonl(_xcon(folders) / "trials.jsonl")) == 2

    delayed = ("Rewards('animal', (Size('reward_correct', delay_s=12.0),), 'reward_correct')")
    folders = _declaring(tmp_path / "delay", delayed, [_long(2)])
    frame = _checked(_opened(folders))
    assert "long-reward-delay: reward_correct's delay is 12 s, past 10 s" in _warnings_item(
        frame).said
    (checks,) = [item for item in frame.preflight.items if item.name == "task checks"]
    assert checks.result == "fail" and "Rust trial engine" in checks.said


def test_a_cap_appearing_between_trials_is_on_the_list_accepted_by_who_caused_it(tmp_path):
    """A cap that a person's change brings about between trials is on the warnings list as it
    appears, never refused: a multiple raised past the cap is accepted by the person who set it as
    they set it (`how` `set`); a base raised so the linked size caps is accepted at the boundary its
    table is built at, by nobody (`how` `boundary`), the change being a ceiling's. Each once."""
    from wl_xcon import warnlist

    calm = ("Rewards('animal', (Size('reward_correct'), Size('reward_big', base='reward_correct', "
            "multiple=1.5)), 'reward_correct', (BySchedule('every', 'reward_big', every=1),))")
    folders = _declaring(tmp_path, calm, [_long(6)])
    service = _opened(folders)
    item = _warnings_item(_checked(service))
    assert warnlist.REWARD_CAPPED not in item.said
    multiple = SetParameter(by=JAKE, name="reward:reward_big:multiple", value=2.0)
    _plays(service, ["right"] * 6, {1: [multiple]})
    _step(service, _start(acknowledged=(*UNKNOWN,)))
    rows = [row for row in _jsonl(_xcon(folders) / "warnings.jsonl")
            if row["code"] == warnlist.REWARD_CAPPED]
    assert [(row["detail"], row["how"], row["by"]["name"]) for row in rows] == [
        (CAPPED, "set", "jake")]

    lowered = ("Rewards('animal', (Size('reward_correct'), Size('reward_big', base='reward_correct', "
               "multiple=1.5)), 'reward_correct', (BySchedule('every', 'reward_big', every=1),))")
    folders = _declaring(tmp_path / "base", lowered, [_long(6)])
    service = _opened(folders)
    _checked(service)
    base = SetParameter(by=JAKE, name="reward_correct", value=0.50)
    _plays(service, ["right"] * 6, {1: [base]})
    _step(service, _start(acknowledged=(*UNKNOWN,)))
    rows = [row for row in _jsonl(_xcon(folders) / "warnings.jsonl")
            if row["code"] == warnlist.REWARD_CAPPED]
    said = "reward_big is capped at its maximum, 0.60 mL: 1.2 times reward_correct, not the 1.5 times set."
    assert [(row["detail"], row["how"], row["by"]) for row in rows] == [(said, "boundary", None)]
    lines = _jsonl(_xcon(folders) / "trials.jsonl")
    assert [line["rewards"][0]["capped"] for line in lines] == [False] * 3 + [True] * 3


def test_a_size_paying_no_dose_is_its_own_warning_and_every_entry_is_accepted_in_every_kind():
    """§7's "round down, record exact": on a kiosk lane's calibration a size below one dose pays
    nothing, its own warning (`reward pays no dose`), never refused; a capped one is `reward
    capped`; each in the order `sizes.warnings` says them, accepted in every session kind."""
    from wl_xcon import sizes, warnlist
    from wl_xcon.bounds import Bounds, Ceiling
    from wl_xcon.findings import SESSION_KINDS
    from wl_xcon.rewardrules import Pick
    from wl_xcon.task import Rewards, Size

    bounds = Bounds(subject="ab01", ceilings={
        "reward_correct": Ceiling(value=2.0, maximum=6.0, unit="doses"),
        "reward_big": Ceiling(value=4.0, maximum=6.0, unit="doses"),
        "reward_tiny": Ceiling(value=0.0, maximum=1.0, unit="doses")}, minima={})
    rewards = Rewards("animal", (Size("reward_correct"), Size("reward_tiny"),
                                 Size("reward_big", base="reward_correct", multiple=4.0),
                                 Size("reward_half", base="reward_tiny", multiple=2.0)),
                      "reward_correct")
    bounds = Bounds(subject="ab01", ceilings={
        **bounds.ceilings, "reward_half": Ceiling(value=0.0, maximum=1.0, unit="doses")},
        minima={})
    table = sizes.build(rewards, {}, bounds, Pick("reward_correct", "default"), ml_per_dose=0.05)
    entries = warnlist.of_sizes(table, rewards, bounds)
    assert [entry.detail for entry in entries] == list(sizes.warnings(table, rewards, bounds))
    assert [entry.code for entry in entries] == [
        warnlist.REWARD_NO_DOSE, warnlist.REWARD_CAPPED, warnlist.REWARD_NO_DOSE]
    assert all(entry.accepted_in == SESSION_KINDS for entry in entries)


# --- in a real browser: the polish rule -------------------------------------------------------------


#: **What the start page's sizes table and the header cut or overlap, measured**: each shown element
#: in either whose content is wider than it is, or whose right edge passes its box's or the window's;
#: each pair of a size row's words whose boxes overlap; and the page scrolling across.
_FLAWS = """() => {
  const found = [];
  const said = (node) => node.tagName.toLowerCase() + ' "' + node.textContent.trim().slice(0, 30) + '"';
  const shown = (node) => { const r = node.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
  const meet = (a, b) => a.left < b.right - 0.5 && b.left < a.right - 0.5 &&
    a.top < b.bottom - 0.5 && b.top < a.bottom - 0.5;
  for (const [outer, inner] of [['#pf-panel', '#reward-sizes'], ['#strip', '#strip']]) {
    const box = document.querySelector(outer).getBoundingClientRect();
    const held = document.querySelector(inner);
    if (!held || !shown(held)) { found.push(inner + ' is not shown'); continue; }
    for (const node of [held, ...Array.from(held.querySelectorAll('*'))].filter(shown)) {
      const rect = node.getBoundingClientRect();
      if (rect.right > box.right + 0.5 || rect.right > window.innerWidth + 0.5) {
        found.push(said(node) + ' leaves ' + outer);
      }
      if (node.clientWidth > 0 && node.scrollWidth > node.clientWidth + 1) {
        found.push(said(node) + ' is cut (' + node.scrollWidth + ' px in ' + node.clientWidth + ')');
      }
    }
  }
  for (const row of document.querySelectorAll('#reward-sizes .sz, #strip .rsz')) {
    const pieces = [];
    const walker = document.createTreeWalker(row, NodeFilter.SHOW_TEXT);
    for (let text = walker.nextNode(); text; text = walker.nextNode()) {
      if (!text.textContent.trim() || !shown(text.parentElement)) { continue; }
      const range = document.createRange();
      range.selectNodeContents(text);
      for (const r of range.getClientRects()) { pieces.push(['"' + text.textContent.trim().slice(0, 30) + '"', r]); }
    }
    for (let i = 0; i < pieces.length; i++) {
      for (let j = i + 1; j < pieces.length; j++) {
        if (meet(pieces[i][1], pieces[j][1])) { found.push(pieces[i][0] + ' overlaps ' + pieces[j][0]); }
      }
    }
  }
  if (document.documentElement.scrollWidth > window.innerWidth) { found.push('the page scrolls across'); }
  return found;
}"""


def test_the_sizes_table_and_header_fit_uncut_at_1024_1280_1440(rig):  # noqa: F811 -- the fixture
    """The start page's sizes table -- its label, the chair rig's line, and sizes with long names,
    a capped one in the warnings' color and a linked one whose own value is unused -- and the
    header's label at its longest ("set by the task, changed from trial 12345") are uncut and
    overlap nothing at each width; the page does not scroll across."""
    from test_page_browser import ONE_TASK, _between_runs, _sign_in
    from wl_xcon.link import Preflight, PreflightItem, SizeRow

    long = "reward_big_after_a_long_streak_of_correct_trials_in_the_crowded_block"
    sizes = (
        SizeRow("reward_correct", 0.35, 0.8, "mL", False, 0.35, None),
        SizeRow(long, 0.6, 0.6, "mL", True, 0.7, None, base="reward_correct", multiple=2.0,
                unused=0.25),
        SizeRow("jackpot", 0.3, 0.5, "mL", False, 0.3, None),
    )
    items = (PreflightItem("task checks", "pass", "planned.py passes its load-time checks"),)
    for kind, changed in (("animal", None), ("task", 12345)):
        rig.hub.offer(_between_runs(
            offered_tasks=ONE_TASK, reward_sizes=kind, task_amounts_changed_from=changed,
            preflight=Preflight("planned.py", items, reward_sizes=kind, sizes=sizes)))
        page = rig.browser_page()
        _sign_in(page)
        page.click('label[for="t-setup"]')
        page.wait_for_selector("#reward-sizes .sz")
        assert page.is_visible("#strip .rsz")
        if changed is not None:
            assert "set by the task, changed from trial 12345" in page.inner_text("#strip")
        for width in (1024, 1280, 1440):
            page.set_viewport_size({"width": width, "height": 900})
            page.wait_for_timeout(100)  # housekeeping: a layout after the resize
            assert page.evaluate(_FLAWS) == [], (kind, width)
        page.close()


from test_page_browser import rig  # noqa: E402,F401 -- the browser fixture, after the tests above
