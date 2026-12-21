"""The next trial waits for the pour (XC-451; the reward structure plan's Task 12; its design's §12
and §16, item 11, approved by the PI 2026-12-19).

- **No trial starts until the pump has finished pouring every reward commanded so far**: the last
  trial's, and a hand reward given at the boundary before it (the controller's ruling F12: the wait
  is last before the trial, after the drain, the commands and `_ends`).
- **A pump that does not finish is a fault, not a wait forever**: the wait has a bound, the doses'
  design time plus the delay plus `pour.MARGIN_S` (an engineering default, unmeasured, which the
  PI is asked to approve at the plan's Task 19). With no dose count -- a chair rig in mL on the
  Python loop -- the design time is 0 (ruling F14). Past the bound the session pauses, by the rig
  (`System("pump")`), with the sentence on the warnings list, and nothing more is commanded.
- **The wait is recorded** on the line of the trial that waited (`pour_wait_s`).
- **On the kiosk** every trial starts with the pump's queue empty, whatever room it has, and a pump
  that does not finish pauses the kiosk for the pump with the same sentence (ruling F13).
- **The pumps say when they finish** (`pouring_s`): `welfare.Simulated` at once unless given a pace,
  `welfare.Absent` refuses, `bridge.Pump` by its own design count.

Every session runs on the simulators, on a clock the test moves: the wait's `idle` moves it, and
nothing else does, so a pour still owed at a boundary is owed in full.
"""

from __future__ import annotations

import math

import pytest

from test_eased import _right
from test_reward_delivery import _limits
from test_taskd import _controls_rows, _Scripted, _scheduled_at_trial, _walled
from wl_xcon import welfare
from wl_xcon.actor import Box, System
from wl_xcon.link import ManualReward, Pause, Resume, Stop

JAKE = Box("jake")
#: The chair rig's nominal volume of one dose, wl-juicer's 50 µL a revolution, for the paced pump.
ML_PER_DOSE = 0.05


class _Clock:
    """The pour wait's clock: moved only by the wait's `idle`, each call kept."""

    def __init__(self) -> None:
        self.t = 1_000.0
        self.idled: list[float] = []

    def __call__(self) -> float:
        return self.t

    def idle(self, seconds: float) -> None:
        assert seconds > 0.0, seconds
        self.idled.append(seconds)
        self.t += seconds


def _pour_s(ml: float) -> float:
    """How long the paced pump takes over `ml`: its doses at the chair rig's design pace."""
    from wl_xcon import pour

    return ml / ML_PER_DOSE * pour.CHAIR_DOSE_S


def _paced(tmp_path, link, *, trials: int = 4, pump=None):
    """A head-fixed chair-rig session on the simulators whose pump pours at wl-juicer's design pace
    on `_Clock`, the wait's clock and idle the same. Each trial's start notes what the pump still
    owes then (`starts`). Returns the session, its pump, the clock and the notes."""
    clock = _Clock()
    if pump is None:
        pump = welfare.Simulated(pace_s_per_dose=_pour_s(ML_PER_DOSE), ml_per_dose=ML_PER_DOSE,
                                 clock=clock)
    session, wall = _walled(tmp_path, link, trials=trials, bounds=_limits())
    link.wall = wall
    session.pump = session.welfare.pump = pump
    session.pour_clock, session.pour_idle = clock, clock.idle
    starts: list[float] = []

    def world(trial, values, index):
        starts.append(pump.pouring_s())
        return _right(values)

    session.world = world
    return session, pump, clock, starts


def _lines(session) -> list[dict]:
    import json

    return [json.loads(line)
            for line in (session.directory / "trials.jsonl").read_text().splitlines()]


# --- the pour module on its own -------------------------------------------------------------------


def test_the_bound_is_the_doses_design_time_plus_the_delay_plus_the_margin():
    """Item 11's bound, and ruling F14: with no dose count the design time is 0."""
    from wl_xcon import pour

    assert pour.bound_s(3, 0.352, 0.0) == pytest.approx(3 * 0.352 + pour.MARGIN_S)
    assert pour.bound_s(2, 0.25, 1.5) == pytest.approx(0.5 + 1.5 + pour.MARGIN_S)
    assert pour.bound_s(None, 0.352, 0.0) == pour.MARGIN_S
    assert pour.bound_s(None, 0.352, 2.0) == pour.MARGIN_S + 2.0
    for doses, dose_s, delay_s in ((-1, 0.3, 0.0), (1, -0.3, 0.0), (1, 0.3, math.inf),
                                   (1.5, 0.3, 0.0), (True, 0.3, 0.0)):
        with pytest.raises(ValueError):
            pour.bound_s(doses, dose_s, delay_s)


