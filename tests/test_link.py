"""The telemetry message a session publishes to its consoles.

S9a §9, "The telemetry contract": every number on the console comes from the object
the record is written from, never computed beside it. These tests exist to catch the
one way that rule breaks silently -- a field that quietly started summing reward
commands instead of reading `welfare.session_total()` would still look like a
telemetry message and would still pass every other test in this suite.
"""

from __future__ import annotations

import gc
import sys
import threading
import time
import weakref
from contextlib import contextmanager
from dataclasses import replace
from types import SimpleNamespace

import pytest

from _builds import builds_of
from _ports import endpoints as free_endpoints
from _rig import DIRECT, RIG, STEREOSCOPE
from wl_xcon import pointer, screen, viewport
from wl_xcon.actor import Box
from wl_xcon.bounds import Bounds, Ceiling, Floor
from wl_xcon.demoscreen import GAZE_EVERY_MS
from wl_xcon.findings import SESSION_KINDS
from wl_xcon.link import (
    MARK_BYTES,
    REFUSAL_HISTORY,
    Absent,
    CancelScheduledStop,
    BackBlock,
    CheckRun,
    ClearOwed,
    CommandRefused,
    ConfigRow,
    ConfigSetting,
    ConditionRow,
    Control,
    Drawn,
    DrawnOutline,
    DrawnWindow,
    Drum,
    Training,
    Counts,
    EndSession,
    FrameError,
    Idle,
    ManualReward,
    Mark,
    NOTE_LIMIT,
    NotDelivered,
    OpenSession,
    ParamRow,
    Pause,
    Performance,
    Preflight,
    PreflightItem,
    Question,
    Refused,
    RemoteBindRefused,
    Resume,
    ResumeSession,
    SCHEMA,
    ScheduleStop,
    ScheduledStop,
    SchemaMismatch,
    ShortfallRow,
    Simulated,
    SetForm,
    SetParameter,
    Staged,
    NextBlock,
    StartRun,
    Stop,
    Stranded,
    TEXT_LIMIT,
    Telemetry,
    Unacknowledged,
    WarningRow,
    ZmqCommands,
    ZmqConsole,
    ZmqGaze,
    ZmqLink,
    ZmqMarks,
    _command_from,
    _decode_command,
    _encode_command,
    decode,
    encode,
)
from wl_xcon.photometry import SRGB
from wl_xcon.scheduler import EVERY_TRIAL, Block, Condition, Scheduler
from wl_xcon.task import OWED, ByCriterion, Counting, Outcome, Polar
from wl_xcon.simulate import Tally
from wl_xcon.welfare import Deployment, Simulated as Pump, Welfare


def _bounds(daily_fluid: float = 250.0) -> Bounds:
    return Bounds(
        subject="A",
        ceilings={"out_of_cage": Ceiling(value=28_800.0, maximum=28_800.0, unit="s")},
        minima={"daily_fluid": Floor(value=daily_fluid, unit="mL")},
    )


def _session_with(
    delivered_ml: float,
    already_today: float | None,
    deployment: Deployment = Deployment.RIG_FIXED,
):
    """A stand-in for `Session`, carrying exactly what `Telemetry.of` reads from it.

    Not a real `Session`: constructing one loads a task file and an allocation from
    disk, which these tests have no reason to do. `Telemetry.of`'s parameters are
    untyped precisely so any object with the right shape counts as a session (see
    `link.py`). `.staged` and `.refusals` are supplied directly as plain tuples --
    stand-ins for the real `Session.staged` property and `Session.refusals` field,
    so this fixture does not need to construct either the live-parameter or the
    console-command machinery to satisfy `Telemetry.of`'s shape.

    **`.link` is a real `Absent()`, not omitted.** It used to be absent here and
    `Telemetry.of` reached it through `getattr(session, "link", None)` -- a default
    that existed only to keep this stand-in working, and that would also have
    swallowed a `Session` genuinely built without a link, and (through the second
    `getattr` beside it) a rename of `ZmqLink.refused`. Both defaults are gone; a
    session with no link is an `AttributeError` now, which is why this line is here
    rather than in `Telemetry.of`. `Absent` is what `taskd.Session` itself defaults
    to, so this is the real object and not a further stand-in.

    `delivered_ml` becomes `welfare.delivered` -- the sync box's delivered-line
    figure -- rather than `welfare.commanded`, with `commanded` pinned to a small
    fixed value distinct from it. **This distinction is load-bearing.** Once
    `.delivered` is set, `session_total()` reconciles to `max(commanded, delivered)`
    (`bounds.reconcile`), so with `commanded` small and `delivered` the larger figure
    -- never the reverse, which `reconcile_report` treats as a fault rather than
    a smaller total -- `session_total()` lands on `delivered_ml`, distinct from
    `commanded`. Set `commanded=delivered_ml` instead (an earlier version of this
    fixture did, and left `.delivered` at its default `None`) and `session_total()`
    returns exactly `commanded` -- indistinguishable from a `Telemetry.of` that read
    `welfare.commanded` directly instead of calling `.session_total()`, which is the
    one bug S9a §9 exists to catch.
    """
    welfare = Welfare(
        bounds=_bounds(),
        pump=Pump(),
        already_today=already_today,
        deployment=deployment,
        commanded=0.1,
        delivered=delivered_ml,
    )
    # The mark, because `Telemetry.of` asks for `out_of_cage_seconds` and an
    # unmarked rig session refuses rather than answering zero (PI, 2026-09-19). A
    # stand-in that skipped it would make every telemetry test here a test of that
    # refusal instead.
    welfare.left_cage(at=0.0, wall_now=0.0)
    return SimpleNamespace(
        spec=SimpleNamespace(
            session_id="2027-01-14_01",
            subject="A",
            # Read by `Telemetry.of` since 2026-09-20: two of the three kinds
            # answer `None` for chair time and a console has to say which.
            deployment=deployment,
            task="tasks/fixation_detection.py",
            allocation="tasks/allocation.py",
            bounds_config="subjects/A/bounds.py",
            # Read by `Telemetry.of` since schema 9: the setup the session runs in.
            geometry=DIRECT,
            # Read by `Telemetry.of` since schema 15: what the session is for, and its calibration.
            session_kind="training",
            calibration=SRGB,
            # Read by `Telemetry.of` since schema 21 (demo mode's Task 4): a real session's.
            demo=None,
            # Read by `Telemetry.of` since schema 24 (the rig readings build): no Nickname.
            nickname=None,
        ),
        welfare=welfare,
        stopped_because="",
        staged=(),
        refusals=(),
        # `Session.answers` (schema 23): what each refusal answers, one for each, here none.
        answers=(),
        # Stand-ins for `Session.parameters` and `Session.recent_outcomes` (P4d-2b
        # b1): the shapes `Telemetry.of` reads, as `staged` and `refusals` are. Each setting's
        # choices seventh since schema 18 (XC-401's fix round, M2), and where its value comes from
        # after them since schema 19, none said here (`tests/test_schema_19.py` reads a session's).
        parameters=(
            ("fix_hold", "s", 0.1, 1.0, 0.3, False, (), None, (), None, None),
            ("reward_correct", "mL", 0.0, 0.4, 0.15, True, (), None, (), None, None),
        ),
        recent_outcomes=("correct", "hang"),
        # Read as a plain attribute by `Telemetry.of`, exactly like `link.refused`
        # and for the same reason -- `Session.refusals` is capped at
        # `REFUSAL_HISTORY` since 2026-09-19, and its discards have to reach the
        # frame or a cap reads as a quiet session.
        refusals_dropped=0,
        link=Absent(),
        phase="running",
        stop_kind=None,
        # The one clock `Telemetry.of` reads (P4d-2a spec §10). There is no `now`
        # here on purpose: the frame clock is for timing trials, and a
        # `Telemetry.of` that handed it to `welfare` would fail on this stand-in.
        wall_now=lambda: 0.0,
        duration_warning=lambda wall_now: welfare.approaching_limit(wall_now),
        # The in-session clock (P4d-2a spec §10 item 3), read as plain attributes
        # -- like `wall_now` above, never through `welfare`, since it bounds
        # nothing and no `welfare` method takes either instant. Opened at the same
        # instant `left_cage` was given above, so `in_session_seconds` is a real
        # number rather than the `None`-before-`open()` case on this stand-in.
        opened_wall_at=0.0,
        ended_wall_at=None,
        # Stand-ins for what schema 8 reads (P4d-2b b2a): a running session, not
        # paused, nothing scheduled, no control yet -- `Session.paused_at`,
        # `.scheduled_stop`, `.controls` and `.controls_dropped`.
        paused_at=None,
        scheduled_stop=None,
        controls=(),
        controls_dropped=0,
        # Read by `Telemetry.of` since schema 10 (P4d-2b b3a): the run in progress
        # or the last one, and the service's own fields.
        task="tasks/fixation_detection.py",
        run_index=0,
        service=False,
        preflight=None,
        question=None,
        offered_tasks=(),
        # `Session.offered_titles` (schema 30; the paradigms build's Task 7).
        offered_titles=(),
        # A stand-in for `Session.performance` (schema 12, session-levels spec §5): a
        # session with nothing counted yet, its levels read as given.
        performance=Performance(Counts({}, 0), None, None, None, None, None, None, None, None),
        # `Session.resumed_at` (schema 13, XC-026): a session opened in this process.
        resumed_at=None,
        # `Session.warnings` (schema 15): nothing accepted yet.
        warnings=(),
        # `Session.plan` and `Session.left` (schema 17): the plain run, no time limit.
        plan=None,
        left=lambda which: None,
        # `Session.moments` (schema 19): the run's start alone, nothing changed yet; and no
        # setting keeps trials out of moving up (`Session.eased`).
        moments=((0, 0.0, "the run's start"),),
        eased=(),
        # `Session.suggestion` and `Session.widening` (schema 20): the rig suggests nothing.
        suggestion=None,
        widening=None,
        # `Session.staircase`, `.bars` and `.pooled` (schema 20, the trainer's panel): no
        # staircase, no confirmed progression and no pool.
        staircase=None,
        bars=None,
        pooled=None,
        # `Session.shaping` and `.full_task` (schema 22, the console settings build's Task 10): a
        # run with no training to switch.
        shaping="",
        full_task=False,
        # `Session.groups` (schema 23, the console interface rework's Task 7): a task with none.
        groups=(),
        # `Session.withdrawals` (schema 23, the whole-build review's I1): nothing withdrawn.
        withdrawals=(),
        # `Session.display_state` (schema 25, build E's Task 6): no run yet, so nothing shown.
        display_state=None,
        # `Session.eye_frame` (schema 33, the eye-calibration block's Task 8): no gaze.
        eye_frame=None,
        # `Session.tracker_frame` (schema 34): no eye tracker named.
        tracker_frame=None,
        lamp_left="",
    )


def _scheduler() -> Scheduler:
    block = Block(name="session", conditions=[Condition("only", {}, target=1)])
    return Scheduler(blocks=[block], seed=0)


def test_a_frame_reads_the_wall_once_and_is_one_instant():
    """**Task 7 fix round 1, Minor 2.** `Telemetry.of` used to read the wall for the
    two durations and let `Session.duration_warning` read it again, so a frame's
    warning and the clocks beside it could describe two moments. The wall here moves
    a second on every read: one read, and the warning is given that same instant."""
    session = _session_with(delivered_ml=1.25, already_today=3.0)
    reads: list = []

    def wall_now() -> float:
        reads.append(None)
        return float(len(reads))

    warned_at: list = []
    session.wall_now = wall_now
    session.duration_warning = lambda at: warned_at.append(at)

    telemetry = Telemetry.of(session, Tally(), _scheduler(), index=0)

    assert len(reads) == 1, "one frame, one reading of the wall"
    assert warned_at == [1.0]
    assert telemetry.out_of_cage_seconds == 1.0


def test_telemetry_reads_welfare_rather_than_recomputing_it():
    """S9a §9's one rule. The console shows what `welfare` says was delivered, never a
    sum of reward commands -- so a bug in `welfare` shows up on screen rather than being
    masked by a second, agreeing implementation."""
    session = _session_with(delivered_ml=1.25, already_today=3.0)
    tally = Tally()

    telemetry = Telemetry.of(session, tally, _scheduler(), index=7)

    assert telemetry.fluid_session_ml == session.welfare.session_total()
    assert telemetry.fluid_today_ml == session.welfare.total_today()
    assert telemetry.shortfall_ml == session.welfare.shortfall()
    assert telemetry.trial_index == 7


def test_an_unknown_day_is_none_and_never_zero():
    """`shortfall()` answers `None` for a day nobody measured, and the console must
    carry that through rather than rendering a confident 0.0 (S9a §9)."""
    session = _session_with(delivered_ml=1.0, already_today=None)

    telemetry = Telemetry.of(session, Tally(), _scheduler(), index=0)

    assert telemetry.fluid_today_ml is None
    assert telemetry.shortfall_ml is None


def _telemetry(**overrides) -> Telemetry:
    """A test telemetry object for console link tests.

    `_session_with(..., already_today=None)` already makes `fluid_today_ml` and
    `shortfall_ml` come out `None` (see `test_an_unknown_day_is_none_and_never_zero`
    above). `**overrides` lets a call site say so explicitly anyway -- via
    `dataclasses.replace` on the assembled `Telemetry` -- without this fixture
    growing a second construction path just to accept keyword tweaks.
    """
    base = Telemetry.of(_session_with(delivered_ml=1.0, already_today=None), Tally(), _scheduler(), index=0)
    return replace(base, **overrides) if overrides else base


def test_absent_publishes_nowhere_and_yields_no_commands():
    """**Unlike `dio.Absent` and `run.Unwired`, this one does not refuse**, and the
    difference is what is lost. A dropped event code is missing from a recording
    forever and a dropped reward is fluid an animal worked for. Telemetry nobody
    subscribed to loses nothing -- the record is the record, and a session with no
    console attached is a normal configuration, which is exactly how the cage-side
    kiosk runs."""
    link = Absent()

    link.publish(_telemetry())

    assert link.drain() == []


def test_simulated_keeps_what_was_published_and_returns_queued_commands():
    link = Simulated()
    link.queue(SetParameter(name="fix_hold", value=0.4, by=Box("jake")))

    link.publish(_telemetry())

    assert len(link.published) == 1
    assert link.drain() == [SetParameter(name="fix_hold", value=0.4, by=Box("jake"))]
    assert link.drain() == [], "a command is delivered once, not every boundary"


# ---------------------------------------------------------------------------
# The wire: encode/decode, and both ends over a real socket
# ---------------------------------------------------------------------------


def test_telemetry_survives_the_wire_unchanged():
    """A golden round-trip, which ADR-0003 requires of every message schema
    ("schema-versioned messages ... version field from day one"). A field that
    silently changes type on the wire is a console rendering something other than
    what the session meant.

    **Every kind of `by`** (b2b spec §6): a wl.works member, a box name, and nobody, in
    each row that names who."""
    from wl_xcon.actor import Member

    member = Member(
        name="Jake Westerberg", account="u-1", issuer="https://wl.works/api/auth", token_id="j-1"
    )
    original = _telemetry(
        fluid_today_ml=None,
        shortfall_ml=None,
        staged=(Staged(name="fix_hold", was=0.3, now=0.4, by=member, bounded=False),),
        refusals=(
            Refused(name="reward_correct", by=member, why="may not exceed 0.4 mL"),
            Refused(name="<transport>", by=None, why="could not decode command"),
        ),
        scheduled_stop=ScheduledStop("trials", 48.0, Box("jake"), "after trial 48"),
        controls=(
            Control("mark", None, 1_700_000_101.5, "mark 1 stamped while paused, before trial 40"),
            Control("note", member, 1_700_000_102.0, 'mark 1: "bubble"'),
        ),
    )

    restored = decode(encode(original))

    assert restored == original
    assert restored.fluid_today_ml is None, "None must not become 0.0 on the wire"
    assert restored.staged[0].by == member
    assert restored.refusals[0].by == member and restored.refusals[1].by is None
    assert restored.controls[0].by is None, "nobody must not become a name on the wire"


def test_a_frame_whose_by_is_no_actor_is_refused_as_a_frame():
    """b2b spec §6: a `by` that is neither a box name nor a member, as a map, is a
    frame that cannot be shown -- `FrameError`, caught where frames are read -- never
    a control rendered with a guessed sender."""
    import msgpack

    data = msgpack.unpackb(
        encode(_telemetry(controls=(Control("pause", Box("jake"), 1.0, "paused at trial 0"),))),
        raw=False,
    )
    data["controls"][0]["by"] = {"kind": "admin"}

    with pytest.raises(FrameError):
        decode(msgpack.packb(data, use_bin_type=True))


def test_a_cage_side_sessions_absent_duration_clock_survives_the_wire_as_none():
    """`out_of_cage_seconds` is `None` for a session that declared the animal is at
    home (`welfare.Deployment`, PI 2026-09-19), and a `0.0` arriving in its place
    would render as a clock that had not started rather than one that does not
    exist. msgpack has a native nil, so this is a claim about `encode`/`decode`
    keeping it and not about the format being able to."""
    original = _telemetry(out_of_cage_seconds=None)

    restored = decode(encode(original))

    assert restored.out_of_cage_seconds is None


def test_a_chaired_sessions_absent_chair_clock_survives_the_wire_as_none():
    """**The same rule on the restraint clock** (PI, 2026-09-20). `chair_seconds` is
    `None` for the two deployment kinds that take no head-fixation marks, and a
    `0.00` arriving in its place would tell an operator a restrained animal had been
    restrained for no time at all.

    Assembled from a real chaired session rather than by overriding the field, so
    this is a claim about `Telemetry.of` reading `welfare` as well as about the wire.
    """
    session = _session_with(
        delivered_ml=1.0, already_today=None, deployment=Deployment.RIG_CHAIRED
    )
    original = Telemetry.of(session, Tally(), _scheduler(), index=0)

    restored = decode(encode(original))

    assert original.chair_seconds is None, "welfare reports absent, not 0.00"
    assert restored.chair_seconds is None
    assert restored.deployment == "rig_chaired"


def test_telemetry_carries_the_deployment_so_a_console_can_say_which_absence():
    """Two of the three kinds answer `None` for chair time, for different reasons: a
    cage-side animal is never restrained and a chaired one is restrained and
    unmarked. A console that derived the kind from which fields were `None` would be
    computing, which `cli.render` promises not to do -- so the declaration is on the
    wire."""
    original = _telemetry(deployment="rig_chaired")

    restored = decode(encode(original))

    assert restored.deployment == "rig_chaired"


def test_telemetry_carries_the_warning_as_the_limit_approaches():
    """`welfare.approaching_limit` read, not recomputed -- the console's whole
    reason for showing it is that it is the same sentence the session would use."""
    session = _session_with(delivered_ml=1.0, already_today=None)
    session.welfare.warn_within = 28_800.0

    telemetry = Telemetry.of(session, Tally(), _scheduler(), index=0)

    assert telemetry.duration_warning == session.welfare.approaching_limit(0.0)
    assert telemetry.duration_warning is not None, "the threshold spans the ceiling"


def test_staged_and_refused_rows_come_back_as_objects_not_raw_dicts():
    """The round-trip above ran on a frame whose `staged` and `refusals` were both
    **empty**, so for as long as it was the only one, `decode` was free to hand back
    whatever msgpack gave it for those two fields and stay green.

    Measured, final review: hand-mutating `decode`'s `refusals=` line to
    `tuple(data["refusals"])` -- dropping the `Refused(**r)` rebuild entirely --
    left the suite at `421 passed, 0 failed`. The same mutation on the `staged=`
    line one row up *did* fail a test, because `tests/test_cli.py`'s `--link`
    end-to-end reads `{s.name for s in frame.staged}` off a frame that really
    crossed a socket. Nothing anywhere did the equivalent for `refusals`, so the
    first refusal an operator caused over a real socket would have reached
    `cli.render`'s `refusal.name` as a plain dict.

    Both fields are non-empty here, and both are checked by attribute rather than
    by equality alone -- `restored == original` on its own is a weaker claim than it
    looks, since it would still hold for anything that compared equal to the
    original tuple."""
    original = _telemetry(
        staged=(Staged(name="fix_hold", was=0.3, now=0.4, by=Box("jake"), bounded=False),),
        refusals=(
            Refused(name="reward_correct", by=Box("jake"), why="may not exceed 0.4 mL"),
            Refused(name="fx_hold", by=Box("sam"), why="not a parameter this task declares"),
        ),
    )

    restored = decode(encode(original))

    assert restored == original
    assert [type(r) for r in restored.refusals] == [Refused, Refused]
    assert [r.name for r in restored.refusals] == ["reward_correct", "fx_hold"]
    assert [r.by for r in restored.refusals] == [Box("jake"), Box("sam")]
    assert restored.refusals[0].why == "may not exceed 0.4 mL"
    assert [type(s) for s in restored.staged] == [Staged]
    assert restored.staged[0].name == "fix_hold"
    assert restored.staged[0].bounded is False


def _drain_until(link, *, tries=50, pause=0.01):
    """Call `link.drain()` repeatedly until it returns a command or `link.refused`
    has *grown* since this call started, or give up after `tries * pause` seconds
    (0.5 s by default) and return the empty list `drain()` last gave.

    **Fix round 1, judgment call 2.** The original name for this gap -- "the REQ/REP
    race" -- was a misnomer the reviewer corrected by measuring it directly, in this
    session's own scratchpad, on this machine -- **not committed under
    `docs/measurements/`, and not a claim about this system's own latency, jitter or
    throughput** (CLAUDE.md; the same disclaimer `link.py`'s `ZmqConsole` docstring
    carries for its settle delay, which this note previously lacked -- the two were
    inconsistent within this one file, and an unmarked number beside a marked one
    reads as the true one). With a zero-delay `console.send()` immediately followed
    by `link.drain()`, the first `drain()` missed the command on every one of 40
    trials, but *zero* were actually lost -- a later `drain()` always got it. There
    is no race and nothing is lost: ZeroMQ's I/O runs on a background thread that a
    zero-timeout `poll()` called in the very next Python statement gives no chance to
    run first, so the command simply is not visible *yet*. The original fix was a
    fixed `time.sleep(0.02)`, the same probe measured clean at 0/2000 -- but a fixed
    sleep tuned on one machine is exactly the kind of assumption that flakes on a
    slower or more loaded one. Retrying is bounded (never longer than `tries *
    pause`) but adaptive: it returns the instant something is visible rather than
    gambling on one wait.

    **`refused` is checked by growth, not by truthiness -- found by this helper's
    own first version being flaky.** `link.refused` is cumulative, like
    `Session.refusals` (never cleared at a boundary), so once one malformed packet
    has been refused, `if link.refused:` is true forever -- a version that checked
    it that way exited on the very first, empty `drain()` of every *later* call in
    the same test, before a real command had any time to arrive.
    """
    refused_before = len(link.refused)
    for _ in range(tries):
        commands = link.drain()
        if commands or len(link.refused) > refused_before:
            return commands
        time.sleep(pause)
    return []


def test_a_console_and_a_session_talk_over_a_real_socket(zmq_cleanup):
    """Over loopback rather than a mock, for the reason `tests/test_eye.py` uses a
    real socket: a protocol proven against a mock is a proof about the mock.

    Uses `_drain_until` rather than a fixed sleep between `console.send()` and
    `link.drain()` -- see that helper's docstring for the full story (fix round 1),
    including why its numbers are marked rather than stated as fact. An earlier
    version of this test's docstring also claimed its fixed sleep was *why*
    `link.publish`/`console.receive` below needed no settle delay of their own; the
    reviewer measured that claim false (with `ZmqConsole`'s PUB/SUB settle forced to
    `0`, the old 20 ms gap already gave 0/40 telemetry misses on its own -- same
    scratchpad probe as `_drain_until`'s, same disclaimer: not committed under
    `docs/measurements/`, not a claim about this system).
    `test_the_system_still_works_with_no_settle_delay` below proves the zero-settle
    case directly instead of leaving an unmeasured claim in a docstring comment.
    """
    link = zmq_cleanup(ZmqLink(pub_endpoint="tcp://127.0.0.1:0", rep_endpoint="tcp://127.0.0.1:0"))
    console = zmq_cleanup(ZmqConsole(link.pub_endpoint, link.rep_endpoint))

    console.send(SetParameter(name="fix_hold", value=0.4, by=Box("jake")))
    commands = _drain_until(link)
    link.publish(_telemetry())

    assert commands == [SetParameter(name="fix_hold", value=0.4, by=Box("jake"))]
    assert console.receive().session_id == _telemetry().session_id


def test_a_console_can_send_a_sequence_of_commands(zmq_cleanup):
    """Fix round 1, **CRITICAL 1**, measured: a REQ socket refuses a second `send()`
    before the first send's reply is read (`zmq.error.ZMQError: Operation cannot be
    accomplished in current state`), and `SetParameter` then `Stop` -- an operator
    adjusting a parameter and then ending the session -- is the ordinary sequence
    S9a §8 is built on. The original real-socket test above sends exactly one
    command and so never exercised this; this is the test that sends two.

    `send()` now reads the *previous* send's reply lazily, on the next `send()`,
    rather than never (see its docstring) -- proven here by the fact that the second
    `send()` does not raise.
    """
    link = zmq_cleanup(ZmqLink(pub_endpoint="tcp://127.0.0.1:0", rep_endpoint="tcp://127.0.0.1:0"))
    console = zmq_cleanup(ZmqConsole(link.pub_endpoint, link.rep_endpoint))

    console.send(SetParameter(name="fix_hold", value=0.4, by=Box("jake")))
    first = _drain_until(link)

    console.send(Stop(by=Box("jake")))
    second = _drain_until(link)

    assert first == [SetParameter(name="fix_hold", value=0.4, by=Box("jake"))]
    assert second == [Stop(by=Box("jake"))]


def test_an_undecodable_command_is_refused_not_raised(zmq_cleanup):
    """Fix round 1, **CRITICAL 2**, measured with `{"kind": "pause"}`: `drain()` used
    to decode a packet before replying to it, so an undecodable packet's exception
    propagated out of `drain` and out of `taskd.py`'s trial loop -- one garbage
    packet, or one console built against a newer schema version (S9a §9 versions the
    wire for exactly this reason, not hypothetically), ended a session with an
    animal in the chair. Worse: because the REP socket was left owing a reply, the
    *next* call's poll/recv against a perfectly valid command failed too -- one bad
    packet took the whole channel down, not just itself.

    Writes the malformed payload directly on `console._req`, bypassing
    `console.send()` (which only ever offers a real `Command`) -- this simulates a
    corrupted packet or a mismatched console build, neither of which goes through
    this codebase's own encoder. Sets `console._awaiting_reply = True` to match: the
    raw send leaves a reply outstanding on this socket exactly as a real
    `console.send()` would, and the console wrapper's own bookkeeping (fix round 1,
    CRITICAL 1) needs to agree with reality or the *next* `console.send()` below
    would try to send without first reading it.
    """
    import msgpack

    link = zmq_cleanup(ZmqLink(pub_endpoint="tcp://127.0.0.1:0", rep_endpoint="tcp://127.0.0.1:0"))
    console = zmq_cleanup(ZmqConsole(link.pub_endpoint, link.rep_endpoint))

    console._req.send(msgpack.packb({"kind": "pause"}, use_bin_type=True))
    console._awaiting_reply = True

    commands = _drain_until(link)

    assert commands == [], "nothing decodable arrived, so nothing is returned"
    assert len(link.refused) == 1
    assert "pause" in link.refused[0].why

    # The other half of CRITICAL 2: the channel must still work afterwards.
    console.send(SetParameter(name="fix_hold", value=0.4, by=Box("jake")))
    commands = _drain_until(link)
    assert commands == [SetParameter(name="fix_hold", value=0.4, by=Box("jake"))]


def test_a_link_refuses_to_bind_where_other_hosts_can_reach_it():
    """S9a §7 justifies `taskd` trusting a command's `by` field outright -- "because
    they are the same machine and the console *is* the authenticator" -- and nothing
    enforced the premise. `ZmqLink` bound whatever string it was handed, so
    `--link tcp://0.0.0.0:5571,...` was accepted in silence and any host on the lab
    network could then move `reward_correct` or issue `Stop` under any `--as` name it
    invented.

    Every form below is a bind other hosts can reach, and a refusal is cheap: the
    operator passes one more flag. The reverse mistake is an open port nobody chose,
    so anything this cannot parse is refused too rather than guessed at. No cleanup
    fixture, because the refusal happens before a `Context` exists."""
    for endpoint in (
        "tcp://0.0.0.0:5571",
        "tcp://192.168.1.50:5571",
        "tcp://*:5571",
        "tcp://eth0:5571",
        "tcp://[::]:5571",
        "udp://127.0.0.1:5571",
    ):
        try:
            ZmqLink(pub_endpoint=endpoint, rep_endpoint="tcp://127.0.0.1:0")
        except RemoteBindRefused as refused:
            assert "P4d-3" in str(refused), "the refusal must name what is waited on"
        else:
            raise AssertionError(f"{endpoint} was bound without being asked for")

    # The REP endpoint is checked too, not only the first argument -- REP is the one
    # that carries commands, so a check that only covered PUB would miss the half
    # that matters most.
    try:
        ZmqLink(pub_endpoint="tcp://127.0.0.1:0", rep_endpoint="tcp://0.0.0.0:5571")
    except RemoteBindRefused:
        pass
    else:
        raise AssertionError("a remote REP endpoint was bound without being asked for")


def _command_kinds() -> list[str]:
    """Every command kind the link accepts, read from `Command`'s own members, so a kind
    added later is in it without anyone editing this list."""
    import typing

    import wl_xcon.link as link_module

    return [member.KIND for member in typing.get_args(link_module.Command)]


def test_a_remote_bind_refusal_names_every_command_the_link_accepts_and_both_flags():
    """XC-172: the refusal listed a few commands and named `wlx run --link-allow-remote`
    alone, though the REP socket also takes (read from `Command`, not from a list here)
    open and end sessions, start runs, and engine build C3's `hand_back`, `range` and
    `revert`, and `wlx taskd` takes the same flag. A host that could reach the port could
    send any of them under an invented name, so the sentence an operator reads before
    passing the flag says all of them: each kind by its wire name, and which service
    acts on it."""
    with pytest.raises(RemoteBindRefused) as refused:
        ZmqLink(pub_endpoint="tcp://127.0.0.1:0", rep_endpoint="tcp://0.0.0.0:0")
    said = " ".join(str(refused.value).split())

    kinds = _command_kinds()
    assert len(kinds) >= 21, "the kinds were read from the code, and there are at least these"
    for kind in kinds:
        assert f"`{kind}`" in said, f"the refusal does not name the {kind!r} command"
    assert "`wlx run`" in said and "`wlx taskd`" in said, "it says which service takes which"
    assert "--link-allow-remote to `wlx run` or to `wlx taskd`" in said, "both flags are named"
    assert "reward volume" in said


def test_every_command_the_refusal_describes_is_one_the_link_accepts():
    """The table the sentence is built from has no kind `Command` lacks: a command taken
    out leaves no description of one the link no longer accepts."""
    import wl_xcon.link as link_module

    assert set(link_module._COMMAND_EXPOSURE) == set(_command_kinds())


def test_the_commands_said_to_be_wlx_taskds_alone_are_the_services_own():
    """The review's M3: the sentence says which service acts on each kind, and nothing held
    the half that says `wlx taskd` alone. The kinds the table gives to `taskd` are the ones
    the service takes between runs and a `wlx run` session refuses
    (`service._SERVICE_COMMANDS`), and those it takes in any phase, which a `wlx run` session
    refuses too (`service._ANY_PHASE`, since the console settings build's Task 8), read from there
    and never copied."""
    import wl_xcon.link as link_module
    from wl_xcon import service

    said = {
        kind for kind, (who, _) in link_module._COMMAND_EXPOSURE.items() if who == "taskd"
    }
    assert said == {command.KIND
                    for command in (*service._SERVICE_COMMANDS, *service._ANY_PHASE)}


def test_the_refusal_says_what_a_command_does_in_each_service_and_reads_as_two_lists():
    """The review's M4: in `wlx taskd` `stop` and `pause` act on the run, a manual reward is
    also given while the animal's return is awaited, and `open` carries the fluid the animal
    has had today and the warnings accepted; each list says `and` before its last item."""
    with pytest.raises(RemoteBindRefused) as refused:
        ZmqLink(pub_endpoint="tcp://127.0.0.1:0", rep_endpoint="tcp://0.0.0.0:0")
    said = " ".join(str(refused.value).split())

    assert "stop the session, or in `wlx taskd` its run" in said
    assert "pause the session, or in `wlx taskd` its run" in said
    assert "between runs or while its return is awaited" in said
    assert "the fluid it has already had today" in said and "accepting warnings" in said
    assert ", and `revert` (" in said and ", and `define_color` (" in said


def test_which_endpoints_count_as_leaving_this_machine():
    """The classification on its own, with no socket involved, because some of the
    cases cannot be bound on every machine and binding is not what is being checked.

    `127.0.0.2` is the reason this is a separate test: it is inside 127.0.0.0/8 and
    must classify as local, and a prefix match on the literal `127.0.0.1` would have
    called it remote. It is *also* not assignable on a stock macOS loopback, while
    Linux binds it, so binding it here would test something different on each host.
    Checking the predicate keeps the case on every host. What a bind that fails
    partway through `ZmqLink.__init__` owes is
    `test_a_link_that_cannot_bind_does_not_abandon_its_context`'s subject."""
    from wl_xcon.link import _binds_beyond_this_machine as beyond

    for local in (
        "tcp://127.0.0.1:5571",
        "tcp://127.0.0.2:5571",
        "tcp://127.53.19.4:0",
        "tcp://localhost:5571",
        "tcp://[::1]:5571",
        "inproc://console",
        "ipc:///tmp/wlx-console",
    ):
        assert not beyond(local), f"{local} is local and was called remote"

    for remote in (
        "tcp://0.0.0.0:5571",
        "tcp://192.168.1.50:5571",
        "tcp://10.0.0.1:5571",
        "tcp://*:5571",
        "tcp://eth0:5571",
        "tcp://[::]:5571",
        "udp://127.0.0.1:5571",
        "nonsense",
    ):
        assert beyond(remote), f"{remote} would be reachable and was called local"


