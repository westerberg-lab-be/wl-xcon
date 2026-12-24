"""**Each animal's controls** (the kiosk plan's Task 9; the design §5.2's "Per-animal control" and §5.5,
and §5.9's items 4, 5 and 6, the PI's welfare review in the UI of 2026-12-06):

- **Item 4, approved as written: an edit addressed to one animal is checked against that animal's own
  bounds only.** A command for one lane is sent inside `link.ToLane`, naming its animal, and handed to
  that lane's `Session` at the boundary it is parked at, so `Session.set` judges it against the lane's
  bounds, as it judges a rig's, and it applies from that animal's next trial. A kiosk refuses a
  session command that names no animal.
- **Item 5, approved as written: each animal has its own stops** -- by clock, trial count or fluid,
  the lane's own `Session._ends` -- **and its own pause and stop**, the kiosk's lane state, never its
  `Session`'s pause, which would hold every animal. **No duration bound** cage-side. **A trial that
  ended `animal_changed` never counts toward a lane's trial-count stop; one that ended `left` does**
  (the controller's ruling from the PI's "counts for neither").
- **Item 6, changed by the PI: a manual reward is charged to the animal the camera sees at the spout,
  or recorded unattributed when it sees none or cannot tell which**, never to an animal it is
  addressed to: a kiosk's manual reward names no animal, and a lane's `Session` refuses one of its own.
- **A kiosk reward is never a dose count handed to `Welfare.deliver` as mL** (the controller's ruling
  on Task 8's concern 1): doses turn into mL through the pump's calibration record (the plan's Task
  11): a manual reward is the setting's doses, charged to no lane, and a lane's trial reward its own
  doses, charged to it; with the record gone, a lane's reward raises `kiosk.Uncalibrated`, nothing
  given and nothing charged. `tests/test_kiosk_doses.py` has the rest.
- **An assignment edited mid-session** (`link.EditAssignment` inside a `ToLane`) is proposed as a new
  version: its settings are staged for the lane's next trial and the version is recorded in the
  lane's `config.json`, so the animal's next kiosk session carries on from it (the controller's
  ruling for Tasks 9 and 14); a change to its task, plan, stage or run length waits for its next
  session.
- **XC-689: a plain lane's run length is its assignment's `trials`**, a console setting, its default
  an engineering default.

Lanes are turned one pass at a time with `Kiosk.turn`, binding no one, as `Kiosk.step` turns the lane
of the animal bound at each boundary (the plan's Task 10, `tests/test_kiosk_binding.py`); so most of
these tests open their lanes with nobody at the screen. Each lane plays a scripted world
(`_cage.Played`: the fixture's held-dot trial answered as written), on the simulated cage
(`tests/_cage.py`).
"""

from __future__ import annotations

import dataclasses
import json
from pathlib import Path

import msgpack
import pytest

import _cage
from test_kiosk_lanes import _at, _bounds, _opened, _rows, _runs
from test_kiosk_open import _service
from test_service import BY, _refused, _Script, _start, _step
from test_service import _open as _rig_open
from test_service import _service as _rig_service
from wl_xcon import actor as actors
from wl_xcon import assignment, kiosk, link, welfare
from wl_xcon import service as kiosk_service
from wl_xcon.run import Interrupted
from wl_xcon.task import Outcome

#: The animals' fixture task's own `target_window`, as each lane's run starts with it.
WINDOW = 3.0


class _Hook:
    """**A lane's `each_frame_also`**: ends each of the lane's next trials, on its first frame, as
    `owed` says, with an `Interrupted` built once, as the kiosk's watch will (the plan's Call 3)."""

    def __init__(self) -> None:
        self.owed: list[Outcome] = []
        self._ends = {outcome: Interrupted(outcome)
                      for outcome in (Outcome.ANIMAL_CHANGED, Outcome.LEFT)}

    def __call__(self, frame: int) -> None:
        if self.owed:
            raise self._ends[self.owed.pop(0)]


def _scripted(service, touches: dict | None = None) -> dict[str, _Hook]:
    """Every lane opened from now on plays a scripted world: its animal touches what `touches` says
    (the distractor by default: no reward) on each trial's second frame. Returns each lane's hook,
    by animal, as its lane opens."""
    parts = service.kiosk.parts
    hooks: dict[str, _Hook] = {}

    def session(kiosk_, animal, *args, **kwargs):
        built = parts.session(kiosk_, animal, *args, **kwargs)
        touched = (touches or {}).get(animal, "distractor")
        built.world = lambda trial, values, index: _cage.Played(touched, at=2)
        built.each_frame_also = hooks.setdefault(animal, _Hook())
        return built

    service.kiosk.lanes_from(dataclasses.replace(parts, session=session))
    return hooks


