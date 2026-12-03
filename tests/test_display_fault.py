"""The fault path (build E's Task 9; its design §5.7 and §9 item 3; the plan's Calls 5-7): **when the
display process dies mid-session the trial ends `FAULT`, the session pauses itself, and it resumes by
itself when the display is back in the session's mode**, both recorded as done by the rig itself,
`{"kind": "system", "name": "display"}` (`taskd.SYSTEM_DISPLAY`; accepted by wl-preproc as written,
2026-11-24).

On the no-op display (`display.NoOp.fail()` / `recover()`) everywhere, and on the display process
itself (`wlx-display offscreen --paced`, killed and started again on the same path) where it runs
(`display_gpu`: Linux on x86-64 with a Vulkan device). **The automatic pause and resume change what
the welfare-listed paused loop does** (`taskd.Session._hold`, whose bytes do not move: the resume is
asked from its per-pass `publish`, Call 6), and they go to the PI's numbered welfare review before
merge.
"""

from __future__ import annotations

import json
import os
import select
import subprocess
import threading
import time
import uuid
from dataclasses import replace
from pathlib import Path

import pytest

from _rig import DIRECT, RIG
from wl_xcon import display, shm, taskd, viewport, web
from wl_xcon.actor import Box, System
from wl_xcon.bounds import Bounds, Ceiling, Floor
from wl_xcon.codes import TRIAL_END, TRIAL_START
from wl_xcon.dio import Simulated as Card
from wl_xcon.geometry import Patch
from wl_xcon.link import Pause, Resume, Simulated, Stop
from wl_xcon.photometry import SRGB
from wl_xcon.task import Outcome
from wl_xcon.taskd import DISPLAY_NOT_BACK, PAUSE_HOUSEKEEPING_S, SYSTEM_DISPLAY, Session, SessionSpec
from wl_xcon.welfare import Deployment, Simulated as Pump

FRAME = 1 / 240
#: The three framework codes the pause uses (`tasks/allocation.py`).
PAUSE_CODE, RESUME_CODE = 4131, 4132
#: The rig itself, as every record row writes it.
RIG_ITSELF = {"kind": "system", "name": "display"}
WALL_NOW = 1_700_000_000.0
#: How many times one of these sessions may wait while paused before the test fails rather than
#: holding the suite (tests/test_taskd.py's Ruling 10).
WAIT_BUDGET = 60


def _bounds() -> Bounds:
    return Bounds(
        subject="A",
        ceilings={
            "reward_correct": Ceiling(value=0.15, maximum=0.40, unit="mL"),
            # 800 s out of the cage: what ends a session nothing else ends (Ruling 10).
            "out_of_cage": Ceiling(value=800.0, maximum=100_000.0, unit="s"),
        },
        minima={"daily_fluid": Floor(value=250.0, unit="mL")},
    )


def _spec(root: Path, **over) -> SessionSpec:
    fields = dict(
        task="tasks/fixation_detection.py", allocation="tasks/allocation.py", root=root,
        session_id="2027-01-14_01", subject="A", trials=3, frame_period=FRAME, seed=3,
        values={"fix_acquisition": 2.0, "fix_hold": 0.3, "response_deadline": 0.6,
                "target_hold": 0.2},
        bounds=_bounds(), already_delivered_today=0.0, deployment=Deployment.RIG_FIXED,
        geometry=DIRECT, session_kind="training", calibration=SRGB)
    fields.update(over)
    return SessionSpec(**fields)


class _Wall:
    """A wall clock that follows a session's frames while trials run and moves by hand while it is
    paused (`_Paused.step`)."""

    def __init__(self) -> None:
        self.at = WALL_NOW
        self.follow = None

    def __call__(self) -> float:
        return self.at + (0.0 if self.follow is None else self.follow())