def test_a_loopback_link_binds_and_an_explicit_remote_one_is_allowed(zmq_cleanup):
    """The other side of the refusal, on real sockets. Loopback still binds with
    nothing extra passed -- a guard that also blocked the ordinary case would be
    worse than the hole it closes -- and `allow_remote=True` is how somebody says a
    non-loopback bind was meant. Port 0 throughout, so neither can collide with
    anything already listening."""
    for endpoint in ("tcp://127.0.0.1:0", "tcp://localhost:0"):
        zmq_cleanup(ZmqLink(pub_endpoint=endpoint, rep_endpoint="tcp://127.0.0.1:0"))

    # Bound on purpose, and it works: the flag is about deliberateness, not about
    # disabling the transport.
    remote = zmq_cleanup(
        ZmqLink(
            pub_endpoint="tcp://0.0.0.0:0",
            rep_endpoint="tcp://0.0.0.0:0",
            allow_remote=True,
        )
    )

    assert remote.pub_endpoint.startswith("tcp://0.0.0.0:")


def _half_built(raised, cls):
    """The `cls` whose constructor raised, read from that constructor's own frame in
    the traceback `raised` holds. That frame keeps it alive for as long as the
    exception is held, which is the situation the test below is about."""
    tb = raised.tb
    while tb is not None:
        candidate = tb.tb_frame.f_locals.get("self")
        if isinstance(candidate, cls):
            return candidate
        tb = tb.tb_next
    raise AssertionError(f"no {cls.__name__} constructor frame in the traceback")


def test_a_link_that_cannot_bind_does_not_abandon_its_context(zmq_cleanup):
    """Found by triggering it: `tcp://127.0.0.2:0` is inside the loopback block, so
    the guard above lets it through, and on a stock macOS loopback it is not an
    assignable address. The `ZMQError` then raised out of `__init__` **after** the
    `Context` and the PUB socket existed and **before** any caller had a handle to
    call `close()` on. Before `__init__` had its `except`, the context was abandoned
    mid-construction, left to whatever freed the object, and the old finalizer could
    deadlock there (`link._release`'s docstring; fixed by Ruling 18).

    **What the `except` still owes is promptness**, and that is what this checks.
    Without it, the half-built link lives as long as its exception does, because the
    constructor's frame in the traceback holds it. Its context stays open and its PUB
    port stays bound for as long as a caller that logs the error, a debugger, or
    `pytest.raises` here holds on to it. The operator's retry, with the REP endpoint
    corrected and the same PUB endpoint, then fails on a port that only the failed
    attempt's exception is keeping bound.

    A REP port already in use is the failure, not `127.0.0.2`: Linux binds that
    address, so it failed only on some hosts, and the test returned early on the
    others. A port in use fails everywhere, and it is the common operator mistake."""
    import zmq

    taken = zmq_cleanup(ZmqLink(pub_endpoint="tcp://127.0.0.1:0", rep_endpoint="tcp://127.0.0.1:0"))

    # From `tests/_ports.py`, not port 0: the failed constructor releases this port and
    # the retry below binds it again, and Linux can hand a released port-0 port to
    # another socket in between (2026-10-01).
    (pub,) = free_endpoints(1)
    with pytest.raises(zmq.ZMQError) as raised:
        ZmqLink(pub_endpoint=pub, rep_endpoint=taken.rep_endpoint)
    # Held from here to the end of the test, as a caller holding the error would.
    half_built = zmq_cleanup(_half_built(raised, ZmqLink))
    # The premise: PUB bound a port, and it was REP's bind that failed.
    assert half_built.pub_endpoint == pub
    assert not hasattr(half_built, "rep_endpoint")

    try:
        retry = zmq_cleanup(
            ZmqLink(pub_endpoint=half_built.pub_endpoint, rep_endpoint="tcp://127.0.0.1:0")
        )
    except zmq.ZMQError as exc:
        raise AssertionError(
            f"the failed constructor still holds its PUB port {half_built.pub_endpoint}: {exc}"
        ) from exc
    assert retry.pub_endpoint == half_built.pub_endpoint
    assert half_built._ctx.closed, "the failed constructor left its context open"


def test_a_flood_of_undecodable_packets_cannot_grow_the_link_without_bound(zmq_cleanup):
    """The test above proves one bad packet is recorded rather than raised. This one
    proves the *thousandth* is not, because `link.refused` was cumulative and
    uncapped and the party deciding its length is the peer, not this end.

    The realistic source is the one `drain()`'s own docstring names: a console built
    against a bumped `SCHEMA` fails to decode nothing -- it fails to *encode*
    something this end understands -- and keeps trying, every packet, forever. Each
    one appended a `Refused`, and `Telemetry.of` re-encoded the whole accumulation
    into every PUB frame at every trial boundary, so both the per-boundary work and
    the frame grew linearly with how long the broken console stayed connected.

    `REFUSAL_HISTORY + 5` packets here rather than a thousand: the property is the
    trim, and the trim either holds at the boundary or does not. What fell off is in
    `refused_dropped`, which is what keeps this a cap rather than a quieter version
    of the silent drop the docstring argues against."""
    import msgpack

    link = zmq_cleanup(ZmqLink(pub_endpoint="tcp://127.0.0.1:0", rep_endpoint="tcp://127.0.0.1:0"))
    console = zmq_cleanup(ZmqConsole(link.pub_endpoint, link.rep_endpoint))

    sent = REFUSAL_HISTORY + 5
    for n in range(sent):
        console._req.send(msgpack.packb({"kind": f"from_a_newer_console_{n}"}, use_bin_type=True))
        console._awaiting_reply = True
        _drain_until(link)
        console._req.recv()
        console._awaiting_reply = False

    assert len(link.refused) == REFUSAL_HISTORY, "the refusal list is unbounded again"
    assert link.refused_dropped == sent - REFUSAL_HISTORY
    # The newest are the ones kept: an operator looking at a console wants what just
    # happened, not what happened first.
    assert f"from_a_newer_console_{sent - 1}" in link.refused[-1].why
    assert f"from_a_newer_console_{sent - REFUSAL_HISTORY}" in link.refused[0].why


def test_telemetry_caps_the_refusal_feed_and_counts_what_it_dropped():
    """The same bound one hop out. `Telemetry.of` concatenates `session.refusals`
    with `session.link.refused` and publishes the result, so capping only the link
    would still let an operator's own refusals -- or the sum of the two -- grow a
    frame without limit.

    `refusals_dropped` adds both losses: what `ZmqLink` already trimmed off its own
    list, and what this cap drops from the concatenation. They cannot double-count,
    because an entry the link discarded never reaches the concatenation at all."""
    session = _session_with(delivered_ml=1.0, already_today=None)
    session.refusals = tuple(
        (f"param_{n}", "jake", "not a parameter this task declares")
        for n in range(REFUSAL_HISTORY + 3)
    )
    session.answers = ((None, None),) * len(session.refusals)
    session.link = Simulated(
        refused=[Refused(name="<transport>", by=None, why="newest")],
        refused_dropped=7,
    )

    telemetry = Telemetry.of(session, Tally(), _scheduler(), index=0)

    assert len(telemetry.refusals) == REFUSAL_HISTORY
    # The session's 53 plus the link's 1 is 54, so 4 fall off this end -- plus the 7
    # the link had already discarded before any of this reached `Telemetry.of`.
    assert telemetry.refusals_dropped == 4 + 7
    assert telemetry.refusals[-1].why == "newest", "the newest must survive the cap"
    assert telemetry.refusals[0].name == "param_4", "the oldest are the ones dropped"


def test_telemetry_refuses_a_session_with_no_link_rather_than_publishing_none():
    """Final-review m5. `Telemetry.of` used to read the link as
    `getattr(getattr(session, "link", None), "refused", ())` -- two defaults, one of
    which existed only to let this file's `SimpleNamespace` stand-in omit `.link`.

    Both hid the same failure. A `Session` genuinely built without a link, or a
    rename of `ZmqLink.refused`, would have made every transport refusal disappear
    from telemetry with nothing raising and the suite still green -- which is the
    shape `dio.Absent`, `welfare.Absent` and `run.Unwired` all exist to refuse
    rather than paper over. `Absent` and `Simulated` now answer `refused` with
    empties of their own, so the read has no reason to be defensive."""
    session = _session_with(delivered_ml=1.0, already_today=None)
    del session.link

    try:
        Telemetry.of(session, Tally(), _scheduler(), index=0)
    except AttributeError:
        pass
    else:
        raise AssertionError("a session with no link published telemetry anyway")


def test_publish_sends_with_dontwait_and_swallows_again(zmq_cleanup):
    """S9a §9's one hard requirement on `publish`: it must never block. **Fix round
    1, IMPORTANT**: nothing previously tested that `flags=zmq.DONTWAIT` is actually
    passed -- deleting it would not have failed a single test. Structural, per
    CLAUDE.md ("no timing claim without a measurement"), rather than a wall-clock
    attempt to fill a PUB queue: the reviewer measured that a real PUB socket does
    not raise `zmq.Again` under load in the first place, it drops the message
    instead, so `publish`'s `except zmq.Again` is correct, deliberate defensive code
    for a documented possibility this build's sockets do not appear to reach --
    **not dead code**, which is exactly what a wall-clock test finding no reachable
    case would wrongly suggest to a future reader.
    """
    import zmq

    link = zmq_cleanup(ZmqLink(pub_endpoint="tcp://127.0.0.1:0", rep_endpoint="tcp://127.0.0.1:0"))

    calls = []

    def fake_send(data, flags=0):
        calls.append(flags)
        raise zmq.Again("simulated full queue")

    link._pub.send = fake_send

    link.publish(_telemetry())  # must not raise

    assert calls == [zmq.DONTWAIT]


def test_the_system_still_works_with_no_settle_delay(zmq_cleanup):
    """Fix round 1, judgment call 1: `ZmqConsole.__init__`'s default 50 ms settle
    delay reduces one real but non-critical gap (see the class docstring) -- it is
    never a correctness requirement, because retrying (`_drain_until`, and the same
    idea applied to `receive` below) is what actually makes delivery reliable, not a
    sleep. Proven by setting `settle_s=0` directly rather than trusting the class
    docstring's measurements at the nonzero default to also describe the zero case.

    Uses `with` for both ends -- exercising `__enter__`/`__exit__` (fix round 1,
    judgment call 3) rather than only the explicit `close()` every other test here
    uses -- and checks `.closed` after both blocks exit, not only the functional
    behaviour inside them. The mutation harness found this necessary: `__enter__`
    returning something other than `self` breaks attribute access inside the block
    and so is already caught, but a neutered `__exit__` that skips `self.close()`
    entirely leaves both blocks looking identical from the inside -- only checking
    afterwards catches it. Also registers both ends with `zmq_cleanup` (fix round 2)
    as a backup: this test's whole point is exercising `__exit__`, so its own
    cleanup must not be the only thing standing between a broken `__exit__` and an
    abandoned `Context`.
    """
    with zmq_cleanup(ZmqLink(pub_endpoint="tcp://127.0.0.1:0", rep_endpoint="tcp://127.0.0.1:0")) as link:
        with zmq_cleanup(ZmqConsole(link.pub_endpoint, link.rep_endpoint, settle_s=0)) as console:
            console.send(SetParameter(name="fix_hold", value=0.4, by=Box("jake")))
            commands = _drain_until(link)
            link.publish(_telemetry())

            assert commands == [SetParameter(name="fix_hold", value=0.4, by=Box("jake"))]
            assert console.receive().session_id == _telemetry().session_id
        assert console._sub.closed and console._req.closed, "__exit__ must close the console"
    assert link._pub.closed and link._rep.closed, "__exit__ must close the link"


def test_close_releases_both_sockets(zmq_cleanup):
    """Found by the mutation harness (`tools/mutate.py --all wl_xcon/link.py`
    reported `close` surviving), the same way `test_record.py` found `close`
    surviving there. The real-socket test above calls `close()` in a `finally`
    purely for hygiene -- so a full suite run does not accumulate open sockets and
    ports across hundreds of tests -- without ever checking that anything closed;
    gutting `close()`'s body would not have failed a single test before this one.
    Also registers both ends with `zmq_cleanup` (fix round 2): this test's whole
    point is exercising `close()`, so its own explicit calls below must not be the
    only thing standing between a broken `close()` and an abandoned `Context` --
    `zmq_cleanup`'s teardown does not depend on `close()` working."""
    link = zmq_cleanup(ZmqLink(pub_endpoint="tcp://127.0.0.1:0", rep_endpoint="tcp://127.0.0.1:0"))
    console = zmq_cleanup(ZmqConsole(link.pub_endpoint, link.rep_endpoint))
    assert not link._pub.closed and not link._rep.closed
    assert not console._sub.closed and not console._req.closed

    link.close()
    console.close()

    assert link._pub.closed and link._rep.closed
    assert console._sub.closed and console._req.closed


def test_close_terminates_the_context_and_a_second_close_is_harmless(zmq_cleanup):
    """`close()` now runs the same release the collector would (`link._release`,
    Ruling 18), so this pins what it owes on the ordinary path: the context is
    terminated, not only the sockets closed, and calling it again does nothing and
    raises nothing -- `with` plus an explicit `close()` inside it is an ordinary way
    to call it twice."""
    link = zmq_cleanup(ZmqLink(pub_endpoint="tcp://127.0.0.1:0", rep_endpoint="tcp://127.0.0.1:0"))
    console = zmq_cleanup(ZmqConsole(link.pub_endpoint, link.rep_endpoint, settle_s=0))

    link.close()
    console.close()

    assert link._ctx.closed, "close() left the link's context unterminated"
    assert console._ctx.closed, "close() left the console's context unterminated"

    link.close()
    console.close()

    assert link._pub.closed and link._rep.closed and link._ctx.closed
    assert console._sub.closed and console._req.closed and console._ctx.closed


@contextmanager
def _interrupted_once(sock):
    """Inside this block, `sock.close` raises `KeyboardInterrupt` once, before it
    closes anything, and is the real `close` from then on. That is a Ctrl-C landing
    between `_release`'s two `sock.close` calls.

    **The block, not the test, owns the stand-in.** If nothing called it -- a
    neutered `close()` or `_release` -- it is removed on the way out. Left in place,
    `zmq_cleanup`'s teardown would call it through `Context.destroy`, and a
    `KeyboardInterrupt` there ends the whole pytest session, not one test: the
    mutation harness saw `close` "caught" by a suite that stopped at 425 of 1092."""

    def close(*args, **kwargs):
        del sock.close  # the next call reaches the real method
        raise KeyboardInterrupt("a Ctrl-C between the two sock.close calls")

    sock.close = close
    try:
        yield
    finally:
        if "close" in vars(sock):
            del sock.close


def test_a_close_interrupted_partway_leaves_the_net_armed_and_a_second_close_finishes(
    zmq_cleanup,
):
    """Ruling 19 (2026-09-27), from the review of Ruling 18. `close()` used to be
    `self._finalizer()`, and `weakref.finalize` removes its registry entry *before*
    it calls `_release`. So a release interrupted partway -- a Ctrl-C between the two
    `sock.close` calls, during `wlx run`'s `with` exit -- left no net at all: the
    finalizer was dead, a second `close()` did nothing, and the context was never
    terminated. `close()` now runs `_release` itself and detaches the finalizer only
    once it has returned, so the net stays armed and a second `close()` finishes the
    release. Both ends, because each has its own `close()`."""
    link = zmq_cleanup(ZmqLink(pub_endpoint="tcp://127.0.0.1:0", rep_endpoint="tcp://127.0.0.1:0"))
    console = zmq_cleanup(ZmqConsole(link.pub_endpoint, link.rep_endpoint, settle_s=0))

    for end, second in ((link, link._rep), (console, console._req)):
        name = type(end).__name__

        with _interrupted_once(second), pytest.raises(KeyboardInterrupt):
            end.close()

        assert not end._ctx.closed, f"the {name}'s release was not interrupted"
        assert end._finalizer.alive, f"an interrupted close() disarmed the {name}'s net"

        end.close()

        assert second.closed, f"a second close() left the {name}'s socket open"
        assert end._ctx.closed, f"a second close() left the {name}'s context unterminated"
        assert not end._finalizer.alive, f"a completed close() left the {name}'s net armed"


@contextmanager
def _collector_paused():
    """No automatic collection runs inside this block, so the only one that can free
    what a test drops is the one the test starts itself, on its own thread. Without
    this, an allocation after the drop could trigger a collection on the test's own
    thread -- and under the deadlock these tests exist for, that would hang the suite
    instead of failing a test."""
    was_enabled = gc.isenabled()
    gc.disable()
    try:
        yield
    finally:
        if was_enabled:
            gc.enable()


def _collected_within(seconds: float) -> bool:
    """Run one full cyclic collection on a daemon thread, and say whether it returned
    within `seconds`.

    **A daemon thread and a bounded join, so the deadlock is a failure and not a
    hang.** Before Ruling 18 this collection never returned: `pyzmq`'s `Context._term`
    waits in `zmq_ctx_destroy` with the GIL released, so this thread could sit there
    while the join below timed out and the test failed. A stuck thread keeps the
    collector marked busy for the rest of the process, so a later `gc.collect()`
    returns at once having collected nothing; the tests after a failure here fail
    too, loudly, rather than hanging."""
    collector = threading.Thread(target=gc.collect, name="wlx-test-collector", daemon=True)
    collector.start()
    collector.join(timeout=seconds)
    return not collector.is_alive()


# **None of the three tests below registers its cyclic object with `zmq_cleanup`, on
# purpose.** That fixture's teardown calls `destroy` on the context. If the collector
# thread is stuck in `term()` on that context, which is the failure these tests
# exist to catch, a second `term()` from the teardown blocks too, and a bounded failure
# becomes a hung suite. When the tests pass, the collector has already terminated the
# context. `tests/_zmq_release.py`'s autouse fixture, which holds every object a test
# builds, is imported only by `test_serve.py` and `test_cli.py`, so it holds nothing
# here. If it ever did, the object would never become garbage, and these tests would
# fail on `ctx.closed` instead of exercising the collector. They could not pass by it.
#
# **What each test holds, and why it cannot change the outcome.** It holds the
# context strongly, and the sockets only through `weakref`s. A context refers to its
# sockets only through its own `WeakSet`, so holding it keeps no socket reachable.
# A strong reference to a socket would keep it in that `WeakSet`, and the old
# `destroy` would then have closed it, so that kind of reference would hide the bug.
# `ctx.closed` stands for the sockets: libzmq's `zmq_ctx_term` returns only once every
# socket in the context is closed, and pyzmq sets `closed` only after it returns. The
# `weakref`s then show that the net let go of the sockets once it ran, and did not
# keep them alive.


def test_an_unclosed_link_in_a_reference_cycle_is_released_by_the_collector():
    """**Ruling 18.** `wlx run --link`'s `ZmqLink` sits in a reference cycle,
    `Session -> Rig -> Session.wall_now -> Session`. If `close()` never ran, only the
    cyclic collector frees it, and the finalizer is the only thing that releases its
    sockets and context. That finalizer used to be `ctx.destroy`. It found no sockets
    in the context's `WeakSet`, because the collector had already cleared them, and
    `term()` then waited forever for sockets that were still open, on the collecting
    thread, which in `wlx run` is the trial process. Reproduced 2026-09-27, in a bare
    script and in this suite. The link here is put in a cycle of its own, which is the
    same situation without building a `Session`."""
    with _collector_paused():
        link = ZmqLink(pub_endpoint="tcp://127.0.0.1:0", rep_endpoint="tcp://127.0.0.1:0")
        link._cycle = link
        ctx = link._ctx
        sockets = [weakref.ref(link._pub), weakref.ref(link._rep)]
        del link

        returned = _collected_within(10.0)

    assert returned, "collecting an unclosed ZmqLink in a reference cycle hung for 10 s"
    assert ctx.closed, "the collector freed the link without terminating its context"
    assert all(ref() is None for ref in sockets), "the finalizer kept the link's sockets alive"


def test_an_unclosed_console_in_a_reference_cycle_is_released_by_the_collector(zmq_cleanup):
    """The console side of the test above. The link it connects to is an ordinary
    one, registered with `zmq_cleanup`. Only the console is dropped in a cycle."""
    link = zmq_cleanup(ZmqLink(pub_endpoint="tcp://127.0.0.1:0", rep_endpoint="tcp://127.0.0.1:0"))
    with _collector_paused():
        console = ZmqConsole(link.pub_endpoint, link.rep_endpoint, settle_s=0)
        console._cycle = console
        ctx = console._ctx
        sockets = [weakref.ref(console._sub), weakref.ref(console._req)]
        del console

        returned = _collected_within(10.0)

    assert returned, "collecting an unclosed ZmqConsole in a reference cycle hung for 10 s"
    assert ctx.closed, "the collector freed the console without terminating its context"
    assert all(ref() is None for ref in sockets), "the finalizer kept the console's sockets alive"


def test_a_console_that_failed_to_connect_is_released_by_the_collector_too():
    """A `ZmqConsole` whose `connect` raises is half-built: its context and its SUB
    socket exist, and the REQ socket does not. Nothing ever calls `close()` on it,
    because no caller ever had a handle. So the finalizer has to release exactly the
    sockets that got made, and from inside a cycle as well. The subclass plants the
    cycle before the constructor runs, and records the context and a `weakref` to
    the socket even though the constructor raises. That is the only way to reach an
    object whose construction failed."""
    import zmq

    planted: dict = {}

    class _Cyclic(ZmqConsole):
        def __init__(self, *args, **kwargs):
            self._cycle = self
            try:
                super().__init__(*args, **kwargs)
            finally:
                planted["ctx"] = self._ctx
                planted["sub"] = weakref.ref(self._sub)

    with _collector_paused():
        try:
            _Cyclic("tcp://a b:5571", "tcp://127.0.0.1:1", settle_s=0)
        except zmq.ZMQError:
            pass
        else:  # pragma: no cover -- libzmq accepted a host with a space in it
            raise AssertionError("connect accepted 'tcp://a b:5571'")

        returned = _collected_within(10.0)

    assert returned, "collecting a half-built ZmqConsole in a reference cycle hung for 10 s"
    assert planted["ctx"].closed, "the collector freed the console without terminating its context"
    assert planted["sub"]() is None, "the finalizer kept the console's SUB socket alive"


def test_the_phase_and_the_kind_of_stop_survive_the_wire():
    """Schema 6 (P4d-2a). A console built against 5 would render an awaiting-return
    frame's advancing clock as a running session, which is why the version moved."""
    original = _telemetry(phase="awaiting_return", stop_kind="limit")

    restored = decode(encode(original))

    assert restored == original
    assert restored.schema == SCHEMA


def test_a_running_sessions_stop_kind_is_none_on_the_wire_and_never_empty():
    restored = decode(encode(_telemetry()))

    assert restored.stop_kind is None
    assert restored.phase == "running"


def test_a_returned_command_is_refused_through_the_unknown_kind_path(zmq_cleanup):
    """P4d-2a spec §10, Task 8: `ReturnedToCage` and its `"returned"` wire kind are
    gone -- the PI ruled the wl-works ELN owns the return, not a console, so the
    browser will never send one and this file implements no such command any more.
    A packet still tagged `"returned"` -- an old console build, or a corrupted one --
    must be refused exactly like any other kind this file does not recognize, never
    decoded into a command. Same shape as
    `test_an_undecodable_command_is_refused_not_raised`: the raw send bypasses
    `console.send()` (which only ever offers a real `Command`), and the channel must
    still work afterwards."""
    import msgpack

    link = zmq_cleanup(ZmqLink(pub_endpoint="tcp://127.0.0.1:0", rep_endpoint="tcp://127.0.0.1:0"))
    console = zmq_cleanup(ZmqConsole(link.pub_endpoint, link.rep_endpoint))

    console._req.send(
        msgpack.packb(
            {"kind": "returned", "at": 1_700_000_123.5, "by": JAKE, "confirmed": True},
            use_bin_type=True,
        )
    )
    console._awaiting_reply = True

    commands = _drain_until(link)

    assert commands == [], "a 'returned' packet must not build a command"
    assert len(link.refused) == 1
    assert "returned" in link.refused[0].why

    # The other half: the channel must still work afterwards.
    console.send(SetParameter(name="fix_hold", value=0.4, by=Box("jake")))
    commands = _drain_until(link)
    assert commands == [SetParameter(name="fix_hold", value=0.4, by=Box("jake"))]


# ---------------------------------------------------------------------------
# Schema 7 (P4d-2b b1): what the browser console reads
# ---------------------------------------------------------------------------


def test_schema_7_reads_the_configuration_from_the_session():
    """Spec §3: which task, which allocation, which bounded config, and the parameter
    rows -- each from the object the record is written from."""
    session = _session_with(delivered_ml=1.0, already_today=None)

    telemetry = Telemetry.of(session, Tally(), _scheduler(), index=0)

    assert telemetry.schema == SCHEMA
    assert telemetry.task == "tasks/fixation_detection.py"
    assert telemetry.allocation == "tasks/allocation.py"
    assert telemetry.bounds_config == "subjects/A/bounds.py"
    assert telemetry.params == (
        ParamRow("fix_hold", "s", 0.1, 1.0, 0.3, False),
        ParamRow("reward_correct", "mL", 0.0, 0.4, 0.15, True),
    )
    assert telemetry.recent_outcomes == ("correct", "hang")


def test_the_limits_are_the_ones_welfare_reads_them_against():
    """`floor_ml` is the day's floor and `out_of_cage_limit_s` the ceiling's *value*
    -- the number `welfare.must_stop` compares with -- never its maximum."""
    session = _session_with(delivered_ml=1.0, already_today=None)
    session.welfare.bounds.ceilings["out_of_cage"] = Ceiling(
        value=3_600.0, maximum=28_800.0, unit="s"
    )

    telemetry = Telemetry.of(session, Tally(), _scheduler(), index=0)

    assert telemetry.floor_ml == 250.0
    assert telemetry.out_of_cage_limit_s == 3_600.0


def test_a_cage_side_session_has_no_limit_to_publish():
    """`None`, never `0.0`: a cage-side session has no out-of-cage ceiling at all, and
    a zero would read as a limit already reached."""
    session = _session_with(delivered_ml=1.0, already_today=None)
    session.welfare = Welfare(
        bounds=Bounds(
            subject="A",
            ceilings={},
            minima={"daily_fluid": Floor(value=250.0, unit="mL")},
        ),
        pump=Pump(),
        already_today=None,
        deployment=Deployment.CAGE_SIDE,
    )
    session.spec.deployment = Deployment.CAGE_SIDE
    session.duration_warning = lambda wall_now: None

    telemetry = Telemetry.of(session, Tally(), _scheduler(), index=0)

    assert telemetry.out_of_cage_limit_s is None
    assert telemetry.out_of_cage_seconds is None


def test_the_last_reward_is_welfares_instant_and_none_before_the_first():
    session = _session_with(delivered_ml=1.0, already_today=None)
    assert Telemetry.of(session, Tally(), _scheduler(), index=0).last_reward_at is None

    session.welfare.last_delivery_wall_at = 1_700_000_123.0

    telemetry = Telemetry.of(session, Tally(), _scheduler(), index=0)
    assert telemetry.last_reward_at == 1_700_000_123.0


def test_a_frame_carries_the_one_instant_it_was_read_at():
    """Ledger Ruling 1 (2026-09-27): `wall_at` is the wall reading `Telemetry.of`
    already takes once per frame -- the instant the frame's durations and warning
    describe, on the session's anchored clock -- so a console ages the frame from it
    and never from a host clock of its own. Still one reading: the wall here moves a
    second on every read, as in `test_a_frame_reads_the_wall_once_and_is_one_instant`."""
    session = _session_with(delivered_ml=1.0, already_today=None)
    reads: list = []

    def wall_now() -> float:
        reads.append(None)
        return 100.0 + len(reads)

    session.wall_now = wall_now

    telemetry = Telemetry.of(session, Tally(), _scheduler(), index=0)

    assert len(reads) == 1, "one frame, one reading of the wall"
    assert telemetry.wall_at == 101.0
    assert telemetry.out_of_cage_seconds == 101.0


def test_schema_7_survives_the_wire_with_its_absences_intact():
    """The golden round trip, with every new field populated and every new `None`
    present: a missing reward time, a cage-side limit, an unset parameter, and a
    categorical one whose value is a string."""
    original = _telemetry(
        params=(
            ParamRow("fix_hold", "s", 0.1, 1.0, 0.3, False),
            ParamRow("target_appearance", "", None, None, None, False),
            ParamRow("shape", "", None, None, "penguin", False),
        ),
        recent_outcomes=("correct", "hang", "no_fixation"),
        last_reward_at=None,
        out_of_cage_limit_s=None,
    )

    restored = decode(encode(original))

    assert restored == original
    assert [type(p) for p in restored.params] == [ParamRow, ParamRow, ParamRow]
    assert restored.params[1].value is None
    assert restored.params[2].value == "penguin"
    assert restored.recent_outcomes == ("correct", "hang", "no_fixation")
    assert restored.last_reward_at is None
    assert restored.out_of_cage_limit_s is None


def test_a_console_can_be_given_a_shorter_receive_timeout(zmq_cleanup):
    """P4d-2b b1: `wlx serve`'s telemetry thread looks between receives at whether it
    should stop, so its wait is short. `wlx console` keeps the 5 s it always had."""
    import zmq

    link = zmq_cleanup(
        ZmqLink(pub_endpoint="tcp://127.0.0.1:0", rep_endpoint="tcp://127.0.0.1:0")
    )
    short = zmq_cleanup(
        ZmqConsole(link.pub_endpoint, link.rep_endpoint, settle_s=0, receive_timeout_s=0.05)
    )
    default = zmq_cleanup(ZmqConsole(link.pub_endpoint, link.rep_endpoint, settle_s=0))

    assert short._sub.getsockopt(zmq.RCVTIMEO) == 50
    assert default._sub.getsockopt(zmq.RCVTIMEO) == 5000
    try:
        short.receive()
    except TimeoutError:
        pass
    else:
        raise AssertionError("a console received a frame nobody published")


def test_a_frame_error_with_no_message_names_only_the_exception_type():
    """Fix round 2, M-e: `f"{type(exc).__name__}: {exc}"` for an exception whose
    own `str()` is empty left a dangling `"FormatError: "` -- a trailing colon and
    space naming nothing, reading as truncated rather than as "no message".
    `0xc1` is msgpack's one reserved, never-used byte, and `msgpack.unpackb`
    raises `FormatError` on it with an empty message -- a real trigger, not a
    synthetic one, confirmed by hand before writing this test."""
    try:
        decode(b"\xc1")
    except FrameError as exc:
        assert str(exc) == (
            "a telemetry frame could not be decoded, so it is not shown: FormatError"
        )
    else:
        raise AssertionError("msgpack's one reserved byte did not raise FrameError")


# ---------------------------------------------------------------------------
# M8 (P4d-2a's review, closed in P4d-2b b2a): a setting's value is checked where
# the command is decoded
# ---------------------------------------------------------------------------


#: "jake" typed at the box, as a hand-built packet carries it: an actor's map (b2b spec
#: §6), never the bare string the wire refuses.
JAKE = {"kind": "box", "name": "jake"}


def _packed(**fields) -> bytes:
    import msgpack

    return msgpack.packb(fields, use_bin_type=True)


@pytest.mark.parametrize(
    "value",
    [True, False, None, [0.4], {"v": 0.4}, float("nan"), float("inf"), float("-inf")],
)
def test_a_setting_that_is_not_a_real_number_or_a_word_is_refused_where_it_is_decoded(
    value,
):
    """M8: `SetParameter.value` was a type hint nothing enforced, so a string reached
    `bounds._finite`, raised `TypeError`, and `run()`'s fault handler ended the whole
    session. A value is a finite real number that is not a `bool`, or a word for a
    categorical parameter; anything else is refused here, naming the parameter and
    the sender, so the refusal a console shows says whose write it was."""
    with pytest.raises(CommandRefused) as refused:
        _decode_command(_packed(kind="set", name="fix_hold", value=value, by=JAKE))

    assert refused.value.name == "fix_hold"
    assert refused.value.by == Box("jake")
    assert "'fix_hold' was sent" in refused.value.why
    assert "the session runs on" in refused.value.why


def test_a_whole_number_decodes_as_a_float_and_a_word_as_itself():
    """A browser's JSON gives `1` for one and `0.5` for a half; both are numbers. A
    categorical choice travels as its word, and `Session.set` checks it against the
    task's `choices`."""
    whole = _decode_command(_packed(kind="set", name="fix_window", value=2, by=JAKE))
    word = _decode_command(_packed(kind="set", name="shape", value="penguin", by=JAKE))

    assert whole == SetParameter(name="fix_window", value=2.0, by=Box("jake"))
    assert type(whole.value) is float
    assert word == SetParameter(name="shape", value="penguin", by=Box("jake"))


@pytest.mark.parametrize(
    "by", [None, {"kind": "box", "name": ""}, {"kind": "box", "name": "   "}, 7]
)
def test_a_command_that_does_not_say_who_sent_it_is_refused(by):
    """S9a §6: every write records its actor. A packet with no usable `by` is refused
    by name rather than recorded as written by nobody."""
    fields = {"kind": "set", "name": "fix_hold", "value": 0.4}
    if by is not None:
        fields["by"] = by

    with pytest.raises(CommandRefused) as refused:
        _decode_command(_packed(**fields))

    assert refused.value.name == "fix_hold"
    assert refused.value.by is None
    assert "who sent it" in refused.value.why


def test_a_string_by_on_the_wire_is_refused_naming_the_rule():
    """b2b spec §6: a name with nothing to say what kind it is is not an actor."""
    import msgpack
    from wl_xcon.link import CommandRefused, _decode_command

    with pytest.raises(CommandRefused) as refused:
        _decode_command(msgpack.packb({"kind": "stop", "by": "jake"}, use_bin_type=True))
    assert refused.value.by is None
    assert "as an actor" in refused.value.why
    assert "a bare name is not one since b2b" in refused.value.why


