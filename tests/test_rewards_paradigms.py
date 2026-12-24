"""**Rewards and tokens beside a task's identity and its configs** (the merge of the paradigms build
after the reward structure's, 2026-12-23): what neither build's own tests could see.

- A config may set a token setting its task declares, as any of its settings, and the run's bank
  reads it; a config naming a reward setting or a size is left out of the offer, since a person sets
  those at the rig alone (the reward structure's REW-11; the paradigms design's "never a bounded
  or welfare-capped setting").
- A run that pays by its task's own declaration is recorded under the task's declared name, with its
  config, beside `rewards` and `tokens`; a resumed session finds the task's file by `task_file`.
- The library's index describes a task declaring rewards and tokens, and its version moves with its
  rewards and not with its name.
- A start naming a config meets every guard of the welfare-listed `Service._route`, as one without.
- A kiosk's approval page builds a lane's sizes at the kiosk's calibration, and takes its kept
  pre-flight again when a size is added beside the animal's limits.
- The start page shows the configs, the sizes and the ask for a missing one together, uncut.
"""

from __future__ import annotations

import json

import pytest

from test_kiosk_paradigms import _assigned
from test_kiosk_paradigms import _opened as _kiosk_opened
from test_rig_names import _declaring
from test_start_block import JAKE, UNKNOWN, VALUES, _jsonl, _start, _step, _xcon
from test_token_exchange import _controls, _opened, _plays, _run, _stage, _token_task
from wl_xcon import library, preflight
from wl_xcon.cli import _load_task
from wl_xcon.declarations import content_hash
from wl_xcon.link import CheckRun, ResumeSession
from wl_xcon.task import TOKENS_MAX_BALANCE

SESSION = "2027-01-14_01"
CONFIG = '''"""A config of the test's token task."""

from wl_xcon.library import Config

CONFIG = Config(name={name!r}, task="token_saver", title="Short row",
                purpose="A row of few tokens.", settings={settings!r})
'''


def _saver(tmp_path, **configs) -> tuple:
    """The token task in `search.py`, declaring the name `token_saver`, a title and a code, with
    `configs`, each its settings by its name."""
    folders = _token_task(tmp_path, [_stage("Long", 30)], triggers="(EveryN(30),)")
    path = folders[1] / "search.py"
    path.write_text(_declaring(path.read_text(), name="token_saver", title="Save tokens", code=217))
    for name, settings in configs.items():
        config = folders[1] / "token_saver" / f"{name}.py"
        config.parent.mkdir(exist_ok=True)
        config.write_text(CONFIG.format(name=name, settings=settings))
    return folders


def _run_rows(folders, event: str) -> list[dict]:
    return [row for row in _jsonl(_xcon(folders) / "runs.jsonl") if row["event"] == event]


def test_a_config_sets_a_token_setting_and_the_runs_bank_reads_it(tmp_path):
    """Picked on the start page, its values sent as the page sends them: the bank holds the config's
    three tokens at most, not the declaration's ten; and the start row names the task by its
    declared name, its code and config, beside the reward and token declarations."""
    folders = _saver(tmp_path, short_row={TOKENS_MAX_BALANCE: 3})
    service = _opened(folders)
    checked = _step(service, CheckRun(by=JAKE, task="search.py", values=dict(VALUES), plan="train"))
    (offered,) = checked.preflight.configs
    assert offered.settings == {TOKENS_MAX_BALANCE: 3} and checked.preflight.configs_unread == ()
    assert [shown.name for shown in offered.params] == [TOKENS_MAX_BALANCE]
    assert [size.name for size in checked.preflight.sizes] == [
        "reward_correct", "jackpot", "reward_token"]

    _plays(service, ["right"] * 4)
    _step(service, _start(acknowledged=(*UNKNOWN,), config="short_row",
                          values={**VALUES, **offered.settings}))

    (start,) = _run_rows(folders, "start")
    assert (start["task"], start["task_file"], start["task_code"], start["config"]) == (
        "token_saver", str(folders[1] / "search.py"), 217, "short_row")
    assert start["config_settings"] == {TOKENS_MAX_BALANCE: 3}
    assert TOKENS_MAX_BALANCE not in [row["name"] for row in start["config_changed"]]
    assert start["rewards"]["default"] == "reward_correct" and start["tokens"]["class"] == "Tokens"
    lines = _jsonl(_xcon(folders) / "trials.jsonl")
    assert [line["tokens"]["end"] for line in lines] == [2, 3, 3, 3]
    (end,) = _run_rows(folders, "end")
    assert end["tokens_held"] == 3
    assert TOKENS_MAX_BALANCE not in [row["name"] for row in end["config_changed"]]


