"""**A fault pauses the whole kiosk, and it resumes by itself** (the kiosk plan's Task 16; the design
§5.6): identity refusing to answer, the camera stopping, the touch panel stopping, a pump fault, or
the reservoir reading empty. While any is faulted no new trial starts, and so no animal gets water
from the kiosk; a trial in flight ends `fault`, unpaid; the screen keeps its between-trials look;
each pause and its end is a session-log row with its reason, named by its own system actor (the
plan's Call 11). A lane a person paused stays paused after.

Every test runs through the real service and kiosk (`Service.step`), on the simulated cage, whose
apparatus faults in scripted spells (`_cage.off`): ab01 arrives at 5 s and touches every target;
the fault runs from 8 s to 9 s."""

from __future__ import annotations

import json
import re
import tracemalloc

import pytest

import _cage
from test_kiosk_binding import _jump, _kiosk, _lanes, _starts
from test_kiosk_controls import _lines
from test_kiosk_lanes import _rows
from test_kiosk_open import FIRST, _block, _kiosk_open, _service
from test_kiosk_restart import _restarted
from test_service import BY, _step
from wl_xcon import identity, kiosk, link, shm, welfare
from wl_xcon.run import Interrupted
from wl_xcon.task import Outcome

#: Each fault, the cage's spell that makes it, and how its sentence starts: what stopped, and when
#: (the Task 18 review, I4: prose for staff, what stopped first).
FAULTS = {
    "identity": ("identity_off", "Identity stopped answering at "),
    "camera": ("camera_off", "The camera stopped at "),
    "touch": ("panel_off", "The touch panel stopped at "),
    "pump": ("pump_off", "The pump failed at "),
    "reservoir": ("reservoir_empty", "The reservoir reads empty at "),
}
#: What each pause waits for, in its sentence (`Kiosk._until`): the cage's pump has a `fault()`
#: reading of its own, so its pause waits for that to read clear.
UNTIL = {
    "identity": "identity answers again",
    "camera": "the camera answers again",
    "touch": "the touch panel answers again",
    "pump": "the pump reads clear",
    "reservoir": "the reservoir reads above empty",
}
#: What a sentence for staff never holds (the Task 18 review, I4).
CLASS_NAME = re.compile(r"\w+(Error|Fault|Exception|Absent):")
#: The fault's spell, in the cage's seconds.
AT, FOR = 8.0, 1.0


def _cage_with(tmp_path, source: str | None, script=None):
    """ab01 and cd02, each touching every target 0.3 s on; ab01 at the screen from 5 s; `source`
    faulted from `AT` for `FOR` seconds."""
    spells = {} if source is None else {FAULTS[source][0]: [_cage.off(AT, FOR)]}
    return _cage.Cage(tmp_path, [_cage.Animal("ab01", accuracy=1.0, rt_s=0.3),
                                 _cage.Animal("cd02", accuracy=1.0, rt_s=0.3)],
                      script or [_cage.arrive(5.0, "ab01")], **spells)


@pytest.mark.parametrize("cut", [None, "a trial", "a press"])
def test_a_stop_as_a_pump_with_no_answers_gives_a_dose_leaves_it_not_known_given(tmp_path, cut):
    """The cage's simulated pump says nothing of what became of a dose. One given is received; one the
    process is stopped in the middle of is charged, with its row, received by nobody, and the restart
    waits for the pump."""
    cage = _cage_with(tmp_path, None, [_cage.arrive(5000.0 if cut == "a press" else 5.0, "ab01")])
    service = _kiosk(cage, asserted=True)
    _lanes(service, cage, "ab01", "cd02")
    held, deliver = service.kiosk, cage.pump.deliver

    def stopping(ml):
        deliver(ml)
        cage.clock.advance(2.0)
        raise KeyboardInterrupt

    if cut is None:
        _passes_until(service, cage, 12.0)
        held.manual_reward(BY)
        rows = _rows(cage, "charged")
        assert len(rows) > 1 and not any(row.get("pump_raised") for row in rows)
        assert held._given == []
        return
    if cut == "a press":
        # cd02 is put at the spout by hand, so the press is its to drink.
        cage.asserted.enroll(True, BY)
        cage.asserted.assert_("cd02", BY)
    else:
        # One press before it, whose row is written once, as given.
        held.manual_reward(BY)
    cage.pump.deliver = stopping
    with pytest.raises(KeyboardInterrupt):
        if cut == "a press":
            held.manual_reward(BY)
        _passes_until(service, cage, 30.0)
    service.shutdown()
    cage.pump.deliver = deliver
    *before, row = _rows(cage, "charged")
    (press,) = _rows(cage, "manual_reward")
    assert row["pump_raised"] is True and not any("pump_raised" in given for given in before)
    if cut == "a press":
        # As it was charged: whose it is, and when, whatever the pump took over it.
        assert not before and row["drinker"]["animal"] == "cd02" and row["at"] == press["at"]
    else:
        assert press["dose"] == before[0]["dose"] and row["earned_by"] == "ab01"
    (fault,) = _rows(cage, "fault")
    assert "stopped while the dose was being given" in fault["why"]
    again, _ = _restarted(cage)
    assert again.kiosk.paused_for == fault["why"]
    assert again.kiosk._pump_retry_at == fault["retry_at"]