def _cage_of(tmp_path, script, touches=None, animals=None):
    """A kiosk on `script`, each lane scripted (`_scripted`), and both animals' lanes open by 5 s
    unless `script` says otherwise."""
    cage, service = _opened(tmp_path, script, animals)
    hooks = _scripted(service, touches)
    return cage, service, hooks


def _both(tmp_path, touches=None, animals=None):
    """Both animals' lanes open, ab01's at 5 s and cd02's at 10 s, with nobody at the screen: since
    the kiosk plan's Task 10 a boundary runs the trial of the animal there, and these tests turn
    each lane by hand (`Kiosk.turn`), binding no one."""
    cage, service, hooks = _cage_of(tmp_path, [], touches, animals)
    for animal, at in (("ab01", 5.0), ("cd02", 10.0)):
        cage.clock.advance(max(0.0, at - cage.clock()))
        assert service.kiosk.open_lane(animal, cage.clock.wall()) is not None
    assert sorted(service.kiosk.lanes) == ["ab01", "cd02"]
    return cage, service, hooks


def _lines(lane) -> list[dict]:
    """The lane's trial lines: its `trials.jsonl` but its gap rows (the kiosk plan's Task 14)."""
    path = lane.session.directory / "trials.jsonl"
    rows = [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []
    return [row for row in rows if row.get("kind") != "gap"]


def _starts(lane) -> list[dict]:
    path = lane.session.directory / "trial_starts.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def _lane_refusals(lane) -> list[str]:
    return [why for _, _, why in lane.session.refusals]


def _to(animal: str, command) -> link.ToLane:
    return link.ToLane(animal=animal, command=command)


# --- item 4: edits to one animal --------------------------------------------------------------------


def test_an_edit_to_one_animal_is_checked_against_its_bounds_only(tmp_path):
    """A reward of 3 doses is within cd02's ceiling (4) and over ab01's (2). Sent to ab01, it is
    refused against ab01's bounds, and the refusal is in ab01's record; sent to cd02, it is staged and
    applies at cd02's next trial. Neither touches the other's value or ceiling."""
    cage, service, _ = _cage_of(tmp_path, [])
    _bounds(cage, "ab01", '"reward_correct": Ceiling(value=1, maximum=2, unit="doses")')
    _bounds(cage, "cd02", '"reward_correct": Ceiling(value=1, maximum=4, unit="doses")')
    for animal, at in (("ab01", 5.0), ("cd02", 10.0)):
        assert service.kiosk.open_lane(animal, at) is not None
    a, b = service.kiosk.lanes["ab01"], service.kiosk.lanes["cd02"]

    _step(service, _to("ab01", link.SetParameter("reward_correct", 3.0, BY)),
          _to("cd02", link.SetParameter("reward_correct", 3.0, BY)))

    (refused,) = _lane_refusals(a)
    assert "reward_correct" in refused and "2" in refused, refused
    refusals = [json.loads(line) for line in (a.session.directory / "refusals.jsonl")
                .read_text().splitlines()]
    assert [row["name"] for row in refusals] == ["reward_correct"]
    assert _lane_refusals(b) == []
    assert service.kiosk.turn("cd02") and service.kiosk.turn("ab01")
    assert b.session.spec.bounds.value("reward_correct") == 3.0
    assert a.session.spec.bounds.value("reward_correct") == 1.0
    assert b.session.spec.bounds.ceilings["reward_correct"].maximum == 4
    assert a.session.spec.bounds.ceilings["reward_correct"].maximum == 2
    assert a.session.spec.bounds is not b.session.spec.bounds


def test_an_edit_applies_from_that_animals_next_trial(tmp_path):
    """A setting sent to ab01 between its trials plays from its very next trial, and cd02's trials
    keep their own. An assignment edited mid-session is proposed as a new version, unapproved, its
    settings staged the same way, and the lane's `config.json` records the version it now runs under,
    so its next kiosk session carries on from it; `assignment_edit` says so in the session log."""
    cage, service, _ = _both(tmp_path)
    kiosk_ = service.kiosk
    a, b = kiosk_.lanes["ab01"], kiosk_.lanes["cd02"]
    assert kiosk_.turn("ab01") and kiosk_.turn("cd02")

    _step(service, _to("ab01", link.SetParameter("target_window", 4.0, BY)))
    assert kiosk_.turn("ab01") and kiosk_.turn("cd02")

    _step(service, _to("ab01", link.EditAssignment("ab01", {"values": {"target_window": 5.0}},
                                                  BY)))
    assert kiosk_.turn("ab01") and kiosk_.turn("cd02")

    assert [line["params"]["target_window"] for line in _lines(a)] == [WINDOW, 4.0, 5.0]
    assert [line["params"]["target_window"] for line in _lines(b)] == [WINDOW] * 3
    held = assignment.load(cage.subjects, "ab01")
    assert (held.version, held.values, held.approved) == (2, {"target_window": 5.0}, False)
    config = json.loads((a.session.directory / "config.json").read_text())
    assert config[assignment.CONFIG_KEY] == assignment.recorded(held)
    assert assignment.load(cage.subjects, "cd02").version == 1
    (row,) = _rows(cage, "assignment_edit")
    assert (row["animal"], row["version"], row["was"], row["applies"]) == (
        "ab01", 2, 1, "next_trial")
    assert row["fields"] == ["values"] and row["by"] == {"kind": "box", "name": "jake"}


def test_an_edit_of_a_lanes_run_waits_for_its_next_session(tmp_path):
    """An assignment edit that changes the run itself -- its task, plan, stage or length -- cannot
    change a run under way: it is proposed for the animal's next session, the lane plays on as it
    was, and its `config.json` keeps the version it runs under, so the next session starts afresh
    from the new one."""
    cage, service, _ = _both(tmp_path)
    a = service.kiosk.lanes["ab01"]
    before = json.loads((a.session.directory / "config.json").read_text())

    _step(service, _to("ab01", link.EditAssignment("ab01", {"trials": 50}, BY)))

    assert assignment.load(cage.subjects, "ab01").trials == 50
    assert json.loads((a.session.directory / "config.json").read_text()) == before
    (row,) = _rows(cage, "assignment_edit")
    assert (row["version"], row["applies"], row["fields"]) == (2, "next_session", ["trials"])
    assert service.kiosk.turn("ab01")
    (start,) = _runs(a.session.directory)
    assert start["trials"] == assignment.PLAIN_TRIALS


def test_an_edit_its_lane_refuses_proposes_nothing(tmp_path):
    """An assignment edit whose settings the lane refuses is refused whole: no version is proposed,
    nothing is staged and nothing is recorded as edited; one naming another animal than its lane's,
    or changing nothing, is refused too."""
    cage, service, _ = _both(tmp_path)
    a = service.kiosk.lanes["ab01"]

    frame = _step(service, _to("ab01", link.EditAssignment(
        "ab01", {"values": {"target_window": "wide"}}, BY)))
    assert any("target_window" in why for why in _refused(frame)), _refused(frame)
    frame = _step(service, _to("ab01", link.EditAssignment(
        "cd02", {"values": {"target_window": 5.0}}, BY)))
    assert any("cd02" in why and "ab01" in why for why in _refused(frame)), _refused(frame)
    frame = _step(service, _to("ab01", link.EditAssignment("ab01", {"values": {}}, BY)))
    assert any("changes nothing" in why for why in _refused(frame)), _refused(frame)

    assert assignment.load(cage.subjects, "ab01").version == 1
    assert assignment.load(cage.subjects, "cd02").version == 1
    assert _rows(cage, "assignment_edit") == []
    assert service.kiosk.turn("ab01")
    assert [line["params"]["target_window"] for line in _lines(a)] == [WINDOW]


def test_an_unaddressed_value_command_is_refused_in_a_kiosk(tmp_path):
    """A kiosk takes a session command only inside a lane command naming its animal (the plan's
    Call 5): sent bare, a setting, a stop, a pause or a schedule is refused, saying so, and no lane
    hears it. A lane command for an animal with no lane is refused, naming it."""
    cage, service, _ = _both(tmp_path)

    frame = _step(service, link.SetParameter("reward_correct", 2.0, BY), link.Pause(by=BY),
                  link.Stop(by=BY), link.ScheduleStop(kind="trials", value=1, by=BY))
    said = _refused(frame)
    assert len(said) == 4 and all("name the animal" in why for why in said), said
    frame = _step(service, _to("ef03", link.Pause(by=BY)))
    assert any("ef03" in why and "no lane" in why for why in _refused(frame)), _refused(frame)

    for lane in service.kiosk.lanes.values():
        assert lane.state == "running"
        assert lane.session.spec.bounds.value("reward_correct") == 1.0
        assert lane.session.scheduled_stop is None
        assert _lane_refusals(lane) == []
    assert _rows(cage, "lane_paused") == [] and _rows(cage, "lane_stopped") == []


def test_a_draft_to_judge_in_a_kiosk_is_dropped_never_refused(tmp_path):
    """A page's draft to judge (`link.Judge`, the setting drawings' Call 3) is **not a command**:
    with no session open it is dropped with no refusal row, since nothing was asked of a run and
    no one sent it. A kiosk opens no session of one animal, so with one open a draft is dropped
    alike -- never refused as a command that names no animal -- and no lane hears it."""
    cage, service, _ = _both(tmp_path)
    draft = link.Judge(asker="0123456789abcdef", seq=1, changes=(
        link.SetParameter("reward_correct", 2.0, link.DRAFT),))

    frame = _step(service, draft)

    assert _refused(frame) == [], _refused(frame)
    assert service.session is None
    for lane in service.kiosk.lanes.values():
        assert lane.state == "running"
        assert lane.session.spec.bounds.value("reward_correct") == 1.0
        assert _lane_refusals(lane) == []


def test_a_lane_command_with_no_kiosk_open_is_refused(tmp_path):
    """With no kiosk open there is no lane: a lane command is refused on the idle feed, saying so,
    and a session that is not a kiosk's refuses one as a command it does not act on, never faulting
    on it."""
    cage = _cage.Cage(tmp_path, [_cage.Animal("ab01")], [])
    service = _service(cage)

    frame = _step(service, _to("ab01", link.Stop(by=BY)))

    assert _refused(frame) == [kiosk_service.NO_KIOSK]
    assert service.kiosk is None and service.session is None
    _, service, _ = _both(tmp_path / "kiosk")
    a = service.kiosk.lanes["ab01"]
    a.session._command(_to("cd02", link.Stop(by=BY)), a.boundary)
    (why,) = _lane_refusals(a)
    assert "'lane' command is not one this session acts on" in why, why
    assert a.session.stopped_because == ""


def test_a_lane_command_during_a_rig_run_is_refused_and_the_run_goes_on(tmp_path):
    """A one-animal session's run has no lanes: a lane command drained during it is refused on its
    feed, saying no kiosk is open -- never kept for after the run, as a service command is -- and
    the run plays to its end."""
    script = _Script({3: [_to("ab01", link.Stop(by=BY))]})
    service = _rig_service(tmp_path, link=script)
    _step(service, _rig_open())

    frame = _step(service, _start(trials=3))

    assert (frame.phase, frame.stop_kind) == ("between_runs", "completed")
    assert _refused(frame) == [kiosk_service.NO_KIOSK]


def test_a_lane_command_crosses_the_wire_whole():
    """`ToLane` on the wire (`"lane"`): its animal and its command, decoded by the command's own
    rule. A lane command inside a lane command, one for the service rather than a lane, an animal
    that is no animal ID or a command that is no map is refused."""
    sent = _to("ab01", link.SetParameter("target_window", 4.0, BY))
    assert link._decode_command(link._encode_command(sent)) == sent
    stop = _to("cd02", link.ScheduleStop(kind="trials", value=3, by=BY))
    assert link._decode_command(link._encode_command(stop)) == stop
    inner = {"kind": "stop", "by": {"kind": "box", "name": "jake"}}
    for data in ({"kind": "lane", "animal": "AB 01", "command": inner},
                 {"kind": "lane", "animal": "ab01", "command": "stop"},
                 {"kind": "lane", "animal": "ab01",
                  "command": {"kind": "lane", "animal": "ab01", "command": inner}},
                 {"kind": "lane", "animal": "ab01",
                  "command": {"kind": "end", "by": {"kind": "box", "name": "jake"},
                              "session_id": "x", "returned": None}}):
        with pytest.raises(link.CommandRefused):
            link._decode_command(msgpack.packb(data))
    assert "lane" in link._COMMAND_EXPOSURE


# --- item 5: each animal's stops, pause and stop ---------------------------------------------------


def test_a_paused_lane_gets_no_trials_and_its_arrivals_are_logged(tmp_path):
    """Paused, ab01's lane takes no turn and runs no trial, its arrivals binding none (the kiosk
    plan's Task 10), while its comings and goings are still `seen` rows and cd02's lane runs on;
    resumed, it runs again. A pause of a paused lane, or a resume of a running one, is refused."""
    cage, service, _ = _cage_of(tmp_path, [_cage.arrive(5.0, "ab01"), _cage.swap(10.0, "cd02"),
                                           _cage.swap(15.0, "ab01"), _cage.swap(20.0, "cd02"),
                                           _cage.swap(25.0, "ab01")])
    _at(service, cage, 5.0)
    _at(service, cage, 10.0)
    a, b = service.kiosk.lanes["ab01"], service.kiosk.lanes["cd02"]
    ran, others = len(_starts(a)), len(_starts(b))
    assert (ran, others) == (1, 1), "each arrival's boundary ran its animal's trial"

    _step(service, _to("ab01", link.Pause(by=BY)))
    assert a.state == "paused"
    (paused,) = _rows(cage, "lane_paused")
    assert (paused["animal"], paused["by"]) == ("ab01", {"kind": "box", "name": "jake"})
    frame = _step(service, _to("ab01", link.Pause(by=BY)), _to("cd02", link.Resume(by=BY)))
    assert len(_refused(frame)) == 2, _refused(frame)
    _at(service, cage, 15.0)
    assert service.kiosk.turn("ab01") is False
    _at(service, cage, 20.0)
    assert service.kiosk.turn("cd02") is True
    _at(service, cage, 25.0)
    assert service.kiosk.turn("ab01") is False

    assert len(_starts(a)) == ran and len(_starts(b)) > others + 1
    assert len(_rows(cage, "seen", "ab01")) == 3
    _step(service, _to("ab01", link.Resume(by=BY)))
    assert a.state == "running"
    (resumed,) = _rows(cage, "lane_resumed")
    assert resumed["animal"] == "ab01"
    assert len(_starts(a)) == ran + 1, "resumed, its animal at the screen runs at that boundary"
    assert service.kiosk.turn("ab01") is True
    assert len(_starts(a)) == ran + 2
    assert a.session.paused_at is None and b.session.paused_at is None


def test_a_stopped_lane_stays_stopped_for_the_session(tmp_path):
    """Stopped, ab01's lane ends its run there, saying who stopped it, and takes no turn again: a
    resume, a pause or a setting for it is refused, and its animal's return opens no new lane.
    cd02's lane runs on."""
    cage, service, _ = _cage_of(tmp_path, [_cage.arrive(5.0, "ab01"), _cage.swap(10.0, "cd02"),
                                           _cage.swap(15.0, "ab01")])
    _at(service, cage, 5.0)
    _at(service, cage, 10.0)
    a = service.kiosk.lanes["ab01"]
    assert service.kiosk.turn("ab01")

    _step(service, _to("ab01", link.Stop(by=BY)))

    assert a.state == "stopped"
    (stopped,) = _rows(cage, "lane_stopped")
    assert (stopped["animal"], stopped["by"]) == ("ab01", {"kind": "box", "name": "jake"})
    start, end = _runs(a.session.directory)
    assert end["event"] == "end" and end["stopped_because"] == stopped["why"] == f"stopped by {BY}"
    assert end["stop_kind"] == "operator"
    frame = _step(service, _to("ab01", link.Resume(by=BY)), _to("ab01", link.Pause(by=BY)),
                  _to("ab01", link.SetParameter("target_window", 4.0, BY)),
                  _to("ab01", link.Stop(by=BY)))
    said = _refused(frame)
    assert len(said) == 4 and all("stopped" in why for why in said), said
    _at(service, cage, 15.0)
    assert service.kiosk.lanes["ab01"] is a and a.state == "stopped"
    assert service.kiosk.turn("ab01") is False
    assert len(_starts(a)) == 2, "its arrival's trial and the one turned by hand, none after"
    assert [row["animal"] for row in _rows(cage, "lane_opened")] == ["ab01", "cd02"]
    assert service.kiosk.turn("cd02") is True
    assert service.kiosk.lanes["cd02"].state == "running"


def test_one_lanes_trial_count_stop_leaves_the_others_running(tmp_path):
    """A stop after 3 trials, sent to ab01, is ab01's alone (`Session._ends`, the lane's own): its
    run ends at the boundary after its third counted trial, the lane stops with the reason, and
    cd02's lane, given no stop, runs on."""
    cage, service, _ = _both(tmp_path)
    kiosk_ = service.kiosk
    a, b = kiosk_.lanes["ab01"], kiosk_.lanes["cd02"]

    _step(service, _to("ab01", link.ScheduleStop(kind="trials", value=3, by=BY)))
    for _ in range(4):
        kiosk_.turn("ab01")
        kiosk_.turn("cd02")

    assert a.state == "stopped" and len(_starts(a)) == 3
    (stopped,) = _rows(cage, "lane_stopped")
    assert stopped["animal"] == "ab01" and stopped["by"] is None
    assert "scheduled stop" in stopped["why"] and "jake" in stopped["why"], stopped
    assert b.state == "running" and len(_starts(b)) == 4
    assert b.session.scheduled_stop is None


def test_animal_changed_never_counts_toward_a_trial_count_stop_and_left_does(tmp_path):
    """The controller's ruling, from the PI's "counts for neither": a trial ended `animal_changed`
    is not one of the lane's trials toward its stop; one ended `left` is the animal's own trial,
    and counts. A stop after 3 trials, set after one trial ended `animal_changed`, ends ab01's run
    after one plain trial, one `animal_changed`, one `left` and one plain more."""
    cage, service, hooks = _both(tmp_path)
    kiosk_ = service.kiosk
    a = kiosk_.lanes["ab01"]
    hooks["ab01"].owed = [Outcome.ANIMAL_CHANGED]
    assert kiosk_.turn("ab01")

    _step(service, _to("ab01", link.ScheduleStop(kind="trials", value=3, by=BY)))
    outcomes = [None, Outcome.ANIMAL_CHANGED, Outcome.LEFT, None, None, None]
    for outcome in outcomes:
        if a.state != "running":
            break
        hooks["ab01"].owed = [] if outcome is None else [outcome]
        kiosk_.turn("ab01")

    assert [line["outcome"] for line in _lines(a)] == [
        "animal_changed", "wrong_target", "animal_changed", "left", "wrong_target"]
    assert a.state == "stopped"
    (stopped,) = _rows(cage, "lane_stopped")
    assert "scheduled stop" in stopped["why"]


def test_no_duration_bound_cage_side(tmp_path):
    """A lane is cage-side: no out-of-cage clock and no duration bound, so a day and more after it
    opened its animal's next trial runs, and nothing ends its run but its own stops."""
    cage, service, _ = _both(tmp_path)
    a = service.kiosk.lanes["ab01"]
    assert a.session.welfare.out_of_cage_seconds(cage.clock.wall()) is None

    cage.clock.advance(30 * 3600.0)

    assert a.session.welfare.must_stop(cage.clock.wall()) is None
    assert service.kiosk.turn("ab01")
    assert a.state == "running" and a.session.stopped_because == ""
    assert len(_starts(a)) == 1


# --- item 6: a manual reward, and no dose count charged as mL ---------------------------------------


def test_a_manual_reward_addressed_to_an_animal_is_refused(tmp_path):
    """The PI's item 6 as he changed it: a kiosk's manual reward is charged to the animal the camera
    sees at the spout, never to an animal it is addressed to. One inside a lane command is refused,
    saying so, with nothing given, charged or strobed."""
    cage, service, _ = _both(tmp_path)

    frame = _step(service, _to("ab01", link.ManualReward(by=BY)))

    (why,) = _refused(frame)
    assert "seen at the spout" in why and "no reward was given" in why, why
    assert cage.pump.delivered == []
    for lane in service.kiosk.lanes.values():
        assert lane.session.welfare.commanded == 0.0
        assert _lane_refusals(lane) == []


def test_a_kiosk_manual_reward_is_given_and_charged_to_no_lane(tmp_path):
    """Sent to the kiosk, a manual reward is the setting's doses (three to start, the PI's), at the
    pump's calibrated volume, for whoever drinks it (the plan's Task 11): given, refused nowhere, and
    charged to no lane's `Welfare`, since it names no animal and nobody earned it."""
    cage, service, _ = _both(tmp_path)

    frame = _step(service, link.ManualReward(by=BY))

    assert _refused(frame) == []
    assert cage.pump.delivered == [pytest.approx(3 * _cage.ML_PER_DOSE)]
    for lane in service.kiosk.lanes.values():
        assert lane.session.welfare.commanded == 0.0 and lane.session.welfare.deliveries == 0


def test_a_lanes_own_manual_reward_is_refused(tmp_path):
    """A lane's `Session` gives no manual reward of its own (`Session._manual_reward`): one reaching
    it by any path would name its animal, which the PI's item 6 rules out. Refused with a sentence,
    nothing given, while paused or not."""
    cage, service, _ = _both(tmp_path)
    a = service.kiosk.lanes["ab01"]

    a.session.receive(link.ManualReward(by=BY))

    (why,) = _lane_refusals(a)
    assert "seen at the spout" in why and "no reward was given" in why, why
    assert cage.pump.delivered == [] and a.session.welfare.commanded == 0.0


def test_who_receives_a_manual_reward_is_who_was_seen_drinking_it_or_nobody():
    """The animal seen drinking a dose receives it; nobody seen, or several that cannot be told
    apart, leaves it unattributed (`received_by` empty, `basis` `unattributed`), for staff to see."""
    def who(drinker):
        given = welfare.attribute(1, None, drinker)
        return given.received_by, given.basis

    assert who(("ab01", "camera", None)) == ("ab01", "seen_drinking")
    assert who(None) == (None, "unattributed")
    assert who(("cd02", "staff_asserted", _cage.STAFF)) == ("cd02", "seen_drinking")


def test_a_lanes_trial_reward_is_refused_with_its_calibration_gone(tmp_path):
    """A correct touch in a lane commands its reward, a whole number of doses, charged to the animal
    the trial is bound to (the kiosk plan's Task 10, `Kiosk.charge`), at the calibrated volume of a
    dose (Task 11). With the kiosk's calibration gone under an open lane the charge raises
    `kiosk.Uncalibrated` before `Welfare.deliver`: nothing is given or charged, the lane's run ends
    on it as a fault, and the lane stops, saying why; the fault is said on the console and goes no
    further than the boundary (XC-688). The kiosk goes on: with its record back, cd02's lane opens
    and runs."""
    cage, service, _ = _cage_of(tmp_path, [_cage.arrive(5.0, "ab01")], touches={"ab01": "target"})
    calibration = service.kiosk.calibration
    _at(service, cage, 4.0)
    assert service.kiosk.open_lane("ab01", cage.clock.wall()) is not None
    service.kiosk.calibration = None

    _at(service, cage, 5.0)

    assert any("for ab01 is refused: no dose calibration record was given to this kiosk" in
               control.said for control in service.controls)
    a = service.kiosk.lanes["ab01"]
    assert cage.pump.delivered == [] and a.session.welfare.commanded == 0.0
    assert a.state == "stopped"
    (stopped,) = _rows(cage, "lane_stopped")
    assert "Uncalibrated" in stopped["why"] and stopped["by"] is None
    (_, end) = _runs(a.session.directory)
    assert end["stop_kind"] == "fault"
    service.kiosk.calibration = calibration
    assert service.kiosk.open_lane("cd02", cage.clock.wall()) is not None
    assert service.kiosk.turn("cd02") and service.kiosk.lanes["cd02"].state == "running"


# --- XC-689: a plain lane's run length --------------------------------------------------------------


def test_a_plain_lanes_run_length_is_its_assignments_setting(tmp_path):
    """XC-689: a lane whose assignment names no plan plays the assignment's `trials` -- a console
    setting, `assignment.PLAIN_TRIALS` until a person sets one (an engineering default) -- and its
    lane stops once they are played."""
    cage, service, _ = _cage_of(tmp_path, [_cage.arrive(5.0, "ab01"), _cage.swap(10.0, "cd02")])
    assert assignment.load(cage.subjects, "cd02").trials == assignment.PLAIN_TRIALS
    assignment.propose(cage.subjects, "ab01", {"trials": 2}, _cage.STAFF, clock=cage.clock.wall)
    assignment.approve(cage.subjects, "ab01", _cage.ACKNOWLEDGED, _cage.STAFF,
                       clock=cage.clock.wall)
    _at(service, cage, 5.0)
    _at(service, cage, 10.0)
    a, b = service.kiosk.lanes["ab01"], service.kiosk.lanes["cd02"]
    assert _runs(a.session.directory)[0]["trials"] == 2
    assert _runs(b.session.directory)[0]["trials"] == assignment.PLAIN_TRIALS

    for _ in range(3):
        service.kiosk.turn("ab01")

    assert len(_starts(a)) == 2 and a.state == "stopped"
    (stopped,) = _rows(cage, "lane_stopped")
    assert stopped["why"] == "every block is finished"


# --- XC-684: a lane's change rows among its lines ---------------------------------------------------


#: `touch_task` with a plan of one stage, `Narrow`, whose staircase steps `target_window` from 4.0
#: down to 2.5, three right in a row one step harder.
STAIRS = "touch_stairs.py"
STAIRS_SOURCE = (
    "\n\nimport dataclasses as _dataclasses\n"
    "from wl_xcon.scheduler import EVERY_TRIAL\n"
    "from wl_xcon.task import Block, ByCriterion, Condition, Plan, Staircase\n"
    "TASK = _dataclasses.replace(TASK, plans={'stairs': Plan([\n"
    "    Block('Narrow', [Condition('c', {}, target=1)], counting=EVERY_TRIAL,\n"
    "          staircase=Staircase('target_window', (4.0, 3.5, 3.0, 2.5))),\n"
    "], order=ByCriterion())})\n"
)


def _stairs(tmp_path) -> tuple:
    """A kiosk whose ab01 runs plan `stairs` and whose cd02 runs its plain task, each touching the
    target on every trial, both lanes open with nobody at the screen; its cage, service and ab01's
    approved assignment."""
    from test_kiosk_open import _kiosk_open

    cage = _cage.Cage(tmp_path / "cage", [_cage.Animal(animal, accuracy=0.0)
                                          for animal in ("ab01", "cd02")], [])
    tasks = tmp_path / "tasks"
    tasks.mkdir()
    (tasks / STAIRS).write_text((_cage.FIXTURES / _cage.TASK).read_text() + STAIRS_SOURCE)
    (tasks / _cage.TASK).write_text((_cage.FIXTURES / _cage.TASK).read_text())
    cage.tasks = tasks
    assignment.propose(cage.subjects, "ab01", {"task": STAIRS, "plan": "stairs",
                                               "start_block": "Narrow"},
                       _cage.STAFF, clock=cage.clock.wall)
    held = assignment.approve(cage.subjects, "ab01", _cage.ACKNOWLEDGED, _cage.STAFF,
                              clock=cage.clock.wall)
    service = _service(cage)
    _step(service, _kiosk_open())
    _scripted(service, {"ab01": "target", "cd02": "target"})
    for animal in ("ab01", "cd02"):
        assert service.kiosk.open_lane(animal, cage.clock.wall()) is not None
    return cage, service, held


def _turn(service, *animals: str) -> None:
    for animal in animals:
        assert service.kiosk.turn(animal, kiosk.Binding(animal, "camera", None))


def test_a_lanes_hand_back_is_carried_where_it_was_made_among_its_trials(tmp_path):
    """XC-684: ab01's and cd02's trials interleave, so ab01's lines are kiosk trials 1, 4, 6 and 8.
    Its staircase starts at the run's 3.0; staff hold ab01's `target_window` at 3.5 before its
    trial 4 and hand it back after it, which resumes the staircase at 3.5, its count started again;
    its trials 6 and 8 are right, two toward the next step. Its record, read for where it
    left off -- by the lane's next kiosk session (`assignment.carried`, `taskd.went_on`) -- puts
    the hand-back before trial 6, as it was made, never after trial 8 by `trial_number - index`:
    the staircase carried stands at 3.5 with two right toward its next step, as the lane left it;
    and in the next kiosk session ab01's first right trial steps it to 3.0."""
    from test_kiosk_open import _kiosk_open
    from test_service import _end
    from wl_xcon.taskd import _load_task

    cage, service, held = _stairs(tmp_path)
    a = service.kiosk.lanes["ab01"]

    _turn(service, "ab01", "cd02")
    _step(service, _to("ab01", link.SetParameter("target_window", 3.5, BY)))
    _turn(service, "cd02", "ab01", "cd02")
    _step(service, _to("ab01", link.HandBack("target_window", BY)))
    _turn(service, "ab01", "cd02", "ab01")

    lines = _lines(a)
    assert [line["trial_number"] for line in lines] == [1, 4, 6, 8]
    assert [line["params"]["target_window"] for line in lines] == [3.0, 3.5, 3.5, 3.5]
    climb = a.session._climb
    assert (climb.value, climb.right) == (3.5, 2)

    _step(service, _end())
    task = _load_task(cage.tasks / STAIRS)
    carried = assignment.carried(cage.sessions, "ab01", held, task)

    assert carried is not None and carried.climb is not None
    assert (carried.climb.value, carried.climb.right) == (3.5, 2)

    _step(service, _kiosk_open())
    _scripted(service, {"ab01": "target", "cd02": "target"})
    assert service.kiosk.open_lane("ab01", cage.clock.wall()) is not None
    _turn(service, "ab01", "ab01")

    assert [line["params"]["target_window"]
            for line in _lines(service.kiosk.lanes["ab01"])] == [3.5, 3.0]


def test_who_opened_the_kiosk_and_who_paused_a_lane_are_named_on_its_page(tmp_path):
    """**`kiosk._words_of`**, who a session-log row names, in words: the page says who opened the
    kiosk, and who paused ab01's lane, beside its state and in the recent list."""
    cage, service, _ = _cage_of(tmp_path, [_cage.arrive(5.0, "ab01")])
    _at(service, cage, 5.0)
    page = _step(service, _to("ab01", link.Pause(by=BY))).kiosk_frame

    (opened,) = _rows(cage, "opened")
    (paused,) = _rows(cage, "lane_paused")
    opener, who = (str(actors.read(row["by"])) for row in (opened, paused))
    assert who == "jake (box, unverified)" and opener
    assert page.opened_by == opener
    (row,) = [row for row in page.lanes if row.animal == "ab01"]
    assert (row.state, row.said) == ("paused", f"by {who}")
    assert f"ab01's lane paused by {who}" in [event.said for event in page.recent]
