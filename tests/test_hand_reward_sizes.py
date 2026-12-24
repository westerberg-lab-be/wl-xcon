"""The hand reward gives any size the session uses (XC-451; the reward structure plan's Task 10; its
design's §11 and §16, item 8, approved by the PI 2026-12-19).

- **The button gives the usual size by default**: a press naming no size pays `reward_correct` from
  the animal's limits, as REW-13 had it, whatever the trial's rule picks.
- **Any other size the session uses is one tap away**: a press may name one, which must be in the
  tables of the session's runs so far (between runs, the last run's), or it is refused, nothing
  given. Its amount is the size's now (`sizes.now`, why `"hand"`): an animal's size its value, a
  task's size its own amount, a linked size its base times its multiple, each capped at its maximum.
- **Recorded with its name**: the `controls.jsonl` row keeps `entry` and `ml` and gains the size's
  kind (`size_kind`: the row's own `kind` is the control's, `reward`), `uncapped_ml` and `capped`.
- **The press travels the console's whole path**: `wlx serve` parses it (`serve.parse_command`),
  the wire carries it (`link`), and the session's paused loop drains it into `_command`'s listed
  pass-through, which hands the size to `_manual_reward` with `held`.
- **The page shows the list** beside the button, each size with its amount now
  (`Telemetry.hand_sizes`, built by `Session.hand_sizes` at the boundary).

Every session here runs on the simulators. The new names are imported inside each test, so that
before they exist a test fails rather than erroring at collection.
"""

from __future__ import annotations

import pytest

from test_eased import _right
from test_reward_delivery import _limits
from test_taskd import (
    REWARD_CODE,
    _controls_rows,
    _Scripted,
    _scheduled_at_trial,
    _walled,
)
from wl_xcon.actor import Box
from wl_xcon.link import ManualReward, Pause, Resume

TASK_TEXT = "tasks/fixation_detection.py"
JAKE = Box("jake")


def _declared(folder, rewards: str, name: str = "declared.py"):
    """`tasks/fixation_detection.py` declaring `rewards` (Python source of a `Rewards`), with a rule
    that picks `jackpot` on every trial where the declaration has one, so a press that took the
    trial's pick would pay it. Engine test material, run only in the simulator."""
    from pathlib import Path

    from _sessions import fixture_text

    text = fixture_text(Path(TASK_TEXT).stem)
    text += ("\nimport dataclasses as _dataclasses\n"
             "from wl_xcon.task import ByChance, Rewards, Size\n"
             f"TASK = _dataclasses.replace(TASK, rewards={rewards})\n")
    path = Path(folder) / name
    path.write_text(text)
    return path


JACKPOT = ("Rewards('animal', (Size('reward_correct'), Size('jackpot')), 'reward_correct', "
           "(ByChance('lucky', 'jackpot', 1),))")
LINKED = ("Rewards('animal', (Size('reward_correct'), "
          "Size('reward_big', base='reward_correct', multiple=3.0)), 'reward_correct')")
OWN = ("Rewards('task', (Size('reward_correct', ml=0.2), Size('jackpot', ml=0.6)), "
       "'reward_correct')")


def _pressed(**body) -> ManualReward:
    """A press as the page sends it: parsed by `wlx serve` (`serve.parse_command`), then across
    the wire (`link`'s encoding), as `wlx taskd` drains it."""
    from wl_xcon import link, serve

    command = serve.parse_command({"kind": "reward", "by": "jake", **body})
    return link._decode_command(link._encode_command(command))


def _paused_press(tmp_path, rewards: str, *presses, trials: int = 4, after: int = 2):
    """A run of `trials` paused by a person after trial `after`; at the pause's first wait the
    page's `presses` arrive, and at its second a resume. Returns the session, run."""
    link = _Scripted(script={1: list(presses), 2: [Resume(by=Box("sam"))]}, step=10.0)
    session, wall = _walled(tmp_path, link, trials=trials,
                            task=str(_declared(tmp_path, rewards)), bounds=_limits())
    link.wall = wall
    session.world = lambda trial, values, index: _right(values)
    _scheduled_at_trial(link, session, after, Pause(by=JAKE))
    session.run()
    return session


def _hand_rows(session) -> list[dict]:
    return [row for row in _controls_rows(session) if row["kind"] == "reward"]