def _passes_until(service, cage, seconds: float) -> list[str | None]:
    """The service's passes, each with its boundary, until the cage's clock reaches `seconds`: why
    the kiosk was paused after each."""
    paused = []
    while cage.clock() < seconds:
        _step(service)
        paused.append(service.kiosk.paused_for)
    return paused


def _rows_of(lane) -> list[dict]:
    path = lane.session.directory / "trials.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines()]


def _warned(service, said: str) -> list[str]:
    return [control.said for control in service.controls
            if control.kind == "warning" and said in control.said]


def _in_flight_at_the_fault(tmp_path, source: str):
    """ab01's lane open, and the service's pass that binds the trial in flight as the fault begins:
    it starts a few frames before `AT` and would end, paid, after it."""
    cage = _cage_with(tmp_path, source)
    service = _kiosk(cage)
    (lane,) = _lanes(service, cage, "ab01")
    _jump(cage, AT - 0.05)
    _step(service)
    return cage, service, lane


@pytest.mark.parametrize("source", sorted(FAULTS))
def test_each_fault_pauses_new_trials_and_says_why(tmp_path, source):
    """With ab01 at the screen and trials running, `source` faults. The boundary after says why the
    kiosk is paused -- `paused_for`, starting with what stopped and why -- in one `fault` row by the
    source's own system actor, with `source` and `pauses` and no animal or file, and in one console
    warning; within `link.NOTE_LIMIT`, never cut. Not one trial starts while it holds, and the kiosk
    never tells the service a trial is ready (no busy pass)."""
    cage = _cage_with(tmp_path, source)
    service = _kiosk(cage)
    (lane,) = _lanes(service, cage, "ab01")
    _jump(cage, 5.0)
    assert all(why is None for why in _passes_until(service, cage, AT - 1.5))
    assert len(_starts(lane)) >= 1

    paused, started = [], []
    while cage.clock() < AT + FOR - 0.1:
        _step(service)
        paused.append(service.kiosk.paused_for)
        started.append(len(_starts(lane)))

    why = service.kiosk.paused_for
    assert why is not None and why.startswith(FAULTS[source][1]), why
    first = paused.index(why)
    assert set(paused[first:]) == {why} and len(paused) - first > 10
    assert set(started[first:]) == {started[first]}
    assert not service.kiosk.ready()
    # Nor does a turn given by hand: the pause is the kiosk's, whoever asks.
    assert not service.kiosk.turn("ab01", kiosk.Binding("ab01", "camera", None))
    assert len(_starts(lane)) == started[first]
    (fault,) = _rows(cage, "fault")
    assert fault["by"] == {"kind": "system", "name": source}
    assert (fault["source"], fault["pauses"], fault["why"]) == (source, True, why)
    assert "animal" not in fault and "file" not in fault
    if source == "pump":
        assert f"({_cage.PUMP_STALLED})" in why, why
    assert f" No trial starts until {UNTIL[source]}, so no animal gets water from the kiosk; a " \
        "trial in flight ends unpaid, recorded as a fault." in why
    assert why.endswith(f"Then kiosk session {FIRST} resumes by itself.") and len(why) <= \
        link.NOTE_LIMIT
    assert "--" not in why and not CLASS_NAME.search(why)
    assert _warned(service, why) == [why]
    assert _rows(cage, "fault_cleared") == []


@pytest.mark.parametrize("source", sorted(FAULTS))
def test_a_running_trial_ends_fault_unpaid(tmp_path, source):
    """ab01's trial starts just before `source` faults and would earn its reward just after. It
    ends `fault` on the fault's first frame: a line in ab01's record saying so, no fluid, nothing
    asked of the pump or charged to ab01, and the kiosk paused by the end of that pass, its
    `fault` row written then."""
    cage, service, lane = _in_flight_at_the_fault(tmp_path, source)

    (line,) = _lines(lane)
    assert line["outcome"] == "fault" and line["fluid_ml"] == 0.0
    assert AT <= cage.clock() < AT + 3 * cage.frame_period
    assert cage.pump.delivered == []
    assert lane.session.welfare.commanded == 0.0 and lane.session.welfare.deliveries == 0
    assert service.kiosk.ledger.pending() == () and service.kiosk.ledger.charged_ml() == 0.0
    assert service.kiosk.paused_for is not None
    (fault,) = _rows(cage, "fault")
    assert fault["source"] == source
    assert lane.state == kiosk.RUNNING and service.kiosk.lane_fault is None