@pytest.mark.parametrize("key, value", [("reward:jackpot:multiple", 2.0), ("jackpot", 0.3),
                                        ("reward:tokens:gain:correct", 2)])
def test_a_config_naming_a_reward_setting_or_a_size_is_left_out_and_refused(tmp_path, key, value):
    """A config never sets what an animal is paid: one naming a size, or a reward setting, is left
    out of the offer with a line naming it, and a start naming it is refused, no run started."""
    folders = _saver(tmp_path, richer={key: value})
    service = _opened(folders)

    checked = _step(service, CheckRun(by=JAKE, task="search.py", values=dict(VALUES), plan="train"))
    frame = _step(service, _start(acknowledged=(*UNKNOWN,), config="richer"))

    assert checked.preflight.configs == ()
    (line,) = checked.preflight.configs_unread
    assert line.startswith("tasks/token_saver/richer.py: ") and repr(key) in line
    assert repr(key) in frame.refusals[-1].why and frame.run_index is None
    assert not (_xcon(folders) / "runs.jsonl").exists()


@pytest.mark.parametrize("old_row", [False, True], ids=["task_file", "a row before it"])
def test_a_resumed_session_finds_the_last_runs_sizes_by_its_task_file(tmp_path, old_row):
    """A start row's `task` is the declared name since the paradigms build, no path, so the sizes a
    hand reward may name after a restart come from the task at `task_file`; a row written before it
    has none, its `task` being the path, and gives the same sizes (the join review's m2)."""
    folders = _saver(tmp_path)
    service = _opened(folders)
    _run(service, ["right"] * 2)
    assert set(service.session.sizes_used) == {"reward_correct", "jackpot", "reward_token"}
    if old_row:
        runs = _xcon(folders) / "runs.jsonl"
        rows = _jsonl(runs)
        for row in rows:
            if row["event"] == "start":
                row["task"] = row.pop("task_file")
        runs.write_text("".join(json.dumps(row) + "\n" for row in rows))

    from test_start_block import _service

    second = _service(folders)
    _step(second)
    resumed = _step(second, ResumeSession(by=JAKE, session_id=SESSION))

    assert resumed.phase == "between_runs", (resumed.refusals, resumed.stranded)
    assert [name for name, _, _ in second.session.hand_sizes()] == ["jackpot", "reward_token"]
    assert _controls(folders, "tokens_lost") == []


def test_the_index_describes_a_task_declaring_rewards_and_tokens(tmp_path):
    """`wlx describe` lists its token settings with the rest and its config; its version is the
    content hash, which a change of name leaves and a change of its rewards moves."""
    folders = _saver(tmp_path, short_row={TOKENS_MAX_BALANCE: 3})
    path = folders[1] / "search.py"
    (tmp_path / "library.bib").write_text("")

    index = library.describe(library.library_root(path), references=tmp_path / "library.bib",
                             allocation=None, earlier=None)

    (task,) = [entry for entry in index["tasks"] if entry["name"] == "token_saver"]
    settings = {row["name"]: row for row in task["settings"]}
    assert (settings[TOKENS_MAX_BALANCE]["start"], settings[TOKENS_MAX_BALANCE]["low"]) == (10, 1)
    assert not [name for name in settings if name.startswith("reward")]
    assert [config["name"] for config in task["configs"]] == ["short_row"]
    json.dumps(index)
    was = content_hash(_load_task(path))
    assert task["version"] == was
    path.write_text(path.read_text().replace('"token_saver"', '"token_keeper"'))
    assert content_hash(_load_task(path)) == was
    path.write_text(path.read_text().replace("Size('jackpot')", "Size('jackpot', delay_s=0.5)"))
    assert content_hash(_load_task(path)) != was


def test_a_start_naming_a_config_meets_the_routes_guards(tmp_path):
    """Beside an open kiosk a start naming a config is refused by `Service._route`, in the words it
    refuses one naming none with, and reads no config."""
    from wl_xcon.link import StartRun

    _, service = _kiosk_opened(tmp_path)
    said = []
    for config in (None, "standard"):
        _step(service, StartRun(by=JAKE, task="first_file.py", values={}, trials=1,
                                acknowledged=(), plan=None, config=config))
        said.append(service.refusals[-1].why)

    assert "approved assignment" in said[0] and said[0] == said[1]