def _delivered(session) -> list[float]:
    return list(session.welfare.pump.delivered)


# --- the button: reward_correct by default ---------------------------------------------------------


def test_the_button_gives_reward_correct_by_default(tmp_path):
    """A press naming no size pays the animal's `reward_correct` at its value (0.15 mL here), never
    the trial's pick (every trial here picks the jackpot), and its row names it with its kind,
    its amount asked and whether it was capped."""
    session = _paused_press(tmp_path, JACKPOT, _pressed())

    row, = _hand_rows(session)
    assert (row["entry"], row["ml"], row["size_kind"], row["uncapped_ml"], row["capped"]) == (
        "reward_correct", 0.15, "animal", 0.15, False)
    assert row["where"] == "given while paused before trial 2"
    assert session.card.codes.count(REWARD_CODE) == 1
    # The trials paid the jackpot (0.35 mL); the press alone paid 0.15.
    assert sorted(set(_delivered(session))) == [0.15, 0.35]
    assert _delivered(session).count(0.15) == 1


# --- a named size the session uses -----------------------------------------------------------------


def test_a_named_size_the_session_uses_is_given_at_its_capped_amount_and_named(tmp_path):
    """In a task-defined session a press naming the task's `jackpot` pays the task's amount held to
    the animal's maximum: 0.6 mL asked, 0.5 mL paid, marked capped; charged and counted as a
    task's reward is, through the rig (`Rig.reward`, why `hand`), and recorded by name."""
    session = _paused_press(tmp_path, OWN, _pressed(size="jackpot"))

    row, = _hand_rows(session)
    assert (row["entry"], row["ml"], row["size_kind"], row["capped"]) == (
        "jackpot", 0.5, "task", True)
    assert row["uncapped_ml"] == pytest.approx(0.6)
    assert row["event_code"] == REWARD_CODE
    assert _delivered(session).count(0.5) == 1
    said = [said for kind, _, _, said in session.controls if kind == "reward"]
    assert said == ["0.5 mL of jackpot, given while paused before trial 2"]
    # Charged: what was commanded is the lines' fluid and the hand's.
    lines = [line["fluid_ml"] for line in _lines(session)]
    assert sum(lines) + 0.5 == pytest.approx(session.welfare.commanded)
    # Never a trial's: no line's rewards carry it.
    assert all(entry["why"] != "hand" for line in _lines(session) for entry in line["rewards"])


def _lines(session) -> list[dict]:
    import json

    return [json.loads(line) for line in
            (session.directory / "trials.jsonl").read_text().splitlines()]


# --- a size the session has not used ---------------------------------------------------------------


def test_a_size_the_session_has_not_used_is_refused_and_nothing_given(tmp_path):
    """`reward_small` is in the animal's limits but in no table of this session's runs, and
    `nonesuch` is nowhere: each press is refused with a sentence naming the sizes it uses, and
    nothing is strobed, charged, given or recorded. **Uses** is every run's so far during a run,
    and the last run's between runs: a size the first run used is given while the second run is
    paused, and refused once it is over."""
    session = _paused_press(tmp_path, JACKPOT, _pressed(size="reward_small"),
                            _pressed(size="nonesuch"))

    assert _hand_rows(session) == []
    assert REWARD_CODE not in session.card.codes
    assert 0.05 not in _delivered(session)
    refused = [why for name, _, why in session.refusals if name == "reward"]
    assert refused == [
        "'reward_small' is no size this session uses (it uses jackpot, reward_correct), and "
        "a hand reward gives only one of those; no reward was given",
        "'nonesuch' is no size this session uses (it uses jackpot, reward_correct), and "
        "a hand reward gives only one of those; no reward was given",
    ]

    # A second run of a task that declares only `reward_correct`: paused, the first run's jackpot
    # is still one the session uses; between runs, only the last run's sizes are.
    plain = _declared(tmp_path, "Rewards('animal', (Size('reward_correct'),), 'reward_correct')",
                      name="plain.py")
    session.spec.task = str(plain)
    session.link.script = {len(session.link.waits) + 1: [_pressed(size="jackpot")],
                           len(session.link.waits) + 2: [Resume(by=Box("sam"))]}
    _scheduled_at_trial(session.link, session, 1, Pause(by=JAKE))
    before = session.welfare.commanded
    session.run()
    row, = _hand_rows(session)
    assert (row["entry"], row["ml"]) == ("jackpot", 0.35)

    session.service, session.phase = True, "between_runs"
    assert set(session.sizes_used) == {"reward_correct"}
    given = session.welfare.commanded
    session._manual_reward(JAKE, 9, held=False, size="jackpot")
    assert session.welfare.commanded == given > before
    assert session.refusals[-1][2] == (
        "'jackpot' is no size this session uses (it uses reward_correct), and a hand reward "
        "gives only one of those; no reward was given")