@pytest.mark.parametrize("source", sorted(FAULTS))
def test_the_kiosk_resumes_by_itself_when_the_fault_clears(tmp_path, source):
    """The fault clears at 9 s. The first boundary after it writes one `fault_cleared` row by the
    same actor, saying the kiosk resumes, and warns it; `paused_for` is `None`, the kiosk tells the
    service a trial is ready again, and ab01's trials run on, each paid -- nobody pressed anything."""
    cage, service, lane = _in_flight_at_the_fault(tmp_path, source)
    _passes_until(service, cage, AT + FOR - 0.1)
    assert service.kiosk.paused_for is not None
    paid, started = len(cage.pump.delivered), len(_starts(lane))

    paused = _passes_until(service, cage, AT + FOR + 0.01)
    assert paused[-1] is None
    assert service.kiosk.ready()
    _passes_until(service, cage, AT + FOR + 2.0)

    (cleared,) = _rows(cage, "fault_cleared")
    assert cleared["by"] == {"kind": "system", "name": source}
    assert (cleared["source"], cleared["pauses"]) == (source, True)
    assert cleared["why"].endswith(f"kiosk session {FIRST} resumes by itself.")
    assert cleared["why"][:1].isupper() and "--" not in cleared["why"]
    assert _warned(service, cleared["why"]) == [cleared["why"]]
    assert len(_rows(cage, "fault")) == 1
    assert len(_starts(lane)) > started and len(cage.pump.delivered) > paid
    after = [line for line in _lines(lane)[1:]]
    assert after and {line["outcome"] for line in after} == {"correct"}
    # The gap before ab01's next trial says when the pause began and when it ended (M5).
    gaps = [row for row in _rows_of(lane) if row.get("kind") == "gap" and row["faults"]]
    (fault,) = gaps[0]["faults"]
    assert fault["why"] == _rows(cage, "fault")[0]["why"] and fault["until"] == cleared["at"]


def test_a_fault_shows_the_between_trials_look(tmp_path):
    """While the camera is stopped, every pass of the service refreshes the display once between
    trials -- no trial's frame, every refresh reported `IDLE`, as between any two trials -- and the
    trial the fault ended left it there."""
    cage, service, lane = _in_flight_at_the_fault(tmp_path, "camera")
    display = cage.display
    reports = shm.ReportBuffer(4096)
    display.reports(reports)
    drawn = []
    frame = display.frame

    def counted(*args, **kwargs):
        drawn.append(args)
        return frame(*args, **kwargs)

    display.frame = counted

    passes = len(_passes_until(service, cage, AT + FOR - 0.1))

    assert passes > 10 and drawn == []
    assert display.reports(reports) == passes
    assert all(flags & shm.IDLE for flags in reports.flags[:passes])


def test_a_fault_during_a_lanes_pause_leaves_the_lane_paused_after(tmp_path):
    """Staff pause ab01's lane; the camera stops and comes back while it is paused. The kiosk pauses
    and resumes by itself, and ab01's lane is still paused after -- its own pause was a person's,
    and only a person resumes it: no trial of ab01's starts until staff resume it, and then its
    trials run again."""
    cage = _cage_with(tmp_path, "camera")
    service = _kiosk(cage)
    (lane,) = _lanes(service, cage, "ab01")
    _step(service, link.ToLane(animal="ab01", command=link.Pause(by=BY)))
    assert lane.state == kiosk.PAUSED
    _jump(cage, 5.0)

    paused = _passes_until(service, cage, AT + FOR + 1.0)

    assert any(paused) and paused[-1] is None
    assert [row["source"] for row in _rows(cage, "fault_cleared")] == ["camera"]
    assert lane.state == kiosk.PAUSED and _starts(lane) == []

    _step(service, link.ToLane(animal="ab01", command=link.Resume(by=BY)))
    _passes_until(service, cage, AT + FOR + 2.0)

    assert lane.state == kiosk.RUNNING and len(_starts(lane)) >= 1


def test_two_faults_at_once_resume_only_when_both_clear(tmp_path):
    """The pump faults from 6 s to 7 s and the reservoir reads empty from 6.5 s to 8 s. The kiosk
    pauses for the pump, and when the pump clears it stays paused, saying the reservoir is why:
    no trial starts until both have cleared, each its own pair of rows."""
    cage = _cage.Cage(tmp_path, [_cage.Animal("ab01", accuracy=1.0, rt_s=0.3)],
                      [_cage.arrive(5.0, "ab01")], pump_off=[_cage.off(6.0, 1.0)],
                      reservoir_empty=[_cage.off(6.5, 1.5)])
    service = _kiosk(cage)
    (lane,) = _lanes(service, cage, "ab01")
    _jump(cage, 5.0)
    _passes_until(service, cage, 7.5)
    started = len(_starts(lane))

    assert service.kiosk.paused_for.startswith("The reservoir reads empty")
    (cleared,) = _rows(cage, "fault_cleared")
    assert cleared["source"] == "pump" and "stays paused, since the reservoir reads empty" in \
        cleared["why"]
    _passes_until(service, cage, 7.99)
    assert len(_starts(lane)) == started

    _passes_until(service, cage, 9.0)

    assert service.kiosk.paused_for is None and len(_starts(lane)) > started
    assert [(row["kind"], row["source"]) for row in _rows(cage, "fault") +
            _rows(cage, "fault_cleared")] == [("fault", "pump"), ("fault", "reservoir"),
                                               ("fault_cleared", "pump"),
                                               ("fault_cleared", "reservoir")]