def test_with_no_dose_count_the_margin_counts_once_for_each_reward_owed():
    """The final review's M-2: on a chair rig in mL there is no dose count, and one margin covers one
    reward of the most doses at the slowest preset; three rewards owed at once wait three margins
    and their delays, never taken for a stalled pump after one. With a dose count the margin is
    once. A count of rewards that is not a whole number from 1 is refused."""
    from types import SimpleNamespace

    from wl_xcon import pour

    in_ml = [SimpleNamespace(doses=None, delay_s=0.5) for _ in range(3)]
    assert pour.owed_bound_s(in_ml, None) == pytest.approx(1.5 + 3 * pour.MARGIN_S)
    assert pour.owed_bound_s(in_ml[:1], None) == pytest.approx(0.5 + pour.MARGIN_S)
    assert pour.owed_bound_s([], None) == pytest.approx(pour.MARGIN_S)
    dosed = [SimpleNamespace(doses=4, delay_s=0.0) for _ in range(3)]
    pump = SimpleNamespace(pace_s_per_dose=0.352)
    assert pour.owed_bound_s(dosed, pump) == pytest.approx(12 * 0.352 + pour.MARGIN_S)
    for rewards in (0, 1.5, True):
        with pytest.raises(ValueError):
            pour.bound_s(None, 0.352, 0.0, rewards)


def test_the_margin_and_the_chair_rigs_pace_are_wl_juicers_design_figures():
    """The chair rig's pace is wl-juicer's draft's `0.052 + 0.300 N` s a dose (352 ms at one
    revolution); the margin is a whole queue at its slowest preset, four revolutions, so a pump
    still pouring the most one reward may be is never taken for a fault. Both are design figures,
    and neither is a measurement."""
    from wl_xcon import pour, sizes

    assert pour.CHAIR_DOSE_S == pytest.approx(0.352)
    assert pour.MARGIN_S == pytest.approx(sizes.MOST_DOSES * (0.052 + 0.300 * 4))
    assert "engineering default, unmeasured" in pour.__doc__


def test_a_simulated_pump_finishes_at_once_unless_given_a_pace():
    clock = _Clock()
    at_once = welfare.Simulated()
    at_once.deliver(0.3)
    assert at_once.pouring_s() == 0.0 and at_once.delivered == [0.3]
    paced = welfare.Simulated(pace_s_per_dose=0.352, ml_per_dose=0.05, clock=clock)
    assert paced.pouring_s() == 0.0
    paced.deliver(0.15)
    assert paced.pouring_s() == pytest.approx(3 * 0.352)
    paced.deliver(0.05)
    assert paced.pouring_s() == pytest.approx(4 * 0.352)
    clock.t += 1.0
    assert paced.pouring_s() == pytest.approx(4 * 0.352 - 1.0)
    clock.t += 10.0
    assert paced.pouring_s() == 0.0
    # A pace with no volume of a dose cannot say how long a volume takes.
    for given in (dict(pace_s_per_dose=0.352), dict(pace_s_per_dose=-1.0, ml_per_dose=0.05),
                  dict(pace_s_per_dose=0.352, ml_per_dose=0.0)):
        with pytest.raises(ValueError):
            welfare.Simulated(**given)


def test_an_absent_pump_refuses_to_say_it_has_finished():
    with pytest.raises(RuntimeError, match="no pump is configured"):
        welfare.Absent().pouring_s()