class _Paused(Simulated):
    """A link whose `idle` -- the paused loop's one wait -- runs a script: on its Nth call it queues
    `script[N]`, calls `acts[N]` (the display failing or coming back), and moves the wall on by
    `step`. A session still paused after `WAIT_BUDGET` waits fails rather than hang."""

    def __init__(self, script=None, acts=None, step: float = 10.0, sleep: float = 0.0) -> None:
        super().__init__()
        self.script, self.acts = dict(script or {}), dict(acts or {})
        self.step, self.sleep = step, sleep
        self.wall: _Wall | None = None
        self.waits = 0

    def idle(self, timeout: float) -> int:
        self.waits += 1
        if self.waits > WAIT_BUDGET:
            raise RuntimeError(f"still paused after {WAIT_BUDGET} waits: nothing ended the pause")
        if self.sleep:
            time.sleep(self.sleep)
        if self.wall is not None:
            self.wall.at += self.step
        for command in self.script.get(self.waits, ()):
            self.queue(command)
        act = self.acts.get(self.waits)
        if act is not None:
            act()
        return super().idle(timeout)


class _DiesAt(display.NoOp):
    """A no-op display that dies at its `at`-th wait from now on (`fail()`), mid-trial, as a display
    process that stalls or is killed."""

    def __init__(self, mode: display.Mode, at: int | None = None) -> None:
        super().__init__(mode)
        self.at, self.waits = at, 0

    def wait(self) -> int:
        self.waits += 1
        if self.at is not None and self.waits == self.at:
            self.fail()
        return super().wait()


def _noop(at: int | None = None) -> _DiesAt:
    return _DiesAt(display.NoOp.at_period(FRAME).mode(), at)


def _session(root: Path, link: _Paused, client, **spec) -> Session:
    wall = _Wall()
    session = Session(_spec(root, **spec), card=Card(), pump=Pump(), link=link, display=client,
                      wall_clock=wall)
    session.left_cage(at=WALL_NOW)
    session.head_fixed(at=wall())
    wall.follow = session.now
    link.wall = wall
    return session


def _rows(session: Session, name: str) -> list[dict]:
    path = session.directory / name
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def _controls(session: Session) -> list[tuple]:
    return [(row["kind"], row["by"], row["trial_index"], row["event_code"])
            for row in _rows(session, "controls.jsonl")]


def _outcomes(session: Session) -> list[str]:
    return [line["outcome"] for line in _rows(session, "trials.jsonl")]


def _without(session: Session, *names: str) -> None:
    session.allocation = replace(session.allocation, task_events={
        code: name for code, name in session.allocation.task_events.items() if name not in names})


# ---------------------------------------------------------------------------
# The actor and the page
# ---------------------------------------------------------------------------


def test_the_rig_itself_is_the_display_process_as_a_system_actor():
    assert SYSTEM_DISPLAY == System("display")
    assert str(SYSTEM_DISPLAY) == "the rig (display process)"
    shown = web._who(SYSTEM_DISPLAY)
    assert "the rig" in shown and "(display process)" in shown and "unverified" not in shown


# ---------------------------------------------------------------------------
# The pause
# ---------------------------------------------------------------------------


def test_a_display_fault_ends_the_trial_as_fault_and_pauses_the_session(tmp_path):
    """**The display dies mid-trial** (its 40th refresh): the trial ends `FAULT`, its marker strobed
    and its `TRIAL_END`; at that boundary `PAUSE` is strobed, once, and the `pause` row is the rig's,
    at the trial about to run; the changes feed says the display died and that the session resumes
    by itself. The display comes back on the second wait."""
    client = _noop(at=40)
    link = _Paused(acts={2: client.recover})
    session = _session(tmp_path, link, client)

    session.run()

    assert _outcomes(session)[0] == "fault"
    codes = session.card.codes
    fault_marker = session.allocation.outcomes[Outcome.FAULT]
    end = codes.index(TRIAL_END)
    assert codes[end - 1] == fault_marker
    assert codes.count(PAUSE_CODE) == 1 and codes[end + 1] == PAUSE_CODE, codes[end - 2:end + 3]
    pause = _controls(session)[0]
    assert pause == ("pause", RIG_ITSELF, 1, PAUSE_CODE)
    (said,) = [s for kind, by, at, s in session.controls if kind == "pause"]
    assert "display process died" in said and "resumes by itself" in said
    displayed = [s for kind, by, at, s in session.controls if kind == "display"]
    assert displayed and "trial 0" in displayed[0]