def test_a_member_survives_the_wire_and_a_frame():
    from wl_xcon.actor import Member
    from wl_xcon.link import Pause, _decode_command, _encode_command

    member = Member(name="Jake Westerberg", account="u-1", issuer="https://wl.works/api/auth", token_id="j-1")
    assert _decode_command(_encode_command(Pause(by=member))) == Pause(by=member)


def test_a_setting_with_no_parameter_name_is_refused():
    with pytest.raises(CommandRefused) as refused:
        _decode_command(_packed(kind="set", name="", value=0.4, by=JAKE))

    assert refused.value.name == "<transport>"
    assert "no parameter name" in refused.value.why


def test_a_malformed_setting_over_the_wire_is_a_refusal_naming_it_and_the_link_goes_on(
    zmq_cleanup,
):
    """The path, not the piece: a real packet on a real socket, a refusal that names
    the parameter and the sender (so the feed says whose write it was), and a channel
    that still carries the next command."""
    link = zmq_cleanup(ZmqLink(pub_endpoint="tcp://127.0.0.1:0", rep_endpoint="tcp://127.0.0.1:0"))
    console = zmq_cleanup(ZmqConsole(link.pub_endpoint, link.rep_endpoint))

    # `True`, not a word: a word is a categorical choice on the wire, and whether it
    # is one of this parameter's choices is `Session.set`'s to say.
    console._req.send(_packed(kind="set", name="fix_hold", value=True, by=JAKE))
    console._awaiting_reply = True
    commands = _drain_until(link)

    assert commands == []
    assert [(r.name, r.by) for r in link.refused] == [("fix_hold", Box("jake"))]

    console.send(SetParameter(name="fix_hold", value=0.4, by=Box("jake")))
    assert _drain_until(link) == [SetParameter(name="fix_hold", value=0.4, by=Box("jake"))]


# ---------------------------------------------------------------------------
# M8 fix round 1: TEXT_LIMIT's stated bound is kept for what a refusal sentence
# quotes, not just for a name or a word
# ---------------------------------------------------------------------------


def test_a_refusal_sentence_quotes_at_most_text_limit_characters_of_a_huge_value():
    """The check the reviewer ran: one packet with a 100,000-float list produced a
    refusal `why` of 500,152 characters before this fix. `_quoted` keeps the
    sentence inside `TEXT_LIMIT`'s promise -- a fixed ceiling on the fixed words
    around the quoted value, not on the value itself."""
    huge = [0.4] * 100_000
    with pytest.raises(CommandRefused) as refused:
        _decode_command(_packed(kind="set", name="fix_hold", value=huge, by=JAKE))

    why = refused.value.why
    assert len(why) < 2 * TEXT_LIMIT + 200
    assert "…" in why


def test_a_setting_with_an_over_long_name_is_refused_without_quoting_all_of_it():
    """The no-name refusal used to embed `{name!r}` unbounded -- the very case
    `TEXT_LIMIT` exists for. `_quoted` truncates it too."""
    long_name = "x" * (TEXT_LIMIT + 1)
    with pytest.raises(CommandRefused) as refused:
        _decode_command(_packed(kind="set", name=long_name, value=0.4, by=JAKE))

    assert long_name not in refused.value.why


def test_an_unknown_kind_is_quoted_within_text_limit():
    """The b2a final review: the unknown-kind refusal quoted the kind whole, so one
    packet could put a string of any length into the transport refusal every frame
    carries. `_quoted` bounds it as it bounds the rest."""
    kind = "x" * 100_000
    with pytest.raises(ValueError) as refused:
        _decode_command(_packed(kind=kind, by=JAKE))

    assert len(str(refused.value)) < TEXT_LIMIT + 100
    assert kind not in str(refused.value)


@pytest.mark.parametrize(
    ("by", "expected"),
    [
        (JAKE, Box("jake")),
        ({"kind": "box", "name": ""}, None),
        ({"kind": "box", "name": "   "}, None),
        ("jake", None),
        (7, None),
        ({"kind": "box", "name": "x" * (TEXT_LIMIT + 1)}, None),
    ],
)
def test_the_no_name_refusal_records_by_under_the_same_rule_as_actor(by, expected):
    """The no-name refusal used to take `data["by"]` unbounded and unchecked for
    blank, unlike `_actor`. It now records the sender only when it is an actor
    `_actor` would also accept -- since b2b a map, never a bare string -- and `None`
    otherwise."""
    with pytest.raises(CommandRefused) as refused:
        _decode_command(_packed(kind="set", name="", value=0.4, by=by))

    assert refused.value.by == expected


def test_the_no_name_refusal_records_unknown_when_by_is_missing_entirely():
    with pytest.raises(CommandRefused) as refused:
        _decode_command(_packed(kind="set", name="", value=0.4))

    assert refused.value.by is None


# ---------------------------------------------------------------------------
# P4d-2b b2a: the five controls on the wire (spec §5.1)
# ---------------------------------------------------------------------------

_CONTROLS = [
    Pause(by=Box("jake")),
    Resume(by=Box("jake")),
    Mark(mark=7, note="reward line bubble", by=Box("jake"),
         pressed_at=1_700_000_000.25, received_at=1_700_000_000.5),
    Mark(mark=2**64 - 1, note="", by=Box("jake"), pressed_at=None, received_at=None),
    ScheduleStop(kind="clock", value="14:30", by=Box("jake")),
    ScheduleStop(kind="trials", value=40, by=Box("jake")),
    ScheduleStop(kind="fluid", value=12.5, by=Box("jake")),
    CancelScheduledStop(by=Box("jake")),
]


@pytest.mark.parametrize("command", _CONTROLS, ids=lambda c: type(c).__name__)
def test_each_control_survives_the_wire_with_who_sent_it(command):
    """Spec §5.1: `SetParameter | Stop` gains `Pause`, `Resume`, `Mark`,
    `ScheduleStop` and `CancelScheduledStop`, each carrying `by`."""
    restored = _decode_command(_encode_command(command))

    assert restored == command
    assert type(restored) is type(command)


@pytest.mark.parametrize(
    "command", [ClearOwed(condition="near", by=Box("jake")),
                ClearOwed(condition="near", by=Box("jake"), rest=True),
                Drum(scope="run", by=Box("jake"))],
    ids=["clear one", "clear the rest", "drum"])
def test_clearing_a_trial_and_switching_drumming_survive_the_wire_with_who_sent_them(command):
    """The PI, 2026-10-11: a console control to clear a trial from the count, and drumming switched
    by the trainer (engine build C2a)."""
    assert _decode_command(_encode_command(command)) == command
    assert (ClearOwed.KIND, Drum.KIND) == ("clear", "drum")


@pytest.mark.parametrize("command", [NextBlock(by=Box("jake")), BackBlock(by=Box("jake"))],
                         ids=["next block", "back one"])
def test_moving_a_block_on_or_back_survives_the_wire_with_who_sent_it(command):
    """The PI, 2026-10-19, "'Next' and 'back one'": two commands, each recorded with who (engine
    build C2b)."""
    restored = _decode_command(_encode_command(command))

    assert restored == command and type(restored) is type(command)
    assert (NextBlock.KIND, BackBlock.KIND) == ("next_block", "back_block")


@pytest.mark.parametrize(
    ("fields", "said"),
    [
        ({"kind": "clear", "condition": "", "by": JAKE}, "condition is text"),
        ({"kind": "clear", "by": JAKE}, "condition is text"),
        ({"kind": "clear", "condition": "near", "rest": "yes", "by": JAKE},
         "rest is true or false"),
        ({"kind": "drum", "scope": "on", "by": JAKE}, "block, run or off"),
        ({"kind": "drum", "by": JAKE}, "block, run or off"),
    ],
)
def test_a_malformed_clear_or_drum_is_refused_where_it_is_decoded(fields, said):
    with pytest.raises(CommandRefused) as refused:
        _decode_command(_packed(**fields))

    assert refused.value.name == fields["kind"]
    assert said in refused.value.why


@pytest.mark.parametrize("command", [Training(setting="clear", on=True, by=Box("jake")),
                                     Training(setting="first_answers", on=False, by=Box("jake"))])
def test_a_training_switch_survives_the_wire_with_who_sent_it(command):
    """The PI, 2026-10-18: the training aid *clear* and the percentage setting, each switched on and
    off by a trainer, recorded with who."""
    assert _decode_command(_encode_command(command)) == command
    assert Training.KIND == "training"


@pytest.mark.parametrize(
    ("fields", "said"),
    [
        ({"kind": "training", "setting": "drum", "on": True, "by": JAKE},
         "a training setting is clear or first_answers"),
        ({"kind": "training", "on": True, "by": JAKE},
         "a training setting is clear or first_answers"),
        ({"kind": "training", "setting": "clear", "on": "yes", "by": JAKE}, "on is true or false"),
    ],
)
def test_a_malformed_training_switch_is_refused_where_it_is_decoded(fields, said):
    with pytest.raises(CommandRefused) as refused:
        _decode_command(_packed(**fields))

    assert refused.value.name == "training" and said in refused.value.why


def test_the_controls_cross_a_real_socket_in_order(zmq_cleanup):
    link = zmq_cleanup(ZmqLink(pub_endpoint="tcp://127.0.0.1:0", rep_endpoint="tcp://127.0.0.1:0"))
    console = zmq_cleanup(ZmqConsole(link.pub_endpoint, link.rep_endpoint))

    seen = []
    for command in _CONTROLS:
        console.send(command)
        seen += _drain_until(link)

    assert seen == _CONTROLS


def test_each_command_names_its_kind():
    """What a refusal is filed under, and what `taskd` names in its feed."""
    assert [type(c).KIND for c in _CONTROLS] == [
        "pause", "resume", "mark", "mark", "schedule", "schedule", "schedule", "cancel",
    ]
    assert Stop.KIND == "stop" and SetParameter.KIND == "set"


@pytest.mark.parametrize(
    ("fields", "name", "said"),
    [
        ({"kind": "pause"}, "pause", "who sent it"),
        ({"kind": "resume", "by": {"kind": "box", "name": ""}}, "resume", "who sent it"),
        ({"kind": "cancel", "by": 3}, "cancel", "who sent it"),
        ({"kind": "mark", "mark": 0, "note": "", "by": JAKE}, "mark", "mark number"),
        ({"kind": "mark", "mark": -1, "note": "", "by": JAKE}, "mark", "mark number"),
        ({"kind": "mark", "mark": True, "note": "", "by": JAKE}, "mark", "mark number"),
        ({"kind": "mark", "mark": "3", "note": "", "by": JAKE}, "mark", "mark number"),
        ({"kind": "mark", "mark": 3, "note": None, "by": JAKE}, "mark", "note"),
        ({"kind": "mark", "mark": 3, "note": "x" * 501, "by": JAKE}, "mark", "note"),
        ({"kind": "mark", "mark": 3, "note": "", "by": JAKE, "pressed_at": "now"}, "mark", "pressed_at"),
        ({"kind": "mark", "mark": 3, "note": "", "by": JAKE, "received_at": float("nan")}, "mark", "received_at"),
        ({"kind": "schedule", "stop": "blocks", "value": 3, "by": JAKE}, "schedule", "clock, trials or fluid"),
        ({"kind": "schedule", "stop": "clock", "value": "25:00", "by": JAKE}, "schedule", "HH:MM"),
        ({"kind": "schedule", "stop": "clock", "value": "9:05", "by": JAKE}, "schedule", "HH:MM"),
        ({"kind": "schedule", "stop": "clock", "value": 1430, "by": JAKE}, "schedule", "HH:MM"),
        ({"kind": "schedule", "stop": "trials", "value": 0, "by": JAKE}, "schedule", "whole number of trials"),
        ({"kind": "schedule", "stop": "trials", "value": 2.5, "by": JAKE}, "schedule", "whole number of trials"),
        ({"kind": "schedule", "stop": "trials", "value": True, "by": JAKE}, "schedule", "whole number of trials"),
        ({"kind": "schedule", "stop": "fluid", "value": 0, "by": JAKE}, "schedule", "mL"),
        ({"kind": "schedule", "stop": "fluid", "value": float("inf"), "by": JAKE}, "schedule", "mL"),
        ({"kind": "schedule", "stop": "fluid", "value": "5", "by": JAKE}, "schedule", "mL"),
    ],
)
def test_a_malformed_control_is_refused_by_name_where_it_is_decoded(fields, name, said):
    """The M8 rule for every control: a field that is the wrong type or out of its
    domain is a refusal with a sentence, filed under the command's kind, never a
    command that faults the session later."""
    with pytest.raises(CommandRefused) as refused:
        _decode_command(_packed(**fields))

    assert refused.value.name == name
    assert said in refused.value.why


def test_check_schedule_is_the_one_rule_for_what_a_schedule_may_be():
    """`taskd` asks the same question of a schedule that reached it without the
    wire (`link.Simulated`), so there is one rule for it."""
    from wl_xcon.link import check_schedule

    assert check_schedule("clock", "00:00") is None
    assert check_schedule("clock", "23:59") is None
    assert check_schedule("trials", 1) is None
    assert check_schedule("fluid", 0.01) is None
    assert "HH:MM" in check_schedule("clock", "24:00")
    assert "whole number" in check_schedule("trials", 1.0)
    assert "mL" in check_schedule("fluid", -2.0)
    assert "clock, trials or fluid" in check_schedule("never", 1)


# ---------------------------------------------------------------------------
# P4d-2b b2a: the mark signal (spec §5.1) -- a third loopback socket, checked once
# per frame, and read into a buffer the link already holds
# ---------------------------------------------------------------------------


def _marked_link(zmq_cleanup) -> ZmqLink:
    return zmq_cleanup(
        ZmqLink(
            pub_endpoint="tcp://127.0.0.1:0",
            rep_endpoint="tcp://127.0.0.1:0",
            mark_endpoint="tcp://127.0.0.1:0",
        )
    )


def _signalled(link, *, tries=200, pause=0.005) -> int:
    """`link.mark_signal()` until it answers a number, bounded as `_drain_until` is and
    for its reason: a signal just sent is not visible to the very next statement."""
    for _ in range(tries):
        mark = link.mark_signal()
        if mark:
            return mark
        time.sleep(pause)
    return 0


def test_a_mark_signal_reaches_the_rig_as_its_number(zmq_cleanup):
    """Spec §5.1: the signal is a fixed-size sequence number. `wlx serve` sends it the
    moment M is pressed, and `taskd` reads it in the frame it arrives."""
    link = _marked_link(zmq_cleanup)
    marks = zmq_cleanup(ZmqMarks(link.mark_endpoint))

    marks.signal(7)
    marks.signal(2**64 - 1)

    assert _signalled(link) == 7
    assert _signalled(link) == 2**64 - 1
    assert link.mark_signal() == 0, "each signal is read once"


def test_the_calibration_key_reaches_the_rig_on_the_mark_socket_as_no_mark_number(zmq_cleanup):
    """`link.BY_HAND` (the eye-calibration block's Task 7): eight bytes with the top bit set, sent
    as a mark's signal is and read as one, and past every number a mark can have (`MARK_ID_LIMIT`,
    2^53 − 1), so `taskd` tells the two apart by the number alone."""
    from wl_xcon.link import BY_HAND, MARK_LIMIT
    from wl_xcon.serve import MARK_ID_LIMIT

    link = _marked_link(zmq_cleanup)
    marks = zmq_cleanup(ZmqMarks(link.mark_endpoint))

    marks.signal(BY_HAND)
    marks.signal(MARK_ID_LIMIT)

    assert BY_HAND == 2**63 and MARK_ID_LIMIT < BY_HAND <= MARK_LIMIT
    assert BY_HAND.to_bytes(MARK_BYTES, "big")[0] == 0x80
    assert _signalled(link) == BY_HAND
    assert _signalled(link) == MARK_ID_LIMIT


def test_with_nothing_waiting_the_check_answers_zero_every_time(zmq_cleanup):
    link = _marked_link(zmq_cleanup)

    assert [link.mark_signal() for _ in range(1000)] == [0] * 1000


def test_the_per_frame_check_keeps_nothing_it_allocates(zmq_cleanup):
    """Hot-path discipline (CLAUDE.md): the check runs every frame, so it must not
    leave memory behind. Measured with `tracemalloc` over ten thousand checks with
    nothing waiting: what is allocated and still held afterwards is nothing. What it
    costs per frame in time is `tools/measure_mark_check.py`'s to say, not this
    test's."""
    import tracemalloc

    link = _marked_link(zmq_cleanup)
    check = link.mark_signal
    for _ in range(100):
        check()
    tracemalloc.start()
    try:
        before = tracemalloc.take_snapshot()
        for _ in range(10_000):
            check()
        after = tracemalloc.take_snapshot()
    finally:
        tracemalloc.stop()

    import wl_xcon.link as link_module

    held = [
        stat
        for stat in after.compare_to(before, "filename")
        if stat.size_diff > 0 and stat.traceback[0].filename == link_module.__file__
    ]
    assert held == []


def test_a_link_given_no_mark_endpoint_has_no_mark_socket_and_answers_zero(zmq_cleanup):
    """`wlx run --link PUB,REP` still works as it did (P4d-2b b1): no third socket,
    and a check that answers zero and never blocks."""
    link = zmq_cleanup(ZmqLink(pub_endpoint="tcp://127.0.0.1:0", rep_endpoint="tcp://127.0.0.1:0"))

    assert link.mark_endpoint is None
    assert link.mark_signal() == 0


def test_a_signal_that_is_not_eight_bytes_naming_a_mark_is_refused_at_the_next_drain(
    zmq_cleanup,
):
    """A malformed signal is not a mark, and it is not dropped silently either: the
    frame only counts it (one integer, no list to grow mid-trial) and `drain`, at the
    boundary, turns the count into one refusal a console shows."""
    link = _marked_link(zmq_cleanup)
    raw = zmq_cleanup(ZmqMarks(link.mark_endpoint))
    raw._push.send(b"abc")
    raw._push.send(bytes(MARK_BYTES))  # eight bytes, but zero is never a mark
    raw._push.send(b"x" * 20)
    raw.signal(9)

    assert _signalled(link) == 9
    assert link.mark_signal() == 0
    assert link.drain() == []
    (refusal,) = link.refused
    assert refusal.name == "mark"
    assert refusal.why.startswith("3 mark signal(s) were not eight bytes naming a mark")
    assert link.mark_malformed == 0, "the count is spent once it is refused"


def test_idle_hands_back_a_mark_as_soon_as_it_arrives(zmq_cleanup):
    """While paused, the loop waits in `idle`, and a mark is stamped the moment it
    arrives rather than at the end of the wait. Bounded by the wait itself."""
    link = _marked_link(zmq_cleanup)
    marks = zmq_cleanup(ZmqMarks(link.mark_endpoint))

    marks.signal(11)
    started = time.monotonic()
    mark = link.idle(5.0)

    assert mark == 11
    assert time.monotonic() - started < 4.0, "idle waited out its timeout with a mark waiting"


def test_idle_wakes_for_a_command_and_leaves_it_for_drain(zmq_cleanup):
    link = _marked_link(zmq_cleanup)
    console = zmq_cleanup(ZmqConsole(link.pub_endpoint, link.rep_endpoint, settle_s=0))

    console.send(Resume(by=Box("jake")))
    started = time.monotonic()
    mark = link.idle(5.0)

    assert mark == 0
    assert time.monotonic() - started < 4.0, "idle waited out its timeout with a command waiting"
    assert _drain_until(link) == [Resume(by=Box("jake"))]


def test_idle_with_nothing_arriving_waits_its_timeout_and_answers_zero(zmq_cleanup):
    link = _marked_link(zmq_cleanup)

    started = time.monotonic()
    assert link.idle(0.05) == 0
    assert time.monotonic() - started >= 0.04


@pytest.mark.parametrize(
    "seconds",
    [float("nan"), float("inf"), float("-inf"), -1.0, -0.001, 2_147_483.648, 1e306, True, "5", None],
)
def test_idle_refuses_a_timeout_zeromq_cannot_take_before_it_polls(
    zmq_cleanup, monkeypatch, seconds
):
    """XC-432: `idle` gave `int(timeout * 1000)` to the poll unchecked, so -0.001 s or
    less was a poll of -1 ms or less, which pyzmq reads as wait forever, and NaN or
    infinity raised `ValueError` or `OverflowError` from `int()` rather than a sentence.
    XC-046's check (`_wait_ms`) now covers it, raised before a poller is built."""
    import zmq

    link = _marked_link(zmq_cleanup)

    def _polled(*args, **kwargs):
        raise AssertionError("a poller was built, so idle began to wait, before the timeout was checked")

    monkeypatch.setattr(zmq, "Poller", _polled)

    with pytest.raises(ValueError, match="^timeout must be a number of seconds from 0 "):
        link.idle(seconds)


def test_idle_of_zero_returns_at_once(zmq_cleanup):
    link = _marked_link(zmq_cleanup)

    started = time.monotonic()
    assert link.idle(0) == 0
    assert link.idle(0.0) == 0
    assert time.monotonic() - started < 1.0


def test_the_mark_endpoint_is_refused_where_other_hosts_can_reach_it():
    """The mark socket is a third door into the session, and gets the first two's
    rule: loopback unless `allow_remote` says otherwise."""
    with pytest.raises(RemoteBindRefused, match="PULL"):
        ZmqLink(
            pub_endpoint="tcp://127.0.0.1:0",
            rep_endpoint="tcp://127.0.0.1:0",
            mark_endpoint="tcp://0.0.0.0:0",
        )


def test_close_releases_the_mark_socket_too(zmq_cleanup):
    link = _marked_link(zmq_cleanup)
    marks = zmq_cleanup(ZmqMarks(link.mark_endpoint))

    link.close()
    marks.close()

    assert link._mark.closed and link._ctx.closed
    assert marks._push.closed and marks._ctx.closed


def test_an_unclosed_link_with_a_mark_socket_is_released_by_the_collector():
    """Ruling 18, for the third socket: it is appended to the list the finalizer
    holds the moment it exists, or collecting an unclosed link hangs on it."""
    with _collector_paused():
        link = ZmqLink(
            pub_endpoint="tcp://127.0.0.1:0",
            rep_endpoint="tcp://127.0.0.1:0",
            mark_endpoint="tcp://127.0.0.1:0",
        )
        link._cycle = link
        ctx = link._ctx
        sockets = [weakref.ref(link._pub), weakref.ref(link._rep), weakref.ref(link._mark)]
        del link

        returned = _collected_within(10.0)

    assert returned, "collecting an unclosed ZmqLink with a mark socket hung for 10 s"
    assert ctx.closed
    assert all(ref() is None for ref in sockets)


def test_an_unclosed_mark_sender_is_released_by_the_collector(zmq_cleanup):
    link = _marked_link(zmq_cleanup)
    with _collector_paused():
        marks = ZmqMarks(link.mark_endpoint)
        marks._cycle = marks
        ctx = marks._ctx
        push = weakref.ref(marks._push)
        del marks

        returned = _collected_within(10.0)

    assert returned, "collecting an unclosed ZmqMarks in a reference cycle hung for 10 s"
    assert ctx.closed
    assert push() is None


def test_a_mark_with_no_rig_to_reach_is_not_delivered_and_says_so(zmq_cleanup):
    """`wlx serve` tells the page the truth (spec §5.3): with no rig on the mark
    endpoint the signal is refused at once, not queued for a session that is gone.
    `IMMEDIATE` makes the socket queue only to a completed connection."""
    (endpoint,) = free_endpoints(1)
    marks = zmq_cleanup(ZmqMarks(endpoint, connect_timeout_s=0.1))

    with pytest.raises(NotDelivered, match="no rig is listening"):
        marks.signal(3)


@pytest.mark.parametrize("mark", [0, -1, 2**64, True])
def test_a_mark_number_that_is_not_one_is_refused_before_it_is_sent(zmq_cleanup, mark):
    link = _marked_link(zmq_cleanup)
    marks = zmq_cleanup(ZmqMarks(link.mark_endpoint))

    with pytest.raises(ValueError, match="mark number"):
        marks.signal(mark)


def test_absent_has_no_marks_and_idle_waits_it_out():
    link = Absent()

    assert link.mark_signal() == 0
    started = time.monotonic()
    assert link.idle(0.02) == 0
    assert time.monotonic() - started >= 0.015


def test_simulated_hands_over_each_queued_mark_once():
    link = Simulated()
    link.marks.extend([4, 5])

    assert link.mark_signal() == 4
    assert link.idle(10.0) == 5, "a simulated idle never waits"
    assert link.mark_signal() == 0


def test_the_refusal_cap_also_bounds_a_repeatedly_malformed_setting(zmq_cleanup):
    """Task 1's review (ledgered ruling): `drain()`'s `except CommandRefused` branch
    -- every `set` that decodes fine and fails `_setting`, such as a boolean value --
    appended straight to `self.refused` with no `REFUSAL_HISTORY` trim, while the
    generic `except Exception` branch beside it did trim. A console retrying the same
    bad write could grow `self.refused` without bound through that one branch, which
    `test_a_flood_of_undecodable_packets_cannot_grow_the_link_without_bound` (above)
    never exercised -- it sends packets `_decode_command` cannot decode at all, the
    `except Exception` path, never a `CommandRefused`. `_refuse` (this task) is the
    one place both branches trim now; this pins the branch that used to bypass it,
    through a real REQ/REP round trip rather than a call to `drain()` in-process.

    **`REFUSAL_HISTORY + 5`, not more (fix round 1, measured).** Past the cap,
    `_drain_until`'s success condition -- `len(self.refused)` growing since the call
    started -- can never fire again, because `_refuse`'s trim holds the list's length
    flat at `REFUSAL_HISTORY`. Every packet sent after that point then burns the
    helper's whole retry budget (tries * pause, ~0.65-0.7 s) waiting for a growth that
    cannot happen, the same way the sibling test above bounds its own count for the
    same reason."""
    import msgpack

    link = zmq_cleanup(ZmqLink(pub_endpoint="tcp://127.0.0.1:0", rep_endpoint="tcp://127.0.0.1:0"))
    console = zmq_cleanup(ZmqConsole(link.pub_endpoint, link.rep_endpoint))

    sent = REFUSAL_HISTORY + 5
    for _ in range(sent):
        console._req.send(
            msgpack.packb(
                {"kind": "set", "name": "fix_hold", "value": True, "by": JAKE},
                use_bin_type=True,
            )
        )
        console._awaiting_reply = True
        _drain_until(link)
        console._req.recv()
        console._awaiting_reply = False

    assert len(link.refused) == REFUSAL_HISTORY
    assert link.refused_dropped == sent - REFUSAL_HISTORY


# ---------------------------------------------------------------------------
# P4d-2b b2a: a command that knows whether it arrived (spec §5.3)
# ---------------------------------------------------------------------------


def _draining(link, until=None, seconds: float = 5.0) -> tuple[threading.Thread, list]:
    """Drain `link` on a thread, as `taskd` would at its boundaries, until `until` has
    arrived -- or any command, when `until` is `None` -- or `seconds` pass. Bounded,
    so a broken sender fails a test rather than hanging it."""
    got: list = []

    def arrived() -> bool:
        return until in got if until is not None else bool(got)

    def run() -> None:
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline and not arrived():
            got.extend(link.drain())
            time.sleep(0.005)

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    return thread, got


def test_a_command_is_delivered_once_the_rig_acknowledges_it(zmq_cleanup):
    """*Sent* means `taskd` acknowledged receipt (spec §5.3): `deliver` returns only
    after the rig's `drain` has replied."""
    link = zmq_cleanup(ZmqLink(pub_endpoint="tcp://127.0.0.1:0", rep_endpoint="tcp://127.0.0.1:0"))
    commands = zmq_cleanup(ZmqCommands(link.rep_endpoint, reply_timeout_s=5.0))
    thread, got = _draining(link)

    commands.deliver(Pause(by=Box("jake")))
    thread.join(timeout=10)

    assert got == [Pause(by=Box("jake"))]


def test_with_no_rig_connected_a_command_is_not_delivered(zmq_cleanup):
    """With `taskd` gone the page is told *not delivered* (spec §5.4), and it is told
    once the connect timeout passes, not after a reply timeout: `IMMEDIATE` queues a
    message only to a completed connection, so there is nothing to wait a reply for."""
    (endpoint,) = free_endpoints(1)
    commands = zmq_cleanup(ZmqCommands(endpoint, reply_timeout_s=30.0, connect_timeout_s=0.1))

    started = time.monotonic()
    with pytest.raises(NotDelivered, match="no rig is connected"):
        commands.deliver(Stop(by=Box("jake")))
    assert time.monotonic() - started < 10.0, "it waited out the reply timeout"


def test_a_rig_that_never_acknowledges_is_not_delivered_and_the_socket_is_reset(zmq_cleanup):
    """*Not delivered* when the exchange times out, **after which the socket is reset**
    (spec §5.3): a REQ socket cannot send again until it reads a reply, so without the
    reset every later command would raise instead of being sent. The rig here is a
    live link nobody drains until the second command."""
    link = zmq_cleanup(ZmqLink(pub_endpoint="tcp://127.0.0.1:0", rep_endpoint="tcp://127.0.0.1:0"))
    commands = zmq_cleanup(ZmqCommands(link.rep_endpoint, reply_timeout_s=0.2))
    first = commands._req

    with pytest.raises(NotDelivered, match="did not acknowledge it within 0.2 s"):
        commands.deliver(Pause(by=Box("jake")))

    assert first.closed, "the timed-out socket was not closed"
    assert commands._req is not first
    assert commands._sockets == [commands._req], "a reset must not grow the release list"

    thread, got = _draining(link, until=Resume(by=Box("jake")))
    commands.deliver(Resume(by=Box("jake")))
    thread.join(timeout=10)
    # The first command was already on the rig's side of the wire, so it may still be
    # drained: a timed-out command is *not acknowledged*, not unsent, which is why
    # the page is told to watch the feed (serve.NOT_DELIVERED).
    assert Resume(by=Box("jake")) in got


class _StillClock:
    """`link`'s `time` for the grace's tests (XC-429): it stands still at `now` unless a
    test moves it, and its `sleep` records what it was asked for and then calls `hold`,
    which waits for nothing unless a test says otherwise. Every other name is the real
    `time`'s."""

    def __init__(self) -> None:
        self.now = 1000.0
        self.slept: list[float] = []
        self.hold = lambda: None

    def __getattr__(self, name):
        return getattr(time, name)

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.hold()


def _still_link(monkeypatch, zmq_cleanup):
    """A live link whose clock is a `_StillClock`, and the console's own command sender
    connected to it, `IMMEDIATE` and all, with a 10 s reply wait. The sender is returned
    as well as its socket: freed, its finalizer would close the socket."""
    import zmq

    import wl_xcon.link as link_module

    clock = _StillClock()
    monkeypatch.setattr(link_module, "time", clock)
    link = zmq_cleanup(ZmqLink(pub_endpoint="tcp://127.0.0.1:0", rep_endpoint="tcp://127.0.0.1:0"))
    commands = zmq_cleanup(ZmqCommands(link.rep_endpoint, reply_timeout_s=10.0))
    assert commands._req.poll(5000, zmq.POLLOUT), "the console never connected to the link"
    return link, clock, commands, commands._req


def _replied(link, req) -> None:
    """The console sends a stop and the link drains it, replying as it reads."""
    req.send(_encode_command(Stop(by=Box("jake"))))
    deadline = time.monotonic() + 10.0
    while not link.drain():
        assert time.monotonic() < deadline, "the stop never reached the link"
        time.sleep(0.005)


def test_a_link_closed_right_after_replying_still_lets_a_late_console_read_the_reply(
    zmq_cleanup, monkeypatch
):
    """XC-429: `wlx run` closes its link right after the boundary that drained a stop,
    and a console's REQ socket, which sets `IMMEDIATE`, loses a reply it has not yet read
    when that connection goes. So `ZmqLink.close` holds its sockets open for
    `REPLY_GRACE_S` after its last reply.

    **The console reads only once the close has begun**, as a console thread kept from
    running does. Inside the grace the reply is there to read. With no grace, the
    console reads once its own monitor says the connection has gone, and finds nothing.

    **The link's clock stands still**, so the grace left is all of `REPLY_GRACE_S`
    however slowly this test runs, and the grace's sleep waits for the console's read
    instead of for time to pass. Every wait here is a bound of 5 or 10 s on something
    that takes milliseconds, so nothing depends on how fast the machine is."""
    import zmq
    from zmq.utils.monitor import recv_monitor_message

    import wl_xcon.link as link_module

    link, clock, _sender, req = _still_link(monkeypatch, zmq_cleanup)
    holding, read = threading.Event(), threading.Event()

    def hold() -> None:
        holding.set()
        read.wait(10)

    clock.hold = hold
    gone = req.get_monitor_socket(zmq.EVENT_DISCONNECTED)
    _replied(link, req)

    closing = threading.Thread(target=link.close)
    closing.start()
    while closing.is_alive() and not holding.wait(0.01):
        pass
    try:
        if not holding.is_set():
            # Closed with no grace: read as a late console would, the connection gone.
            assert gone.poll(5000), "the link closed and the console never saw it go"
            recv_monitor_message(gone)
        try:
            reply = req.recv()
        except zmq.Again:
            reply = None
    finally:
        read.set()
        closing.join(10)
        req.disable_monitor()
        gone.close(linger=0)

    assert reply == b"received", "the console lost the rig's reply when the link closed"
    assert clock.slept == [pytest.approx(link_module.REPLY_GRACE_S)], (
        "the grace is all of REPLY_GRACE_S when the close comes at once"
    )


@pytest.mark.parametrize(
    ("case", "expected"),
    [
        ("nothing was replied", []),
        ("the grace has passed", []),
        ("the clock stepped back an hour", ["grace"]),
        ("closed a second time", ["grace"]),
    ],
)
def test_close_waits_only_after_a_recent_reply_and_never_past_the_grace(
    zmq_cleanup, monkeypatch, case, expected
):
    """XC-429's grace, and only it: no wait when nothing was replied or the grace has
    already passed by the time of the close; never more than `REPLY_GRACE_S`, even on a
    clock that stepped back (`left` would be an hour); and once only, since a second
    `close` has nothing more to hold for (review M1 and M3, 2026-10-31)."""
    import wl_xcon.link as link_module

    link, clock, _sender, req = _still_link(monkeypatch, zmq_cleanup)
    if case != "nothing was replied":
        _replied(link, req)
    if case == "the grace has passed":
        clock.now += link_module.REPLY_GRACE_S
    elif case == "the clock stepped back an hour":
        clock.now -= 3600.0

    link.close()
    if case == "closed a second time":
        link.close()

    assert clock.slept == [
        pytest.approx(link_module.REPLY_GRACE_S) for _ in expected
    ], case