def test_a_cause_of_any_length_never_cuts_the_sentence(tmp_path):
    """A touch panel whose `alive()` raises with a cause of 2,000 characters: the pause's sentence
    quotes it cut, and is whole within `link.NOTE_LIMIT`, its water fact and its end said."""
    cage = _cage_with(tmp_path, None)
    service = _kiosk(cage)
    _lanes(service, cage, "ab01")

    def broken() -> bool:
        raise OSError(5, "x" * 2000, "/dev/input/" + "y" * 400)

    cage.panel.alive = broken
    _step(service)

    why = service.kiosk.paused_for
    assert why.startswith("The touch panel stopped at ") and "(" + "x" * 10 in why, why
    assert not CLASS_NAME.search(why)
    assert len(why) <= link.NOTE_LIMIT and why.endswith("resumes by itself.")
    assert "no animal gets water from the kiosk" in why


def test_a_pause_left_open_by_a_restart_is_cleared_once_not_written_again(tmp_path):
    """The reservoir reads empty from 8 s to 9 s, and wlx taskd stops at 8.5 s, the kiosk paused.
    Started again, the kiosk is paused as it was, with no second `fault` row; past 9 s it clears,
    one `fault_cleared` row, and trials run on."""
    cage = _cage_with(tmp_path, "reservoir")
    service = _kiosk(cage)
    (lane,) = _lanes(service, cage, "ab01")
    _jump(cage, 5.0)
    _passes_until(service, cage, AT + 0.5)
    assert service.kiosk.paused_for is not None

    again, _ = _restarted(cage, touches={"ab01": "target", "cd02": "target"})

    assert again.kiosk.held is None
    assert again.kiosk.paused_for == service.kiosk.paused_for
    # The restart says first what it is paused for, never that it resumes (the review's I2).
    (said,) = [control.said for control in again.controls
               if control.kind == "warning" and "restarted" in control.said]
    assert said.startswith(f"Kiosk session {FIRST} restarted still paused, since the reservoir "
                           f"reads empty: no trial starts, so no animal gets water"), said
    assert f"from the kiosk, until {UNTIL['reservoir']}; wlx taskd stopped with it open" in said
    assert "resumes" not in said and len(said) <= link.NOTE_LIMIT
    _passes_until(again, cage, AT + FOR - 0.1)
    assert len(_rows(cage, "fault")) == 1 and _rows(cage, "fault_cleared") == []
    _passes_until(again, cage, AT + FOR + 1.0)
    assert again.kiosk.paused_for is None
    assert [row["source"] for row in _rows(cage, "fault_cleared")] == ["reservoir"]


class _Apparatus:
    """A kiosk's apparatus as its faults read it, each source faulted as `faulted` names, or none."""

    def __init__(self) -> None:
        self.faulted: str | None = None
        self.reading = identity.Reading("confirmed", "ab01", 1.0, 0.0, "camera", None)
        self.gone = identity.IdentityAbsent("gone")
        self.identity = self.pump = self.reservoir = self
        self.panel = _Panel(self)
        self.bridge = _Bridge(self)
        #: No pump has raised, so no wait holds, and no dose handed over has failed.
        self._pump_retry_at = None
        self.failed = None

    def alive(self) -> bool:
        if self.faulted == "identity":
            raise self.gone
        return self.faulted != "camera"

    def latest(self):
        return self.reading

    def fault(self) -> str | None:
        return "stalled" if self.faulted == "pump" else None

    def empty(self) -> bool:
        return self.faulted == "reservoir"


class _Bridge:
    """The USB bridge as its fault is read: a sentence already held (`bridge.Port.fault`)."""

    def __init__(self, apparatus: _Apparatus) -> None:
        self.apparatus = apparatus

    def fault(self) -> str | None:
        return "its port closed" if self.apparatus.faulted == "bridge" else None


class _Panel:
    def __init__(self, apparatus: _Apparatus) -> None:
        self.apparatus = apparatus

    def alive(self) -> bool:
        return self.apparatus.faulted != "touch"

    def latest(self):
        return None


def test_the_watch_reads_the_faults_allocating_nothing_per_frame():
    """**Hot path**: 10,000 frames of a bound trial with every source clear, and 1,000 trials ended
    `fault` by each source in turn -- a prebuilt `Interrupted`, its traceback let go as the trial
    loop lets it go -- keep nothing `kiosk.py` allocates; each fault is marked for the boundary."""
    apparatus = _Apparatus()
    faults = kiosk._Faults(apparatus)
    ended = {outcome: Interrupted(outcome)
             for outcome in (Outcome.ANIMAL_CHANGED, Outcome.LEFT, Outcome.FAULT)}
    binding = kiosk.Binding("ab01", "camera", None)
    watch = kiosk.Watch(binding, apparatus, apparatus.panel, kiosk.Settings(), ended,
                        frame_period=1 / 240, faults=faults)

    def frames(count: int) -> None:
        frame = 1
        while frame <= count:
            watch(frame)
            frame += 1

    def everything() -> None:
        apparatus.faulted = None
        watch.arm(binding)
        frames(10_000)
        for index, source in enumerate(kiosk.FAULT_SOURCES):
            apparatus.faulted = source
            for _ in range(1000):
                watch.arm(binding)
                try:
                    frames(2)
                except Interrupted as interrupted:
                    assert interrupted.outcome is Outcome.FAULT
                    interrupted.__traceback__ = None
                else:
                    raise AssertionError(f"{source} ended no trial")
            assert faults.seen[index]
            faults.seen[index] = False
            faults.causes[index] = None

    everything()
    tracemalloc.start()
    try:
        everything()
        before = tracemalloc.take_snapshot()
        everything()
        after = tracemalloc.take_snapshot()
    finally:
        tracemalloc.stop()
    grown = [stat for stat in after.compare_to(before, "filename")
             if stat.size_diff > 0 and stat.traceback[0].filename == kiosk.__file__]
    assert grown == []