def test_the_session_resumes_by_itself_when_the_display_is_back(tmp_path):
    """**Resume by itself** (the PI, 2026-11-20): the display back on the third wait, the same pass
    resumes the session as the rig: `RESUME` strobed once, straight after `PAUSE` (no trial ran
    between), the `resume` row the rig's with `paused_s` the wall's 30 s gap, and the run goes on to
    its next trials, none of them faulted."""
    client = _noop(at=40)
    link = _Paused(acts={3: client.recover}, step=10.0)
    session = _session(tmp_path, link, client)

    session.run()

    assert link.waits == 3, "it resumed on the pass the display came back in"
    codes = session.card.codes
    assert codes.count(RESUME_CODE) == 1 and codes.index(RESUME_CODE) == codes.index(PAUSE_CODE) + 1
    assert _controls(session) == [("pause", RIG_ITSELF, 1, PAUSE_CODE),
                                  ("resume", RIG_ITSELF, 1, RESUME_CODE)]
    pause, resume = _rows(session, "controls.jsonl")
    assert resume["paused_s"] == pytest.approx(30.0)
    assert resume["at"] - pause["at"] == pytest.approx(30.0)
    outcomes = _outcomes(session)
    assert outcomes[0] == "fault" and len(outcomes) > 1 and "fault" not in outcomes[1:], outcomes
    assert session.stop_kind == "completed" and session.paused_at is None
    assert not session.system_paused


class _StallsOnce(display.NoOp):
    """A no-op display whose `at`-th wait stalls once (`run.Fault`) and is alive again at once, as a
    display process restarted and found again by the trial's boundary."""

    def __init__(self, mode: display.Mode, at: int) -> None:
        super().__init__(mode)
        self.at, self.waits = at, 0

    def wait(self) -> int:
        self.waits += 1
        if self.waits == self.at:
            raise display.Fault("the display process posted no refresh (a test's stall)")
        return super().wait()


def test_a_trial_that_faulted_on_the_display_pauses_even_when_it_is_back_by_the_boundary(tmp_path):
    """**The fault pauses, not only a dead display**: a display that stalled mid-trial and is alive
    again by the trial's boundary (restarted, found again) still pauses the session as the rig at
    that boundary, and the first pass of the paused loop finds it back and resumes it."""
    link = _Paused()
    session = _session(tmp_path, link, _StallsOnce(display.NoOp.at_period(FRAME).mode(), at=40))

    session.run()

    assert _outcomes(session)[0] == "fault"
    assert _controls(session) == [("pause", RIG_ITSELF, 1, PAUSE_CODE),
                                  ("resume", RIG_ITSELF, 1, RESUME_CODE)]
    assert link.waits == 1


def test_a_display_dead_between_trials_pauses_before_the_next(tmp_path):
    """**A display found dead at a boundary** (it died after trial 0 ended, its last refresh shown):
    trial 0 ends as it would, and the session pauses as the rig before trial 1, `PAUSE` after trial
    0's `TRIAL_END` and before trial 1's `TRIAL_START`; it resumes when the display is back."""
    client = _noop()
    link = _Paused(acts={2: client.recover})
    session = _session(tmp_path, link, client)
    seen = [0]

    def die_after_first(condition, values, result):
        seen[0] += 1
        if seen[0] == 1:
            client.fail()

    session.observe = die_after_first

    session.run()

    assert _outcomes(session)[0] != "fault"
    assert _controls(session)[:2] == [("pause", RIG_ITSELF, 1, PAUSE_CODE),
                                      ("resume", RIG_ITSELF, 1, RESUME_CODE)]
    codes = session.card.codes
    first_end, pause = codes.index(TRIAL_END), codes.index(PAUSE_CODE)
    assert first_end < pause < codes.index(TRIAL_START, first_end)
    assert len(_outcomes(session)) == 3