#: How many times over `test_the_frames_published_just_before_close_reach_the_console`
#: publishes and closes, and how many frames each time before the last: about 34 KB, a
#: test frame being under 2 KB. Enough that libzmq's I/O thread has not sent them all
#: when the close comes straight after (an unrecorded scratchpad probe, not in `tools/` and not re-runnable, of this shape with
#: `linger=0`, 2026-11-20, lost some in 52 of 60 rounds, and none of 40 with 4 frames),
#: and well inside the connection's buffers (macOS's `net.inet.tcp.sendspace` is 128
#: KiB), so the linger lets every frame go (none of 400 rounds lost in that probe).
#: Counts, not a measurement of this system's timing.
CLOSE_ROUNDS, CLOSE_BURST = 20, 20


def test_the_frames_published_just_before_close_reach_the_console(zmq_cleanup, monkeypatch):
    """**The last frame a session publishes is the one that says how it ended**, and
    `wlx run` closes its link right after it. The PUB socket used to be closed with
    `linger=0`, which discards what libzmq's I/O thread has not yet written to the
    connection, so a console whose rig ended on the out-of-cage limit or a scheduled
    clock time could be left showing a session still running (main's nightly CI,
    2026-11-17 to 2026-11-20: two `wlx serve` end-to-end tests, "wlx run had ended, exit
    code 0" with `stop_kind` `None` on the console). `close` now lets the PUB's frames
    go on for up to `PUBLISH_LINGER_S`.

    **Each round closes the link the moment its last frame is published**, as `wlx
    run` does with nothing between, so the frames are still queued at the close however
    fast the machine; and the console reads only after it, every frame, in order. The
    bound is set long here: it is a bound on a wait, and this test is about what is
    delivered, not how fast.

    **What the linger does not do** (libzmq 4.3.5's `src/session_base.cpp`, read
    2026-11-20): it holds the connection until every queued message has been taken
    from the socket's pipe, not until it is written, so a console so far behind that
    the connection's buffers are full still loses what had not been written by then.
    This test keeps its frames well inside those buffers."""
    import zmq

    import wl_xcon.link as link_module

    monkeypatch.setattr(link_module, "PUBLISH_LINGER_S", 10.0)
    frame = _telemetry()
    last = replace(frame, stop_kind="limit")
    burst = [encode(replace(frame, trial_index=index + 1)) for index in range(CLOSE_BURST)]
    for round_ in range(CLOSE_ROUNDS):
        link = zmq_cleanup(
            ZmqLink(pub_endpoint="tcp://127.0.0.1:0", rep_endpoint="tcp://127.0.0.1:0")
        )
        console = zmq_cleanup(
            ZmqConsole(link.pub_endpoint, None, settle_s=0, receive_timeout_s=0.01)
        )
        try:
            # A SUB hears only what is published after its subscription joins.
            deadline = time.monotonic() + 10.0
            while True:
                link.publish(frame)
                try:
                    console.receive()
                    break
                except TimeoutError:
                    assert time.monotonic() < deadline, "the console's subscription never joined"
            # Encoded beforehand and sent back to back, so the I/O thread cannot keep
            # up by sending each while the next is encoded; the last through `publish`.
            for raw in burst:
                link._pub.send(raw)
            link.publish(last)
            link.close()

            console._sub.setsockopt(zmq.RCVTIMEO, 5000)
            got = []
            while True:
                try:
                    received = console.receive()
                except TimeoutError:
                    break
                if received.trial_index or received.stop_kind:
                    got.append((received.trial_index, received.stop_kind))
                if received.stop_kind == "limit":
                    break
        finally:
            link.close()
            console.close()
        assert got == [(index + 1, None) for index in range(CLOSE_BURST)] + [(0, "limit")], (
            f"round {round_ + 1}: the link closed and the console got "
            f"{len(got)} of the {CLOSE_BURST + 1} frames published just before, "
            f"{'the last among them' if got and got[-1][1] else 'not the last'}"
        )
        assert link._ctx.closed, "close() left the link's context unterminated"


#: Every wait a `Zmq*` constructor in `link.py` takes, as `(build, keyword, least)`,
#: `least` being the shortest it takes in milliseconds (XC-046). `ZmqLink` takes none;
#: `ZmqConsole`'s `settle_s` is a sleep, not a wait ZeroMQ is given, and `time.sleep`
#: refuses a NaN or a negative itself.
_WAITS = [
    (lambda endpoint, **wait: ZmqConsole(endpoint, None, settle_s=0, **wait), "receive_timeout_s", 0),
    (lambda endpoint, **wait: ZmqMarks(endpoint, **wait), "connect_timeout_s", 1),
    (lambda endpoint, **wait: ZmqCommands(endpoint, **wait), "reply_timeout_s", 1),
    (lambda endpoint, **wait: ZmqCommands(endpoint, **wait), "connect_timeout_s", 1),
]
_WAIT_IDS = ["ZmqConsole.receive", "ZmqMarks.connect", "ZmqCommands.reply", "ZmqCommands.connect"]
#: The waits that must wait (the review's I1): a reply wait of 0 reports every command
#: not delivered while the rig applies it, and a connect wait of 0 says no rig is
#: listening on a sender's first try when one is.
_WAITS_THAT_WAIT = [wait for wait in _WAITS if wait[2]]
_WAITS_THAT_WAIT_IDS = [name for wait, name in zip(_WAITS, _WAIT_IDS) if wait[2]]


@pytest.fixture
def _no_context(monkeypatch):
    """A `zmq.Context` that fails the test if one is made, so a refusal is shown to
    come before anything opens (the review's N4)."""
    import zmq

    def _made(*args, **kwargs):
        raise AssertionError("a ZeroMQ context was made before the wait was checked")

    monkeypatch.setattr(zmq, "Context", _made)


def _wait_on_the_wire(built, keyword: str) -> int:
    """The milliseconds `built` gives ZeroMQ for `keyword`: a socket's own option where
    a socket carries the wait, else the poll's."""
    import zmq

    if isinstance(built, ZmqConsole):
        return built._sub.getsockopt(zmq.RCVTIMEO)
    if keyword == "reply_timeout_s":
        return built._req.getsockopt(zmq.RCVTIMEO)
    return built._connect_ms


@pytest.mark.parametrize(
    "seconds",
    [
        float("nan"),
        float("inf"),
        float("-inf"),
        -1.0,
        # One millisecond negative is `RCVTIMEO` -1, which ZeroMQ reads as wait forever;
        # pyzmq's `poll` reads every negative so.
        -0.001,
        # One millisecond past the largest `RCVTIMEO` holds (a C `int`).
        2_147_483.648,
        1e300,
        # Finite, but past a float's range once in milliseconds (the review's M1).
        1e306,
        sys.float_info.max,
        True,
        "5",
        None,
    ],
)
@pytest.mark.parametrize(("build", "keyword", "least"), _WAITS, ids=_WAIT_IDS)
def test_a_wait_zeromq_cannot_take_is_refused_before_anything_opens(
    _no_context, build, keyword, least, seconds
):
    """XC-046: each wait reached `int(seconds * 1000)` and the socket unchecked. NaN and
    infinity raised from inside `int()`; one past what `RCVTIMEO` holds raised pyzmq's
    `OverflowError`; `"5"` became a thousand fives; and a negative was taken in silence,
    `-0.001` as ZeroMQ's wait forever. Now each is a plain `ValueError` naming the
    parameter, raised before a context is made (`_no_context`)."""
    (endpoint,) = free_endpoints(1)

    with pytest.raises(ValueError, match=f"^{keyword} must be a number of seconds"):
        build(endpoint, **{keyword: seconds})


@pytest.mark.parametrize("seconds", [0, 0.0, 0.0004, 0.0009])
@pytest.mark.parametrize(("build", "keyword", "least"), _WAITS_THAT_WAIT, ids=_WAITS_THAT_WAIT_IDS)
def test_a_reply_or_connect_wait_under_a_millisecond_is_refused(
    _no_context, build, keyword, least, seconds
):
    """The review's I1: zero is no wait for a reply or a connection. A reply wait of 0
    reported every command *not delivered* while the rig applied it -- a manual reward
    among them -- and `0.0004` truncated to that 0. Each wait that must wait takes 1 ms
    at least."""
    (endpoint,) = free_endpoints(1)

    with pytest.raises(ValueError, match=f"^{keyword} must be a number of seconds from 0.001 "):
        build(endpoint, **{keyword: seconds})


@pytest.mark.parametrize("seconds", [0.001, 5, 0.05, 2_147_483.647])
@pytest.mark.parametrize(("build", "keyword", "least"), _WAITS, ids=_WAIT_IDS)
def test_a_wait_zeromq_can_take_is_taken_to_the_millisecond(
    zmq_cleanup, build, keyword, least, seconds
):
    """The largest is exactly what `RCVTIMEO` holds, and 1 ms the shortest every wait
    takes; each is read back from where ZeroMQ is given it."""
    (endpoint,) = free_endpoints(1)
    built = zmq_cleanup(build(endpoint, **{keyword: seconds}))

    assert _wait_on_the_wire(built, keyword) == int(seconds * 1000)


@pytest.mark.parametrize(("seconds", "ms"), [(0, 0), (0.0, 0), (0.0004, 1), (0.0009, 1)])
def test_a_receive_wait_of_zero_does_not_wait_and_a_shorter_than_a_millisecond_one_waits_one(
    zmq_cleanup, seconds, ms
):
    """A console's receive wait of 0 is ZeroMQ's do-not-wait (`wlx serve`'s tests build
    their recorders so). A positive one under 1 ms waits 1 ms, never truncated to that
    0 (the review's N1)."""
    (endpoint,) = free_endpoints(1)
    built = zmq_cleanup(ZmqConsole(endpoint, None, settle_s=0, receive_timeout_s=seconds))

    assert _wait_on_the_wire(built, "receive_timeout_s") == ms


def test_an_unclosed_command_sender_is_released_by_the_collector(zmq_cleanup):
    link = zmq_cleanup(ZmqLink(pub_endpoint="tcp://127.0.0.1:0", rep_endpoint="tcp://127.0.0.1:0"))
    with _collector_paused():
        commands = ZmqCommands(link.rep_endpoint)
        commands._cycle = commands
        ctx = commands._ctx
        req = weakref.ref(commands._req)
        del commands

        returned = _collected_within(10.0)

    assert returned, "collecting an unclosed ZmqCommands in a reference cycle hung for 10 s"
    assert ctx.closed
    assert req() is None


def test_close_releases_the_command_socket(zmq_cleanup):
    link = zmq_cleanup(ZmqLink(pub_endpoint="tcp://127.0.0.1:0", rep_endpoint="tcp://127.0.0.1:0"))
    commands = zmq_cleanup(ZmqCommands(link.rep_endpoint))

    commands.close()

    assert commands._req.closed and commands._ctx.closed


def test_a_console_built_to_read_only_has_no_command_socket(zmq_cleanup):
    """`wlx serve`'s telemetry thread reads and never sends (P4d-2b b2a): the REQ
    socket belongs to its command thread, so each socket has one owning thread
    (spec §2). A console given no REQ endpoint opens none, and refuses to send."""
    link = zmq_cleanup(ZmqLink(pub_endpoint="tcp://127.0.0.1:0", rep_endpoint="tcp://127.0.0.1:0"))
    console = zmq_cleanup(ZmqConsole(link.pub_endpoint, None, settle_s=0))

    assert console._req is None
    assert len(console._sockets) == 1
    with pytest.raises(RuntimeError, match="no command endpoint"):
        console.send(Stop(by=Box("jake")))
    link.publish(_telemetry())
    console.close()
    assert console._sub.closed and console._ctx.closed


# ---------------------------------------------------------------------------
# Schema 8 (P4d-2b b2a): what the controls need on the page (spec §5.1)
# ---------------------------------------------------------------------------


def test_schema_8_reads_the_pause_the_schedule_and_the_feed_from_the_session():
    """Whether the session is paused and since when, the scheduled stop (kind,
    target, who, and its words), and the bounded list of recent control events --
    each read from the `Session` the record is written from."""
    session = _session_with(delivered_ml=1.0, already_today=None)
    session.paused_at = 1_700_000_100.0
    session.scheduled_stop = ("trials", 48.0, Box("jake"), "after trial 48")
    session.controls = (
        ("pause", Box("jake"), 1_700_000_100.0, "paused at trial 40"),
        ("mark", None, 1_700_000_101.5, "mark 1 stamped while paused, before trial 40"),
    )
    session.controls_dropped = 3

    telemetry = Telemetry.of(session, Tally(), _scheduler(), index=40)

    assert telemetry.schema == SCHEMA == 34
    assert telemetry.paused_at == 1_700_000_100.0
    assert telemetry.scheduled_stop == ScheduledStop(
        kind="trials", target=48.0, by=Box("jake"), said="after trial 48"
    )
    assert telemetry.controls == (
        Control("pause", Box("jake"), 1_700_000_100.0, "paused at trial 40"),
        Control("mark", None, 1_700_000_101.5, "mark 1 stamped while paused, before trial 40"),
    )
    assert telemetry.controls_dropped == 3
    assert telemetry.view == "direct" and telemetry.half_ipd_cm is None


def test_a_stereoscope_session_publishes_its_view_and_the_half_ipd_its_field_was_built_for():
    """`Telemetry.of` reads `spec.geometry.half_ipd_cm`, not only `view`: direct view's
    `None` alone would stay green with that read dropped."""
    session = _session_with(delivered_ml=1.0, already_today=3.0)
    session.spec.geometry = STEREOSCOPE

    telemetry = Telemetry.of(session, Tally(), _scheduler(), index=1)

    assert telemetry.view == "stereoscope"
    assert telemetry.half_ipd_cm == 1.6


def test_a_running_session_with_nothing_scheduled_says_so_with_none():
    telemetry = _telemetry()

    assert telemetry.paused_at is None
    assert telemetry.scheduled_stop is None
    assert telemetry.controls == () and telemetry.controls_dropped == 0


def test_schema_8_survives_the_wire_with_its_absences_intact():
    """The golden round trip, both ways round: everything populated, and every new
    field at its absence."""
    populated = _telemetry(
        paused_at=1_700_000_100.0,
        scheduled_stop=ScheduledStop("clock", 1_700_003_600.0, Box("jake"), "at 14:30"),
        controls=(
            Control("note", Box("jake"), 1_700_000_102.0, 'mark 1: "<b>bubble</b>"'),
            Control("resume", Box("sam"), 1_700_000_200.0, "resumed after 1:40 paused"),
        ),
        controls_dropped=7,
    )
    bare = _telemetry()

    for original in (populated, bare):
        restored = decode(encode(original))
        assert restored == original
        assert all(type(c) is Control for c in restored.controls)
    assert type(decode(encode(populated)).scheduled_stop) is ScheduledStop
    assert decode(encode(bare)).scheduled_stop is None
    assert decode(encode(bare)).paused_at is None


def test_a_frame_carries_the_setup_the_session_runs_in():
    """Direct-view spec §3: the choice is published for the whole session (schema 9)."""
    stereo = replace(_telemetry(), view="stereoscope", half_ipd_cm=1.6)

    assert decode(encode(stereo)).view == "stereoscope"
    assert decode(encode(stereo)).half_ipd_cm == 1.6
    assert decode(encode(_telemetry())).half_ipd_cm is None
    assert SCHEMA == 34


def test_a_schema_7_frame_is_refused_by_a_schema_22_reader():
    """§3's schema rule: a reader built for 22 refuses 7 by name, before touching a
    field (`SchemaMismatch`), and says which it reads."""
    old = encode(replace(_telemetry(), schema=7))

    with pytest.raises(SchemaMismatch, match="carried schema 7 and this console reads schema 34"):
        decode(old)


# ---------------------------------------------------------------------------
# P4d-2b b2a, amended 2026-09-28 (PI): a manual reward during a pause
# ---------------------------------------------------------------------------


def test_a_manual_reward_crosses_the_wire_as_one_press_with_who_pressed_it(zmq_cleanup):
    """PI, 2026-09-28: one press gives one correct-trial reward. The command carries who
    pressed it and nothing else -- the size is the bounded config's `reward_correct`,
    read by the rig, so nothing a console sends can set it -- and it crosses a real
    socket like every other control."""
    command = ManualReward(by=Box("jake"))
    link = zmq_cleanup(ZmqLink(pub_endpoint="tcp://127.0.0.1:0", rep_endpoint="tcp://127.0.0.1:0"))
    console = zmq_cleanup(ZmqConsole(link.pub_endpoint, link.rep_endpoint))

    console.send(command)

    assert ManualReward.KIND == "reward"
    assert _decode_command(_encode_command(command)) == command
    assert _drain_until(link) == [command]


@pytest.mark.parametrize("by", [None, {"kind": "box", "name": ""}, 3])
def test_a_manual_reward_that_does_not_say_who_pressed_it_is_refused(by):
    """S9a §6, as for every command: a reward nobody pressed is refused by its kind."""
    fields = {"kind": "reward"}
    if by is not None:
        fields["by"] = by

    with pytest.raises(CommandRefused) as refused:
        _decode_command(_packed(**fields))

    assert refused.value.name == "reward"
    assert "who sent it" in refused.value.why


def test_a_command_the_rig_took_and_never_acknowledged_is_told_from_one_never_sent(
    zmq_cleanup,
):
    """No accidental doubles (PI, 2026-09-28). A command handed to a connected rig that
    does not acknowledge it may still be applied, so it raises `Unacknowledged` -- a
    `NotDelivered`, so every caller that catches that still does -- and `wlx serve`
    answers a reward in that state *unknown*. A command that never left, with no rig
    connected, is a plain `NotDelivered`: nothing was given."""
    link = zmq_cleanup(ZmqLink(pub_endpoint="tcp://127.0.0.1:0", rep_endpoint="tcp://127.0.0.1:0"))
    took = zmq_cleanup(ZmqCommands(link.rep_endpoint, reply_timeout_s=0.2))
    (gone,) = free_endpoints(1)
    never = zmq_cleanup(ZmqCommands(gone, reply_timeout_s=30.0, connect_timeout_s=0.1))

    with pytest.raises(Unacknowledged, match="did not acknowledge it within 0.2 s"):
        took.deliver(ManualReward(by=Box("jake")))
    with pytest.raises(NotDelivered, match="no rig is connected") as not_sent:
        never.deliver(ManualReward(by=Box("jake")))

    assert issubclass(Unacknowledged, NotDelivered)
    assert not isinstance(not_sent.value, Unacknowledged)


def test_a_timed_out_command_is_on_the_wire_once_and_never_resent(zmq_cleanup):
    """XC-136. No accidental doubles (PI, 2026-09-28), at the link rather than through
    `wlx serve`: the rig here is a ROUTER socket that reads every frame and answers
    none, so it counts what `deliver` puts on the wire. One timed-out command is one
    frame, however long the socket then lives -- the reset opens a fresh socket and
    sends nothing on it -- and the next command is the only other frame, after it.
    Counts and outcomes only: the windows below bound how long the test looks, and no
    assertion reads how long anything took."""
    import zmq

    ctx = zmq.Context()
    rig = ctx.socket(zmq.ROUTER)
    try:
        rig.setsockopt(zmq.LINGER, 0)
        port = rig.bind_to_random_port("tcp://127.0.0.1")
        commands = zmq_cleanup(ZmqCommands(
            f"tcp://127.0.0.1:{port}", reply_timeout_s=0.2, connect_timeout_s=10.0))

        def seen_within(seconds: float) -> list:
            frames: list = []
            deadline = time.monotonic() + seconds
            while time.monotonic() < deadline:
                if rig.poll(50, zmq.POLLIN):
                    frames.append(rig.recv_multipart())
            return frames

        with pytest.raises(Unacknowledged):
            commands.deliver(ManualReward(by=Box("jake")))
        after_timeout = seen_within(1.0)
        # Read before anything else is sent, so a resend is what fails here.
        assert [_decode_command(frames[-1]) for frames in after_timeout] == [
            ManualReward(by=Box("jake"))
        ]

        with pytest.raises(Unacknowledged):
            commands.deliver(Pause(by=Box("jake")))
        after_second = seen_within(1.0)
    finally:
        rig.close(linger=0)
        ctx.term()

    assert [_decode_command(frames[-1]) for frames in after_second] == [
        Pause(by=Box("jake"))
    ]


def test_a_command_right_after_a_connect_timeout_is_told_the_same_and_the_socket_is_kept(
    zmq_cleanup, monkeypatch
):
    """XC-136. A connect timeout is the no-reset path: nothing was sent, so the REQ
    socket owes no reply and is not replaced (`_reset` is only for an unacknowledged
    send). A `deliver` right after it must say *no rig is connected* again -- not
    raise a socket-state error from a send the first call never made, and not claim
    an acknowledgment was missed -- and once a rig is listening on that endpoint the
    very same socket delivers."""
    (endpoint,) = free_endpoints(1)
    commands = zmq_cleanup(ZmqCommands(endpoint, reply_timeout_s=30.0, connect_timeout_s=0.1))
    socket = commands._req

    for _ in range(2):
        with pytest.raises(NotDelivered, match="no rig is connected") as raised:
            commands.deliver(Stop(by=Box("jake")))
        assert not isinstance(raised.value, Unacknowledged)
        assert commands._req is socket and not socket.closed
        assert commands._sockets == [socket], "a connect timeout must not touch the sockets"

    # A rig comes up where the sender was pointed. The wait for the connection is
    # lengthened for this call only: ZeroMQ reconnects on its own schedule, and the
    # question here is whether the kept socket can deliver, not how fast it connects.
    monkeypatch.setattr(commands, "_connect_ms", 20_000)
    link = zmq_cleanup(ZmqLink(pub_endpoint="tcp://127.0.0.1:0", rep_endpoint=endpoint))
    thread, got = _draining(link, seconds=30.0)

    commands.deliver(Resume(by=Box("jake")))
    thread.join(timeout=30)

    assert got == [Resume(by=Box("jake"))]
    assert commands._req is socket


# ---------------------------------------------------------------------------
# P4d-2b b3a-1: schema 10, the idle frame, and the service's commands
# ---------------------------------------------------------------------------

PREFLIGHT = Preflight(
    task="fixation_detection.py",
    items=(
        PreflightItem("task checks", "pass", "passes"),
        PreflightItem("pump calibration", "unknown", "not measured (V10)"),
    ),
)
QUESTION = Question(
    mark="return",
    session_id="2027-01-14_01",
    at=1_700_000_000.0,
    said="the return given for subject 'A' is 9000 s before the clock",
    answers=("confirm", "re-type"),
)


def test_schema_10_survives_the_wire_with_its_absences_intact():
    """Spec §6.3: the run index, `None` before any run; the pending run's pre-flight;
    the question a console owes an answer on; and whether a service sent it."""
    populated = _telemetry(
        run_index=2, service=True, preflight=PREFLIGHT, question=QUESTION,
        offered_tasks=("fixation_detection.py",), phase="between_runs",
    )
    before_any_run = _telemetry(run_index=None, block=None, task=None, service=True)

    for original in (populated, before_any_run, _telemetry()):
        assert decode(encode(original)) == original
    assert type(decode(encode(populated)).preflight.items[0]) is PreflightItem
    assert type(decode(encode(populated)).question) is Question
    assert SCHEMA == 34


def test_a_session_before_its_first_run_has_no_block_task_or_counts():
    """Unknown is `None`, never a guess (S9a §9): with no run, there is no block and no
    task; zero trials and no outcome are true."""
    session = _session_with(delivered_ml=1.0, already_today=None)
    session.task = None
    session.run_index = None

    telemetry = Telemetry.of(session, None, None, index=0)

    assert (telemetry.block, telemetry.task, telemetry.run_index) == (None, None, None)
    assert (telemetry.outcomes, telemetry.hangs, telemetry.owed) == ({}, 0, {})


def test_an_idle_frame_is_its_own_shape_and_survives_the_wire():
    """The b3a-1 plan, decision 8: no session, so none of a session's numbers."""
    idle = Idle(
        schema=SCHEMA,
        phase="idle",
        wall_at=1_700_000_000.0,
        stranded=(Stranded("2027-01-13_01", "B", 1_699_990_000.0), Stranded("2027-01-13_02", "", None)),
        question=replace(QUESTION, mark="departure", answers=("confirm", "amend")),
        refusals=(Refused(name="open", by=Box("jake"), why="a session is open"),),
        refusals_dropped=0,
        animals=("A", "B"),
        offered_tasks=("fixation_detection.py",),
    )

    restored = decode(encode(idle))

    assert restored == idle
    assert all(type(s) is Stranded for s in restored.stranded)


def test_an_idle_frame_carries_the_last_closed_sessions_summary_across_the_wire():
    """Schema 11 (the b3a-2 final review, I2; spec §6.2: "The session then closes and the
    page shows its summary"): the idle frame carries the closed session's last frame
    until the next session opens -- a whole `Telemetry`, so the page renders one shape
    -- and an unknown day inside it stays `None`, never `0` (S9a §9)."""
    closed = _telemetry(
        phase="closed", stop_kind="operator", service=True, fluid_today_ml=None,
        shortfall_ml=None, run_index=1,
    )
    idle = Idle(
        schema=SCHEMA, phase="idle", wall_at=1_700_000_000.0, stranded=(), question=None,
        refusals=(), refusals_dropped=0, animals=("A",), offered_tasks=(), closed=closed,
    )

    restored = decode(encode(idle))

    assert restored == idle
    assert type(restored.closed) is Telemetry and restored.closed.phase == "closed"
    assert (restored.closed.fluid_today_ml, restored.closed.shortfall_ml) == (None, None)
    assert decode(encode(replace(idle, closed=None))).closed is None
    assert SCHEMA == 34


def test_idle_of_carries_what_it_is_given_as_the_closed_summary():
    closed = _telemetry(phase="closed", service=True)

    idle = Idle.of(
        wall_at=1.0, stranded=(), question=None, refusals=(), refusals_dropped=0,
        link=Simulated(), animals=(), offered_tasks=(), closed=closed,
    )

    assert idle.closed is closed


def test_an_idle_frame_of_another_schema_is_refused_by_name():
    old = encode(
        Idle(
            schema=13, phase="idle", wall_at=1.0, stranded=(), question=None,
            refusals=(), refusals_dropped=0, animals=(), offered_tasks=(),
        )
    )

    with pytest.raises(SchemaMismatch, match="carried schema 13 and this console reads schema 34"):
        decode(old)


def test_an_idle_frame_carries_the_links_refusals_too_capped_and_counted():
    link = Simulated()
    link.refused.extend(Refused("<transport>", None, f"bad {i}") for i in range(3))
    mine = [Refused("open", Box("jake"), f"refused {i}") for i in range(REFUSAL_HISTORY)]

    idle = Idle.of(
        wall_at=1.0, stranded=(), question=None, refusals=mine, refusals_dropped=4,
        link=link, animals=(), offered_tasks=(),
    )

    assert len(idle.refusals) == REFUSAL_HISTORY
    assert idle.refusals[-1].why == "bad 2"
    assert idle.refusals_dropped == 4 + 3


SERVICE_COMMANDS = (
    OpenSession(
        by=Box("jake"), session_id="2027-01-14_01", animal="A",
        deployment="rig_fixed", view="direct", session_kind="piloting", departure="09:30",
        delivered_today=12.5, answer="amend", amend_to="08:45",
        amend_reason="typed 09:30 for 08:45",
        accepted=(("default calibration", "the sRGB standard's"), ("head free", "the head is free")),
    ),
    CheckRun(by=Box("jake"), task="fixation_detection.py", values={"fix_hold": 0.3, "looks": "circle"}),
    StartRun(
        by=Box("jake"), task="fixation_detection.py", values={"fix_hold": 0.3}, trials=100,
        acknowledged=("pump calibration", "eye tracker"),
    ),
    EndSession(by=Box("jake"), session_id=None, returned="now", confirm=True),
    ResumeSession(by=Box("jake"), session_id="2027-01-13_01"),
)


@pytest.mark.parametrize("command", SERVICE_COMMANDS, ids=lambda c: c.KIND)
def test_the_services_commands_cross_a_real_socket_intact(zmq_cleanup, command):
    link = zmq_cleanup(ZmqLink(pub_endpoint="tcp://127.0.0.1:0", rep_endpoint="tcp://127.0.0.1:0"))
    console = zmq_cleanup(ZmqConsole(link.pub_endpoint, link.rep_endpoint))

    console.send(command)

    assert _decode_command(_encode_command(command)) == command
    assert _drain_until(link) == [command]


@pytest.mark.parametrize(
    ("fields", "said"),
    [
        ({"kind": "open", "session_id": 7}, "session_id"),
        ({"kind": "open", "deployment": "cage_side"}, "rig_fixed or rig_chaired"),
        ({"kind": "open", "deployment": ""}, "a deployment must be chosen"),
        ({"kind": "open", "deployment": None}, "a deployment must be chosen"),
        ({"kind": "open", "view": "sideways"}, "direct or stereoscope"),
        ({"kind": "open", "answer": "maybe"}, "confirm, amend or none"),
        ({"kind": "open", "delivered_today": float("nan")}, "delivered_today"),
        ({"kind": "open", "delivered_today": True}, "delivered_today"),
        ({"kind": "open", "amend_reason": "x" * 501}, "amend_reason"),
        ({"kind": "open", "session_kind": "demo"}, "training, piloting or recording"),
        ({"kind": "open", "session_kind": None}, "training, piloting or recording"),
        ({"kind": "open", "session_kind": "Recording"}, "training, piloting or recording"),
        ({"kind": "open", "accepted": "default calibration"}, "accepted warnings"),
        ({"kind": "open", "accepted": [["x", "y"]] * 17}, "accepted warnings"),
        ({"kind": "open", "accepted": ["default calibration"]}, "accepted warnings"),
        ({"kind": "open", "accepted": [["", "y"]]}, "accepted warnings"),
        ({"kind": "open", "accepted": [["x", ""]]}, "accepted warnings"),
        ({"kind": "open", "accepted": [["x", "y" * 501]]}, "accepted warnings"),
        ({"kind": "open", "accepted": [[3, "y"]]}, "accepted warnings"),
        ({"kind": "start", "values": {"fix_hold": "x" * 201}}, "at most 200"),
        ({"kind": "start", "values": {"fix_hold": float("inf")}}, "not a real number"),
        ({"kind": "start", "values": {f"p{i}": 1.0 for i in range(65)}}, "at most 64"),
        ({"kind": "start", "trials": 0}, "trials"),
        ({"kind": "start", "trials": True}, "trials"),
        ({"kind": "start", "acknowledged": "pump calibration"}, "acknowledged"),
        ({"kind": "start", "acknowledged": ["x"] * 17}, "acknowledged"),
        ({"kind": "check", "task": ""}, "task"),
        ({"kind": "end", "confirm": "yes"}, "confirm"),
        ({"kind": "end", "returned": 1_700_000_000}, "returned"),
        ({"kind": "resume_session", "session_id": ""}, "session_id"),
        ({"kind": "resume_session", "session_id": 7}, "session_id"),
    ],
)
def test_a_service_command_with_a_malformed_field_is_refused_before_it_exists(fields, said):
    """M8's rule for the new commands: every field checked where the bytes become a
    command, the refusal naming what it could of the command and its sender."""
    base = {
        "open": {
            "by": JAKE, "session_id": "2027-01-14_01", "animal": "A",
            "deployment": "rig_fixed", "view": "direct", "session_kind": "training",
            "departure": "09:30", "delivered_today": None, "answer": None, "amend_to": None,
            "amend_reason": "", "accepted": [],
        },
        "check": {"by": JAKE, "task": "t.py", "values": {}},
        "start": {"by": JAKE, "task": "t.py", "values": {}, "trials": 3, "acknowledged": []},
        "end": {"by": JAKE, "session_id": None, "returned": None, "confirm": False},
        "resume_session": {"by": JAKE, "session_id": "2027-01-13_01"},
    }[fields["kind"]]

    with pytest.raises(CommandRefused) as refused:
        _decode_command(_packed(**{**base, **fields}))

    assert refused.value.name == fields["kind"] or refused.value.name in fields.get("values", {})
    assert said in refused.value.why


def test_an_end_command_whose_confirm_is_not_a_bool_is_never_coerced():
    """Task 1's carry: `marks.page_return` refuses a `confirm` that is not exactly
    `True` or `False`, so the wire refuses a `1`, a `"true"` and a missing-typed value
    before an `EndSession` exists, and an absent one is `False`."""
    base = {"kind": "end", "by": JAKE, "session_id": None, "returned": None}

    for bad in (1, 0, "true", [True], 1.0):
        with pytest.raises(CommandRefused, match="confirm"):
            _decode_command(_packed(**base, confirm=bad))
    assert _decode_command(_packed(**base)).confirm is False
    assert _decode_command(_packed(**base, confirm=True)).confirm is True


# ---------------------------------------------------------------------------
# Schema 12 (session-levels spec §5): the strip's four levels, and the return
# ---------------------------------------------------------------------------


def test_the_strips_levels_and_the_return_survive_the_wire():
    original = replace(
        _telemetry(),
        performance=Performance(
            session=Counts({"correct": 9, "no_fixation": 2}, 1),
            task=Counts({"correct": 7}, 0),
            run=Counts({"correct": 4}, 0),
            block=Counts({"correct": 2}, 0),
            task_name="fixation_detection",
            runs_of_task=2,
            run_in_session=3,
            block_in_session=27,
            block_type="near",
        ),
        returned_at=1_700_000_100.0,
    )
    assert decode(encode(original)) == original
    # 12 added `performance` (the strip's session, task, run and block counts) and
    # `returned_at` (the recorded return).
    assert SCHEMA == 34