def test_a_manual_reward_while_identity_is_gone_is_given_and_attributed_once_it_answers(tmp_path):
    """Nobody is at the screen; identity refuses every call from 8 s to 9 s, and staff press a manual
    reward at 8.2 s, dose 1, which cd02 drinks. The press is given -- staff's to give, capped as for nobody seen -- and nothing
    else faults; who drank it is not asked while identity is gone, and is answered, cd02, at the
    first boundary after it answers again."""
    cage = _cage.Cage(tmp_path, [_cage.Animal("ab01", accuracy=1.0, rt_s=0.3),
                                 _cage.Animal("cd02", accuracy=1.0, rt_s=0.3)],
                      [], {1: "cd02"}, identity_off=[_cage.off(AT, FOR)])
    service = _kiosk(cage)
    _lanes(service, cage, "ab01", "cd02")
    _jump(cage, AT + 0.2)
    _step(service)
    assert service.kiosk.paused_for.startswith("Identity stopped answering")
    paid = len(cage.pump.delivered)

    _step(service, link.ManualReward(by=BY))
    _passes_until(service, cage, AT + FOR - 0.1)

    assert len(cage.pump.delivered) == paid + 1
    assert service.kiosk.ledger.pending() == (1,)
    assert [row["source"] for row in _rows(cage, "fault")] == ["identity"]

    _passes_until(service, cage, AT + FOR + 0.1)

    assert service.kiosk.ledger.pending() == ()
    (attributed,) = _rows(cage, "attributed")
    assert (attributed["dose"], attributed["received_by"]) == (1, "cd02")


# --- a pump that cannot say it is clear (the PI, 2026-12-10: "Retry after a set time") ---------------


class _NoReading(welfare.Simulated):
    """A pump with no `fault()` reading, as every pump the kiosk has today: it raises at every dose
    while `dead`, giving nothing, and gives as `welfare.Simulated` does once it is not."""

    def __init__(self) -> None:
        super().__init__()
        self.dead = True
        self.asked = 0

    def deliver(self, ml: float) -> None:
        self.asked += 1
        if self.dead:
            raise _cage.PumpFault("the pump did not answer")
        super().deliver(ml)


def _dead_pump(tmp_path):
    cage = _cage_with(tmp_path, None)
    cage.pump = _NoReading()
    service = _kiosk(cage)
    (lane,) = _lanes(service, cage, "ab01")
    assert not service.kiosk._faulting.reads_pump
    _jump(cage, 5.0)
    return cage, service, lane


def _until_paused(service, cage, limit: float) -> None:
    """Passes, at least one, until the kiosk is paused."""
    _step(service)
    while service.kiosk.paused_for is None:
        assert cage.clock() < limit, "the kiosk never paused"
        _step(service)


def test_a_pump_that_fails_every_dose_costs_one_recorded_dose_per_wait(tmp_path):
    """A pump with no reading raises at every dose. ab01's first right trial's dose is charged and
    recorded as the pump's (`pump_raised`), the kiosk pauses, and it stays paused -- no trial, no
    dose -- for the whole console wait (`pump_retry_s`, ten minutes); then it resumes, the next
    trial's dose tests the pump, fails, and the kiosk pauses again. Three waits: exactly three doses
    asked of the pump, three charged and none given, a `fault` and a `fault_cleared` row and a
    warning each, every one saying the kiosk waits for the retry, never that the pump reads clear."""
    cage, service, lane = _dead_pump(tmp_path)
    wait = service.kiosk.settings.pump_retry_s
    assert wait == 600.0

    for retry in range(3):
        _until_paused(service, cage, 5.0 + (retry + 1) * (wait + 10))
        assert cage.pump.asked == retry + 1
        started = len(_starts(lane))
        _jump(cage, cage.clock() + wait - 1.0)
        for _ in range(20):
            _step(service)
        assert service.kiosk.paused_for is not None and len(_starts(lane)) == started
        assert cage.pump.asked == retry + 1
        _jump(cage, cage.clock() + 1.0)

    charged = _rows(cage, "charged")
    assert len(charged) == 3 and all(row["pump_raised"] is True for row in charged)
    assert cage.pump.delivered == []
    faults, cleared = _rows(cage, "fault"), _rows(cage, "fault_cleared")
    assert [row["source"] for row in faults] == ["pump"] * 3
    assert all("pump retry wait of 10 minutes is over" in row["why"] for row in faults)
    assert all("reads clear" not in row["why"] for row in faults + cleared)
    assert all(row["retry_at"] == pytest.approx(row["at"] + wait, abs=1e-6) for row in faults)
    # Staff are warned each time the pump fails, never once for all three.
    assert _warned(service, "The pump failed") == [row["why"] for row in faults]
    assert all(len(row["why"]) <= link.NOTE_LIMIT for row in faults)
    assert len(cleared) == 2 and all(row["why"].startswith(
        "The pump retry wait of 10 minutes is over, and the next reward tests the pump; kiosk "
        "session") for row in cleared)


