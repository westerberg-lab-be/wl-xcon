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

import tracemalloc

import pytest

import _cage
from test_kiosk_binding import _jump, _kiosk, _lanes, _starts
from test_kiosk_controls import _lines
from test_kiosk_lanes import _rows
from test_kiosk_open import FIRST
from test_kiosk_restart import _restarted
from test_service import BY, _step
from wl_xcon import identity, kiosk, link, shm
from wl_xcon.run import Interrupted
from wl_xcon.task import Outcome

#: Each fault, the cage's spell that makes it, and how its sentence starts: what stopped.
FAULTS = {
    "identity": ("identity_off", "identity stopped answering ("),
    "camera": ("camera_off", "the camera stopped: "),
    "touch": ("panel_off", "the touch panel stopped: "),
    "pump": ("pump_off", "the pump faulted (" + _cage.PUMP_STALLED),
    "reservoir": ("reservoir_empty", "the reservoir reads empty: "),
}
#: The fault's spell, in the cage's seconds.
AT, FOR = 8.0, 1.0


def _cage_with(tmp_path, source: str | None, script=None):
    """ab01 and cd02, each touching every target 0.3 s on; ab01 at the screen from 5 s; `source`
    faulted from `AT` for `FOR` seconds."""
    spells = {} if source is None else {FAULTS[source][0]: [_cage.off(AT, FOR)]}
    return _cage.Cage(tmp_path, [_cage.Animal("ab01", accuracy=1.0, rt_s=0.3),
                                 _cage.Animal("cd02", accuracy=1.0, rt_s=0.3)],
                      script or [_cage.arrive(5.0, "ab01")], **spells)


def _passes_until(service, cage, seconds: float) -> list[str | None]:
    """The service's passes, each with its boundary, until the cage's clock reaches `seconds`: why
    the kiosk was paused after each."""
    paused = []
    while cage.clock() < seconds:
        _step(service)
        paused.append(service.kiosk.paused_for)
    return paused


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
    assert "is paused -- no new trial starts, so no animal gets water from the kiosk" in why
    assert why.endswith("when it resumes by itself") and len(why) <= link.NOTE_LIMIT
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
    assert cleared["why"].endswith(f"kiosk session {FIRST} resumes by itself")
    assert _warned(service, cleared["why"]) == [cleared["why"]]
    assert len(_rows(cage, "fault")) == 1
    assert len(_starts(lane)) > started and len(cage.pump.delivered) > paid
    after = [line for line in _lines(lane)[1:]]
    assert after and {line["outcome"] for line in after} == {"correct"}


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

    assert service.kiosk.paused_for.startswith("the reservoir reads empty")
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
    assert why.startswith("the touch panel stopped (OSError: ")
    assert len(why) <= link.NOTE_LIMIT and why.endswith("when it resumes by itself")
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
    assert service.kiosk.paused_for.startswith("identity stopped answering")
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