def test_a_run_started_with_the_display_down_starts_paused(tmp_path):
    """**A run whose display is down as it starts** (its mode read, its heartbeat gone) pauses as
    the rig before its first trial: `PAUSE` before any `TRIAL_START`, the row at trial 0; it runs
    once the display is back."""
    client = _noop()
    client.fail()
    link = _Paused(acts={2: client.recover})
    session = _session(tmp_path, link, client)

    session.run()

    codes = session.card.codes
    assert codes.index(PAUSE_CODE) < codes.index(TRIAL_START)
    assert _controls(session)[:2] == [("pause", RIG_ITSELF, 0, PAUSE_CODE),
                                      ("resume", RIG_ITSELF, 0, RESUME_CODE)]
    assert len(_outcomes(session)) == 3 and "fault" not in _outcomes(session)


def test_a_screen_too_large_faults_its_trial_and_never_pauses(tmp_path):
    """**Review Focus 5 on this path**: a layout the display refuses as too large ends its trial
    `FAULT`, and the display, alive, pauses nothing (`display.Paced.failed` false)."""

    class Refusing(_DiesAt):
        wants_screens = True

        def show(self, shown, *, change: bool) -> int:
            raise display.TooLarge("the layout is 70123 bytes and the display's layout slot holds "
                                   "65536: it is refused whole, never cut")

    link = _Paused()
    session = _session(tmp_path, link, Refusing(display.NoOp.at_period(FRAME).mode()), trials=2)
    session.display_setup = SETUP

    session.run()

    assert _outcomes(session) == ["fault", "fault"]
    assert _controls(session) == [] and PAUSE_CODE not in session.card.codes and link.waits == 0


def test_a_layout_the_display_refuses_to_draw_faults_its_trial_and_never_pauses(tmp_path):
    """**Build E's whole-build review, I1**: a display that reports it drew the trial's layout
    black, refused (`display.Refused`, raised by `Display.wait` on `shm.REFUSED`), ends the trial
    `FAULT` with the sentence on the changes feed, and the display, alive and refreshing, pauses
    nothing (`display.Paced.failed` false): no `PAUSE`, no row, the run goes on to its next trial,
    which faults the same way."""
    client = _noop()
    client.refuse()
    link = _Paused()
    session = _session(tmp_path, link, client, trials=2)

    session.run()

    assert _outcomes(session) == ["fault", "fault"]
    assert _controls(session) == [] and PAUSE_CODE not in session.card.codes and link.waits == 0
    assert session.paused_at is None and not session.system_paused and client.alive()
    said = [s for kind, by, at, s in session.controls if kind == "display"]
    assert len(said) == 2 and all("not shown" in s and "NoOp.refuse" in s for s in said), said
    assert said[0].startswith("trial 0: ")


def test_a_run_whose_display_runs_at_another_rate_than_its_session_is_refused(tmp_path):
    """**Build E's whole-build review, I2** (the reviewer's probe): a session whose frames are paced
    at 240 Hz, its display back at 120 Hz between runs, is refused the run, naming both rates, as a
    person's resume at another rate is refused in a run (Call 7), before anything of the run is
    numbered, strobed or written; within `warnlist.REFRESH_WITHIN` (239.999 Hz) it runs."""
    link = _Paused()
    slow = display.NoOp.at_period(1 / 120)
    session = _session(tmp_path, link, slow, frame_period=1 / 240)
    strobed = list(session.card.codes)

    with pytest.raises(SystemExit) as refused:
        session.run()

    said = str(refused.value)
    assert said.startswith("task refused, session not started: the display process is back at "
                           "120 Hz, and this session's frames are paced at 240 Hz"), said
    assert "does not start at another rate" in said
    assert _outcomes(session) == [] and session.card.codes == strobed
    assert session.display_state is None and session.run_index is None

    near = display.NoOp(replace(display.NoOp.at_period(FRAME).mode(), refresh_mhz=239_999))
    session = _session(tmp_path / "near", _Paused(), near, trials=1)
    session.run()
    assert len(_outcomes(session)) == 1


def test_a_simulated_session_held_paused_with_nothing_to_end_it_fails_rather_than_hangs(tmp_path):
    """**Build E's whole-build review, M1**: a no-op display that dies and never comes back, on the
    simulated link, with a wall clock that never reaches the out-of-cage limit: nothing ends the
    rig's pause, and the simulated link, which never waits, raises after `link.IDLE_LIMIT` idles in
    a row rather than spin a core for ever."""
    from wl_xcon import link as _link
    from wl_xcon.link import Simulated

    client = _noop(at=40)
    session = Session(_spec(tmp_path), card=Card(), pump=Pump(), link=Simulated(), display=client,
                      wall_clock=lambda: WALL_NOW)
    session.left_cage(at=WALL_NOW)
    session.head_fixed(at=WALL_NOW)

    with pytest.raises(RuntimeError, match="held paused with nothing to end it"):
        session.run()
    assert session.paused_at is not None and session.system_paused
    assert _link.IDLE_LIMIT >= 50 * WAIT_BUDGET