def test_a_pump_that_raised_waits_the_set_time_though_it_reads_clear(tmp_path):
    """**The PI, 2026-12-12, asked in the UI: "Always wait the set time"** (WEL-28). The cage's pump
    has a `fault()` reading. It raises at ab01's first dose and its reading says it is clear at once:
    the kiosk stays paused for the whole console wait all the same, saying so, and then the next
    dose tests the pump, which gives it."""
    cage = _cage_with(tmp_path, None)
    service = _kiosk(cage)
    (lane,) = _lanes(service, cage, "ab01")
    assert service.kiosk._faulting.reads_pump
    deliver, asked = cage.pump.deliver, []

    def once(ml: float) -> None:
        asked.append(ml)
        if len(asked) == 1:
            raise _cage.PumpFault(_cage.PUMP_STALLED)
        deliver(ml)

    cage.pump.deliver = once
    _jump(cage, 5.0)
    _until_paused(service, cage, 20.0)
    wait = service.kiosk.settings.pump_retry_s
    (fault,) = _rows(cage, "fault")
    assert fault["source"] == "pump" and fault["retry_at"] == pytest.approx(fault["at"] + wait)
    assert "pump retry wait of 10 minutes is over" in fault["why"]
    assert cage.pump.fault() is None

    _jump(cage, cage.clock() + wait - 1.0)
    started = len(_starts(lane))
    for _ in range(20):
        _step(service)
    assert service.kiosk.paused_for == fault["why"]
    assert len(asked) == 1 and len(_starts(lane)) == started

    _jump(cage, cage.clock() + 1.0)
    _passes_until(service, cage, cage.clock() + 3.0)
    assert service.kiosk.paused_for is None and len(cage.pump.delivered) >= 1
    assert len(_rows(cage, "fault")) == len(_rows(cage, "fault_cleared")) == 1


def test_a_pump_that_raises_while_it_reads_faulted_waits_too_and_a_restart_keeps_the_wait(tmp_path):
    """The pump's reading has paused the kiosk, with no wait, when a manual press finds it raising:
    the wait begins then, and is in a row of its own, so a restart holds it."""
    cage = _cage_with(tmp_path, "pump")
    service = _kiosk(cage)
    _lanes(service, cage, "ab01", "cd02")
    _jump(cage, AT + 0.1)
    _step(service)
    assert service.kiosk.paused_for is not None and service.kiosk._pump_retry_at is None

    _step(service, link.ManualReward(by=BY))
    _step(service)
    wait = service.kiosk.settings.pump_retry_s
    first, second = _rows(cage, "fault")[0], _rows(cage, "fault")[-1]
    assert "retry_at" not in first and second["source"] == "pump"
    assert second["retry_at"] == pytest.approx(second["at"] + wait)
    _jump(cage, AT + FOR + 1.0)
    _step(service)
    assert cage.pump.fault() is None and service.kiosk.paused_for is not None

    again, _ = _restarted(cage, touches={"ab01": "target", "cd02": "target"})
    assert again.kiosk._pump_retry_at == second["retry_at"]


def test_a_press_that_fails_in_the_wait_of_a_pump_with_no_reading_renews_it(tmp_path):
    """The pump has no reading. It fails ab01's dose, and two minutes into that wait it fails a press:
    the wait is the set time from the press, in a `fault` row and a warning of its own, and a restart
    keeps it."""
    cage, service, _ = _dead_pump(tmp_path)
    _until_paused(service, cage, 20.0)
    _jump(cage, cage.clock() + 120.0)
    _step(service, link.ManualReward(by=BY))
    _step(service)
    first, second = [row for row in _rows(cage, "fault") if row.get("source") == "pump"]
    assert second["retry_at"] == pytest.approx(second["at"] + 600.0)
    assert second["retry_at"] > first["retry_at"] + 100.0
    assert service.kiosk._pump_retry_at == second["retry_at"]
    assert service.kiosk.paused_for == second["why"]
    assert _warned(service, "The pump failed") == [first["why"], second["why"]]
    again, _ = _restarted(cage, touches={"ab01": "target", "cd02": "target"})
    assert again.kiosk._pump_retry_at == second["retry_at"]
    assert again.kiosk.paused_for == second["why"]


def test_a_pump_that_recovers_is_given_doses_again_after_the_wait(tmp_path):
    """The pump with no reading fails ab01's first dose and is mended during the wait. When the wait
    is over the kiosk resumes by itself, the next dose tests the pump and is given, and trials run
    on, each paid, with no second pause."""
    cage, service, lane = _dead_pump(tmp_path)
    _until_paused(service, cage, 20.0)
    cage.pump.dead = False
    _jump(cage, cage.clock() + service.kiosk.settings.pump_retry_s + 0.01)

    _passes_until(service, cage, cage.clock() + 3.0)

    assert service.kiosk.paused_for is None
    assert len(cage.pump.delivered) >= 2
    assert len(_rows(cage, "fault")) == 1 and len(_rows(cage, "fault_cleared")) == 1
    (undelivered,) = [row for row in _rows(cage, "charged") if row.get("pump_raised")]
    assert undelivered["dose"] == 1