def test_a_frame_between_runs_carries_the_session_alone():
    performance = Performance(Counts({}, 0), None, None, None, None, None, None, None, None)
    original = replace(_telemetry(), performance=performance, phase="between_runs")
    assert decode(encode(original)).performance == performance


def test_the_frame_reads_the_levels_from_the_session():
    """Read, never recomputed (the `Telemetry` docstring's rule): the frame's levels are
    `session.performance` as the session gives them."""
    session = _session_with(delivered_ml=1.0, already_today=None)
    session.performance = Performance(
        Counts({"correct": 3}, 1), Counts({"correct": 2}, 0), Counts({"correct": 1}, 0),
        None, "fixation_detection", 1, 1, None, None,
    )

    assert Telemetry.of(session, Tally(), _scheduler(), index=0).performance == (
        session.performance
    )


def test_the_frame_reads_the_return_from_welfare():
    """`welfare.returned_wall_at`, read as every welfare figure on the frame is: `None`
    before the return, the recorded instant after it (spec §5)."""
    session = _session_with(delivered_ml=1.0, already_today=None)
    assert Telemetry.of(session, Tally(), _scheduler(), index=0).returned_at is None

    session.welfare.returned_to_cage(at=600.0, wall_now=600.0)

    assert Telemetry.of(session, Tally(), _scheduler(), index=0).returned_at == 600.0


# ---------------------------------------------------------------------------
# Schema 13 (XC-026 spec §8a items 4-5): which stranded sessions can be resumed, the
# instant one was, and the command that resumes one
# ---------------------------------------------------------------------------


def test_a_stranded_sessions_resumability_and_why_survive_the_wire():
    """Both fields, written and read by name: a resumable one, and one that is not with
    the sentence the page shows for it."""
    idle = Idle(
        schema=SCHEMA, phase="idle", wall_at=1_700_000_000.0,
        stranded=(
            Stranded("2027-01-13_01", "B", 1_699_990_000.0, resumable=True, why=""),
            Stranded("2027-01-13_02", "B", 1_699_991_000.0, resumable=False, why="its record was written before"),
            Stranded("2027-01-13_03", "", None, resumable=False, why="its welfare record cannot be read"),
            # Schema 21 (XC-504): a stranded demo in a rig's demo folder says so.
            Stranded("demo-1", "testmonk", 1_699_992_000.0, why="a demo", demo_folder=True),
        ),
        question=None, refusals=(), refusals_dropped=0, animals=("B",), offered_tasks=(),
    )
    import msgpack

    packed = msgpack.unpackb(encode(idle), raw=False)["stranded"]

    assert [(s["resumable"], s["why"], s["demo_folder"]) for s in packed] == [
        (True, "", False), (False, "its record was written before", False),
        (False, "its welfare record cannot be read", False), (False, "a demo", True),
    ]
    assert decode(encode(idle)) == idle
    assert Stranded("x", "B", 1.0) == Stranded("x", "B", 1.0, resumable=False, why="",
                                               demo_folder=False)
    # A flag that is not a bool is a malformed frame, as every wire flag is.
    bad = msgpack.unpackb(encode(idle), raw=False)
    bad["stranded"][3]["demo_folder"] = 1
    with pytest.raises(FrameError):
        decode(msgpack.packb(bad, use_bin_type=True))


def test_the_instant_a_session_was_resumed_survives_the_wire_and_none_stays_none():
    resumed = replace(_telemetry(), resumed_at=1_700_000_050.0)

    assert decode(encode(resumed)).resumed_at == 1_700_000_050.0
    assert decode(encode(_telemetry())).resumed_at is None
    # 13 added `Stranded.resumable` and `why`, and `Telemetry.resumed_at`.
    assert SCHEMA == 34


def test_the_frame_reads_the_resume_from_the_session():
    """`Session.resumed_at`, read as given: `None` for a session opened in this process,
    the resume's instant for one resumed."""
    session = _session_with(delivered_ml=1.0, already_today=None)
    assert Telemetry.of(session, Tally(), _scheduler(), index=0).resumed_at is None

    session.resumed_at = 1_700_000_050.0

    assert Telemetry.of(session, Tally(), _scheduler(), index=0).resumed_at == 1_700_000_050.0


def test_a_schema_13_frame_is_refused_by_name():
    """b2b (schema 14): a frame whose `by`s are strings is refused by its schema, by
    name, before any `by` is read."""
    with pytest.raises(SchemaMismatch, match="carried schema 13 and this console reads schema 34"):
        decode(encode(replace(_telemetry(), schema=13)))


def test_a_resume_session_command_names_its_session_or_is_refused():
    """XC-026 spec §8a item 5: kind `resume_session`, since `resume` is the pause's. A
    resume naming no session is refused before a command exists, naming the field."""
    assert _command_from({"kind": "resume_session", "by": JAKE, "session_id": "2027-01-13_01"}) == (
        ResumeSession(by=Box("jake"), session_id="2027-01-13_01")
    )
    assert ResumeSession.KIND == "resume_session"

    for missing in ({"kind": "resume_session", "by": JAKE},
                    {"kind": "resume_session", "by": JAKE, "session_id": None}):
        with pytest.raises(CommandRefused) as refused:
            _command_from(missing)
        assert (refused.value.name, refused.value.by) == ("resume_session", Box("jake"))
        assert "session_id" in refused.value.why
    with pytest.raises(CommandRefused, match="'resume_session' command must say who sent it"):
        _command_from({"kind": "resume_session", "session_id": "2027-01-13_01"})


# ---------------------------------------------------------------------------
# Schema 15 (engine build B): what a session is for, its calibration, and its warnings
# ---------------------------------------------------------------------------


def test_schema_15_carries_the_kind_the_calibration_and_the_warnings_both_ways():
    row = WarningRow("head free", "the head is free", SESSION_KINDS, Box("jake"), 1_700_000_000.0)
    sent = _telemetry(session_kind="piloting", warnings=(row,))
    unloaded = _telemetry(calibration=None)
    idle = Idle(
        schema=SCHEMA, phase="idle", wall_at=1.0, stranded=(), question=None, refusals=(),
        refusals_dropped=0, animals=(), offered_tasks=(),
        warnings=(WarningRow("default calibration", "the standard's", SESSION_KINDS, None, None),),
    )

    assert (sent.schema, decode(encode(sent))) == (34, sent)
    assert type(decode(encode(sent)).warnings[0]) is WarningRow
    assert decode(encode(unloaded)).calibration is None
    assert decode(encode(idle)) == idle


# ---------------------------------------------------------------------------
# Schema 16 (engine build C2a): what is still owed, forgiven and drummed
# ---------------------------------------------------------------------------


def test_schema_16_carries_each_shortfall_drumming_the_training_aids_and_each_conditions_counts():
    """Engine spec §16.6; the PI, 2026-10-11 and 2026-10-18: a cap's shortfall flagged as possible
    avoidance, a cleared one with who cleared it, whether trials are drummed, the training aid
    *clear* and the percentage setting, each condition's counts, and each level's drummed tries
    with the right ones among them. A reader of 16 refuses 15."""
    sent = _telemetry(
        shortfalls=(ShortfallRow("b", "near", 3, "cap", True, None, 12),
                    ShortfallRow("b", "far", 1, "cleared", False, Box("jake"), None)),
        drumming="run",
        clearable=False,
        clearing=True,
        first_answers=False,
        conditions=(ConditionRow("near", 12, 15, 9, 4, 8, 2, 3, 1, True, 3, 2),),
        trials=12,
        aids=("drumming", "clear"),
        rule="percentage",
        past_targets=False,
    )
    sent = replace(sent, performance=replace(
        sent.performance, session=Counts({"correct": 9}, 0, drummed=3, right_drummed=2)))

    assert decode(encode(sent)) == sent
    # The paired booleans differ above, so a swap in the reader cannot go unseen; and each alone.
    for alone in ("clearing", "first_answers", "past_targets"):
        flags = {"clearing": False, "first_answers": False, "past_targets": False, alone: True}
        only = replace(sent, rule="streak", **flags)
        assert decode(encode(only)) == only
    assert decode(encode(replace(sent, rule=None))).rule is None
    with pytest.raises(SchemaMismatch, match="carried schema 15 and this console reads schema 34"):
        decode(encode(replace(sent, schema=15)))


def test_a_frame_names_every_condition_of_the_open_block_and_its_scheduler_s_shortfalls():
    """Engine spec §16.6: "owed" for every condition of the open block, a condition owing nothing
    included -- it named only those queued, one under a block drawing with replacement -- and the
    run's shortfalls and drumming, the training aid *clear* and the percentage setting, and each
    condition's counts (the PI, 2026-10-18), read from the scheduler."""
    block = Block(name="b", conditions=[Condition("near", {}, target=1),
                                        Condition("far", {}, target=2)], drum=True)
    scheduler = Scheduler(blocks=[block], seed=0, clearing=True)
    scheduler.record(scheduler.next_trial().name, Outcome.CORRECT)
    paid = scheduler.drawn.condition.name
    other = "far" if paid == "near" else "near"
    scheduler.clear(other, by=Box("jake"))

    frame = Telemetry.of(_session_with(delivered_ml=1.0, already_today=None), Tally(), scheduler,
                         index=1)

    assert list(frame.owed) == ["near", "far"]
    assert frame.owed[paid] == {"near": 0, "far": 1}[paid]
    assert frame.owed[other] == {"near": 0, "far": 1}[other]
    assert frame.shortfalls == (ShortfallRow("b", other, 1, "cleared", False, Box("jake"), 0),)
    assert (frame.drumming, frame.clearing, frame.first_answers) == ("block", True, False)
    assert (frame.trials, frame.aids, frame.rule, frame.past_targets) == (
        1, ("drumming", "clear"), None, False)
    assert [(row.condition, row.trials, row.right, row.owed, row.moved_past)
            for row in frame.conditions] == [
        (name, int(name == paid), int(name == paid), frame.owed[name], int(name == other))
        for name in ("near", "far")]


def test_a_frame_says_whether_a_trial_of_the_open_block_can_be_cleared():
    """The engineering review's Minor 3: a plain run of N, whose every-trial table owes nothing,
    offers no *clear* -- one would only shorten the run -- until its trials are drummed."""
    flat = Scheduler([Block(name="session", conditions=[Condition("session", {}, target=5)],
                            counting=EVERY_TRIAL)])
    owing = Scheduler([Block(name="b", conditions=[Condition("near", {}, target=5)])],
                      counting=Counting(after_stimulus=OWED))

    def clearable(scheduler) -> bool:
        session = _session_with(delivered_ml=1.0, already_today=None)
        return Telemetry.of(session, Tally(), scheduler, index=1).clearable

    assert (clearable(flat), clearable(owing)) == (False, True)
    flat.drum("run")
    assert clearable(flat)


def test_a_frame_names_the_open_blocks_rule_as_none_a_streak_or_a_percentage():
    """Important 3 of Task 9's fix round: the first-answers switch acts only under a percentage,
    so the frame carries the rule's kind -- a flat run of N has none."""
    def rule(**block) -> str | None:
        scheduler = Scheduler([Block(name="b", conditions=[Condition("near", {}, target=3)],
                                     **block)])
        session = _session_with(delivered_ml=1.0, already_today=None)
        return Telemetry.of(session, Tally(), scheduler, index=1).rule

    assert (rule(), rule(criterion=(1.0, 2)), rule(criterion=(0.8, 5))) == (
        None, "streak", "percentage")


def test_a_frame_says_a_criterion_block_is_past_its_targets_and_whether_its_rule_is_a_streak():
    """The controller's rulings on the plan's revision review: past a criterion block's targets the
    page says it draws until the criterion is met, and in a block whose rule is a streak the
    first-answers switch says it changes nothing (M4); neither once the criterion is met."""
    block = Block(name="b", conditions=[Condition("near", {}, target=1)], criterion=(1.0, 2))
    scheduler = Scheduler([block])

    def frame() -> Telemetry:
        session = _session_with(delivered_ml=1.0, already_today=None)
        return Telemetry.of(session, Tally(), scheduler, index=1)

    scheduler.record(scheduler.next_trial().name, Outcome.CORRECT)
    assert (frame().past_targets, frame().rule) == (True, "streak")
    scheduler.record(scheduler.next_trial().name, Outcome.CORRECT)
    assert scheduler.finished and not frame().past_targets


def test_a_schema_14_frame_of_either_shape_is_refused_by_name():
    """§3's schema rule, for both shapes (the review's minor ruling: the draft tested
    `Telemetry` only)."""
    idle = Idle(schema=14, phase="idle", wall_at=1.0, stranded=(), question=None, refusals=(),
                refusals_dropped=0, animals=(), offered_tasks=())

    for old in (replace(_telemetry(), schema=14), idle):
        with pytest.raises(
                SchemaMismatch, match="carried schema 14 and this console reads schema 34"):
            decode(encode(old))


def test_a_frame_reads_the_kind_the_calibration_and_the_warnings_from_the_session():
    session = _session_with(delivered_ml=1.0, already_today=None)
    session.spec.session_kind = "piloting"
    session.warnings = (("head free", "the head is free", SESSION_KINDS, Box("jake"), 1.0),)

    built = Telemetry.of(session, Tally(), _scheduler(), index=0)

    assert (built.session_kind, built.calibration) == ("piloting", "srgb-standard")
    assert built.warnings == (WarningRow("head free", "the head is free", SESSION_KINDS, Box("jake"), 1.0),)
    session.spec.calibration = None
    assert Telemetry.of(session, Tally(), _scheduler(), index=0).calibration is None


def test_a_frame_cuts_a_warnings_sentence_and_code_as_the_wire_cuts_its_other_text():
    """Nothing bounds a warning's sentence where it is made -- a task's `color-on-default`
    names every colored choice (408 characters for visual_search, counted 2026-10-08), and a
    record that will not load is quoted -- while the frame is re-encoded at every trial
    boundary. So a frame cuts a sentence longer than `NOTE_LIMIT` characters to that many plus
    "…", and a code longer than `TEXT_LIMIT` the same way, as `_quoted` cuts a value; one at
    its limit is carried whole, and `warnings.jsonl` keeps every word."""
    session = _session_with(delivered_ml=1.0, already_today=None)
    session.warnings = (
        ("c" * (TEXT_LIMIT + 1), "x" * (NOTE_LIMIT + 1), SESSION_KINDS, Box("jake"), 1.0),
        ("c" * TEXT_LIMIT, "y" * NOTE_LIMIT, SESSION_KINDS, Box("jake"), 2.0),
    )

    cut, whole = Telemetry.of(session, Tally(), _scheduler(), index=0).warnings

    assert (cut.code, cut.detail) == ("c" * TEXT_LIMIT + "…", "x" * NOTE_LIMIT + "…")
    assert (whole.code, whole.detail) == ("c" * TEXT_LIMIT, "y" * NOTE_LIMIT)
    assert (cut.accepted_in, cut.by, cut.at) == (SESSION_KINDS, Box("jake"), 1.0)
    assert WarningRow.of("c", "x" * 5_000, (), None, None).detail == "x" * NOTE_LIMIT + "…"


# ---------------------------------------------------------------------------
# Schema 17 (engine build C2b): the plan a run plays, its next block and its time left
# ---------------------------------------------------------------------------


def test_schema_17_carries_the_plan_the_next_block_the_time_left_and_the_plans_offered():
    """Engine build C2b: the plan the run plays, the block it goes on to, the seconds of trials
    left before the block's and the run's time limits, and a pre-flight's plan and the plans its
    task offers. A reader of 17 refuses 16 by name."""
    preflight = Preflight(task="planned.py", items=(PreflightItem("task checks", "pass", "ok"),),
                          plan="train", plans=("train", "test"))
    sent = _telemetry(plan="train", next_block="hard", block_left_s=12.5, run_left_s=600.0,
                      trials_to_run=200, passed_at=41, fell_back=2, preflight=preflight)

    assert decode(encode(sent)) == sent
    assert decode(encode(replace(sent, plan=None, next_block=None, block_left_s=None,
                                 run_left_s=None, preflight=replace(preflight, plan=None,
                                                                    plans=())))).plan is None
    with pytest.raises(SchemaMismatch, match="carried schema 16 and this console reads schema 34"):
        decode(encode(replace(sent, schema=16)))


def test_a_check_and_a_start_carry_the_plan_by_its_name_or_none_for_the_plain_run():
    """Engine build C2b: decoded by the wire's own rules, the plan is text of 1 to `TEXT_LIMIT`
    characters, or absent for the plain run; refused otherwise, naming the field."""
    check = CheckRun(by=Box("jake"), task="planned.py", values={}, plan="train")
    start = StartRun(by=Box("jake"), task="planned.py", values={}, trials=5, acknowledged=(),
                     plan="train")
    plain = StartRun(by=Box("jake"), task="planned.py", values={}, trials=5, acknowledged=())

    for command in (check, start, plain):
        assert _decode_command(_encode_command(command)) == command
    assert plain.plan is None
    for wrong in ("", 7, "x" * (TEXT_LIMIT + 1)):
        with pytest.raises(CommandRefused, match="a 'start' command's plan is text"):
            _command_from({"kind": "start", "by": {"kind": "box", "name": "jake"},
                           "task": "planned.py", "values": {}, "trials": 5, "acknowledged": [],
                           "plan": wrong})


def test_start_run_config_round_trips_and_a_bad_name_is_refused():
    """The paradigms build's Task 7 (its design §5.8): a start names the config it was picked with
    by its name, `None` for the task's own starting values; on the wire under the key `config`,
    absent for `None`, so a start with none is the bytes it was. A name breaking the one name rule
    (`task.NAME_RULE`) is refused as the start, saying so, before any path is built from it."""
    import msgpack

    picked = StartRun(by=Box("jake"), task="fixation_detection.py", values={}, trials=5,
                      acknowledged=(), config="standard")
    plain = StartRun(by=Box("jake"), task="fixation_detection.py", values={}, trials=5,
                     acknowledged=())

    for command in (picked, plain):
        assert _decode_command(_encode_command(command)) == command
    assert plain.config is None
    assert msgpack.unpackb(_encode_command(picked), raw=False)["config"] == "standard"
    assert "config" not in msgpack.unpackb(_encode_command(plain), raw=False)
    sent = {"kind": "start", "by": {"kind": "box", "name": "jake"}, "task": "fixation_detection.py",
            "values": {}, "trials": 5, "acknowledged": []}
    assert _command_from({**sent, "config": None}).config is None
    assert _command_from({**sent, "config": "easy_2"}).config == "easy_2"
    for wrong in ("", 7, "Standard", "../standard", "stand-ard", "s", "x" * 49, "_x", "x__y"):
        with pytest.raises(CommandRefused, match="config") as refused:
            _command_from({**sent, "config": wrong})
        assert refused.value.name == "start"


def test_schema_32_carries_the_offered_configs_and_titles_and_refuses_31(monkeypatch):
    """Schema 32 (the paradigms build's Task 7; its plan's Rulings 3 and 9; 30 before its merge
    after the reward structure's 31): the pre-flight's offered configs (`ConfigRow`s, a word or a
    number for each setting) and the lines for those left out, and each frame's offered titles, idle
    or a session's, cross the wire as sent; a config's setting that is no number or word, and a title
    that is not a triple of words, are malformed frames; and a reader of 31 refuses 32 and 32 refuses
    31, by name, for all three shapes."""
    import msgpack

    from wl_xcon import link as wire

    configs = (ConfigRow(name="standard", title="Standard", purpose="dimmer", version="sha256:ab",
                         settings={"fix_luminance": 30.0, "fix_window": 2, "shape": "disc"},
                         params=(ConfigSetting("fix_luminance", "Fixation luminance", "cd/m2",
                                               0.0, 80.0, 1.0),
                                 ConfigSetting("fix_window", "Fixation window", "deg", 0.5, None,
                                               1.0, whole=True),
                                 ConfigSetting("shape", "Shape"))),)
    titles = (("fixation_detection.py", "fixation", "Fixation"), ("rig.py", "", ""))
    sent = _telemetry(preflight=replace(PREFLIGHT, configs=configs,
                                        configs_unread=("tasks/fixation/old.py: it sets 'x'",)),
                      offered_titles=titles)
    idle = Idle.of(wall_at=1.0, stranded=(), question=None, refusals=(), refusals_dropped=0,
                   link=Simulated(), animals=(), offered_tasks=("fixation_detection.py", "rig.py"),
                   offered_titles=titles)

    assert decode(encode(sent)) == sent and decode(encode(idle)) == idle
    assert type(decode(encode(sent)).preflight.configs[0]) is ConfigRow
    assert decode(encode(_telemetry())).offered_titles == ()
    for broken in (True, None, float("inf"), [1]):
        data = msgpack.unpackb(encode(sent), raw=False)
        data["preflight"]["configs"][0]["settings"]["fix_window"] = broken
        with pytest.raises(FrameError):
            decode(msgpack.packb(data, use_bin_type=True))
    # What the page shows each setting by (the paradigms build's Task 9), checked as it is read:
    # a row of other keys, naming no setting of the config or one twice, a limit that is no finite
    # number, a step of none, a word or a flag that is neither.
    good = msgpack.unpackb(encode(sent), raw=False)["preflight"]["configs"][0]["params"]
    for change in ({"extra": 1}, {"name": "gone"}, {"low": True}, {"high": float("inf")},
                   {"low": "0"}, {"step": 0}, {"step": None}, {"label": 3}, {"unit": None},
                   {"whole": 1}, {"percent": "no"}):
        data = msgpack.unpackb(encode(sent), raw=False)
        data["preflight"]["configs"][0]["params"][0] = {**good[0], **change}
        with pytest.raises(FrameError):
            decode(msgpack.packb(data, use_bin_type=True))
    for rows in ([good[0], good[0]], "fix_luminance", [["fix_luminance"]]):
        data = msgpack.unpackb(encode(sent), raw=False)
        data["preflight"]["configs"][0]["params"] = rows
        with pytest.raises(FrameError):
            decode(msgpack.packb(data, use_bin_type=True))
    for broken in ([["rig.py", ""]], [["rig.py", "", 3]], "rig.py"):
        for frame in (sent, idle):
            data = msgpack.unpackb(encode(frame), raw=False)
            data["offered_titles"] = broken
            with pytest.raises(FrameError):
                decode(msgpack.packb(data, use_bin_type=True))
    assert SCHEMA == 34
    for shape in (sent, idle, _drawn()):
        with pytest.raises(SchemaMismatch,
                           match="carried schema 31 and this console reads schema 34"):
            decode(encode(replace(shape, schema=31)))
    monkeypatch.setattr(wire, "SCHEMA", 31)
    for shape in (sent, idle, _drawn()):
        with pytest.raises(SchemaMismatch,
                           match="carried schema 34 and this console reads schema 31"):
            decode(encode(shape))


def test_a_frame_names_the_runs_plan_its_next_block_and_its_time_left():
    """`Telemetry.of` reads the session's plan and time left (`Session.plan`, `Session.left`) and
    the scheduler's next block, recomputing nothing."""
    session = SimpleNamespace(**{**vars(_session_with(1.25, 3.0)), "plan": "train",
                                 "left": lambda which: {"block": 3.0, "run": 30.0}[which]})
    scheduler = Scheduler([Block("easy", [Condition("a", {}, target=1)]),
                           Block("hard", [Condition("b", {}, target=1)])], seed=0)

    frame = Telemetry.of(session, Tally(), scheduler, 0)

    assert (frame.plan, frame.next_block, frame.block_left_s, frame.run_left_s) == (
        "train", "hard", 3.0, 30.0)
    assert (frame.trials_to_run, frame.passed_at, frame.fell_back) == (None, None, 0)
    assert Telemetry.of(session, None, None, 0).block_left_s is None


def test_a_frame_says_when_a_top_stage_passed_how_often_the_plan_fell_back_and_its_trials():
    """The engine C2b plan's science review, I1 and I2: the trial after which a training
    progression's top stage first met its rule, the times the plan fell back a stage, and the open
    block's number of trials, read from the scheduler."""
    session = SimpleNamespace(**{**vars(_session_with(1.25, 3.0)), "plan": "train",
                                 "left": lambda which: None})
    stages = [Block("easy", [Condition("a", {}, target=1)], criterion=(1.0, 1)),
              Block("hard", [Condition("b", {}, target=1)], criterion=(1.0, 1), trials=5)]
    scheduler = Scheduler(stages, seed=0, order=ByCriterion(fall_back=(0.5, 1)))
    for outcome in (Outcome.CORRECT, Outcome.WRONG_TARGET, Outcome.CORRECT):
        scheduler.record(scheduler.next_trial().name, outcome)
        if scheduler.ends is not None:
            scheduler.advance(scheduler.ends)
    for _ in range(5):
        scheduler.record(scheduler.next_trial().name, Outcome.CORRECT)
    assert scheduler.ends is None

    frame = Telemetry.of(session, Tally(), scheduler, 0)

    assert (frame.trials_to_run, frame.passed_at, frame.fell_back) == (5, 7, 1)


def test_between_runs_a_frame_carries_none_of_the_finished_runs_block_fields():
    """The final review of engine build C2b, M1: the scheduler a finished run leaves stays, and
    with it its open block's number of trials, its top stage's pass and its fall-backs; between
    runs no block is open, so the frame says none of them, as it says no next block and no time
    left -- the page, `/health` and `wlx console` read none of them then."""
    session = SimpleNamespace(**{**vars(_session_with(1.25, 3.0)), "plan": "train",
                                 "phase": "between_runs", "stop_kind": "completed",
                                 "left": lambda which: 30.0})
    stages = [Block("easy", [Condition("a", {}, target=1)], criterion=(1.0, 1)),
              Block("hard", [Condition("b", {}, target=1)], criterion=(1.0, 1), trials=5)]
    scheduler = Scheduler(stages, seed=0, order=ByCriterion(fall_back=(0.5, 1)))
    for outcome in (Outcome.CORRECT, Outcome.WRONG_TARGET, Outcome.CORRECT):
        scheduler.record(scheduler.next_trial().name, outcome)
        if scheduler.ends is not None:
            scheduler.advance(scheduler.ends)
    for _ in range(5):
        scheduler.record(scheduler.next_trial().name, Outcome.CORRECT)
    assert scheduler.ends is None
    assert (scheduler.block.trials, scheduler.passed_at, scheduler.fell_back) == (5, 7, 1)

    frame = Telemetry.of(session, Tally(), scheduler, 0)

    assert (frame.next_block, frame.block_left_s, frame.run_left_s) == (None, None, None)
    assert (frame.trials_to_run, frame.passed_at, frame.fell_back) == (None, None, 0)


# ---------------------------------------------------------------------------
# Schema 18 (XC-401): a setting's value that is a whole position, eccentricity and direction first
# ---------------------------------------------------------------------------


def test_a_settings_position_reaches_the_console_eccentricity_and_direction_first():
    """XC-401 (the PI, 2026-10-19, "Polar first, x-y allowed": "The review report, the console
    and the record show eccentricity and direction first, with (x, y) beside them"): a setting
    whose value is a whole position -- a `task.Polar`, or an (x, y) pair -- reaches the console as
    the rig's words for it, the review report's (`review.position_words`). Its eccentricity is the
    true visual angle `atan(√(tan²x + tan²y))` and its direction `atan2(tan y, tan x)`: (20°, 20°)
    is 27.236° out at 45°, never the 28.284° that `√(x² + y²)` gives off the axes, and (12.5°,
    -7.25°) is computed here from the same two formulas, off the diagonal, its direction from 0° to
    360° (the PI, 2026-10-30, "0 to 360 everywhere"): 330.151°, never -29.849°. Its `value` is then
    `None`, so no console offers to set it as a number or a word -- a `Polar` was no value the
    wire could carry at all -- and every other value is carried as it was. Each row is
    `Session.parameters`' shape as far as its seventh item, the setting's choices, which declare a
    pair a position (the fix round's M2); where the value comes from (schema 19) is left out."""
    import math

    places = ((20.0, 20.0), (12.5, -7.25))
    session = SimpleNamespace(**{**vars(_session_with(1.25, 3.0)), "parameters": (
        ("target_pos", "deg", None, None, (20.0, 20.0), False, places),
        ("probe_pos", "deg", None, None, (12.5, -7.25), False, places),
        ("cue_pos", "deg", None, None, Polar(8.0, 45.0), False, (Polar(8.0, 45.0),)),
        ("fix_hold", "s", 0.1, 1.0, 0.3, False, ()),
        ("target_appearance", "", None, None, "circle", False, ("circle", "square")),
    )})

    frame = Telemetry.of(session, Tally(), _scheduler(), 0)

    target, probe, cue, hold, looks = frame.params
    tan = math.tan(math.radians(20.0))
    assert round(math.degrees(math.atan(math.hypot(tan, tan))), 3) == 27.236
    assert (target.value, target.position) == (None, "27.236° at 45° · (x, y) (20, 20)")
    across, up = (math.tan(math.radians(v)) for v in (12.5, -7.25))
    out = round(math.degrees(math.atan(math.hypot(across, up))), 3)
    toward = round(math.degrees(math.atan2(up, across)) % 360.0, 3)
    assert toward == 330.151
    assert probe.position == f"{out:g}° at {toward:g}° · (x, y) (12.5, -7.25)"
    assert (cue.value, cue.position) == (None, "8° at 45° · (x, y) (5.675, 5.675)")
    assert (hold.value, hold.position, looks.value, looks.position) == (0.3, None, "circle", None)
    assert decode(encode(frame)) == frame


def test_a_staged_position_reaches_the_console_as_its_words():
    """XC-401: a staged change of a setting that holds a whole position -- which only code makes,
    a console sending numbers and words alone (`link._setting`) -- carries each value as the rig's
    words for it, eccentricity and direction first, as a word value already travels there; a
    `Polar` was no value the wire could carry."""
    session = SimpleNamespace(**{**vars(_session_with(1.25, 3.0)), "staged": (
        ("target_pos", Polar(8.0, 0.0), Polar(8.0, 45.0), Box("jake"), False, "set", (), False, "", None, ()),
        ("fix_hold", 0.3, 0.4, Box("jake"), False, "set", (), False, "", None, ()),
    ), "parameters": (
        ("target_pos", "deg", None, None, Polar(8.0, 0.0), False,
         (Polar(8.0, 0.0), Polar(8.0, 45.0))),
        ("fix_hold", "s", 0.1, 1.0, 0.3, False, ()),
    )})

    frame = Telemetry.of(session, Tally(), _scheduler(), 0)

    moved, held = frame.staged
    assert (moved.was, moved.now) == (
        "8° at 0° · (x, y) (8, 0)", "8° at 45° · (x, y) (5.675, 5.675)")
    assert (held.was, held.now) == (0.3, 0.4)
    assert decode(encode(frame)) == frame


def test_schema_18_carries_a_settings_position_and_refuses_17_by_name():
    """XC-401: `ParamRow.position`, the rig's words for a setting's value that is a whole
    position, crosses the wire both ways; a reader of 18 refuses 17 by name."""
    sent = _telemetry(params=(
        ParamRow("target_pos", "deg", None, None, None, False, "8° at 45° · (x, y) (5.675, 5.675)"),
        ParamRow("fix_hold", "s", 0.1, 1.0, 0.3, False),
    ))

    assert (sent.schema, decode(encode(sent))) == (34, sent)
    assert decode(encode(sent)).params[1].position is None
    with pytest.raises(SchemaMismatch, match="carried schema 17 and this console reads schema 34"):
        decode(encode(replace(sent, schema=17)))


def test_a_pair_is_a_position_only_where_its_setting_is_declared_one():
    """The fix round's M2: a pair is shown as a position only for a setting declared as one -- one
    whose choices are each a `Polar` or an (x, y) pair, as check 8 reads a whole position as one
    setting (`check._points`); no unit says it, a coordinate and a size being `deg` alike. A
    setting holding `(0.3, 0.6)` that is not a position keeps its plain form, on its card and on a
    staged change, where it read 0.671° at 63.435°. A `Polar` is a position by its type, wherever
    it is, as the record writes one (REC-25)."""
    session = SimpleNamespace(**{**vars(_session_with(1.25, 3.0)), "parameters": (
        ("span", "deg", 0.0, 1.0, (0.3, 0.6), False, ()),
        ("labels", "", None, None, (0.3, 0.6), False, ("near", (0.3, 0.6))),
        ("target_pos", "deg", None, None, (0.3, 0.6), False, ((0.3, 0.6), (5.0, 0.0))),
        ("cue", "deg", None, None, Polar(8.0, 0.0), False, ()),
    ), "staged": (
        ("span", (0.3, 0.6), (0.4, 0.6), Box("jake"), False, "set", (), False, "", None, ()),
        ("target_pos", (5.0, 0.0), (0.3, 0.6), Box("jake"), False, "set", (), False, "", None, ()),
    )})

    frame = Telemetry.of(session, Tally(), _scheduler(), 0)

    span, labels, target, cue = frame.params
    assert (span.value, span.position, labels.value, labels.position) == (
        (0.3, 0.6), None, (0.3, 0.6), None)
    assert target.value is None and target.position.endswith(" · (x, y) (0.3, 0.6)")
    assert cue.position == "8° at 0° · (x, y) (8, 0)"
    plain, moved = frame.staged
    assert (plain.was, plain.now) == ((0.3, 0.6), (0.4, 0.6))
    assert (moved.was, moved.now) == ("5° at 0° · (x, y) (5, 0)", target.position)


def test_a_position_that_is_not_finite_is_said_plainly_and_never_faults_the_frame():
    """The fix round's M1: a position holding an infinite or a NaN number has no direction, and
    converting it raised `ValueError` (a math domain error) out of `Telemetry.of`, at every trial's
    boundary, which faults the run. It is said plainly, as written and as not a position, and the
    frame crosses the wire."""
    import math

    session = SimpleNamespace(**{**vars(_session_with(1.25, 3.0)), "parameters": (
        ("target_pos", "deg", None, None, (math.inf, 0.0), False, ((math.inf, 0.0), (5.0, 0.0))),
        ("cue", "deg", None, None, Polar(math.nan, 45.0), False, ()),
    ), "staged": (
        ("cue", Polar(8.0, 45.0), Polar(-math.inf, 45.0), Box("jake"), False, "set", (), False, "", None, ()),
    )})

    frame = Telemetry.of(session, Tally(), _scheduler(), 0)

    target, cue = frame.params
    assert (target.value, target.position) == (None, "not a position: (x, y) (inf, 0)")
    assert (cue.value, cue.position) == (None, "not a position: nan° at 45°")
    assert frame.staged[0].now == "not a position: -inf° at 45°"
    assert decode(encode(frame)) == frame