def test_only_routed_hands_the_route_a_command():
    """`Service._route`, welfare-listed, knows nothing of configs: handed a start naming one, it would
    start the run with none, silently (the join review's m3). So nothing but `_routed`, and the
    `_start_from_config` it sends such a start by, names it, and `_routed` alone names that; asked
    of the parser, over the package."""
    import ast
    from pathlib import Path

    import wl_xcon

    named = {"_route": set(), "_start_from_config": set()}
    for path in sorted(Path(wl_xcon.__file__).parent.glob("*.py")):
        for within in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(within, (ast.FunctionDef, ast.AsyncFunctionDef)):
                for node in ast.walk(within):
                    if isinstance(node, ast.Attribute) and node.attr in named:
                        named[node.attr].add(f"{path.stem}.{within.name}")

    assert named == {"_route": {"service._routed", "service._start_from_config"},
                     "_start_from_config": {"service._routed"}}


def test_a_kiosks_approval_page_takes_its_pre_flight_again_when_a_size_is_added(tmp_path):
    """The page's kept pre-flight builds the lane's sizes in doses at the kiosk's calibration, as the
    lane will, so its task checks pass; and a size added beside the animal's limits takes it again,
    here one the limits file defines too, which no lane opens on."""
    from wl_xcon.sizes import ADDED

    cage, service = _kiosk_opened(tmp_path)
    before = _assigned(service, "ab01")
    (checked,) = [item for item in before.checks if item.name == preflight.TASK_CHECKS]
    assert checked.result == preflight.PASS and before.checks_said == ""

    (cage.subjects / "ab01" / ADDED).write_text(json.dumps({
        "name": "reward_correct", "value": 1.0, "maximum": 2.0, "unit": "doses",
        "by": {"kind": "box", "name": "ana"}, "at": cage.clock.wall() - 60, "run": None,
        "warned_high": False}) + "\n")

    assert "'reward_correct' is in" in _assigned(service, "ab01").checks_said


def test_the_start_page_fits_the_configs_the_sizes_and_the_ask_together(rig):  # noqa: F811
    """The PI's polish rule, on the start page both builds add to: a config picked, one left out, a
    size table and the ask for a missing size at once, at each width, nothing cut or overlapping."""
    from test_missing_size_page import _FLAWS as _ASK_FLAWS
    from test_missing_size_page import ITEMS, MISSING
    from test_page_browser import (
        _ACROSS, _BAR_CROWDED, _NAME_OVERRUNS, LONGEST_CONFIG_TITLE, ONE_TASK, _between_runs,
        _configs_shown, _sign_in,
    )
    from test_reward_console import _FLAWS as _SIZE_FLAWS
    from wl_xcon.link import SizeRow

    rig.hub.offer(_between_runs(offered_tasks=ONE_TASK))
    page = rig.browser_page()
    _sign_in(page)
    _configs_shown(rig, page, preflight=dict(
        items=ITEMS, missing=MISSING, missing_unit="mL", reward_sizes="animal",
        configs_unread=("tasks/planned/old.py: it names 'fix_holdd', which the task does not "
                        "declare as a setting",),
        sizes=(SizeRow("reward_correct", 0.35, 0.8, "mL", False, 0.35, None),)))
    page.select_option("#config-sel", "gentle_start")
    page.click('label[for="t-setup"]')
    page.wait_for_selector("#reward-sizes .sz")
    page.wait_for_selector("#ask-sizes .ask")
    for width in (1024, 1280, 1440):
        page.set_viewport_size({"width": width, "height": 900})
        page.wait_for_timeout(100)  # housekeeping: a layout after the resize
        assert page.evaluate(_SIZE_FLAWS) == [], width
        assert page.evaluate(_ASK_FLAWS) == [], width
        assert page.evaluate(_NAME_OVERRUNS, [[".controlbar"], [LONGEST_CONFIG_TITLE]]) == [], width
        assert page.evaluate(_BAR_CROWDED, [".controlbar"]) == [], width
        assert page.evaluate(_ACROSS) == [], width


from test_page_browser import rig  # noqa: E402,F401 -- the browser fixture, after the tests above