# ---------------------------------------------------------------------------
# A person while the rig holds the pause (Review Focus 2)
# ---------------------------------------------------------------------------


def test_a_resume_while_the_display_is_down_is_refused(tmp_path):
    """**Review Focus 2**: a person's resume while the display is down is refused, with the sentence,
    and writes no row; the pause stays the rig's, and the session resumes by itself when the display
    is back."""
    client = _noop(at=40)
    link = _Paused(script={1: [Resume(by=Box("sam"))]}, acts={3: client.recover})
    session = _session(tmp_path, link, client)

    session.run()

    assert ("resume", Box("sam"), DISPLAY_NOT_BACK) in session.refusals
    assert DISPLAY_NOT_BACK == ("the display process is not back; the session resumes by itself "
                                "when it is")
    assert _controls(session) == [("pause", RIG_ITSELF, 1, PAUSE_CODE),
                                  ("resume", RIG_ITSELF, 1, RESUME_CODE)]
    assert session.card.codes.count(RESUME_CODE) == 1 and link.waits == 3


def test_a_persons_pause_during_a_system_pause_keeps_it_paused(tmp_path):
    """**Review Focus 2**: a person's pause while the rig holds the session makes the pause the
    person's: a `pause` row by the person, `event_code` null and nothing strobed (the rig's `PAUSE`
    marks where the gap began; wl-preproc's answer of 2026-11-24, point 4); the display back on wait
    2 resumes nothing, and the session waits for the person, whose resume on wait 6 is taken:
    `RESUME` once, the row by the person, `paused_s` from the rig's pause."""
    client = _noop(at=40)
    link = _Paused(script={1: [Pause(by=Box("jake"))], 6: [Resume(by=Box("jake"))]},
                   acts={2: client.recover}, step=10.0)
    session = _session(tmp_path, link, client)

    session.run()

    assert link.waits == 6, "the display's return resumed a person's pause"
    assert _controls(session) == [("pause", RIG_ITSELF, 1, PAUSE_CODE),
                                  ("pause", {"kind": "box", "name": "jake"}, 1, None),
                                  ("resume", {"kind": "box", "name": "jake"}, 1, RESUME_CODE)]
    codes = session.card.codes
    assert codes.count(PAUSE_CODE) == 1 and codes.count(RESUME_CODE) == 1
    assert codes.index(RESUME_CODE) == codes.index(PAUSE_CODE) + 1
    assert _rows(session, "controls.jsonl")[2]["paused_s"] == pytest.approx(60.0)
    said = [s for kind, by, at, s in session.controls if kind == "pause"]
    assert "no longer resumes by itself" in said[1] and "jake" in said[1]
    assert not any(kind == "pause" for kind, by, why in session.refusals)


def test_a_persons_pause_is_never_resumed_by_the_display(tmp_path):
    """**A person's pause when the display dies stays a person's pause**: paused by a person before
    trial 0, the display dying on wait 1 pauses nothing more, its return on wait 3 resumes nothing;
    the person's resume on wait 2, while the display is down, is refused with a sentence that does
    not promise a resume by itself; on wait 5 it is taken."""
    client = _noop()
    link = _Paused(script={2: [Resume(by=Box("sam"))], 5: [Resume(by=Box("sam"))]},
                   acts={1: client.fail, 3: client.recover})
    link.queue(Pause(by=Box("jake")))
    session = _session(tmp_path, link, client)

    session.run()

    assert link.waits == 5
    assert _controls(session)[:2] == [("pause", {"kind": "box", "name": "jake"}, 0, PAUSE_CODE),
                                      ("resume", {"kind": "box", "name": "sam"}, 0, RESUME_CODE)]
    assert all(row[1] != RIG_ITSELF for row in _controls(session))
    (refused,) = [why for name, by, why in session.refusals if name == "resume"]
    assert refused == "the display process is not back; resume once it is"