def test_a_setting_is_a_position_where_check_8_reads_its_choices_as_points():
    """XC-401's second fix round (N1): the console reads a setting's choices as check 8 does
    (`check._points`), both through one function, `task.is_point`: a `Polar` of two numbers, or an
    (x, y) pair of two numbers, a tuple or a list. A setting whose choices are `[x, y]` lists is a
    position, its list value shown eccentricity and direction first; one whose choices are pairs
    of words is not, and keeps its plain form."""
    from wl_xcon.task import P, is_point

    assert all(is_point(v)
               for v in (Polar(8.0, 45.0), Polar(8, 0), (1.0, 2.0), [1.0, 2.0], (1, -2)))
    assert not any(is_point(v) for v in (Polar(P("e"), 45.0), ("a", "b"), (1.0,), (1.0, 2.0, 3.0),
                                         (True, 1.0), [1.0, "b"], "ab", 5.0, None))
    session = SimpleNamespace(**{**vars(_session_with(1.25, 3.0)), "parameters": (
        ("listed", "deg", None, None, [10.0, 10.0], False, ([8.0, 0.0], [10.0, 10.0])),
        ("named", "", None, None, ("a", "b"), False, (("a", "b"), ("c", "d"))),
    )})

    frame = Telemetry.of(session, Tally(), _scheduler(), 0)

    listed, named = frame.params
    assert (listed.value, listed.position) == (None, "14.002° at 45° · (x, y) (10, 10)")
    assert (named.value, named.position) == (("a", "b"), None)


def test_an_integer_past_a_floats_range_is_said_plainly_as_no_position():
    """XC-401's second fix round (N2): `math.isfinite(10**400)` raised `OverflowError` out of
    `Telemetry.of`, an integer past a float's range being no float at all. It is said plainly as
    not a position, as an infinity is, written in the `g` form every number in the report is."""
    session = SimpleNamespace(**{**vars(_session_with(1.25, 3.0)), "parameters": (
        ("target_pos", "deg", None, None, (10**400, 0.0), False, ((10**400, 0.0), (5.0, 0.0))),
        ("cue", "deg", None, None, Polar(-(10**5000), 45.0), False, ()),
    )})

    frame = Telemetry.of(session, Tally(), _scheduler(), 0)

    target, cue = frame.params
    assert target.position == "not a position: (x, y) (1e+400, 0)"
    assert cue.position == "not a position: -1e+5000° at 45°"
    assert decode(encode(frame)) == frame


# ---------------------------------------------------------------------------
# Demo mode (schema 21; its design §3.7-§3.9): `demo` on every frame, the `Drawn` shape, and
# the gaze channel, the link's fourth socket
# ---------------------------------------------------------------------------


def _drawn(**overrides) -> Drawn:
    """A demo's screen as `pointer.Drawing` publishes one: a fixation point and a Gabor resolved
    with the default calibration, a declared window, an array's target object's window and another
    judged for one eye, an outline, the direct view's viewport and its stand-in housings, and the
    keys."""
    from wl_xcon.photometry import Gray, Michelson
    from wl_xcon.task import Disc, Gabor, Stimulus, Trial

    visible = {
        "fix": Stimulus("fix", at=(0.0, 0.0), looks=Disc(size=0.3, color=Gray(40.0))),
        "g": Stimulus("g", at=(5.0, -2.0), looks=Gabor(sf=2.0, sigma=0.5, contrast=Michelson(0.8))),
    }
    resolved = screen.resolve(visible, {}, Trial(start="s", states=[]), DIRECT,
                              frame_period=1 / 240, frame=12, calibration=SRGB)
    base = Drawn(
        schema=SCHEMA, phase="drawn", session_id="demo-2026-11-14_1012", trial=3, frame=12,
        screen=resolved,
        windows=(DrawnWindow("fix", 0.0, 0.0, 2.0, "both", False),
                 DrawnWindow("search.0", 7.25, 3.5, 1.5, "both", True),
                 DrawnWindow("search.1", -7.25, -3.5, 1.5, "left", False)),
        outlines=(DrawnOutline("picture", 4.0, 4.0, 3.0,
                               "not drawn yet: Picture is drawn in engine build A4"),),
        viewports=viewport.viewports(RIG, DIRECT), housings=DIRECT.housings, stand_in=True,
        mask_deg=None, keys=("lever", "bar"),
    )
    return replace(base, **overrides) if overrides else base


def _repacked(frame, change) -> bytes:
    """`frame` on the wire with `change` made to its mapping, as a peer might send it."""
    import msgpack

    data = msgpack.unpackb(encode(frame), raw=False)
    change(data)
    return msgpack.packb(data, use_bin_type=True)


def test_schema_21_carries_demo_on_every_frame_idle_or_running():
    """§3.7 (§14 item 12): every frame, idle or running, carries `demo`, and an idle frame `gaze`,
    so every page and `wlx console` can say DEMO and offer a demo only where one can open. Both
    round-trip either way, a closed summary's included; a frame without either is malformed, never
    read as a real session's; and a frame of schema 20 is refused by name, each shape."""
    from _frames import idle as idle_frame

    assert SCHEMA == 34
    running = _telemetry()
    assert running.demo is False, "a real session's frame unless it says otherwise"
    for demo in (True, False):
        sent = replace(running, demo=demo)
        assert decode(encode(sent)) == sent and decode(encode(sent)).demo is demo
        idle = idle_frame(demo=demo, gaze=not demo, closed=sent)
        back = decode(encode(idle))
        assert back == idle
        assert (back.demo, back.gaze, back.closed.demo) == (demo, not demo, demo)

    said = dict(wall_at=1.0, stranded=(), question=None, refusals=(), refusals_dropped=0,
                link=Absent(), animals=("testmonk",), offered_tasks=())
    assert (Idle.of(**said).demo, Idle.of(**said).gaze) == (False, False)
    assert (Idle.of(**said, demo=True).demo, Idle.of(**said, demo=True).gaze) == (True, False)
    assert (Idle.of(**said, gaze=True).demo, Idle.of(**said, gaze=True).gaze) == (False, True)

    for frame, key in ((running, "demo"), (idle_frame(), "demo"), (idle_frame(), "gaze")):
        with pytest.raises(FrameError, match=f"KeyError: '{key}'"):
            decode(_repacked(frame, lambda data: data.pop(key)))
        with pytest.raises(FrameError, match="a flag is true or false, not 1"):
            decode(_repacked(frame, lambda data: data.update({key: 1})))
    with pytest.raises(FrameError, match="KeyError: 'demo'"):
        decode(_repacked(idle_frame(closed=running), lambda data: data["closed"].pop("demo")))

    for frame in (running, idle_frame(), _drawn()):
        with pytest.raises(SchemaMismatch, match="carried schema 20 and this console reads schema 34"):
            decode(encode(replace(frame, schema=20)))


def test_drawn_round_trips_whole_under_the_schema_check():
    """§3.9: a `Drawn` crosses the link whole -- its screen each block as its own class, its windows,
    outlines, viewports and housings as theirs, every tuple a tuple -- and blank at a trial's end, and
    through the stereoscope with its field's edge; checked for its schema first, as every frame is."""
    from wl_xcon.geometry import Housing

    sent = _drawn()
    back = decode(encode(sent))

    assert type(back) is Drawn and back == sent
    assert type(back.screen) is screen.Screen and type(back.screen.items[0]) is screen.Item
    assert [type(w) for w in back.windows] == [DrawnWindow] * 3
    assert [type(o) for o in back.outlines] == [DrawnOutline]
    assert [type(v) for v in back.viewports] == [viewport.Viewport]
    assert [type(h) for h in back.housings] == [Housing, Housing]
    assert type(back.viewports[0].pitch_cm) is tuple and type(back.keys) is tuple
    assert [w.target for w in back.windows] == [False, True, False]

    blank = _drawn(screen=None, windows=(), outlines=(), stand_in=False,
                   viewports=viewport.viewports(RIG, STEREOSCOPE), housings=(),
                   mask_deg=STEREOSCOPE.mask_deg,
                   vergence_half_deg=STEREOSCOPE.vergence_half_deg)
    assert decode(encode(blank)) == blank and decode(encode(blank)).screen is None
    assert decode(encode(blank)).mask_deg == 12.0
    assert decode(encode(blank)).vergence_half_deg == STEREOSCOPE.vergence_half_deg > 1.0

    with pytest.raises(SchemaMismatch, match="carried schema 20 and this console reads schema 34"):
        decode(encode(replace(sent, schema=20)))


@pytest.mark.parametrize(
    ("change", "said"),
    [
        (lambda data: data.pop("windows"), "KeyError: 'windows'"),
        (lambda data: data["windows"][0].pop("eye"), "KeyError: 'eye'"),
        (lambda data: data["windows"][1].update(target=1), "a flag is true or false, not 1"),
        (lambda data: data["windows"][0].update(x_deg=float("nan")), "a drawing's number is a finite one, not nan"),
        (lambda data: data["outlines"][0].update(size_deg="3"), "a drawing's number is a finite one, not '3'"),
        (lambda data: data["outlines"][0].update(why=None), "a name or a reason is a string, not None"),
        (lambda data: data.update(windows={"name": "fix"}), "TypeError"),
        (lambda data: data.update(trial=-1), "a count is a whole number from 0, not -1"),
        (lambda data: data.update(frame=True), "a count is a whole number from 0, not True"),
        (lambda data: data.update(stand_in="yes"), "a flag is true or false, not 'yes'"),
        (lambda data: data.update(mask_deg=float("inf")), "a drawing's number is a finite one, not inf"),
        (lambda data: data.pop("vergence_half_deg"), "KeyError: 'vergence_half_deg'"),
        (lambda data: data.update(vergence_half_deg=float("nan")), "a drawing's number is a finite one, not nan"),
        (lambda data: data.update(keys=["lever", 2]), "a name or a reason is a string, not 2"),
        (lambda data: data["viewports"][0].update(pitch_cm=[0.03]), "a pair is two numbers"),
        (lambda data: data["viewports"][0].update(width_px=1.5), "a count is a whole number from 0, not 1.5"),
        (lambda data: data["housings"][0].update(left_cm=9.0), "ValueError: a housing's left edge"),
        (lambda data: data["screen"]["items"][0]["shape"].update(kind="Disc"),
         "ValueError: 'Disc' is no kind a screen description is made of"),
        (lambda data: data["screen"]["items"][0].pop("fill"), "ValueError: a Item carries"),
        (lambda data: data["screen"].update(schema=2), "ValueError: a screen description of schema 2"),
    ],
    ids=["no-windows", "window-no-eye", "target-not-a-flag", "x-nan", "size-a-word", "why-none",
         "windows-a-map", "trial-negative", "frame-a-bool", "stand-in-a-word", "mask-infinite",
         "no-vergence", "vergence-nan",
         "key-a-number", "pitch-one-number", "pixels-a-fraction", "housing-inside-out",
         "screen-unknown-kind", "item-no-fill", "screen-other-schema"],
)
def test_a_malformed_drawn_is_a_frame_error(change, said):
    """A `Drawn` whose fields do not hold what they say is a frame that cannot be shown --
    `FrameError`, caught where frames are read (`wlx console`, `wlx serve`) -- never a drawing at a
    guessed place: a field missing, a number not finite, a flag or a word of the wrong kind, a
    housing inside out (`geometry.Housing`'s own rule), and a screen `screen.from_wire` refuses."""
    with pytest.raises(FrameError, match="^a telemetry frame could not be decoded") as raised:
        decode(_repacked(_drawn(), change))
    assert said in str(raised.value)


def _gazed_link(zmq_cleanup, **kwargs) -> ZmqLink:
    return zmq_cleanup(ZmqLink("tcp://127.0.0.1:0", "tcp://127.0.0.1:0", None,
                               "tcp://127.0.0.1:0", **kwargs))


#: **How long a gaze test waits for a report to arrive, or for a send to go**: a deadline in
#: seconds, never a count of tries, so a loaded computer's slow loopback is waited out and a
#: report that never comes fails the test (the demo build's CI fix, 2026-11-17). A patience, not a
#: measurement.
DELIVERED_WITHIN_S = 10.0
#: How long such a wait sleeps between looks: housekeeping.
_LOOK_S = 0.005


def _gazed(link, buffer, *, within_s=DELIVERED_WITHIN_S) -> int:
    """`link.gaze_into(buffer)` until a report is read, within `within_s`, else `-1`: a report
    just sent is not visible to the very next statement."""
    deadline = time.monotonic() + within_s
    while True:
        size = link.gaze_into(buffer)
        if size >= 0 or time.monotonic() > deadline:
            return size
        time.sleep(_LOOK_S)


def _sent(gaze, message, *, within_s=DELIVERED_WITHIN_S) -> bool:
    """`gaze.send(message)` until it goes, within `within_s`: the PUSH connects in the background,
    and `IMMEDIATE` refuses a send before it has."""
    deadline = time.monotonic() + within_s
    while not gaze.send(message):
        if time.monotonic() > deadline:
            return False
        time.sleep(_LOOK_S)
    return True


def _caught_up(link, gaze, buffer, report, newest: int) -> tuple[list[int], int]:
    """**The rig's reads until it has read the page's newest report, the page going on as a page
    does**: each report read into `buffer` and its number kept, until the one in `buffer` is
    `newest`, the last the page sent; and whenever none has come for `GAZE_EVERY_MS`, the page
    sends its next, `report(newest + 1)`, as the page reports at least that often while it steers
    (`web.py`'s `pump`). Returns the numbers read and the newest sent; past `DELIVERED_WITHIN_S`
    the test fails, saying what was read.

    **Why the page goes on** (the demo build's CI fix, 2026-11-17): **a conflating socket can hold
    its newest message back until the next is sent.** libzmq keeps a `CONFLATE` socket's one
    message in a double buffer whose writer gives up the swap that meets a read ("If it fails, due
    to the consumer reading from the front buffer, it just gives up, which is ok since writes are
    many and redundant": `src/dbuffer.hpp`, libzmq v4.3.5, read 2026-11-17), so a report written
    while the other end is looking for one waits in the back buffer for the next write. Both gaze
    ends conflate, so the last of a burst can wait at either: on CI the 2,001st of 2,001 was never
    read in ten seconds, the 2,000th read alone, and the reads after the allocation measure, which
    looks for a report 100,000 times, ended short of the 64th of 64. A page never stops at one
    report, so its next carries the pointer on; a test that stopped at one waited for a report no
    write would release."""
    seen: list[int] = []
    deadline = time.monotonic() + DELIVERED_WITHIN_S
    quiet_since = time.monotonic()
    while pointer.MESSAGE.unpack(buffer)[0] != newest:
        now = time.monotonic()
        if now > deadline:
            pytest.fail(f"the rig never read the page's newest report, {newest}, within "
                        f"{DELIVERED_WITHIN_S:g} s; it read {seen[-5:]}")
        if link.gaze_into(buffer) >= 0:
            seen.append(pointer.MESSAGE.unpack(buffer)[0])
            quiet_since = now
        elif now - quiet_since >= GAZE_EVERY_MS / 1000:
            newest += 1
            assert gaze.send(report(newest)), f"report {newest} to a connected rig was refused"
            quiet_since = now
        else:
            time.sleep(_LOOK_S)
    return seen, newest


_REPORT = pointer.pack(7, 1.5, -2.0, over=True, b=False, button=True, held=0b101,
                       presses=(1, 2, 3, 4, 5, 6, 7, 8, 9))


def test_the_gaze_endpoint_binds_loopback_only_even_with_allow_remote(zmq_cleanup):
    """§3.8: the gaze socket moves a demo's eye, so it is loopback's alone, `--link-allow-remote`
    or not -- refused before a context exists, as every remote bind is -- and a link told it may
    bind remotely still binds it on loopback. It keeps only the newest report waiting (`CONFLATE`;
    the whole-build review's M1); a link given no gaze endpoint has no gaze socket."""
    import zmq

    for allow_remote in (False, True):
        for endpoint in ("tcp://0.0.0.0:5574", "tcp://192.168.1.50:5574", "tcp://*:5574",
                         "tcp://eth0:5574", "tcp://[::]:5574", "udp://127.0.0.1:5574"):
            with pytest.raises(RemoteBindRefused,
                               match=r"PULL \(gaze\).*whatever --link-allow-remote says"):
                ZmqLink("tcp://127.0.0.1:0", "tcp://127.0.0.1:0", None, endpoint,
                        allow_remote=allow_remote)

    link = _gazed_link(zmq_cleanup, allow_remote=True)
    assert link.gaze_endpoint.startswith("tcp://127.0.0.1:")
    assert link._gaze.getsockopt(zmq.CONFLATE) == 1
    assert link._gaze in link._sockets, "released with the rest (`_release`)"
    plain = zmq_cleanup(ZmqLink("tcp://127.0.0.1:0", "tcp://127.0.0.1:0"))
    assert plain.gaze_endpoint is None and plain._gaze is None
    assert plain.gaze_into(bytearray(pointer.MESSAGE.size)) == -1


def test_gaze_into_reads_one_message_allocating_nothing(zmq_cleanup):
    """§3.8, hot-path discipline (CLAUDE.md): a demo's frame reads up to `pointer.DRAIN` reports
    through `gaze_into`, each into the buffer the source made once, by `recv_into` -- no bytes
    object -- one a call, each once, its size whole, so an oversize one is told from a report. Its
    code builds nothing, and over a drain of reads it keeps nothing it allocates (`tracemalloc`, as
    `test_the_per_frame_check_keeps_nothing_it_allocates`; what pyzmq takes and gives back inside
    one call it does not see, `ZmqLink.gaze_into` says how much). **The window holds a live read**:
    a report is seen waiting (`POLLIN`) before the first snapshot, unread, and at least one read is
    counted inside it (the build's re-review, N6: with `CONFLATE` a read before the window could
    take the only one). Of `DRAIN` reports sent at once, the socket keeps the newest (M1): read in
    order, each once, the last read the page's newest, once the page goes on reporting as it does
    (`_caught_up`: a conflating socket can hold the newest back until the next is sent)."""
    import tracemalloc

    import zmq

    link = _gazed_link(zmq_cleanup)
    gaze = zmq_cleanup(ZmqGaze(link.gaze_endpoint))
    buffer = bytearray(pointer.MESSAGE.size)

    assert _sent(gaze, _REPORT)
    assert _gazed(link, buffer) == pointer.MESSAGE.size
    assert bytes(buffer) == _REPORT
    assert link.gaze_into(buffer) == -1, "each report is read once"
    assert _sent(gaze, b"y" * 50)
    assert _gazed(link, buffer) == 50 and bytes(buffer) == b"y" * pointer.MESSAGE.size
    assert builds_of(ZmqLink.gaze_into) == []

    def report(seq: int) -> bytes:
        return pointer.pack(seq, 1.5, -2.0, over=True, b=False, button=False, held=0,
                            presses=(0,) * pointer.KEYS)

    for seq in range(1, pointer.DRAIN + 1):
        assert _sent(gaze, report(seq))
    take = link.gaze_into
    # The reads above warmed the path; now one waits, unread, before the window opens.
    deadline = time.monotonic() + DELIVERED_WITHIN_S
    waiting = False
    while not waiting and time.monotonic() < deadline:
        waiting = bool(link._gaze.getsockopt(zmq.EVENTS) & zmq.POLLIN)
        if not waiting:
            time.sleep(_LOOK_S)
    assert waiting, "no report was waiting to be read inside the measure"
    inside = 0
    tracemalloc.start()
    try:
        before = tracemalloc.take_snapshot()
        calls = 0
        while calls < 100_000:
            if take(buffer) >= 0:
                inside += 1
            calls += 1
        after = tracemalloc.take_snapshot()
    finally:
        tracemalloc.stop()
    later, newest = _caught_up(link, gaze, buffer, report, pointer.DRAIN)
    read = inside + len(later)

    import wl_xcon.link as link_module

    held = [stat for stat in after.compare_to(before, "filename")
            if stat.size_diff > 0 and stat.traceback[0].filename == link_module.__file__]
    assert held == []
    assert inside >= 1, "the measure held no read"
    assert later == sorted(set(later)) and read <= newest, (read, newest, later[-5:])
    assert bytes(buffer) == report(newest), "the last read is the page's newest"


def test_after_a_pause_the_rig_reads_the_newest_report_and_no_send_is_refused(zmq_cleanup):
    """**The whole-build review's M1**: while the rig reads nothing -- between runs, paused -- the
    page's reports go on. Both ends keep only the newest waiting (`CONFLATE`), so not one send to
    the connected rig is refused (the page is never told *not delivered* for it), and the first
    report the rig reads after the pause is from the end of what was sent, never the oldest of a
    queue: before it the rig's queue held the first 64 and replayed them, and every send past both
    queues was refused. Read in order, each once, the last read the page's newest, once the page
    goes on reporting as it does (`_caught_up`: a conflating socket can hold the newest back until
    the next is sent)."""
    link = _gazed_link(zmq_cleanup)
    gaze = zmq_cleanup(ZmqGaze(link.gaze_endpoint))
    buffer = bytearray(pointer.MESSAGE.size)

    def numbered(seq: int) -> bytes:
        return pointer.pack(seq, float(seq), 0.0, over=True, b=False, button=False, held=0,
                            presses=(0,) * pointer.KEYS)

    assert _sent(gaze, numbered(1)) and _gazed(link, buffer) == pointer.MESSAGE.size, "connected"
    refused = [seq for seq in range(2, 2002) if not gaze.send(numbered(seq))]
    assert refused == []
    time.sleep(0.5)  # the pause: the rig reads nothing
    seen, newest = _caught_up(link, gaze, buffer, numbered, 2001)
    assert seen and seen[0] > 1000 and seen == sorted(set(seen)), (seen[:5], newest)
    assert link.gaze_into(buffer) == -1, "nothing older waits behind it"


def test_gaze_into_answers_minus_one_with_none_waiting(zmq_cleanup):
    """With nothing waiting, `-1` every time, the buffer untouched; and the links with no gaze
    socket answer the same: `Absent`, and `Simulated` with its reports spent, which hands each a
    test sent over once, cut to the buffer, its size whole."""
    link = _gazed_link(zmq_cleanup)
    buffer = bytearray(pointer.MESSAGE.size)

    assert [link.gaze_into(buffer) for _ in range(1000)] == [-1] * 1000
    assert buffer == bytearray(pointer.MESSAGE.size), "nothing was written"
    assert (Absent().gaze_endpoint, Absent().gaze_into(buffer)) == (None, -1)

    simulated = Simulated()
    assert simulated.gaze_endpoint == "simulated" and simulated.gaze_into(buffer) == -1
    simulated.gazes.extend([_REPORT, b"z" * 50])
    assert simulated.gaze_into(buffer) == pointer.MESSAGE.size and bytes(buffer) == _REPORT
    assert simulated.gaze_into(buffer) == 50 and bytes(buffer) == b"z" * pointer.MESSAGE.size
    assert simulated.gaze_into(buffer) == -1 and simulated.gazes == []
    assert Simulated(gaze_endpoint=None).gaze_endpoint is None


def test_a_gaze_report_with_no_rig_is_not_sent_and_never_waits(zmq_cleanup):
    """§4.5: `wlx serve` pushes each report with ZeroMQ's non-blocking send. With no rig on the
    gaze endpoint, `IMMEDIATE` queues nothing and `send` answers `False` at once; like the rig's, it
    keeps only the newest report waiting (`CONFLATE`; the whole-build review's M1)."""
    import zmq

    (endpoint,) = free_endpoints(1)
    gaze = zmq_cleanup(ZmqGaze(endpoint))

    started = time.monotonic()
    assert [gaze.send(_REPORT) for _ in range(3)] == [False] * 3
    assert time.monotonic() - started < 1.0
    assert gaze._push.getsockopt(zmq.CONFLATE) == 1
    assert gaze._push.getsockopt(zmq.IMMEDIATE) == 1
    assert gaze.endpoint == endpoint


def test_close_releases_the_gaze_sockets_and_an_unclosed_one_is_released_by_the_collector(
    zmq_cleanup,
):
    """Ruling 18, for the fourth socket and its sender: each appended to the list the finalizer
    holds the moment it exists, so `close` releases it and collecting an unclosed one does not
    hang on it."""
    link = _gazed_link(zmq_cleanup)
    with ZmqGaze(link.gaze_endpoint) as gaze:
        assert not gaze._push.closed
    assert gaze._push.closed and gaze._ctx.closed
    link.close()
    assert link._gaze.closed and link._ctx.closed

    with _collector_paused():
        unclosed = ZmqLink("tcp://127.0.0.1:0", "tcp://127.0.0.1:0", None, "tcp://127.0.0.1:0")
        unclosed._cycle = unclosed
        ctx, socket = unclosed._ctx, weakref.ref(unclosed._gaze)
        sender = ZmqGaze(unclosed.gaze_endpoint)
        sender._cycle = sender
        sender_ctx, push = sender._ctx, weakref.ref(sender._push)
        del unclosed, sender

        returned = _collected_within(10.0)

    assert returned, "collecting an unclosed link or gaze sender in a reference cycle hung for 10 s"
    assert ctx.closed and sender_ctx.closed
    assert socket() is None and push() is None


# --- The timing switch's command (the console settings build's Task 2) --------------------------

#: One `SetForm` of each shape a card sends, and how many values `_setting` decodes in it.
FORMS = [
    (SetForm(name="fix_hold", shape="non_aging", numbers={"shortest": 0.75, "longest": 1.25},
             by=Box("jake")), 2),
    (SetForm(name="fix_hold", shape="uniform", numbers={"low": 0.2, "high": 0.4}, by=Box("jake")),
     2),
    (SetForm(name="fix_hold", shape="normal",
             numbers={"mean": 0.5, "sd": 0.1, "low": 0.3, "high": 0.7}, by=Box("jake")), 4),
    (SetForm(name="fix_hold", shape="list", numbers={}, by=Box("jake"),
             values=(0.3, 0.5, 0.7)), 3),
    (SetForm(name="fix_hold", shape="weights", numbers={}, by=Box("jake"), values=(0.3, 0.5),
             weights=(3.0, 1.0)), 4),
    (SetForm(name="fix_size", shape="scaled", numbers={"factor": 0.3}, by=Box("jake")), 1),
]


@pytest.mark.parametrize("form, decoded", FORMS)
def test_set_form_round_trips_and_its_numbers_pass_through_setting(monkeypatch, form, decoded):
    """`SetForm` over the wire and back, each shape (the design's §3; the planner's call: a new
    command beside `SetRange`, `KIND` `"form"`), every number, value and weight decoded by
    `_setting`, M8's rule, welfare-listed and called unchanged: counted here, so a decoder that
    skipped it would show. A word among them is refused, and so are more than `LISTED_LIMIT`
    values, and a shape that is none of the six."""
    import wl_xcon.link as link

    calls = []
    real = link._setting

    def counted(value, name, by):
        calls.append(value)
        return real(value, name, by)

    monkeypatch.setattr(link, "_setting", counted)
    assert SetForm.KIND == "form"
    assert _decode_command(_encode_command(form)) == form
    assert len(calls) == decoded


def test_a_form_with_a_word_too_many_values_or_no_shape_is_refused_where_it_is_decoded():
    from wl_xcon.link import LISTED_LIMIT

    assert LISTED_LIMIT == 64
    cases = [
        (dict(shape="uniform", numbers={"low": "short", "high": 0.4}),
         "'fix_hold' was sent the word 'short' as its 'low': a drawn form's numbers are finite "
         "numbers, never a word"),
        (dict(shape="list", values=[0.3, "long"]),
         "'fix_hold' was sent the word 'long' among its values"),
        (dict(shape="weights", values=[0.3, 0.5], weights=[1.0, "heavy"]),
         "'fix_hold' was sent the word 'heavy' among its weights"),
        (dict(shape="list", values=[0.5] * (LISTED_LIMIT + 1)),
         f"a 'form' command's values are at most {LISTED_LIMIT} numbers"),
        (dict(shape="list", values=0.5), f"a 'form' command's values are at most {LISTED_LIMIT}"),
        (dict(shape="spiky", numbers={"low": 0.2}), "a 'form' command's shape is one of "
         "non_aging, uniform, normal, list, weights, scaled"),
        (dict(numbers={"low": 0.2}), "a 'form' command's shape is one of"),
        (dict(shape="uniform", numbers={"low": float("nan"), "high": 0.4}),
         "which is not a real number"),
    ]
    for fields, said in cases:
        with pytest.raises(CommandRefused) as refused:
            _decode_command(_packed(kind="form", name="fix_hold", by=JAKE, **fields))
        assert said in refused.value.why, (fields, refused.value.why)


def test_a_card_carries_its_switch_and_the_shape_in_force_over_the_wire():
    """Schema 22: each `ParamRow` says whether its card offers the drawn side (`switch`) and the
    shape in force, a person's or the open block's draw, by whom; both cross the wire whole, and a
    reader of 21 refuses 22 by name."""
    shape = {"shape": "non_aging", "numbers": {"shortest": 0.75, "longest": 1.25}, "values": [],
             "weights": [], "by": "person"}
    rows = (ParamRow.of("fix_hold", "s", 0.05, 2.0, 0.3, False, (), "form", (), None, None,
                        "drawn", shape),
            ParamRow.of("fix_window", "deg", 0.5, 5.0, 2.0, False))
    sent = _telemetry(params=rows)

    restored = decode(encode(sent))

    assert restored.params == rows
    assert (restored.params[0].switch, restored.params[0].shape) == ("drawn", shape)
    assert (restored.params[1].switch, restored.params[1].shape) == (None, None)
    assert SCHEMA == 34
    with pytest.raises(SchemaMismatch, match="carried schema 21 and this console reads schema 34"):
        decode(encode(replace(sent, schema=21)))


def test_a_card_carries_its_profile_over_the_wire():
    """Schema 22: a drawn card's profile crosses the wire whole, a fixed card's is none."""
    from wl_xcon import variation
    from wl_xcon.task import NonAging

    wait = NonAging.between(0.75, 1.25)
    shape = {**variation.shaped(wait), "by": "person"}
    profile = variation.profile(wait).as_dict()
    rows = (ParamRow.of("fix_hold", "s", 0.05, 2.0, 0.3, False, (), "form", (), None, None,
                        "drawn", shape, profile),
            ParamRow.of("fix_window", "deg", 0.5, 5.0, 2.0, False))

    restored = decode(encode(_telemetry(params=rows)))

    assert restored.params == rows
    assert restored.params[0].profile == profile and len(profile["density"]) == 20
    assert restored.params[1].profile is None


def test_a_card_carries_each_limits_reason_over_the_wire():
    """Schema 22 (the console settings plan's Task 4): a card's `why`, each limit's one-line reason
    or `None`, crosses the wire whole; a card whose setting declares no bound carries none."""
    why = {"low": "below 0 cannot be", "high": "a fraction is at most 1"}
    rows = (ParamRow.of("catch_share", "fraction", 0.0, 1.0, 0.1, False, why=why),
            ParamRow.of("free", "deg", None, None, 2.0, False))

    restored = decode(encode(_telemetry(params=rows)))

    assert restored.params == rows
    assert (restored.params[0].why, restored.params[1].why) == (why, None)


#: A color card as the rig makes it (`ParamRow.color`; the console settings design's §6).
COLOR_CARD = {
    "sets": {"isohue": {"apex": [0.31272, 0.329], "luminance_cd_m2": 15.0, "design": None,
                        "hues": {"green": {"xy": [0.31324, 0.50711], "srgb": "#4a9a3e"},
                                 "red": {"xy": [0.45955, 0.32918], "srgb": None}}}},
    "set": "isohue", "hue": "green", "approximate": True,
    "saturation": {"setting": "distractor_saturation", "value": 0.25, "cd_m2": 7.5},
    "luminance": {"setting": "distractor_fraction", "value": 0.5, "cd_m2": 7.5,
                  "set_wide": False},
}


def test_set_color_round_trips_and_a_malformed_one_is_refused_where_it_is_decoded():
    """`SetColor` over the wire and back (the design's §6: a pick names a set and a hue), `KIND`
    `"color"`, and from a page's body (`serve.parse_command`); a set, a hue or a name that is no
    text of 1 to `TEXT_LIMIT` characters is refused, naming the field."""
    from wl_xcon.link import CommandRefused, SetColor, TEXT_LIMIT
    from wl_xcon.serve import parse_command

    pick = SetColor(name="distractor_appearance", colorset="isohue", color="red", by=Box("jake"))
    assert SetColor.KIND == "color"
    assert _decode_command(_encode_command(pick)) == pick
    body = {"kind": "color", "name": "distractor_appearance", "colorset": "isohue",
            "color": "red"}
    parsed = parse_command({**body, "by": "jake"})
    assert (type(parsed), parsed.name, parsed.colorset, parsed.color) == (
        SetColor, "distractor_appearance", "isohue", "red")
    for field, bad in (("colorset", 3), ("color", ""), ("color", "r" * (TEXT_LIMIT + 1)),
                       ("name", None)):
        with pytest.raises(CommandRefused, match=f"a 'color' command's {field} is text"):
            _command_from({**body, "by": {"kind": "box", "name": "jake"}, field: bad})