def test_the_pump_retry_wait_is_a_console_setting_with_a_floor():
    """`pump_retry_s` is a console setting: a label, a unit, a minimum and a step, ten minutes to
    start (the PI's), refused below its minimum."""
    form = kiosk.SETTING_FORMS["pump_retry_s"]
    assert (form.label, form.unit, form.minimum, form.step) == ("Pump retry wait", "s", 60.0, 60.0)
    assert kiosk.Settings().pump_retry_s == 600.0
    assert kiosk.Settings(pump_retry_s=120.0).pump_retry_s == 120.0
    for bad in (59.0, 0, -1.0, None, True, float("nan")):
        with pytest.raises(ValueError, match="pump_retry_s"):
            kiosk.Settings(pump_retry_s=bad)


def test_a_pump_retry_wait_goes_on_across_a_restart(tmp_path):
    """The pump with no reading fails a dose and wlx taskd stops two minutes into the wait. Started
    again, the kiosk is still paused for the pump, says so first, and resumes when the wait that
    began before the stop is over, not a whole wait after the restart."""
    cage, service, lane = _dead_pump(tmp_path)
    _until_paused(service, cage, 20.0)
    (fault,) = _rows(cage, "fault")
    _jump(cage, cage.clock() + 120.0)
    pump = cage.pump

    again, _ = _restarted(cage, touches={"ab01": "target", "cd02": "target"})
    assert again.kiosk.paused_for is not None and again.kiosk._pump_retry_at == fault["retry_at"]
    (said,) = [control.said for control in again.controls
               if control.kind == "warning" and "restarted" in control.said]
    assert said.startswith(f"Kiosk session {FIRST} restarted still paused, since the pump failed")
    pump.dead = False
    _jump(cage, cage.clock() + 600.0 - 120.0 + 0.01)
    _step(again)
    assert again.kiosk.paused_for is None


# --- identity whose reading raises while it says it is alive (the review's I1) --------------------


def test_identity_whose_reading_raises_while_alive_is_one_pause_until_a_reading_succeeds(tmp_path):
    """From 8 s to 9 s identity's reading raises while its `alive()` still answers. That is one
    pause, said once: `paused_for` set throughout, no trial, no second row or warning at the
    boundaries after; at 9 s a reading succeeds, one `fault_cleared` row, and trials run on."""
    cage = _cage_with(tmp_path, None)
    camera = cage.identity
    read = camera.latest

    def latest():
        if AT <= cage.clock() < AT + FOR:
            raise identity.IdentityAbsent("the stream's frame could not be decoded")
        return read()

    camera.latest = latest
    service = _kiosk(cage)
    (lane,) = _lanes(service, cage, "ab01")
    _jump(cage, 5.0)
    _passes_until(service, cage, AT)
    paused = _passes_until(service, cage, AT + FOR - 0.05)
    started = len(_starts(lane))

    why = service.kiosk.paused_for
    assert why is not None and why.startswith("Identity stopped answering at "), why
    assert not CLASS_NAME.search(why) and "(" in why
    assert set(paused[1:]) == {why} and len(paused) > 10
    (fault,) = _rows(cage, "fault")
    assert fault["source"] == "identity" and _rows(cage, "fault_cleared") == []
    assert _warned(service, "Identity stopped answering") == [why]

    _passes_until(service, cage, AT + FOR + 2.0)

    assert service.kiosk.paused_for is None and len(_starts(lane)) > started
    assert [row["source"] for row in _rows(cage, "fault_cleared")] == ["identity"]


# --- a manual press during a pause (the review's M1) ------------------------------------------------


def _pressing(tmp_path, **spells):
    """cd02 at the spout from 1 s; ab01's per-trial reward limit 2 doses, cd02's 5; a press gives 4
    doses; the cage faulted as `spells` say; both lanes open."""
    from test_kiosk_lanes import _bounds
    from test_kiosk_open import _block, _kiosk_open, _service

    cage = _cage.Cage(tmp_path, [_cage.Animal("ab01"), _cage.Animal("cd02")],
                      [_cage.arrive(1.0, "cd02")], **spells)
    service = _service(cage)
    _step(service, _kiosk_open(kiosk=_block(manual_doses=4)))
    _bounds(cage, "ab01", '"reward_correct": Ceiling(value=1, maximum=2, unit="doses")')
    _bounds(cage, "cd02", '"reward_correct": Ceiling(value=1, maximum=5, unit="doses")')
    _lanes(service, cage, "ab01", "cd02")
    _jump(cage, 2.5)
    _step(service)
    return cage, service


def test_a_press_while_the_camera_is_stopped_is_capped_as_for_nobody_seen(tmp_path):
    """The camera stops at 2 s holding the reading it stopped on, cd02 at the spout. A press of 4
    doses is not capped by cd02's limit (5), from a reading that may be stale, but as for nobody
    seen, by the smallest among the lanes, ab01's 2: refused, nothing given."""
    cage, service = _pressing(tmp_path, camera_off=[_cage.off(2.0, 5.0)])
    assert service.kiosk.paused_for.startswith("The camera stopped")

    with pytest.raises(kiosk.ManualRefused, match="past ab01's per-trial reward limit of 2"):
        service.kiosk.manual_reward(BY)

    assert cage.pump.delivered == [] and _rows(cage, "manual_reward") == []