@pytest.mark.parametrize(("back_mhz", "stays"), [(120_000, True), (239_999, False)])
def test_a_display_back_in_another_mode_does_not_resume_by_itself(tmp_path, back_mhz, stays):
    """**A display back in another mode keeps the session paused** (the plan's Call 7; Task 7's
    concern 3): back at 120 Hz for a session that began at 240 Hz, its mode read afresh, the session
    stays paused, the changes feed naming both rates, once however many passes it stays; back at
    240 Hz on wait 6 it resumes. **A refresh within rounding is the session's** (Review Focus 4:
    239.999 Hz is 240 Hz's), so that one resumes on wait 2."""
    client = _noop(at=40)
    other = replace(client.mode(), refresh_mhz=back_mhz)
    link = _Paused(acts={2: lambda: client.recover(other), 6: lambda: client.recover(
        display.NoOp.at_period(FRAME).mode())})
    session = _session(tmp_path, link, client)

    session.run()

    said = [s for kind, by, at, s in session.controls if kind == "display" and by == SYSTEM_DISPLAY]
    if stays:
        assert link.waits == 6
        assert len(said) == 1, said
        assert "120 Hz" in said[0] and "240 Hz" in said[0] and "stays paused" in said[0]
    else:
        assert link.waits == 2 and said == []
    assert _controls(session) == [("pause", RIG_ITSELF, 1, PAUSE_CODE),
                                  ("resume", RIG_ITSELF, 1, RESUME_CODE)]


def test_a_resume_while_the_display_is_back_in_another_mode_is_refused_naming_both(tmp_path):
    """A person's resume while the display is back at another rate is refused too, both rates in
    the sentence: the run's frames would be paced at a rate the display does not refresh at. A stop
    ends the session, as ever."""
    client = _noop(at=40)
    other = replace(client.mode(), refresh_mhz=120_000)
    link = _Paused(script={3: [Resume(by=Box("sam"))], 4: [Stop(by=Box("sam"))]},
                   acts={2: lambda: client.recover(other)})
    session = _session(tmp_path, link, client)

    session.run()

    (why,) = [why for name, by, why in session.refusals if name == "resume"]
    assert "120 Hz" in why and "240 Hz" in why
    assert session.stop_kind == "operator" and RESUME_CODE not in session.card.codes


# ---------------------------------------------------------------------------
# What still ends a session the rig paused
# ---------------------------------------------------------------------------


def test_the_out_of_cage_limit_ends_a_system_paused_session(tmp_path):
    """**`_ends` is still asked on every pass** (`_hold`, welfare-listed, unchanged): a display that
    never comes back holds the session paused, the wall five minutes a wait, and the out-of-cage
    limit (800 s) ends it as `limit` on the third wait, never resumed."""
    client = _noop(at=40)
    link = _Paused(step=300.0)
    session = _session(tmp_path, link, client)

    session.run()

    assert session.stop_kind == "limit" and session.stopped_because.startswith("out_of_cage")
    assert link.waits == 3
    assert _controls(session) == [("pause", RIG_ITSELF, 1, PAUSE_CODE)]
    assert RESUME_CODE not in session.card.codes
    assert link.published[-1].stop_kind == "limit"


def test_a_stop_ends_a_system_paused_session_and_the_display_resumes_nothing(tmp_path):
    """A person's stop while the rig holds the pause ends the session; the display back in the same
    pass resumes nothing (no `RESUME`, no row)."""
    client = _noop(at=40)
    link = _Paused(script={2: [Stop(by=Box("sam"))]}, acts={2: client.recover})
    session = _session(tmp_path, link, client)

    session.run()

    assert session.stop_kind == "operator"
    assert [row[0] for row in _controls(session)] == ["pause", "stop"]
    assert RESUME_CODE not in session.card.codes
    assert session.refusals == [], "the rig tried to resume a stopping session"