def test_the_wait_returns_the_time_waited_or_the_sentence_past_its_bound():
    """`wait` idles until the pump has finished and returns how long, 0.0 for a pump already done;
    past the bound it returns item 11's sentence, having commanded nothing of the pump."""
    from wl_xcon import pour

    clock = _Clock()
    pump = welfare.Simulated(pace_s_per_dose=0.352, ml_per_dose=0.05, clock=clock)
    assert pour.wait(pump, clock, 30.0, clock.idle) == pour.Poured(0.0)
    assert clock.idled == []
    pump.deliver(0.15)
    waited = pour.wait(pump, clock, 30.0, clock.idle)
    assert isinstance(waited, pour.Poured) and waited.waited_s == pytest.approx(3 * 0.352)
    assert pour.finished(pump)

    class Stuck(welfare.Simulated):
        def pouring_s(self) -> float:
            return 1.0

    stuck = Stuck()
    clock.idled.clear()
    late = pour.wait(stuck, clock, 4.5, clock.idle)
    assert late == pour.NotPoured("the pump has not finished the last reward after 4.5 s; "
                                  "nothing more is commanded until it has")
    assert sum(clock.idled) == pytest.approx(4.5) and stuck.delivered == []


def test_a_pump_that_cannot_say_whether_it_has_finished_is_refused():
    from wl_xcon import pour

    class Mute:
        def deliver(self, ml: float) -> None:
            pass

    with pytest.raises(TypeError, match="cannot say"):
        pour.finished(Mute())


def test_the_bridges_pump_says_what_it_still_owes_by_its_own_design_count():
    """`bridge.Pump.pouring_s` is the port's `_drained_at` less its clock: what wl-juicer, at the
    calibration's revolutions, has still to give of what it was sent; 0.0 once given."""
    import _bridge
    from wl_xcon import bridge

    now = [50.0]
    port = bridge.Port(_bridge.PATH, system=_bridge.Cable(), clock=lambda: now[0],
                       threaded=False)
    pump = bridge.Pump(port)
    pump.calibrated(0.05, 1)
    assert pump.pouring_s() == 0.0 and pump.pace_s_per_dose == pytest.approx(0.25)
    port._drained_at = now[0] + 3 * 0.25
    assert pump.pouring_s() == pytest.approx(0.75)
    now[0] += 1.0
    assert pump.pouring_s() == 0.0


# --- the session: the whole path ------------------------------------------------------------------


def test_no_trial_starts_while_a_simulated_pump_is_pouring(tmp_path):
    """Every trial of a chair-rig run starts with nothing still pouring, though each right trial's
    reward pours for a second and more of the wait's clock; and a hand reward given while a person
    has the session paused (ruling F12) is poured before the next trial starts too: that trial's
    wait is the last trial's reward and the hand reward, in full."""
    link = _Scripted(script={1: [ManualReward(by=JAKE)], 2: [Resume(by=JAKE)]}, step=10.0)
    session, pump, clock, starts = _paced(tmp_path, link, trials=4)
    _scheduled_at_trial(link, session, 2, Pause(by=JAKE))

    session.run()

    lines = _lines(session)
    assert len(lines) == 4 and starts == [0.0] * 4
    hand = [row for row in _controls_rows(session) if row["kind"] == "reward"]
    assert len(hand) == 1 and hand[0]["ml"] == 0.15
    assert all(line["fluid_ml"] > 0 for line in lines)
    # The third trial waited for the second's reward and the hand reward together.
    assert lines[2]["pour_wait_s"] == pytest.approx(_pour_s(lines[1]["fluid_ml"] + 0.15))
    assert sum(clock.idled) == pytest.approx(_pour_s(sum(pump.delivered)))