# --- a linked size ---------------------------------------------------------------------------------


def test_a_linked_size_by_hand_pays_its_capped_amount(tmp_path):
    """`reward_big` is three times `reward_correct` (0.15 mL): 0.45 mL asked, held to its maximum of
    0.40 mL, paid 0.40 and recorded capped, with the amount asked."""
    session = _paused_press(tmp_path, LINKED, _pressed(size="reward_big"))

    row, = _hand_rows(session)
    assert (row["entry"], row["ml"], row["size_kind"], row["capped"]) == (
        "reward_big", 0.4, "animal", True)
    assert row["uncapped_ml"] == pytest.approx(0.45)
    assert _delivered(session).count(0.4) == 1


# --- the held pass-through carries the size --------------------------------------------------------


def test_the_held_pass_through_carries_the_size(tmp_path):
    """`_command`'s listed pass-through hands the press's size to `_manual_reward` with `held`: the
    jackpot named on the page is the jackpot given, in the pause it was drained in. A press during
    a run but not drained by the held loop is given too since the PI's ruling R-A (2026-12-21), at
    its size; and the wire and `wlx serve` carry the size, a press without one carrying none."""
    from wl_xcon import serve

    session = _paused_press(tmp_path, JACKPOT, _pressed(size="jackpot"))

    row, = _hand_rows(session)
    assert (row["entry"], row["ml"], row["size_kind"]) == ("jackpot", 0.35, "animal")
    assert row["where"] == "given while paused before trial 2"

    assert _pressed(size="jackpot") == ManualReward(by=Box("jake"), size="jackpot")
    assert _pressed() == ManualReward(by=Box("jake"))
    assert ManualReward(by=Box("jake")).size is None
    for bad in (3, "", " " * 3, "x" * 201, ["jackpot"], True):
        with pytest.raises(serve.BadCommand):
            serve.parse_command({"kind": "reward", "by": "jake", "size": bad})

    # Not held (R-A): given all the same, at the size it names, between trials.
    session.phase, session.paused_at, session.stopped_because = "running", None, ""
    given = session.welfare.commanded
    session._command(_pressed(size="jackpot"), 7, held=False)
    assert session.welfare.commanded == pytest.approx(given + 0.35)
    assert _hand_rows(session)[-1]["where"] == "given between trials, before trial 7"


# --- the frame: the list beside the button ---------------------------------------------------------


def test_the_frame_carries_each_size_and_its_amount_while_a_hand_reward_can_be_given(tmp_path):
    """`Telemetry.hand_sizes` lists each size the session uses that the button does not already
    give, with its amount now and whether it is capped, on every frame published while a press
    is taken -- during a run, paused or not, since the PI's ruling R-A (2026-12-21), or between
    runs -- across the wire; none at a run's first boundary, before any table names a size."""
    from wl_xcon import link

    session = _paused_press(tmp_path, OWN)

    paused = [frame for frame in session.link.published if frame.paused_at is not None]
    running = [frame for frame in session.link.published
               if frame.paused_at is None and frame.phase == "running"]
    want = (link.HandSize("reward_correct", 0.2, False), link.HandSize("jackpot", 0.5, True))
    assert paused and all(frame.hand_sizes == want for frame in paused)
    assert running and all(frame.hand_sizes in ((), want) for frame in running)
    assert any(frame.hand_sizes == want for frame in running)
    assert link.decode(link.encode(paused[-1])).hand_sizes == want

    session.service, session.phase = True, "between_runs"
    assert session.hand_sizes() == (("reward_correct", 0.2, False), ("jackpot", 0.5, True))