def test_an_allocation_without_pause_codes_warns_by_the_system_actor(tmp_path):
    """**XC-352's D5, for the rig** (and wl-preproc's answer of 2026-11-24, point 4): on an allocation
    with neither `PAUSE` nor `RESUME` the rig's pause holds with the `pause unmarked` warning, said on
    the changes feed and accepted into `warnings.jsonl` by the rig itself; nothing is strobed; both
    rows carry `event_code` null, so wl-preproc times them through the clock fit."""
    client = _noop(at=40)
    link = _Paused(acts={2: client.recover})
    session = _session(tmp_path, link, client)
    _without(session, "PAUSE", "RESUME")

    session.run()

    assert PAUSE_CODE not in session.card.codes and RESUME_CODE not in session.card.codes
    assert _controls(session) == [("pause", RIG_ITSELF, 1, None), ("resume", RIG_ITSELF, 1, None)]
    warned = [(by, said) for kind, by, at, said in session.controls if kind == "warning"]
    assert [by for by, _ in warned] == [SYSTEM_DISPLAY]
    assert "no PAUSE or RESUME event code" in warned[0][1]
    (row,) = _rows(session, "warnings.jsonl")
    assert (row["code"], row["how"], row["by"]) == ("pause unmarked", "pause", RIG_ITSELF)


def test_an_allocation_with_pause_but_no_resume_strobes_the_rigs_pause_once(tmp_path):
    """wl-preproc's point 4, the other half: the rig's own pause strobes `PAUSE` exactly once and its
    row carries it; its resume, with no `RESUME` in the allocation, strobes nothing and writes null."""
    client = _noop(at=40)
    link = _Paused(acts={2: client.recover})
    session = _session(tmp_path, link, client)
    _without(session, "RESUME")

    session.run()

    assert session.card.codes.count(PAUSE_CODE) == 1 and RESUME_CODE not in session.card.codes
    assert _controls(session) == [("pause", RIG_ITSELF, 1, PAUSE_CODE),
                                  ("resume", RIG_ITSELF, 1, None)]


# ---------------------------------------------------------------------------
# On the display process itself (`display_gpu`): killed, and started again on the same path
# ---------------------------------------------------------------------------

gpu_mark = pytest.mark.display_gpu

PIXELS = (64, 36)
SETUP = display.Setup(viewports=viewport.viewports(RIG, DIRECT, pixels=PIXELS), calibration=SRGB,
                      task_patch=Patch("bottom-left", 4, 4), flip_patch=Patch("bottom-right", 4, 4),
                      pixels=PIXELS)
SLOT_BYTES = 1 << 16
MAX_ITEMS = 64
START_TIMEOUT_S = 60


@pytest.fixture
def region_path():
    base = Path("/dev/shm") if Path("/dev/shm").is_dir() else Path(os.environ.get("TMPDIR", "/tmp"))
    path = base / f"wlx-display-fault-{os.getpid()}-{uuid.uuid4().hex[:12]}"
    yield str(path)
    for leftover in base.glob(path.name + "*"):
        leftover.unlink(missing_ok=True)


class _Headless:
    """`wlx-display offscreen --paced HZ` on `path`, started, killed and started again by a test."""

    def __init__(self, display_binary, path: str) -> None:
        self.binary, self.path = str(display_binary("wlx-display")), path
        self.proc: subprocess.Popen | None = None

    def start(self, hz: float) -> None:
        command = [self.binary, "offscreen", "--paced", str(hz), "--path", self.path,
                   "--pixels", f"{PIXELS[0]},{PIXELS[1]}", "--slot-bytes", str(SLOT_BYTES),
                   "--max-items", str(MAX_ITEMS)]
        self.proc = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                     text=True)
        ready, _, _ = select.select([self.proc.stdout], [], [], START_TIMEOUT_S)
        if not (ready and self.proc.stdout.readline()):
            self.proc.kill()
            _, err = self.proc.communicate()
            pytest.fail(f"wlx-display offscreen --paced did not start: {err.strip()}")
        # Its ready line comes before its first refresh, whose heartbeat is the first: until then a
        # client reads it as not alive. Wait for that beat, as a session opened later finds it.
        probe = shm.Region.attach(self.path)
        try:
            deadline = time.monotonic() + START_TIMEOUT_S
            while probe.heartbeat_ns() == 0:
                if time.monotonic() > deadline:
                    pytest.fail("wlx-display offscreen --paced started and never beat")
                time.sleep(0.005)
        finally:
            probe.close()

    def kill(self) -> None:
        if self.proc is not None and self.proc.poll() is None:
            self.proc.kill()
        if self.proc is not None:
            self.proc.communicate()
        self.proc = None