def test_a_pump_that_never_finishes_pauses_the_session_at_the_bound_and_commands_nothing_more(
        tmp_path):
    """A pump still pouring past the bound -- here a chair rig's, with no dose count, so the bound
    is the margin alone (ruling F14) -- pauses the session at that boundary: by the rig
    (`System("pump")`), `PAUSE` strobed, the sentence on the controls row, the changes feed and the
    warnings list. No trial starts and nothing more is given. A person's resume waits for the pump
    again, and pauses again at the bound; a stop then ends the session."""
    from wl_xcon import pour

    class Stuck(welfare.Simulated):
        def pouring_s(self) -> float:
            return 0.0 if not self.delivered else 3.0

    pump = Stuck()
    link = _Scripted(script={1: [Resume(by=JAKE)], 2: [Stop(by=JAKE)]}, step=10.0)
    session, _, clock, starts = _paced(tmp_path, link, trials=6, pump=pump)

    session.run()

    said = ("the pump has not finished the last reward after 18.78 s; nothing more is commanded "
            "until it has")
    assert said == pour.NotPoured(pour.unfinished(pour.MARGIN_S)).sentence
    lines = _lines(session)
    assert len(lines) == 1 and len(starts) == 1
    assert pump.delivered == [entry["ml"] for entry in lines[0]["rewards"]]
    pauses = [row for row in _controls_rows(session) if row["kind"] == "pause"]
    assert len(pauses) == 2
    for row in pauses:
        assert row["by"] == {"kind": "system", "name": "pump"}
    fed = [text for kind, by, _, text in session.controls if kind == "pause"]
    assert len(fed) == 2 and all(text.endswith(f": {said}") for text in fed), fed
    assert session.paused_at is not None and not session.system_paused
    assert clock.idled and sum(clock.idled) == pytest.approx(2 * pour.MARGIN_S)
    assert any(detail == said and by == System("pump")
               for _, detail, _, by, _ in session.warnings)
    assert [text for kind, _, _, text in session.controls if kind == "warning"].count(said) == 2
    assert session.stopped_because and "jake" in session.stopped_because


def test_a_hand_reward_is_refused_while_the_pump_still_pours_and_given_once_it_has(tmp_path):
    """The PI's ruling R-A (2026-12-21): "Any time, except pump still pouring" (closes XC-808). A
    session the pour wait paused because its pump has not finished (`System("pump")`) refuses a
    hand reward with the sentence, nothing strobed or given; once the pump has caught up, the same
    press, the session still paused, is given."""
    class Stuck(welfare.Simulated):
        stuck = True

        def pouring_s(self) -> float:
            return 3.0 if self.delivered and self.stuck else 0.0

    pump = Stuck()
    link = _Scripted(script={1: [ManualReward(by=JAKE)], 2: [ManualReward(by=JAKE)],
                             3: [Stop(by=JAKE)]}, step=10.0)
    session, _, clock, starts = _paced(tmp_path, link, trials=6, pump=pump)
    link.each = lambda: setattr(pump, "stuck", len(link.waits) < 2)

    session.run()

    ((name, by, why),) = [r for r in session.refusals if r[0] == "reward"]
    assert (name, by) == ("reward", JAKE)
    assert why == ("the pump is still pouring the last reward, and the session is paused until it "
                   "finishes; no reward was given -- press again when it finishes")
    hand = [row for row in _controls_rows(session) if row["kind"] == "reward"]
    assert len(hand) == 1 and hand[0]["where"] == "given while paused before trial 1"
    lines = _lines(session)
    assert len(lines) == 1
    assert pump.delivered == [entry["ml"] for entry in lines[0]["rewards"]] + [0.15]


def test_a_hand_reward_while_a_person_holds_the_session_is_given_though_the_pump_still_pours(
        tmp_path):
    """The one refusal is the pump's own pause (R-A): a person's pause, with the last trial's reward
    still pouring, gives the press, and the next trial waits for both."""
    link = _Scripted(script={1: [ManualReward(by=JAKE)], 2: [Resume(by=JAKE)]}, step=10.0)
    session, pump, clock, starts = _paced(tmp_path, link, trials=3)
    _scheduled_at_trial(link, session, 1, Pause(by=JAKE))
    poured: list[float] = []
    link.each = lambda: poured.append(pump.pouring_s())

    session.run()

    assert [r for r in session.refusals if r[0] == "reward"] == []
    assert poured[0] > 0.0, "the first trial's reward was still pouring at the press"
    hand = [row for row in _controls_rows(session) if row["kind"] == "reward"]
    assert len(hand) == 1
    assert starts == [0.0] * 3


def test_the_wait_is_recorded_on_the_line_of_the_trial_that_waited(tmp_path):
    """`pour_wait_s` on each line is how long that trial's start waited for the pour before it: 0.0
    for the first, and for each after it the last trial's reward poured in full."""
    session, pump, clock, starts = _paced(tmp_path, _Scripted(), trials=4)

    session.run()

    lines = _lines(session)
    assert len(lines) == 4
    assert lines[0]["pour_wait_s"] == 0.0
    for before, line in zip(lines, lines[1:]):
        assert line["pour_wait_s"] == pytest.approx(_pour_s(before["fluid_ml"])), line
    assert starts == [0.0] * 4