def test_a_color_card_and_a_look_in_words_cross_the_wire():
    """Schema 22, XC-420 closed: a color card crosses the wire whole, and a value that is a look
    crosses as its words with `value` null -- a staged one too, its `was` and `now` the words."""
    from wl_xcon.photometry import ColorSet, ColorSetLight
    from wl_xcon.review import appearance_words
    from wl_xcon.task import Disc, P

    isohue = ColorSet.load("tests/fixtures/isohue.json")
    green, red = (Disc(size=1.0, color=ColorSetLight(isohue, hue, saturation=P("pale")))
                  for hue in ("green", "red"))
    row = ParamRow.of("distractor_appearance", "appearance", None, None, green, False,
                      (green, red), "run", color=COLOR_CARD)
    assert (row.value, row.words, row.color) == (
        None, "Disc: color isohue green at saturation pale", COLOR_CARD)
    staged = Staged(name="distractor_appearance", was=appearance_words(green),
                    now=appearance_words(red), by=Box("jake"), bounded=False)
    sent = _telemetry(params=(row, ParamRow.of("fix_window", "deg", 0.5, 5.0, 2.0, False)),
                      staged=(staged,))

    restored = decode(encode(sent))

    assert restored == sent
    assert restored.params[0].color == COLOR_CARD and restored.params[1].color is None
    assert restored.params[1].words is None
    assert restored.staged[0].now == "Disc: color isohue red at saturation pale"


# --- Schema 23: what a box needs, and verdicts keyed to the page's command id -----------------


def test_a_row_carries_what_a_box_needs_over_the_wire():
    """Schema 23 (the console interface design's "What the rig must send that it does not"): each
    row's `whole`, `step`, `choices`, `start`, `label`, `help`, `group`, `percent`, `members`,
    `applied` and `warned`, a staged row's `cid` and `warnings` and a refusal's `cid` and `value`,
    cross the wire whole. A row's choices are words only, at most `CHOICES_LIMIT`, else none; its
    start a number or a word, else none. Each field malformed is a malformed frame, never read; and
    a reader of 22 refuses 23 by name."""
    from wl_xcon.link import CHOICES_LIMIT, Applied, PoolMember

    member = PoolMember(bit=2, odd="blue", among="red", odd_hex="#2476c8", among_hex="#bf5c5c",
                        on=True)
    rows = (
        ParamRow.of("set_size", "objects", 1, 12, 6, False, section="Other", whole=True, step=1,
                    start=4, label="Set size", help="How many discs the ring shows.",
                    group="Ring", applied=Applied(trial=3, by="jake (box, unverified)"),
                    warned=("crowded-array: too close",)),
        ParamRow.of("move_up_bar", "fraction", 0.0, 1.0, 0.8, False, step=0.05, percent=True,
                    start=0.8),
        ParamRow.of("pairings", "pairings", 1, 4095, 66, False, members=(member,)),
        ParamRow.of("side", "", None, None, "left", False, ("left", "right"), start="left"),
        ParamRow.of("many", "", None, None, "c0", False,
                    tuple(f"c{n}" for n in range(CHOICES_LIMIT + 1))),
        ParamRow.of("look", "appearance", None, None, None, False, (Polar(1.0, 0.0), 3.0),
                    start=Polar(1.0, 0.0)),
    )
    assert (rows[3].choices, rows[3].start) == (("left", "right"), "left")
    assert rows[4].choices == () and rows[5].choices == () and rows[5].start is None
    assert (rows[0].whole, rows[0].step, rows[0].group, rows[0].applied.trial) == (
        True, 1, "Ring", 3)
    staged = Staged(name="set_size", was=4.0, now=6.0, by=Box("jake"), bounded=False, cid="b-7",
                    warnings=("crowded-array: too close",))
    refused = Refused(name="set_size", by=Box("jake"), why="a whole number", cid="b-8",
                      value=4.5)
    sent = _telemetry(params=rows, staged=(staged,), refusals=(refused,))

    restored = decode(encode(sent))

    assert restored == sent
    assert restored.params[2].members == (member,) and type(restored.params[2].members[0]) is (
        PoolMember)
    assert type(restored.params[0].applied) is Applied
    assert (restored.staged[0].cid, restored.staged[0].warnings) == (
        "b-7", ("crowded-array: too close",))
    assert (restored.refusals[0].cid, restored.refusals[0].value) == ("b-8", 4.5)
    plain = decode(encode(_telemetry()))
    assert all((p.whole, p.choices, p.group, p.members, p.applied, p.warned) ==
               (False, (), None, None, None, ()) for p in plain.params)

    def params(change):
        return lambda data: change(data["params"][0])

    bad = [
        (params(lambda p: p.update(whole=1)), "a flag is true or false, not 1"),
        (params(lambda p: p.update(step=0)), "a step is a number above 0"),
        (params(lambda p: p.update(step="1")), "a drawing's number is a finite one"),
        (params(lambda p: p.update(choices=[1, 2])), "a list of words"),
        (params(lambda p: p.update(start=[4])), "a value is a finite number or a word"),
        (params(lambda p: p.update(label=None)), "a name or a reason is a string"),
        (params(lambda p: p.update(group=3)), "a name or a reason is a string"),
        (params(lambda p: p.update(applied={"trial": -1, "by": "jake"})),
         "a count is a whole number from 0"),
        (params(lambda p: p.update(warned="crowded")), "a list of words"),
        (lambda data: data["params"][2]["members"][0].update(odd_hex="blue"),
         "a swatch is #rrggbb or empty"),
        (lambda data: data["params"][2]["members"][0].update(bit=0),
         "a pairing's bit is a whole number from 1"),
        (lambda data: data["staged"][0].update(cid="x" * 65), "a command id is printable text"),
        (lambda data: data["staged"][0].update(warnings=[3]), "a list of words"),
        (lambda data: data["refusals"][0].update(cid=""), "a command id is printable text"),
        (lambda data: data["refusals"][0].update(value={"x": 1}), "a value is a finite number"),
        (params(lambda p: p.pop("whole")), "KeyError: 'whole'"),
    ]
    for change, said in bad:
        with pytest.raises(FrameError, match=said):
            decode(_repacked(sent, change))

    assert SCHEMA == 34
    with pytest.raises(SchemaMismatch, match="carried schema 22 and this console reads schema 34"):
        decode(encode(replace(sent, schema=22)))


def test_a_frame_lists_the_tasks_groups(tmp_path):
    """Schema 23 (the console interface rework's Task 7; the design's goal 8, the PI: "One box
    after Timing"): a frame names each group the task declares -- its title, its settings in the
    order it declares them, its sentence, and the section its settings share, where its box sits
    -- read off the session between runs as in one (the task's declaration), and crossing the wire
    whole; a task with none lists none; each field malformed is a malformed frame, never read."""
    import _sessions
    from wl_xcon.dio import Simulated as Card
    from wl_xcon.link import GroupRow
    from wl_xcon.taskd import Session, SessionSpec

    spec = SessionSpec(
        task=str(_sessions.grouped_task(tmp_path)), allocation="tasks/allocation.py",
        root=tmp_path, session_id="2027-01-14_01", subject="A", trials=1, frame_period=1 / 240,
        seed=1, values={}, bounds=_sessions.bounds(), already_delivered_today=0.0,
        deployment=Deployment.RIG_FIXED, geometry=DIRECT, session_kind="training",
        calibration=SRGB)
    session = Session(spec, card=Card(), pump=Pump())
    holds = GroupRow("Holds", ("fix_hold", "target_hold"),
                     "Hold {fix_hold} on the cross, then {target_hold} on the target", "Timing")
    assert session.groups == ((holds.name, holds.settings, holds.sentence, holds.section),)
    rows = {row[0]: ParamRow.of(*row) for row in session.parameters}
    assert (rows["fix_hold"].group, rows["target_hold"].group, rows["hit_bar"].group) == (
        "Holds", "Holds", None)
    assert (rows["hit_bar"].percent, rows["hit_bar"].label) == (True, "Bar to pass")
    stand_in = _session_with(delivered_ml=1.0, already_today=None)
    stand_in.groups = session.groups
    framed = Telemetry.of(stand_in, Tally(), _scheduler(), index=0)
    assert framed.groups == (holds,)

    restored = decode(encode(framed))

    assert restored == framed and type(restored.groups[0]) is GroupRow
    assert restored.groups[0].settings == ("fix_hold", "target_hold")
    assert _telemetry().groups == () and decode(encode(_telemetry())).groups == ()
    plain = replace(framed, groups=(replace(holds, sentence=None),))
    assert decode(encode(plain)).groups[0].sentence is None

    def group(change):
        return lambda data: change(data["groups"][0])

    bad = [
        (lambda data: data.update(groups={}), "a frame's groups are a list"),
        (group(lambda g: g.pop("section")), "a group is its name, settings, sentence and section"),
        (group(lambda g: g.update(extra=1)), "a group is its name, settings, sentence and section"),
        (group(lambda g: g.update(settings=[])), "a group's settings are one or more names"),
        (group(lambda g: g.update(settings=["fix_hold", 3])), "a group's settings are one or more"),
        (group(lambda g: g.update(settings="fix_hold")), "a group's settings are one or more"),
        (group(lambda g: g.update(sentence=7)), "a name or a reason is a string"),
        (group(lambda g: g.update(name="")), "a group's name is a word"),
        (group(lambda g: g.update(section=None)), "a name or a reason is a string"),
        (lambda data: data.pop("groups"), "KeyError: 'groups'"),
    ]
    for change, said in bad:
        with pytest.raises(FrameError, match=said):
            decode(_repacked(framed, change))


def test_a_frame_lists_the_acts_withdrawn_by_command_id():
    """Schema 23 (the console interface rework's whole-build review, I1: "say 'withdrawn' only on
    the rig's word"): a frame carries the command id of each act a withdrawal took back, read off
    the session (`Session.withdrawals`), crossing the wire whole; none by default; a list that is
    not one of command ids is a malformed frame, never read."""
    stand_in = _session_with(delivered_ml=1.0, already_today=None)
    stand_in.withdrawals = ("pg-1", "pg-7")
    framed = Telemetry.of(stand_in, Tally(), _scheduler(), index=0)
    assert framed.withdrawals == ("pg-1", "pg-7")
    assert decode(encode(framed)) == framed
    assert _telemetry().withdrawals == () and decode(encode(_telemetry())).withdrawals == ()
    bad = [
        (lambda data: data.update(withdrawals="pg-1"), "a list of command ids"),
        (lambda data: data.update(withdrawals=[None]), "a list of command ids"),
        (lambda data: data.update(withdrawals=["x" * 65]), "a list of command ids"),
        (lambda data: data.pop("withdrawals"), "KeyError: 'withdrawals'"),
    ]
    for change, said in bad:
        with pytest.raises(FrameError, match=said):
            decode(_repacked(framed, change))


def test_a_box_command_carries_its_cid_beside_it_never_inside_its_value():
    """Schema 23 (the console interface design's goal 4): a box's command -- a value, a hand-back,
    a range, a draw, a color's pick -- carries the page's command id beside its fields, over the
    wire and from a page's body (`serve.parse_command`), absent for none; one that is no printable
    text of 1 to 64 characters is refused naming the field, before any session sees it, and a
    command of another kind takes none."""
    from wl_xcon.link import CID_LIMIT, HandBack, SetColor, SetRange
    from wl_xcon.serve import BadCommand, parse_command

    jake = Box("jake")
    commands = (
        SetParameter(name="set_size", value=6.0, by=jake, cid="box-1"),
        HandBack(name="set_size", by=jake, cid="box-2"),
        SetRange(name="fix_hold", numbers={"low": 0.2}, by=jake, cid="box-3"),
        SetForm(name="fix_hold", shape="uniform", numbers={"low": 0.2, "high": 0.4}, by=jake,
                cid="box-4"),
        SetColor(name="odd_color", colorset="isohue", color="red", by=jake, cid="box-5"),
    )
    for command in commands:
        assert _decode_command(_encode_command(command)) == command
        assert _decode_command(_encode_command(replace(command, cid=None))).cid is None
    assert parse_command({"kind": "set", "name": "set_size", "value": 6, "by": "jake",
                          "cid": "box-1"}) == commands[0]
    assert parse_command({"kind": "hand_back", "name": "set_size", "by": "jake",
                          "cid": "box-2"}) == commands[1]
    assert parse_command({"kind": "set", "name": "set_size", "value": 6, "by": "jake"}).cid is None
    for cid in ("", "x" * (CID_LIMIT + 1), "two\nlines", 7):
        with pytest.raises(CommandRefused, match="a 'set' command's cid is printable text of 1"):
            _decode_command(_packed(kind="set", name="set_size", value=6.0, by=JAKE, cid=cid))
        with pytest.raises(BadCommand, match="a 'range' command's cid is printable text of 1"):
            parse_command({"kind": "range", "name": "fix_hold", "numbers": {"low": 0.2},
                           "by": "jake", "cid": cid})
    with pytest.raises(BadCommand, match="a stop command takes no cid"):
        parse_command({"kind": "stop", "by": "jake", "cid": "box-9"})


def test_apply_many_and_withdraw_round_trip_and_call_setting(monkeypatch):
    """The console interface plan's Task 4: an apply of several -- a value, a range, a draw and a
    color's pick -- and a withdrawal cross the wire and a page's body (`serve.parse_command`) as
    made, under their required command id, **each decoded change through `link._setting`**, M8's
    rule, welfare-listed and called unchanged: counted here, every value and number once. Each
    change takes the command's `by` and no `by` or `cid` of its own; 1 to `APPLY_LIMIT` of them, of
    the four kinds; and an act with no id is refused, before any session sees it."""
    import re

    import wl_xcon.link as link
    from wl_xcon.link import APPLY_LIMIT, ApplyMany, SetColor, SetRange, Withdraw
    from wl_xcon.serve import BadCommand, parse_command

    calls = []
    real = link._setting

    def counted(value, name, by):
        calls.append((name, value))
        return real(value, name, by)

    monkeypatch.setattr(link, "_setting", counted)
    jake = Box("jake")
    applied = ApplyMany(changes=(
        SetParameter(name="fix_hold", value=0.35, by=jake),
        SetRange(name="fix_acquisition", numbers={"low": 3.0, "high": 5.0}, by=jake),
        SetForm(name="response_deadline", shape="list", numbers={}, by=jake, values=(0.6, 0.8)),
        SetColor(name="odd_color", colorset="isohue", color="red", by=jake),
    ), cid="all-1", by=jake)
    withdraw = Withdraw(cid="all-1", by=jake)
    assert (ApplyMany.KIND, Withdraw.KIND, APPLY_LIMIT) == ("apply_many", "withdraw", 64)

    assert _decode_command(_encode_command(applied)) == applied
    assert sorted(calls) == sorted([("fix_hold", 0.35), ("fix_acquisition", 3.0),
                                    ("fix_acquisition", 5.0), ("response_deadline", 0.6),
                                    ("response_deadline", 0.8)])
    assert _decode_command(_encode_command(withdraw)) == withdraw
    calls.clear()
    body = {"kind": "apply_many", "by": "jake", "cid": "all-1", "changes": [
        {"kind": "set", "name": "fix_hold", "value": 0.35},
        {"kind": "range", "name": "fix_acquisition", "numbers": {"low": 3.0, "high": 5.0}},
        {"kind": "form", "name": "response_deadline", "shape": "list", "values": [0.6, 0.8]},
        {"kind": "color", "name": "odd_color", "colorset": "isohue", "color": "red"}]}
    assert parse_command(body) == applied
    assert len(calls) == 5
    assert parse_command({"kind": "withdraw", "by": "jake", "cid": "all-1"}) == withdraw

    refused = [
        ({"changes": []}, "changes are 1 to 64 in a list"),
        ({"changes": [{"kind": "set", "name": "fix_hold", "value": 0.3}] * (APPLY_LIMIT + 1)},
         "changes are 1 to 64 in a list"),
        ({"changes": [{"kind": "hand_back", "name": "fix_hold"}]}, "'hand_back' is none of them"),
        ({"changes": [{"kind": "set", "name": "fix_hold", "value": 0.3, "cid": "x"}]},
         "takes no cid of its own"),
        ({"changes": [{"kind": "set", "name": "fix_hold", "value": True}]},
         "'fix_hold' was sent True"),
        ({"changes": [{"kind": "set", "name": "fix_hold", "value": 0.3}], "cid": None},
         "names its act by a cid"),
    ]
    for over, said in refused:
        fields = {"kind": "apply_many", "by": JAKE, "cid": "all-1", **over}
        with pytest.raises(CommandRefused, match=re.escape(said)):
            _decode_command(_packed(**fields))
    with pytest.raises(CommandRefused, match="a 'withdraw' command names its act by a cid"):
        _decode_command(_packed(kind="withdraw", by=JAKE))
    with pytest.raises(BadCommand, match="a set change in an apply_many takes no by"):
        parse_command({**body, "changes": [{"kind": "set", "name": "fix_hold", "value": 0.3,
                                            "by": "kim"}]})
    with pytest.raises(BadCommand, match="a withdraw command takes no name"):
        parse_command({"kind": "withdraw", "by": "jake", "cid": "all-1", "name": "fix_hold"})


def _xtasks_or_skip():
    """The wl-xtasks checkout holding the pop-out search, as `tests/test_popout_search.py` looks
    for it; skipped where there is none, failed under `WLX_REQUIRE_XTASKS=1`."""
    import os
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    found = next((c for c in (root / "wl-xtasks", root.parent / "wl-xtasks")
                  if (c / "tasks" / "popout_search.py").is_file()), None)
    if found is None:
        if os.environ.get("WLX_REQUIRE_XTASKS") == "1":  # pragma: no cover - CI's
            raise AssertionError("WLX_REQUIRE_XTASKS=1 but no wl-xtasks checkout holding "
                                 "tasks/popout_search.py was found")
        pytest.skip("no wl-xtasks checkout holding tasks/popout_search.py")
    return found / "tasks" / "popout_search.py"


def test_the_pool_row_lists_its_pairs_as_data(tmp_path):
    """Schema 23 (the console interface design's goal 7, the PI: "4 × 4 grid, add or remove"): the
    pop-out's pool's setting's row, as the session makes it, lists its twelve pairings as data in
    the pool's order -- bits 1 to 2048, each odd one's and distractors' color by name with its
    `#rrggbb` swatch -- each `on` as the value 66 holds it (blue among red and red among blue,
    the run's first pairings), and crosses the wire whole; every other row lists none."""
    import re
    from pathlib import Path

    from wl_xcon.dio import Simulated as Card
    from wl_xcon.taskd import Session, SessionSpec

    import _sessions

    task = _xtasks_or_skip()
    spec = SessionSpec(
        task=str(task), allocation="tasks/allocation.py", root=tmp_path,
        session_id="2027-01-14_01", subject="A", trials=1, frame_period=1 / 240, seed=1,
        values={"pairings": 66}, bounds=_sessions.bounds(), already_delivered_today=0.0,
        deployment=Deployment.RIG_FIXED, geometry=DIRECT, session_kind="training",
        calibration=SRGB, plan="training")
    session = Session(spec, card=Card(), pump=Pump())
    rows = {row[0]: ParamRow.of(*row) for row in session.parameters}

    members = rows["pairings"].members
    colors = ("blue", "purple", "red", "green")
    assert [m.bit for m in members] == [2 ** n for n in range(12)]
    assert [(m.odd, m.among) for m in members] == [
        (odd, among) for odd in colors for among in colors if among != odd]
    assert all(re.fullmatch(r"#[0-9a-f]{6}", m.odd_hex) and re.fullmatch(r"#[0-9a-f]{6}",
               m.among_hex) for m in members)
    assert len({m.odd_hex for m in members}) == 4
    assert {m.odd: m.odd_hex for m in members} == {m.among: m.among_hex for m in members}
    assert [(m.odd, m.among) for m in members if m.on] == [("blue", "red"), ("red", "blue")]
    assert sum(m.bit for m in members if m.on) == 66
    assert all(row.members is None for name, row in rows.items() if name != "pairings")

    restored = decode(encode(_telemetry(params=(rows["pairings"],))))
    assert restored.params[0].members == members


# ---------------------------------------------------------------------------
# The setting drawings build's Task 3 (its design's §5.5; its plan's Calls 1, 3 and 4): a `Judge`
# on the command socket, never a command, and the rig's answers on every frame (`Telemetry.judged`)
# ---------------------------------------------------------------------------

_ASKER = "0123456789abcdef"


def _a_judge(**over) -> dict:
    """A judge's wire map, as a page's draft makes it: no `by`, no `cid`."""
    return {"kind": "judge", "asker": _ASKER, "seq": 7,
            "changes": [{"kind": "set", "name": "fix_hold", "value": 0.35}], **over}


def test_a_judge_crosses_the_wire_with_no_by():
    """A draft of a value and a range crosses the wire as made, as `judge`, its fields exactly the
    asker, its count and its changes -- no `by` and no `cid`, on it or on any change -- each change
    decoded as the draft's (`link.DRAFT`), never anyone's act."""
    import msgpack

    from wl_xcon.link import DRAFT, Judge, SetRange

    judge = Judge(asker=_ASKER, seq=2 ** 53, changes=(
        SetParameter(name="fix_hold", value=0.35, by=DRAFT),
        SetRange(name="fix_acquisition", numbers={"low": 3.0, "high": 5.0}, by=DRAFT),
    ))
    packed = _encode_command(judge)
    fields = msgpack.unpackb(packed, raw=False)

    assert Judge.KIND == "judge"
    assert set(fields) == {"kind", "asker", "seq", "changes"}
    assert fields["kind"] == "judge"
    assert all("by" not in change and "cid" not in change for change in fields["changes"])
    assert _decode_command(packed) == judge
    assert _command_from(_a_judge(seq=0)) == Judge(
        asker=_ASKER, seq=0, changes=(SetParameter(name="fix_hold", value=0.35, by=DRAFT),))


def test_a_judge_with_a_by_or_cid_is_refused():
    """A judge is no one's act: one that says who sent it, or names a command id, is refused before
    any session sees it, filed under `judge` and by nobody; and so is a change in it naming either."""
    import re

    for over, said in (({"by": JAKE}, "takes no by"), ({"cid": "box-1"}, "takes no cid"),
                       ({"by": JAKE, "cid": "box-1"}, "takes no by or cid")):
        with pytest.raises(CommandRefused, match=re.escape(said)) as refused:
            _decode_command(_packed(**_a_judge(**over)))
        assert (refused.value.name, refused.value.by) == ("judge", None)
    with pytest.raises(CommandRefused, match="takes no cid of its own") as refused:
        _decode_command(_packed(**_a_judge(changes=[
            {"kind": "set", "name": "fix_hold", "value": 0.35, "cid": "x"}])))
    assert (refused.value.name, refused.value.by) == ("judge", None)


def test_a_judges_values_pass_setting_unchanged(monkeypatch):
    """Every value and number a judge carries is decoded by `link._setting`, M8's rule,
    welfare-listed and called unchanged: counted here, each once; and a NaN is refused in
    `_setting`'s own sentence, as a real `set` of it is."""
    import wl_xcon.link as link
    from wl_xcon.link import DRAFT

    calls = []
    real = link._setting

    def counted(value, name, by):
        calls.append((name, value, by))
        return real(value, name, by)

    monkeypatch.setattr(link, "_setting", counted)
    _decode_command(_packed(**_a_judge(changes=[
        {"kind": "set", "name": "fix_hold", "value": 0.35},
        {"kind": "range", "name": "fix_acquisition", "numbers": {"low": 3.0, "high": 5.0}}])))
    assert sorted(calls, key=repr) == sorted([("fix_hold", 0.35, DRAFT),
                                              ("fix_acquisition", 3.0, DRAFT),
                                              ("fix_acquisition", 5.0, DRAFT)], key=repr)
    monkeypatch.undo()

    with pytest.raises(CommandRefused) as as_set:
        _decode_command(_packed(kind="set", name="fix_hold", value=float("nan"), by=JAKE))
    with pytest.raises(CommandRefused) as as_judged:
        _decode_command(_packed(**_a_judge(changes=[
            {"kind": "set", "name": "fix_hold", "value": float("nan")}])))
    assert as_judged.value.why == as_set.value.why
    assert as_judged.value.name == "fix_hold"


def test_a_bad_asker_or_seq_is_refused():
    """The asker is sixteen lowercase hex digits (`link.ASKER`) and the draft's count a whole
    number from 0 to 2**53, the most a page's numbers count exactly; anything else is refused,
    filed under `judge` and by nobody, and the ends are taken. A judge's changes are 1 to
    `APPLY_LIMIT`, as an apply's are."""
    from wl_xcon.link import APPLY_LIMIT

    for asker in ("0123456789ABCDEF", "0123456789abcde", "0123456789abcdef0", "", None, 7,
                  "0123456789abcdeg", " 0123456789abcde"):
        with pytest.raises(CommandRefused, match="sixteen lowercase hex digits") as refused:
            _decode_command(_packed(**_a_judge(asker=asker)))
        assert (refused.value.name, refused.value.by) == ("judge", None)
    for seq in (-1, 2 ** 53 + 1, True, 1.0, "1", None):
        with pytest.raises(CommandRefused, match="a whole number from 0 to 9007199254740992") \
                as refused:
            _decode_command(_packed(**_a_judge(seq=seq)))
        assert (refused.value.name, refused.value.by) == ("judge", None)
    for seq in (0, 2 ** 53):
        assert _decode_command(_packed(**_a_judge(seq=seq))).seq == seq
    for changes in ([], [{"kind": "set", "name": "fix_hold", "value": 0.3}] * (APPLY_LIMIT + 1),
                    None):
        with pytest.raises(CommandRefused, match="changes are 1 to 64 in a list") as refused:
            _decode_command(_packed(**_a_judge(changes=changes)))
        assert (refused.value.name, refused.value.by) == ("judge", None)
    with pytest.raises(CommandRefused, match="'hand_back' is none of them"):
        _decode_command(_packed(**_a_judge(changes=[{"kind": "hand_back", "name": "fix_hold"}])))


def test_judged_round_trips_in_telemetry():
    """Each asker's latest answer rides the frame (`Telemetry.judged`), every state and a refusal
    among them, and crosses the wire as made; none by default; and a malformed one -- a state not
    in `JUDGED_STATES`, a field missing or added, a finding not a word -- is a malformed frame."""
    from wl_xcon.link import JUDGED_STATES, Judged

    answers = (
        Judged(asker=_ASKER, seq=3, at_trial=12, state="judged",
               new=("crowded-array: the array's objects crowd",), cleared=(), refused=None),
        Judged(asker="fedcba9876543210", seq=0, at_trial=12, state="judged", new=(),
               cleared=("objects-touch: two touch",), refused="'set_size' is 40: past its limit"),
        Judged(asker="00000000000000ff", seq=1, at_trial=0, state="paused-only", new=(),
               cleared=(), refused=None),
        Judged(asker="00000000000000fe", seq=1, at_trial=0, state="no-run", new=(), cleared=(),
               refused=None),
        Judged(asker="00000000000000fd", seq=2, at_trial=7, state="estimate-only", new=(),
               cleared=(), refused=None),
    )
    assert {answer.state for answer in answers} == set(JUDGED_STATES)
    sent = replace(_telemetry(), judged=answers)

    assert _telemetry().judged == ()
    assert decode(encode(_telemetry())).judged == ()
    assert decode(encode(sent)) == sent
    import msgpack

    data = msgpack.unpackb(encode(sent), raw=False)
    good = data["judged"][0]
    for bad in ({**good, "state": "unbuilt"}, {k: v for k, v in good.items() if k != "seq"},
                {**good, "extra": 1}, {**good, "new": [3]}, {**good, "refused": 3},
                {**good, "seq": True}, {**good, "asker": "nope"}):
        with pytest.raises(FrameError):
            decode(msgpack.packb({**data, "judged": [bad]}, use_bin_type=True))
    with pytest.raises(FrameError):
        decode(msgpack.packb({**data, "judged": {"a": 1}}, use_bin_type=True))


# --- the setting drawings' description on every frame (the setting drawings plan's Task 6) -----


def _description() -> dict:
    """A small description of `drawings.describe`'s shape (its top-level keys, a nested list and
    dict, a float, a `None`, a non-ASCII word): what the frame carries, never read here."""
    return {"version": 1, "key": "0123456789abcdef:01234567",
            "drawings": {"fix_hold": ["timeline", "distribution"]},
            "labels": {"fix_hold": "Hold on the dot — °"},
            "screen": {"viewports": [{"eye": "both", "distance_cm": 57.0,
                                      "ahead_cm": [0.0, -1.5]}], "background": "#000000"},
            "plan": None, "estimate": {"codes": ["crowded-array"], "relations": []}}


def test_drawings_round_trip_in_telemetry():
    """Task 5's verdict, *every frame* (its measurement, docs/measurements/dev-machine/
    2026-11-24-drawings-size/): the run's description rides each frame as `Telemetry.drawings`
    and crosses the wire as made, under schema 27 with `judged`; none by default; and a reader of
    27 refuses a frame of 26 -- read since the kiosk's merge (schema 28) as the current schema
    refusing 26."""
    sent = replace(_telemetry(), drawings=_description())

    assert _telemetry().drawings is None
    assert decode(encode(_telemetry())).drawings is None
    assert decode(encode(sent)).drawings == _description()
    assert decode(encode(sent)) == sent
    with pytest.raises(SchemaMismatch, match="carried schema 26 and this console reads schema 34"):
        decode(encode(replace(sent, schema=26)))


def test_a_drawings_field_that_is_no_dict_reads_none():
    """A `drawings` that is no description -- not a mapping, or one without a whole-number
    `version` -- reads as none, never a malformed frame: the drawings are a display's, and a frame's
    welfare numbers must still be shown. A frame without the field at all is malformed, as any
    schema-27 field's absence is."""
    import msgpack

    data = msgpack.unpackb(encode(replace(_telemetry(), drawings=_description())), raw=False)
    for bad in ([1, 2], "drawings", 3, True, {"key": "k"}, {"version": "1"}, {"version": True},
                {"version": 1.0}):
        assert decode(msgpack.packb({**data, "drawings": bad}, use_bin_type=True)).drawings is None
    assert decode(msgpack.packb(data, use_bin_type=True)).drawings == _description()
    with pytest.raises(FrameError):
        decode(msgpack.packb({k: v for k, v in data.items() if k != "drawings"},
                             use_bin_type=True))


def test_a_frame_says_what_the_display_showed_and_refuses_a_malformed_row():
    """Schema 25 (build E's Task 6; the display design's §5.2 item 4): `Telemetry.display`, what the
    display showed as `taskd.Session.display_state` reads it at a boundary, crosses the wire whole
    -- its refresh, format and development flag, the late refreshes of the last trial and of the
    session, the reports lost, the frames never taken, whether it is alive -- and `None` before any
    run; a row missing a
    field or carrying one it has not, a count that is no whole number, or a flag that is no bool is
    a malformed frame, refused by name; and a reader of 24 refuses 25."""
    from wl_xcon.link import DisplayRow

    row = DisplayRow(refresh_mhz=119_999, format="A2B10G10R10_UNORM_PACK32", development=False,
                     late_last_trial=2, late_session=5, unread_last_trial=0, unread_session=1,
                     missed_last_trial=1, missed_session=3, alive=True)
    sent = _telemetry(display=row)

    assert decode(encode(sent)).display == row
    assert _telemetry().display is None and decode(encode(_telemetry())).display is None
    bad = [
        (lambda data: data["display"].pop("alive"), "the display's row carries"),
        (lambda data: data["display"].update(extra=1), "the display's row carries"),
        (lambda data: data["display"].update(late_session=-1), "late_session is a whole number"),
        (lambda data: data["display"].update(late_last_trial=1.5), "late_last_trial is a whole"),
        (lambda data: data["display"].update(missed_session=-1), "missed_session is a whole number"),
        (lambda data: data["display"].pop("missed_last_trial"), "the display's row carries"),
        (lambda data: data["display"].update(refresh_mhz=0), "refresh_mhz is a whole number"),
        (lambda data: data["display"].update(alive=1), "a flag is true or false"),
        (lambda data: data["display"].update(format=None), "format is a word"),
        (lambda data: data.pop("display"), "KeyError: 'display'"),
    ]
    for change, said in bad:
        with pytest.raises(FrameError, match=said):
            decode(_repacked(sent, change))
    assert SCHEMA == 34
    with pytest.raises(SchemaMismatch, match="carried schema 24 and this console reads schema 34"):
        decode(encode(replace(sent, schema=24)))


def test_schema_26_carries_which_sync_box_and_refuses_25_by_name(monkeypatch):
    """Schema 26 (the sync box client, XC-460; its design §6): `Idle.sync_box`, which box the
    rig's sessions take their number from -- `"none"` by default, `"simulated"`, or `HOST:PORT` --
    crosses the wire as sent, by name; a missing or non-text one is a malformed frame, refused by
    name; and a reader of 25 refuses 26 and 26 refuses 25, by name, for all three shapes -- read
    since the setting drawings' merge (schema 27) as a reader of 25 refusing the current schema and
    the current refusing 25."""
    import msgpack

    from wl_xcon import link as wire

    made = Idle.of(wall_at=1.0, stranded=(), question=None, refusals=(), refusals_dropped=0,
                   link=Simulated(), animals=(), offered_tasks=())
    assert made.sync_box == "none" and _idle_24().sync_box == "none"
    for box in ("none", "simulated", "wl-rig-sync0.local:8740"):
        sent = _idle_24(sync_box=box)
        assert decode(encode(sent)) == sent and decode(encode(sent)).sync_box == box
        assert msgpack.unpackb(encode(sent), raw=False)["sync_box"] == box
    assert Idle.of(wall_at=1.0, stranded=(), question=None, refusals=(), refusals_dropped=0,
                   link=Simulated(), animals=(), offered_tasks=(),
                   sync_box="simulated").sync_box == "simulated"
    idle = _idle_24(sync_box="simulated")
    for change, said in [
        (lambda data: data.update(sync_box=None), "a name or a reason is a string"),
        (lambda data: data.update(sync_box=8740), "a name or a reason is a string"),
        (lambda data: data.pop("sync_box"), "KeyError: 'sync_box'"),
    ]:
        with pytest.raises(FrameError, match=said):
            decode(_repacked(idle, change))

    assert SCHEMA == 34
    shapes = (_telemetry(), idle, _drawn())
    for sent in shapes:
        with pytest.raises(SchemaMismatch,
                           match="carried schema 25 and this console reads schema 34"):
            decode(encode(replace(sent, schema=25)))
    monkeypatch.setattr(wire, "SCHEMA", 25)
    for sent in shapes:
        with pytest.raises(SchemaMismatch,
                           match="carried schema 34 and this console reads schema 25"):
            decode(encode(sent))