def _on_display(root: Path, link: _Paused, client, **spec) -> Session:
    """A session on the display process, which draws: the target's look is set (the task gives it
    no start; a no-op display never resolves it), the task's first choice."""
    from wl_xcon.cli import _load_task

    task = _load_task(Path("tasks/fixation_detection.py"))
    (appearance,) = [param for param in task.params if param.name == "target_appearance"]
    values = {**_spec(root).values, "target_appearance": appearance.choices[0]}
    session = _session(root, link, client, values=values, **spec)
    session.display_setup = SETUP
    return session


@gpu_mark
def test_a_display_process_killed_mid_trial_pauses_and_its_restart_resumes(
        display_binary, region_path, tmp_path, monkeypatch):
    """**On `Display` and the display process itself**: killed 0.1 s into the first trial, which
    ends `FAULT` on the stall; the session pauses as the rig; the display started again on the same
    path (a new region, a new instance) on the second wait, the session finds it, attached again,
    and resumes as the rig; the run goes on to trials that do not fault."""
    headless = _Headless(display_binary, region_path)
    headless.start(240.0)
    client = display.Display(region_path)
    link = _Paused(acts={2: lambda: headless.start(240.0)}, sleep=PAUSE_HOUSEKEEPING_S / 5)
    session = _on_display(tmp_path, link, client)
    real = taskd.run_trial
    first = [True]

    def killing(*args, **kwargs):
        if first[0]:
            first[0] = False
            threading.Timer(0.1, headless.kill).start()
        return real(*args, **kwargs)

    monkeypatch.setattr(taskd, "run_trial", killing)
    try:
        session.run()
    finally:
        client.close()
        headless.kill()

    outcomes = _outcomes(session)
    assert outcomes[0] == "fault" and len(outcomes) == 3 and "fault" not in outcomes[1:], outcomes
    assert _controls(session) == [("pause", RIG_ITSELF, 1, PAUSE_CODE),
                                  ("resume", RIG_ITSELF, 1, RESUME_CODE)]


@gpu_mark
def test_a_display_process_back_at_another_rate_keeps_the_session_paused(
        display_binary, region_path, tmp_path):
    """**On the display process itself, Task 7's concern 3**: a display killed before the run starts
    (its region left, its heartbeat gone) starts the run paused as the rig; started again at 120 Hz
    for a run that began at 240 Hz, its new region's mode is read and the session stays paused,
    saying both rates; started again at 240 Hz, it resumes and the run's trials play."""
    headless = _Headless(display_binary, region_path)
    headless.start(240.0)
    client = display.Display(region_path)

    def again(hz: float):
        def restart():
            headless.kill()
            headless.start(hz)
        return restart

    link = _Paused(acts={1: again(120.0), 4: again(240.0)}, sleep=PAUSE_HOUSEKEEPING_S / 5)
    session = _on_display(tmp_path, link, client, trials=1)
    # The region's mode read, then the display gone, its heartbeat older than `STALL_S`: the run
    # reads the mode, and finds it dead.
    client.mode()
    headless.kill()
    deadline = time.monotonic() + 5.0
    while client.alive():
        assert time.monotonic() < deadline, "a killed display still read as alive after 5 s"
        time.sleep(0.01)
    try:
        session.run()
    finally:
        client.close()
        headless.kill()

    assert _controls(session) == [("pause", RIG_ITSELF, 0, PAUSE_CODE),
                                  ("resume", RIG_ITSELF, 0, RESUME_CODE)]
    said = [s for kind, by, at, s in session.controls if kind == "display" and by == SYSTEM_DISPLAY]
    assert len(said) == 1 and "120 Hz" in said[0] and "240 Hz" in said[0], said
    assert link.waits >= 4 and _outcomes(session) and "fault" not in _outcomes(session)