# --- the kiosk ------------------------------------------------------------------------------------


def test_every_trial_starts_with_an_empty_queue_on_the_kiosk(tmp_path):
    """ab01's trials pay through the bridge, and each one starts only once wl-juicer has given every
    dose before it, by the bridge's own design count: the queue is empty, its whole room free, at
    every trial's start, and every dose is taken."""
    from test_bridge import _bridged, _lanes, _rows, _until

    cage, service, cable, port = _bridged(tmp_path)
    (lane,) = _lanes(service, cage, "ab01")
    turn, owed = service.kiosk.turn, []
    service.kiosk.turn = lambda *given: (owed.append((port.room(), service.kiosk.pump.pouring_s()))
                                         or turn(*given))
    _until(service, cage, lambda: len(_rows(cage, "charged")) >= 4, seconds=60.0)
    assert len(owed) >= 4 and set(owed) == {(15, 0.0)}
    assert not any(row.get("pump_raised") for row in _rows(cage, "charged"))


def test_a_kiosk_trial_waits_for_the_pour_not_for_room(tmp_path):
    """The pump still giving two doses has room for thirteen, more than ab01's trial can pay, and
    still no trial starts: the kiosk not paused, and the service waiting no longer than the pour has
    left (`Kiosk.pour_left_s`), so the trial starts as the pour ends. Once the two are given, the
    trial starts."""
    from test_bridge import _bridged, _lanes, _paused, _starts, _until
    from wl_xcon import service as service_module

    cage, service, cable, port = _bridged(tmp_path)
    (lane,) = _lanes(service, cage, "ab01")
    _until(service, cage, lambda: len(_starts(lane)) >= 1)
    started = len(_starts(lane))
    port._drained_at = port._clock() + 2 * port._dose_s - 1e-9
    assert port.room() == 13 and service.kiosk._pays("ab01") <= 13
    assert not service.kiosk._room("ab01") and not service.kiosk.ready()
    assert 0.0 < service.kiosk.pour_left_s() <= 2 * port._dose_s
    from test_service import _step

    # The service's wait between passes is the pour's left, never 0 (a spin) nor a console's wait.
    waits = []
    idle = service.link.idle
    service.link.idle = lambda timeout: (waits.append(timeout), idle(timeout))[1]
    _step(service)
    assert len(_starts(lane)) == started and not _paused(service)
    assert 0.0 < waits[-1] <= 2 * port._dose_s < service_module.HOUSEKEEPING_S, waits
    _until(service, cage, lambda: len(_starts(lane)) > started)


def test_a_kiosk_pump_that_never_finishes_pauses_the_kiosk_with_the_sentence(tmp_path,
                                                                            monkeypatch):
    """Ruling F13: the kiosk holds its wait to the same bound -- the doses still owed as it began,
    at the pump's own pace, plus the margin -- and past it pauses the kiosk for the pump with item
    11's sentence, a `fault` row by the pump, until the console's pump retry wait is over."""
    from test_bridge import _bridged, _lanes, _later, _paused, _rows, _starts, _until
    from test_service import _step
    from wl_xcon import bridge, pour

    cage, service, cable, port = _bridged(tmp_path)
    (lane,) = _lanes(service, cage, "ab01")
    _until(service, cage, lambda: len(_starts(lane)) >= 1)
    started = len(_starts(lane))
    monkeypatch.setattr(bridge.Pump, "pouring_s", lambda self: 1.0)
    bound = pour.bound_s(math.ceil(1.0 / port._dose_s), port._dose_s, 0.0)
    said = pour.unfinished(bound)
    _step(service)
    assert not _paused(service) and len(_starts(lane)) == started
    # Just inside the bound the kiosk still waits; past it, it pauses for the pump.
    _later(cage, cable, port, bound - 1.0)
    _step(service)
    _step(service)
    assert not _paused(service) and len(_starts(lane)) == started
    _later(cage, cable, port, 2.0)
    _step(service)
    _step(service)
    assert _paused(service)
    (fault,) = [row for row in _rows(cage, "fault") if row["source"] == "pump"]
    assert said in fault["why"] and fault["by"] == {"kind": "system", "name": "pump"}
    assert said in service.kiosk.paused_for
    assert len(_starts(lane)) == started