def test_a_press_while_the_reservoir_reads_empty_is_given_and_warned(tmp_path):
    """The reservoir reads empty from 2 s. A press is staff's to give, and is given, capped by cd02
    at the spout; staff are warned the animal may have got less than was charged."""
    cage, service = _pressing(tmp_path, reservoir_empty=[_cage.off(2.0, 5.0)])
    assert service.kiosk.paused_for.startswith("The reservoir reads empty")

    assert service.kiosk.manual_reward(BY) == pytest.approx(4 * _cage.ML_PER_DOSE)
    _step(service)

    (said,) = _warned(service, "while the reservoir reads empty")
    assert said.startswith(f"a manual reward in kiosk session {FIRST} was given (dose 1")
    assert "may have got less" in said


def test_a_restored_retry_instant_is_never_more_than_one_wait_away(tmp_path):
    """The re-review's R2: a pump fault row whose `retry_at` lies further off than one wait -- as a
    clock set back between the stopped process and the next would leave it -- is held to one wait
    from the restart, so the pause cannot outlast the console's wait."""
    cage, service, lane = _dead_pump(tmp_path)
    _until_paused(service, cage, 20.0)
    path = cage.sessions / FIRST / "kiosk" / "session.jsonl"
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    for row in rows:
        if row.get("kind") == "fault" and row.get("source") == "pump":
            row["retry_at"] = row["at"] + 10 * service.kiosk.settings.pump_retry_s
    path.write_text("".join(json.dumps(row) + "\n" for row in rows))

    again, _ = _restarted(cage, touches={"ab01": "target", "cd02": "target"})
    assert again.kiosk._pump_retry_at == pytest.approx(
        again.kiosk._restarted_at + again.kiosk.settings.pump_retry_s, abs=1e-6)


# --- the wait set at the kiosk's open (the PI's approval of Service._open, 2026-12-10) ---------------


def test_a_console_set_retry_wait_reaches_a_kiosk_opened_through_the_service(tmp_path):
    """**The path**: a real kiosk's open -- no demo -- carrying a two-minute pump retry wait, through
    the wire (`link._encode_command`, `link._decode_command`) and `Service._open`, opens a kiosk
    whose settings hold it and whose `opened` row records it; and a pump with no reading that fails
    ab01's first dose keeps the kiosk paused for two minutes, not ten: no trial a second before
    they are over, the next dose asked of the pump just after."""
    import msgpack

    sent = _kiosk_open(kiosk=_block(pump_retry_s=120.0))
    payload = link._encode_command(sent)
    assert msgpack.unpackb(payload, raw=False)["kiosk"]["pump_retry_s"] == 120.0
    received = link._decode_command(payload)
    assert received.kiosk.pump_retry_s == 120.0

    cage = _cage_with(tmp_path, None)
    cage.pump = _NoReading()
    service = _service(cage)
    _step(service, received)
    assert service.kiosk is not None and service.kiosk.settings.pump_retry_s == 120.0
    opened = json.loads((cage.sessions / service.kiosk.session_id / "kiosk" / "session.jsonl")
                        .read_text().splitlines()[0])
    assert opened["settings"]["pump_retry_s"] == 120.0

    _lanes(service, cage, "ab01")
    _jump(cage, 5.0)
    _until_paused(service, cage, 20.0)
    (fault,) = _rows(cage, "fault")
    assert fault["retry_at"] == pytest.approx(fault["at"] + 120.0, abs=1e-6)
    assert "pump retry wait of 2 minutes is over" in fault["why"]
    # The pass that resumes also runs the next trial, whose dose tests the dead pump again.
    faulted = cage.clock() - (cage.clock.wall() - fault["at"])
    _jump(cage, faulted + 119.0)
    _step(service)
    assert service.kiosk.paused_for is not None
    assert _rows(cage, "fault_cleared") == [] and cage.pump.asked == 1
    _jump(cage, faulted + 120.01)
    _passes_until(service, cage, faulted + 125.0)
    assert len(_rows(cage, "fault_cleared")) == 1 and cage.pump.asked == 2


def test_an_open_that_sends_no_retry_wait_gets_ten_minutes(tmp_path):
    """An open whose kiosk block has no `pump_retry_s`, or `None`, gets the PI's ten minutes, and a
    wait below the console's minute is refused at the wire, naming the setting."""
    import msgpack

    bare = msgpack.unpackb(link._encode_command(_kiosk_open()), raw=False)
    del bare["kiosk"]["pump_retry_s"]
    received = link._decode_command(msgpack.packb(bare))
    assert received.kiosk.pump_retry_s == link.PUMP_RETRY_S == kiosk.Settings().pump_retry_s
    bare["kiosk"]["pump_retry_s"] = None
    assert link._decode_command(msgpack.packb(bare)).kiosk.pump_retry_s == 600.0

    cage = _cage_with(tmp_path, None)
    service = _service(cage)
    _step(service, received)
    assert service.kiosk is not None and service.kiosk.settings.pump_retry_s == 600.0

    bare["kiosk"]["pump_retry_s"] = 30.0
    with pytest.raises(link.CommandRefused, match="pump_retry_s"):
        link._decode_command(msgpack.packb(bare))