def test_schema_28_carries_the_kiosk_open_and_refuses_27_by_name(monkeypatch):
    """Schema 28 (the kiosk plan's Task 7; 27 on its branch, 28 at its merge after the setting
    drawings' 27): `Idle.kiosk`, the number of the kiosk session open in the service, or `None` by
    default, crosses the wire as sent; a non-text one or none at all is a malformed frame, refused
    by name; and a reader of 27 refuses 28 and 28 refuses 27, by name, for all three shapes."""
    from wl_xcon import link as wire

    made = Idle.of(wall_at=1.0, stranded=(), question=None, refusals=(), refusals_dropped=0,
                   link=Simulated(), animals=(), offered_tasks=())
    assert made.kiosk is None and _idle_24().kiosk is None
    for kiosk in (None, "2027-01-14_01"):
        sent = _idle_24(kiosk=kiosk)
        assert decode(encode(sent)) == sent and decode(encode(sent)).kiosk == kiosk
    assert Idle.of(wall_at=1.0, stranded=(), question=None, refusals=(), refusals_dropped=0,
                   link=Simulated(), animals=(), offered_tasks=(),
                   kiosk="2027-01-14_01").kiosk == "2027-01-14_01"
    idle = _idle_24(kiosk="2027-01-14_01")
    for change, said in [
        (lambda data: data.update(kiosk=1), "a name or a reason is a string"),
        (lambda data: data.pop("kiosk"), "KeyError: 'kiosk'"),
    ]:
        with pytest.raises(FrameError, match=said):
            decode(_repacked(idle, change))

    assert SCHEMA == 34
    shapes = (_telemetry(), idle, _drawn())
    for sent in shapes:
        with pytest.raises(SchemaMismatch,
                           match="carried schema 27 and this console reads schema 34"):
            decode(encode(replace(sent, schema=27)))
    monkeypatch.setattr(wire, "SCHEMA", 27)
    for sent in shapes:
        with pytest.raises(SchemaMismatch,
                           match="carried schema 34 and this console reads schema 27"):
            decode(encode(sent))


def test_schema_30_carries_the_rigs_systems_and_refuses_29_by_name(monkeypatch):
    """Schema 30 (the session manifest, XC-356): `Idle.systems` and `systems_ticked`, none by default,
    cross the wire as sent; a name that is not text, or none at all, is a malformed frame, refused by
    name; and a reader of 29 refuses 30 and 30 refuses 29, by name, for all three shapes."""
    from wl_xcon import link as wire

    assert (_idle_24().systems, _idle_24().systems_ticked) == ((), ())
    idle = _idle_24(systems=("syncbox", "spikeglx"), systems_ticked=("syncbox",))
    assert decode(encode(idle)) == idle
    assert Idle.of(wall_at=1.0, stranded=(), question=None, refusals=(), refusals_dropped=0,
                   link=Simulated(), animals=(), offered_tasks=(), systems=["syncbox"],
                   systems_ticked=["syncbox"]).systems == ("syncbox",)
    for field in ("systems", "systems_ticked"):
        with pytest.raises(FrameError):
            decode(_repacked(idle, lambda data: data.update({field: [1]})))
        with pytest.raises(FrameError, match=f"KeyError: '{field}'"):
            decode(_repacked(idle, lambda data: data.pop(field)))

    assert SCHEMA == 34
    shapes = (_telemetry(), idle, _drawn())
    for sent in shapes:
        with pytest.raises(SchemaMismatch,
                           match="carried schema 29 and this console reads schema 34"):
            decode(encode(replace(sent, schema=29)))
    monkeypatch.setattr(wire, "SCHEMA", 29)
    for sent in shapes:
        with pytest.raises(SchemaMismatch,
                           match="carried schema 34 and this console reads schema 29"):
            decode(encode(sent))


def test_schema_31_the_reward_structure_refuses_30_by_name(monkeypatch):
    """Schema 31 (the reward structure plan, which took 30 on its branch and became 31 at its merge
    after the session manifest's 30): a reader of 30 refuses 31 and 31 refuses 30, by name, for all
    three shapes, so a console of either build never reads the other's frames as its own."""
    from wl_xcon import link as wire

    assert SCHEMA == 34
    shapes = (_telemetry(), _idle_24(), _drawn())
    for sent in shapes:
        with pytest.raises(SchemaMismatch,
                           match="carried schema 30 and this console reads schema 34"):
            decode(encode(replace(sent, schema=30)))
    monkeypatch.setattr(wire, "SCHEMA", 30)
    for sent in shapes:
        with pytest.raises(SchemaMismatch,
                           match="carried schema 34 and this console reads schema 30"):
            decode(encode(sent))


@pytest.mark.parametrize("kind", ["pause", "resume", "stop", "mark"])
def test_a_command_by_a_system_actor_is_refused(kind):
    """**No console sends as the rig itself** (build E's Task 9): a command whose `by` is
    `{"kind": "system", "name": "display"}` -- the actor the rig records its own pause and resume
    under -- is refused, the sentence saying only the rig itself acts as the system, and its
    refusal names nobody; a setting's malformed refusal names nobody for it either (`_sender`)."""
    rig = {"kind": "system", "name": "display"}
    with pytest.raises(CommandRefused) as refused:
        _decode_command(_packed(kind=kind, by=rig, mark=1, note="", pressed_at=None,
                                received_at=None))

    assert refused.value.by is None
    assert "only the rig itself acts as the system" in refused.value.why
    assert "the rig (display process)" in refused.value.why
    with pytest.raises(CommandRefused) as malformed:
        _decode_command(_packed(kind="set", name="", value=0.4, by=rig))
    assert malformed.value.by is None
# ---------------------------------------------------------------------------
# Schema 24 (the rig readings build, 2026-11-21; its design §6): the departure's instant and the
# Nickname on a session's frames, the offered animals' Nicknames and a stranded demo's flag on an
# idle one
# ---------------------------------------------------------------------------


def _idle_24(**overrides) -> Idle:
    """An idle frame with a stranded demo, a stranded animal and an animal's Nickname."""
    base = Idle(
        schema=SCHEMA, phase="idle", wall_at=1_799_913_800.0,
        stranded=(
            Stranded("demo-20270114-0900", "testmonk", 1_799_913_700.0, why="a demo", demo=True),
            Stranded("2027-01-13_01", "Ziggy", 1_799_913_720.5),
        ),
        question=None, refusals=(), refusals_dropped=0, animals=("Ziggy", "nala"),
        offered_tasks=(), nicknames=(("Ziggy", "Ziggy Stardust"),),
    )
    return replace(base, **overrides) if overrides else base


def test_schema_24_carries_the_departure_and_the_nickname_across_the_wire():
    """The design §6: `left_cage_at` and `nickname` on a session's frame, `nicknames` and each
    stranded entry's `demo` on an idle one, written by name and read back as they were sent; each
    absence (`None`, none, no demo) stays one; an instant that is not finite is carried for
    `/health` to leave out, never refused here; and each new key of the wrong type is a malformed
    frame, as its neighbors' are."""
    import math

    import msgpack

    sent = _telemetry(left_cage_at=1799913720.5, nickname="Ziggy Stardust")
    idle = _idle_24(closed=_telemetry(phase="closed", left_cage_at=1799913720.5,
                                      nickname="Ziggy Stardust", returned_at=1799920000.0))

    assert decode(encode(sent)) == sent
    assert (decode(encode(sent)).left_cage_at, decode(encode(sent)).nickname) == (
        1799913720.5, "Ziggy Stardust")
    back = decode(encode(idle))
    assert back == idle
    assert back.nicknames == (("Ziggy", "Ziggy Stardust"),)
    assert all(type(pair) is tuple for pair in back.nicknames)
    assert [(s.session_id, s.demo) for s in back.stranded] == [
        ("demo-20270114-0900", True), ("2027-01-13_01", False)]
    assert back.closed.left_cage_at == 1799913720.5 and back.closed.nickname == "Ziggy Stardust"
    on_wire = msgpack.unpackb(encode(sent), raw=False)
    assert (on_wire["left_cage_at"], on_wire["nickname"]) == (1799913720.5, "Ziggy Stardust")
    idle_wire = msgpack.unpackb(encode(idle), raw=False)
    assert idle_wire["nicknames"] == [["Ziggy", "Ziggy Stardust"]]
    assert [s["demo"] for s in idle_wire["stranded"]] == [True, False]

    # Each absent, the same: a cage-side session's or one before its departure, an animal with no
    # Nickname, no animal with one, no stranded demo.
    plain = _telemetry(left_cage_at=None, nickname=None)
    quiet = _idle_24(nicknames=(), stranded=(Stranded("2027-01-13_01", "Ziggy", 1.0),))
    assert decode(encode(plain)) == plain
    assert (decode(encode(plain)).left_cage_at, decode(encode(plain)).nickname) == (None, None)
    assert decode(encode(quiet)) == quiet
    assert decode(encode(quiet)).nicknames == () and decode(encode(quiet)).stranded[0].demo is False
    assert Idle.of(wall_at=1.0, stranded=(), question=None, refusals=(), refusals_dropped=0,
                   link=Simulated(), animals=(), offered_tasks=()).nicknames == ()
    assert Idle.of(wall_at=1.0, stranded=(), question=None, refusals=(), refusals_dropped=0,
                   link=Simulated(), animals=("Ziggy",), offered_tasks=(),
                   nicknames=[["Ziggy", "Ziggy Stardust"]]).nicknames == (
        ("Ziggy", "Ziggy Stardust"),)
    assert Stranded("x", "B", 1.0).demo is False

    # A whole number is an instant too, read as a float, as the dataclass says.
    whole = decode(_repacked(sent, lambda data: data.update(left_cage_at=1799913720)))
    assert (whole.left_cage_at, type(whole.left_cage_at)) == (1799913720.0, float)
    # Not finite: carried, for `/health` to leave `out_since` out (the design §2).
    assert math.isnan(decode(encode(_telemetry(left_cage_at=math.nan))).left_cage_at)
    assert decode(encode(_telemetry(left_cage_at=math.inf))).left_cage_at == math.inf

    def frame_key(key, value):
        return lambda data: data.update({key: value})

    def stranded_demo(value):
        return lambda data: data["stranded"][0].update(demo=value)

    bad = [
        (sent, frame_key("left_cage_at", "1799913720.5"), "an instant is a number or null"),
        (sent, frame_key("left_cage_at", True), "an instant is a number or null"),
        (sent, frame_key("nickname", 7), "a name or a reason is a string"),
        (sent, lambda data: data.pop("left_cage_at"), "KeyError: 'left_cage_at'"),
        (sent, lambda data: data.pop("nickname"), "KeyError: 'nickname'"),
        (idle, frame_key("nicknames", "Ziggy"), "a list of \\[folder, Nickname\\] pairs"),
        (idle, frame_key("nicknames", None), "a list of \\[folder, Nickname\\] pairs"),
        (idle, frame_key("nicknames", [["Ziggy"]]), "a Nickname is a \\[folder, Nickname\\] pair"),
        (idle, frame_key("nicknames", [["Ziggy", "Ziggy", "Stardust"]]),
         "a Nickname is a \\[folder, Nickname\\] pair"),
        (idle, frame_key("nicknames", ["Ziggy Stardust"]),
         "a Nickname is a \\[folder, Nickname\\] pair"),
        (idle, frame_key("nicknames", ["Zs"]), "a Nickname is a \\[folder, Nickname\\] pair"),
        (idle, frame_key("nicknames", [["Ziggy", None]]), "a name or a reason is a string"),
        (idle, frame_key("nicknames", [[1, "Ziggy Stardust"]]), "a name or a reason is a string"),
        (idle, lambda data: data.pop("nicknames"), "KeyError: 'nicknames'"),
        (idle, stranded_demo(1), "a flag is true or false, not 1"),
        (idle, stranded_demo(None), "a flag is true or false, not None"),
        (idle, lambda data: data["stranded"][0].pop("demo"), "KeyError: 'demo'"),
        (idle, lambda data: data["closed"].update(nickname=["Ziggy"]),
         "a name or a reason is a string"),
    ]
    for frame, change, said in bad:
        with pytest.raises(FrameError, match=said):
            decode(_repacked(frame, change))


def test_a_frame_of_the_schema_before_and_a_reader_of_it_refuse_each_other(monkeypatch):
    """The design §6: "a reader of 23 refuses 24 by name, and 24 refuses 23, for every shape" --
    a session's frame, an idle one and a demo's screen, each named before any other field is read
    (`SchemaMismatch`), so a console never shows a frame with no departure as one with none.
    Written through `link.SCHEMA - 1` and `link.SCHEMA` (the rig readings review, M4), so a later
    bump renumbers it with the constant, as `test_health`'s Review Focus 5 test is written."""
    from wl_xcon import link as wire

    now, before = wire.SCHEMA, wire.SCHEMA - 1
    shapes = (_telemetry(left_cage_at=1799913720.5, nickname="Ziggy Stardust"), _idle_24(),
              _drawn())

    for sent in shapes:
        with pytest.raises(SchemaMismatch,
                           match=f"carried schema {before} and this console reads schema {now}"):
            decode(encode(replace(sent, schema=before)))
    monkeypatch.setattr(wire, "SCHEMA", before)
    for sent in shapes:
        with pytest.raises(SchemaMismatch,
                           match=f"carried schema {now} and this console reads schema {before}"):
            decode(encode(sent))


def _real_session(tmp_path, **spec):
    """A real `taskd.Session` on the simulators (`tests/_sessions.py`'s), its spec changed by
    `spec`, not opened: what `Telemetry.of` reads a rig deployment's departure and the Nickname
    from."""
    from wl_xcon.dio import Simulated as Card
    from wl_xcon.taskd import Session

    import _sessions

    made = _sessions.session(tmp_path)
    if spec:
        made = Session(replace(made.spec, **spec), card=Card(), pump=Pump())
        made.wall_clock = lambda: _sessions.WALL
    return made


def test_the_frames_departure_is_the_welfare_records_own(tmp_path):
    """The design §2, §6: `left_cage_at` is `welfare.left_cage_wall_at`, read, never computed: a
    rig session's departure as recorded; an amended one's amended instant, which bounds the
    session (the path `marks.page_departure(..., amend_to=...)` takes, `welfare.amend_mark` then
    `left_cage`); still the departure after the return, which `returned_at` says (`health` decides
    absence by it); and `None` for a cage-side session, which has no departure. Across the wire
    as read."""
    from wl_xcon import marks

    from _sessions import WALL, typed

    departed = _real_session(tmp_path / "departed")
    marks.depart(departed, marks.decide_departure(
        departed, WALL - 3 * 3600, marks.Confirm(by=Box("jake"), how="t"), by=Box("jake"),
        how="t"))
    frame = Telemetry.of(departed, None, None, index=0)
    assert frame.left_cage_at == departed.welfare.left_cage_wall_at == WALL - 3 * 3600
    assert decode(encode(frame)).left_cage_at == WALL - 3 * 3600

    amended = _real_session(tmp_path / "amended")
    marks.depart(amended, marks.page_departure(
        amended, departure=typed(5 * 3600), answer="amend", amend_to=typed(600),
        amend_reason="typo", by=Box("jake")))
    frame = Telemetry.of(amended, None, None, index=0)
    assert frame.left_cage_at == amended.welfare.left_cage_wall_at
    assert frame.left_cage_at == pytest.approx(WALL - 600, abs=1.0), "the amended instant"
    assert frame.out_of_cage_seconds == pytest.approx(600, abs=1.0), "the one that bounds it"
    assert frame.returned_at is None

    marks.take_return(amended, WALL - 60, confirmed=True, by=Box("jake"), how="the page")
    back = Telemetry.of(amended, None, None, index=0)
    assert back.returned_at == WALL - 60
    assert back.left_cage_at == amended.welfare.left_cage_wall_at == frame.left_cage_at

    cage_side = _real_session(
        tmp_path / "cage", deployment=Deployment.CAGE_SIDE,
        bounds=Bounds(subject="A", ceilings={}, minima={"daily_fluid": Floor(value=250.0,
                                                                              unit="mL")}))
    frame = Telemetry.of(cage_side, None, None, index=0)
    assert (frame.deployment, frame.left_cage_at, frame.out_of_cage_seconds) == (
        "cage_side", None, None)
    assert decode(encode(frame)).left_cage_at is None


def test_the_frames_nickname_is_the_sessions(tmp_path):
    """The design §4.2, §6: `Telemetry.nickname` is `SessionSpec.nickname`, the one the open read,
    read as given, and `None` for a session with none."""
    from wl_xcon import marks

    from _sessions import WALL

    def departed(made):
        marks.depart(made, marks.decide_departure(
            made, WALL - 600, marks.Confirm(by=Box("jake"), how="t"), by=Box("jake"), how="t"))
        return made

    named = departed(_real_session(tmp_path / "named", nickname="Ziggy Stardust"))
    plain = departed(_real_session(tmp_path / "plain"))

    assert Telemetry.of(named, None, None, index=0).nickname == "Ziggy Stardust"
    assert plain.spec.nickname is None
    assert Telemetry.of(plain, None, None, index=0).nickname is None
    assert decode(encode(Telemetry.of(named, None, None, index=0))).nickname == "Ziggy Stardust"


# --- the kiosk's page (the kiosk plan's Task 18) ---------------------------------------------------


def test_the_wires_assignment_fields_are_the_assignments_own():
    """An edit's fields, refused on the wire unless named here, are the assignment file's
    (`assignment.FIELDS`): a field added there without here could not be edited from a page."""
    from wl_xcon import assignment, link as _link

    assert _link.ASSIGNMENT_FIELDS == assignment.FIELDS


def test_a_kiosk_services_frame_crosses_the_wire_whole(tmp_path):
    """A real kiosk service's published frame, a swap and an unknown face in its log, a proposal
    waiting and a lane open, is the same after the wire's encoding as before, its kiosk frame
    included; and the service with no kiosk open says it can open one."""
    import _cage
    from test_kiosk_open import _block, _kiosk_open, _service
    from test_service import _step
    from wl_xcon import link as _link

    cage = _cage.Cage(tmp_path, [_cage.Animal("ab01", accuracy=1.0, rt_s=0.3),
                                 _cage.Animal("cd02", accuracy=1.0, rt_s=0.3)],
                      [_cage.arrive(5.0, "ab01"), _cage.swap(5.5, "cd02"), _cage.unknown(20.0)])
    service = _service(cage)
    before = _step(service)
    assert before.kiosk_host and before.kiosk_frame is None
    _step(service, _kiosk_open(kiosk=_block(finger_mm=500.0)))
    _step(service, _link.EditAssignment(animal="cd02", fields={"values": {"fix_hold": 0.4}},
                                        by=_cage.STAFF))
    for second in (5.0, 6.0, 10.0, 20.0, 21.0):
        cage.clock.advance(max(0.0, second - cage.clock()))
        sent = _step(service)
    k = sent.kiosk_frame
    assert k is not None and k.lanes and k.faces.rows and k.recent and k.warnings
    # Each assignment's pre-flight and its settings as JSON (the Task 18 review, I1 and I3) cross too.
    assert all(row.checks and row.values_whole for row in k.assignments)
    assert any(row.run_warnings for row in k.assignments)
    (cd02,) = [row for row in k.assignments if row.animal == "cd02"]
    assert ("fix_hold", "0.4") in cd02.values_json
    assert _link.decode(_link.encode(sent)) == sent


# --- The eye-calibration block's commands and frame (schema 33, its Task 8) ----------------------


@pytest.mark.parametrize("sent", [
    {"act": "skip", "dot": (7.0, 0.0)},
    {"act": "repeat", "dot": (-14.0, 14.0)},
    {"act": "end"},
    {"act": "kind", "eye": "left", "kind": "affine"},
    {"act": "kind", "eye": "right", "kind": None},
    {"act": "choose", "choice": "simpler"},
    {"act": "set", "name": "holds_per_dot", "value": 3},
    {"act": "set", "name": "good_deg", "value": 0.4},
    {"act": "set", "name": "warn_deg", "value": 0.25},
    {"act": "set", "name": "automatic", "value": "on"},
    {"act": "shift"},
    {"act": "automatic", "choice": "on"},
    {"act": "automatic", "choice": "off"},
    {"act": "rerun"},
    {"act": "use_new"},
    {"act": "keep_old"},
])
def test_an_eye_command_crosses_the_wire_whole(sent):
    from wl_xcon.link import EyeCommand

    command = EyeCommand(by=Box("jake"), **sent)

    assert _decode_command(_encode_command(command)) == command


@pytest.mark.parametrize(("fields", "said"), [
    ({"act": "fly"}, "an 'eye' command's act is one of skip, repeat, end, kind, choose, set"),
    ({"act": "skip"}, "to skip a dot names it by two finite numbers of degrees"),
    ({"act": "skip", "dot": [1.0, float("nan")]}, "two finite numbers"),
    ({"act": "repeat", "dot": [True, 0.0]}, "two finite numbers"),
    ({"act": "kind", "eye": "both", "model": "affine"}, "eye is 'left' or 'right'"),
    ({"act": "kind", "eye": "left", "model": "cubic"}, "a map's kind is 'affine'"),
    ({"act": "choose", "choice": "later"}, "one of repeat, simpler, last, anyway"),
    ({"act": "set", "value": 3}, "name"),
    ({"act": "automatic"}, "turned 'on' or 'off'"),
    ({"act": "automatic", "choice": True}, "turned 'on' or 'off'"),
])
def test_an_eye_command_that_is_not_one_is_refused_where_it_is_decoded(fields, said):
    with pytest.raises(CommandRefused) as refused:
        _decode_command(_packed(kind="eye", by=JAKE, **fields))

    assert said in refused.value.why and refused.value.by == Box("jake")


def test_the_eye_frame_crosses_the_wire_whole_and_is_none_without_gaze():
    from wl_xcon.link import EyeDot, EyeFrame

    frame = EyeFrame(version=4, shift_left=(0.5, -0.25), shift_right=(0.0, 0.0),
                     quality_left="good", quality_right="no map", used="left", awaiting="choice",
                     dots=(EyeDot(0.0, 0.0, 5, 0, 5, "done"), EyeDot(7.0, 0.0, 2, 0, 5, "")),
                     miss_left=0.31, miss_right=None, set_aside=1, seconds=42.5, rewards=12,
                     ml=0.9, by_key=3, drift_left=(0.31, -0.02), drift_right=None,
                     drift_used=(0.3, 0.0), drift_count=7, drift_over=10, drift_warning=True,
                     drift_measured=True, shift_why="", automatic=True, rerun_suggested=True,
                     rerun="awaiting", old_miss_left=0.42, old_miss_right=None,
                     new_miss_left=0.21, new_miss_right=0.3, old_quality_left="fair",
                     old_quality_right="no map", new_quality_left="good",
                     new_quality_right="good")

    assert SCHEMA == 34
    assert decode(encode(_telemetry(eye=frame))).eye == frame
    quiet = EyeFrame(version=0, shift_left=(0.0, 0.0), shift_right=(0.0, 0.0),
                     quality_left="no map", quality_right="no map", used="none", awaiting="",
                     shift_why="no eye has a map to shift")
    assert decode(encode(_telemetry(eye=quiet))).eye == quiet
    assert decode(encode(_telemetry())).eye is None


def test_the_page_sends_an_eye_command_by_the_wire_s_own_rule():
    """`wlx serve` takes an `eye` command from the page by the wire's field names and checks it by
    the rig's own rule (`link._command_from`), so the page's word for a refusal is the rig's."""
    from wl_xcon.link import EyeCommand
    from wl_xcon.serve import BadCommand, parse_command

    assert parse_command({"kind": "eye", "act": "skip", "dot": [7, 0], "by": "jake"}) == (
        EyeCommand(by=Box("jake"), act="skip", dot=(7.0, 0.0)))
    assert parse_command({"kind": "eye", "act": "kind", "eye": "left", "model": "affine",
                          "by": "jake"}) == EyeCommand(by=Box("jake"), act="kind", eye="left",
                                                       kind="affine")
    with pytest.raises(BadCommand, match="one of repeat, simpler, last, anyway"):
        parse_command({"kind": "eye", "act": "choose", "choice": "later", "by": "jake"})
    with pytest.raises(BadCommand, match="takes no trials"):
        parse_command({"kind": "eye", "act": "end", "trials": 3, "by": "jake"})


# --- Where the eyes are now (the eye-calibration block's Task 12; its design §10) ----------------


def test_gaze_now_round_trips_and_a_missing_position_is_none():
    """`GazeNow` on the wire is the packet a session fills (`GazePacket`), read by `decode` as any
    frame, by its schema first: each eye's position and the one in use, `None` for none, the eyes
    in use, the hold and when."""
    from wl_xcon.link import GAZE_EYES, GazeNow, GazePacket, decode, encode

    sent = GazeNow(left=(1.25, -0.5), right=None, used=(1.25, -0.5), eyes="left", hold_s=0.4,
                   at=1_800_000_000.5)
    assert decode(encode(sent)) == sent
    for eyes in GAZE_EYES:
        assert decode(encode(replace(sent, eyes=eyes))).eyes == eyes
    packet = GazePacket()
    made = packet.buffer
    filled = packet.fill(0.0, 0.0, float("nan"), 1.0, float("nan"), float("nan"), 3, 0.0, 5.0)
    assert filled is made, "the one buffer, filled in place"
    assert decode(bytes(filled)) == GazeNow((0.0, 0.0), None, None, "both", 0.0, 5.0)


def test_a_gaze_report_out_of_shape_is_refused_as_a_malformed_frame():
    """A gaze report carries exactly its fields: one more or less, an eye number past the four, or
    an instant that is no number or not finite is a malformed frame, never a `GazeNow`."""
    import msgpack

    from wl_xcon.link import SCHEMA, FrameError, GazeNow, decode, encode

    good = msgpack.unpackb(encode(GazeNow(None, None, None, "none", 0.0, 1.0)))
    for bad in ({**good, "extra": 1}, {k: v for k, v in good.items() if k != "at"},
                {**good, "eyes": 4}, {**good, "eyes": True}, {**good, "at": "now"},
                {**good, "at": float("inf")}):
        with pytest.raises(FrameError, match="TypeError: a gaze report"):
            decode(msgpack.packb(bad))
    assert good["schema"] == SCHEMA


def test_the_eye_frames_console_fields_round_trip():
    """The block's Task 12 adds to `EyeFrame` what the console's screens show: the dot up now, each
    eye's kind and both kinds' scores, its first score, each dot's miss, the four choices, the
    settings, when calibrated and the correction log. Each comes back as it went."""
    from wl_xcon.link import EyeFrame, EyeLogRow, decode, encode

    eye = EyeFrame(
        version=7, shift_left=(0.75, -0.27), shift_right=(0.68, -0.31), quality_left="good",
        quality_right="fair", used="both", awaiting="choice", current=(5.0, -5.0),
        kind_left="second_order", kind_right="affine", affine_left=0.4, affine_right=0.9,
        second_left=0.2, second_right=None, start_left=1.3, start_right=1.4,
        per_dot_left=((0.0, 0.0, 0.1, 0.1, 0.0), (5.0, 5.0, 0.3, 4.8, 5.2)),
        per_dot_right=((0.0, 0.0, 0.5, -0.3, -0.4),),
        choices=(("repeat", "", "Shows the dots again."), ("simpler", "left", "Fewer dots."),
                 ("last", "none", "None found."), ("anyway", "both", "Keeps them.")),
        settings=(("holds_per_dot", 5), ("early", True), ("warn_deg", 0.3)),
        calibrated_at=1_800_000_000.0,
        log=(EyeLogRow(1_800_000_100.0, 318, "shift", (0.27, -0.16), None, "Box Op", 6, 7),
             EyeLogRow(1_800_000_000.0, None, "calibrated", None, None, "the block", 2, 3)))
    from _frames import frame as telemetry

    back = decode(encode(telemetry(eye=eye)))
    assert back.eye == eye
    assert type(back.eye.settings[0][1]) is int and type(back.eye.settings[1][1]) is bool


def test_schema_33_the_eye_calibration_block_refuses_32_by_name(monkeypatch):
    """Schema 33 (the eye-calibration block, which took 30 on its branch and became 33 at its merge
    after the paradigms build's 32): a reader of 32 refuses 33 and 33 refuses 32, by name, for all
    four shapes, `GazeNow` among them, so a console of either build never reads the other's frames
    as its own."""
    from wl_xcon import link as wire
    from wl_xcon.link import GazeNow

    gaze = GazeNow(left=(0.1, 0.2), right=None, used=(0.1, 0.2), eyes="left", hold_s=0.2, at=3.0)
    assert SCHEMA == 34
    shapes = (_telemetry(), _idle_24(), _drawn())
    for sent in shapes:
        with pytest.raises(SchemaMismatch,
                           match="carried schema 32 and this console reads schema 34"):
            decode(encode(replace(sent, schema=32)))
    now = [encode(sent) for sent in shapes]
    monkeypatch.setattr(wire, "SCHEMA", 32)
    old = encode(gaze)
    for payload in now:
        with pytest.raises(SchemaMismatch,
                           match="carried schema 34 and this console reads schema 32"):
            decode(payload)
    monkeypatch.setattr(wire, "SCHEMA", 34)
    with pytest.raises(SchemaMismatch, match="carried schema 32 and this console reads schema 34"):
        decode(old)


def test_a_frame_that_sends_gaze_allocates_nothing_more(zmq_cleanup):
    """The plan's Task 12: `GazeNow` is sent from a frame only as a copy into a buffer allocated
    once. Read from the instructions (`_builds.builds_of`): filling the packet and the link's send
    build nothing of their own; and measured (`tracemalloc`, as the mark check is) over ten thousand
    sends on a real PUB socket with nobody listening: nothing allocated in this module is held."""
    import tracemalloc

    import wl_xcon.link as link_module
    from wl_xcon.link import GazePacket

    assert builds_of(GazePacket.fill) == []
    assert builds_of(ZmqLink.publish_gaze) == []
    assert builds_of(Absent.publish_gaze) == []
    link = zmq_cleanup(ZmqLink(pub_endpoint="tcp://127.0.0.1:0", rep_endpoint="tcp://127.0.0.1:0"))
    packet = GazePacket()
    send, fill = link.publish_gaze, packet.fill
    for n in range(100):
        send(fill(0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 3, 0.01 * n, 1.0 * n))
    tracemalloc.start()
    try:
        before = tracemalloc.take_snapshot()
        for n in range(10_000):
            send(fill(0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 3, 0.01 * n, 1.0 * n))
        after = tracemalloc.take_snapshot()
    finally:
        tracemalloc.stop()
    held = [stat for stat in after.compare_to(before, "filename")
            if stat.size_diff > 0 and stat.traceback[0].filename == link_module.__file__]
    assert held == []


# --- The eye tracker's frame and command (schema 34; XC-958) --------------------------------------


def _tracker_frame(**over):
    from wl_xcon.link import TrackerFrame

    fields = dict(
        name="simulated", answers=True, silent_why="", session="2027-01-14_01", phase="open",
        head="fixed", eye_lamp="on", level_w_m2=2.0, behavior_lamps="not known",
        behavior_video="off", may_be_on=False, said="", question="", may_fix=True, may_free=True,
        may_go_without=False, may_release=True, eyes_back=False, must_check=False, check="",
        check_why="", check_s=None, waited_s=None, doubted=("left",), not_looked_for="",
        warnings=("Soon.",), warning_codes=("box_restart_soon",),
        pull_plug=False, close_refused="Refused.", may_close_unfinished=True, release_port=5599, changes=3, dark_in_s=599.5, faults=("Not kept.",),
        standing=("Session 2027-01-14_01 is open.",))
    return TrackerFrame(**{**fields, **over})


def test_schema_34_carries_the_eye_tracker_and_refuses_33_by_name(monkeypatch):
    from wl_xcon import link as wire

    assert SCHEMA == 34
    for sent in (_telemetry(tracker=_tracker_frame()), _telemetry(),
                 replace(_idle_24(), tracker=_tracker_frame(level_w_m2=None, check_s=3.5)),
                 _telemetry(lamp_left="It may be on."), replace(_idle_24(), lamp_left="It may be on.")):
        assert decode(encode(sent)) == sent
        with pytest.raises(SchemaMismatch, match="carried schema 33 and this console reads"):
            decode(encode(replace(sent, schema=33)))
        payload = encode(sent)
        with monkeypatch.context() as old:
            old.setattr(wire, "SCHEMA", 33)
            with pytest.raises(SchemaMismatch, match="carried schema 34 and this console reads"):
                decode(payload)


@pytest.mark.parametrize(("field", "value"), [
    ("eye_lamp", None), ("eye_lamp", False), ("behavior_lamps", "dark"), ("may_be_on", None),
    ("warnings", "Soon."), ("doubted", [1]), ("pull_plug", None), ("release_port", "5"),
    ("changes", None)])
def test_a_tracker_frame_that_is_not_whole_is_refused_and_never_read_as_off(field, value):
    import msgpack

    data = msgpack.unpackb(encode(_telemetry(tracker=_tracker_frame())))
    data["tracker"][field] = value
    with pytest.raises(FrameError):
        decode(msgpack.packb(data))


def test_the_tracker_command_crosses_the_wire_and_a_malformed_one_is_refused():
    from wl_xcon.link import TRACKER_ACTS, TRACKER_EYES, TrackerCommand

    for act in TRACKER_ACTS:
        sent = TrackerCommand(by=Box("Kit"), act=act, eye="left" if act in TRACKER_EYES else None,
                              confirmed=3 if act == "fixed" else None, where="the rig PC's page")
        assert _decode_command(_encode_command(sent)) == sent
    by = {"kind": "box", "name": "Kit"}
    for bad in ({}, {"act": "light"}, {"act": ["fixed"]}, {"act": "fixed", "eye": "left"},
                {"act": "start_eye"}, {"act": "start_eye", "eye": "both"},
                {"act": "start_eye", "eye": ["left"]}, {"act": "fixed", "confirmed": True},
                {"act": "fixed", "confirmed": "3"}, {"act": "fixed", "where": 4}):
        with pytest.raises(CommandRefused):
            _command_from({"kind": "tracker", "by": by, **bad})
