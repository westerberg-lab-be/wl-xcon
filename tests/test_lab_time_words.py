"""Every session logs its words (lab-time spec §3.1, plan Task 3; XC-391): `xcon/words.jsonl`,
every word the card sent, in order, each with its instant on the session's anchored clock.

**Paths, not pieces** (spec §10): every claim here goes through `Session.run`, an in-process
`wlx taskd` (`Service` on `link.Simulated`) or `wlx run`, never through `codelog.Timed` alone,
whose own tests are `tests/test_codelog.py`. The rows are read back through wl-preproc's own
`decode_stream`, through the required link, as wl-preproc will read them."""

from __future__ import annotations

import builtins
import itertools
import json
import os
import shutil
import threading
from pathlib import Path

import pytest

import _sync
from _rig import DIRECT, RIG
from _rig import PATH as RIG_FILE
from _sessions import OPEN_ACCEPTED, WALL, typed
from wl_xcon import codelog, hostclock, taskd
from wl_xcon.actor import Box
from wl_xcon.bounds import Bounds, Ceiling, Floor
from wl_xcon.cli import _load_allocation, main
from wl_xcon.codes import RUN_END_MARKER
from wl_xcon.dio import Simulated as Card
from wl_xcon.encode import TRIAL_NUMBER
from wl_xcon.link import ManualReward, OpenSession, Pause, Resume, Simulated
from wl_xcon.photometry import SRGB
from wl_xcon.service import Service
from wl_xcon.taskd import Session, SessionSpec
from wl_xcon.welfare import Deployment, Simulated as Pump

#: wl-preproc's decoder, as `tests/test_taskd.py` guards it: a missing checkout skips these
#: decodes locally and fails this module under `WLX_REQUIRE_PREPROC=1`, which CI sets.
_REQUIRED = os.environ.get("WLX_REQUIRE_PREPROC") == "1"
try:
    from wl_preproc.contracts import events as their_events
except ImportError as exc:  # pragma: no cover - exercised by the CI job
    if _REQUIRED:
        raise AssertionError(
            f"WLX_REQUIRE_PREPROC=1 but wl-preproc is not importable ({exc}). The word log "
            f"read by wl-preproc's own decoder is the only check that it can time a session; "
            f"skipping it would report a log nobody decoded"
        ) from exc
    their_events = None

_decodes = pytest.mark.skipif(
    their_events is None, reason="wl-preproc checkout not beside this repo; nothing can decode",
)

BY = Box("jake")
#: `tests/test_taskd.py`'s instant, from which every wall here is read.
WALL_NOW = 1_700_000_000.0
#: `OPERATOR_MARK`, `HEAD_FIXED` (`tasks/allocation.py`).
MARK_CODE, HEAD_FIXED = 4133, 4128

VALUES = {
    "fix_acquisition": 4.0, "fix_hold": 0.3, "response_deadline": 0.6, "target_hold": 0.2,
    "fix_window": 2.0, "target_window": 3.0, "target_x": 10.0, "target_y": 0.0,
    "target_appearance": None, "fix_luminance": 40.0, "target_luminance": 40.0,
}


def _bounds(out_of_cage: float = 800.0) -> Bounds:
    """`tests/test_taskd.py`'s `_bounds`: the out-of-cage ceiling ends a broken session on
    simulated seconds."""
    return Bounds(
        subject="A",
        ceilings={
            "reward_correct": Ceiling(value=0.15, maximum=0.40, unit="mL"),
            "out_of_cage": Ceiling(value=out_of_cage, maximum=1_000_000.0, unit="s"),
        },
        minima={"daily_fluid": Floor(value=250.0, unit="mL")},
    )


def _spec(tmp_path, trials: int = 3, **kwargs) -> SessionSpec:
    """`tests/test_taskd.py`'s `_spec`."""
    spec = SessionSpec(
        task="tasks/fixation_detection.py", allocation="tasks/allocation.py", root=tmp_path,
        session_id="2027-01-14_01", subject="A", trials=trials, frame_period=1 / 240, seed=1,
        values=dict(VALUES), bounds=_bounds(), already_delivered_today=0.0,
        deployment=Deployment.RIG_FIXED, geometry=DIRECT, session_kind="training",
        calibration=SRGB,
    )
    for name, value in kwargs.items():
        setattr(spec, name, value)
    return spec


def _session(spec, *, link=None, card=None, pump=None, wall_clock=None) -> Session:
    """`tests/test_taskd.py`'s `_session`: simulators, a wall that follows the frames unless
    one is given, out of the cage and head-fixed."""
    session = Session(spec, card=card or Card(), pump=pump or Pump(),
                      **({} if link is None else {"link": link}))
    session.wall_clock = wall_clock or (lambda: WALL_NOW + session.now())
    session.left_cage(at=WALL_NOW)
    session.head_fixed(at=session.wall_now())
    return session


def _rows(directory: Path) -> list[dict]:
    path = Path(directory) / codelog.WORDS
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def _words(directory: Path) -> list[int]:
    return [row["word"] for row in _rows(directory)]


def _decoded(stream) -> list[tuple]:
    """Each event as `(type, code, escape, words)`, the times left out: the card's codes are
    decoded with stand-in times, the log's with its own."""
    return [
        (type(event).__name__, getattr(event, "code", None), getattr(event, "escape", None),
         getattr(event, "words", None), getattr(event, "reason", None))
        for event in their_events.decode_stream(stream)
    ]


class _Covering(Simulated):
    """A link for a session that covers what the decode test names: a pause queued after the
    first trial, a manual reward in its first paused wait and its resume in the second, and,
    armed after the second trial, a mark that reaches the rig in the third trial's tenth frame
    (its first check is the boundary's, as `tests/test_taskd.py`'s `_MarkAfter` says)."""

    def __init__(self) -> None:
        super().__init__()
        self.waits = 0
        self.armed = False
        self.checks = 0

    def idle(self, timeout: float) -> int:
        self.waits += 1
        if self.waits > 50:
            raise RuntimeError("still paused after 50 waits: nothing ended the pause")
        command = {1: ManualReward(by=BY), 2: Resume(by=BY)}.get(self.waits)
        if command is not None:
            self.queue(command)
        return super().idle(timeout)

    def mark_signal(self) -> int:
        if not self.armed:
            return 0
        self.checks += 1
        return 7 if self.checks == 11 else 0


def _covered(tmp_path) -> tuple[Session, Card]:
    link, card = _Covering(), Card()
    session = _session(_spec(tmp_path, trials=3), link=link, card=card)
    ran = [0]

    def observe(condition, values, result) -> None:
        ran[0] += 1
        if ran[0] == 1:
            link.queue(Pause(by=BY))
        if ran[0] == 2:
            link.armed = True

    session.observe = observe
    session.run()
    return session, card


# --- the word log, through `Session.run` ------------------------------------------------------


@_decodes
def test_words_decode_as_the_card_sent_them(tmp_path):
    """A run of three trials, a pause with a manual reward, its resume, a mark stamped in a
    frame and the run's end: the log holds every word the card sent, in order, and decodes under
    wl-preproc's own `decode_stream` to the events the card's codes decode to."""
    session, card = _covered(tmp_path)
    codes = card.codes
    assert codes.count(4131) == codes.count(4132) == codes.count(4134) == 1, "pause, resume, reward"
    assert codes.count(MARK_CODE) == 1
    assert "mark 1 stamped in trial 2, frame 10" in [said for *_, said in session.controls]

    rows = _rows(session.directory)

    assert [row["word"] for row in rows] == codes
    assert [row["n"] for row in rows] == list(range(len(codes)))
    assert {row["process"] for row in rows} == {0}
    assert _decoded([(row["at"], row["word"]) for row in rows]) == _decoded(
        [(0.0, word) for word in codes]
    )
    assert session.card.inner is card, "the card's codes are `card.inner.codes`"


def test_at_is_the_anchored_clock(tmp_path):
    """An injected wall counting by 1.0 a read: each row's `at` is one of its readings, and
    never goes back."""
    counter = itertools.count(WALL_NOW, 1.0)
    read: list[float] = []

    def wall() -> float:
        read.append(next(counter))
        return read[-1]

    session = _session(_spec(tmp_path, trials=3, bounds=_bounds(out_of_cage=900_000.0)),
                       wall_clock=wall)
    session.run()

    rows = _rows(session.directory)
    assert [row["word"] for row in rows] == session.card.codes
    at = [row["at"] for row in rows]
    assert set(at) <= set(read)
    assert at == sorted(at)


class _CutInTrialNumber(Card):
    """A card that fails on the third word of the second `TRIAL_NUMBER` escape: the escape and
    its high word are sent, the low word and the checksum are not."""

    def __init__(self) -> None:
        super().__init__()
        self.escapes = 0
        self.since = None

    def emit(self, code: int) -> None:
        if self.since is not None:
            self.since += 1
            if self.since == 2 and self.escapes == 2:
                raise RuntimeError("the card failed mid-payload")
        if code == TRIAL_NUMBER:
            self.escapes += 1
            self.since = 0
        super().emit(code)


@_decodes
def test_a_faulted_trial_keeps_its_words(tmp_path):
    """A card that fails mid-payload: the log holds exactly the words sent before the fault, the
    escape and its high word last, and decodes to a `DecodeError` for the cut payload at its
    end, with no event invented from words never sent (W4)."""
    card = _CutInTrialNumber()
    session = _session(_spec(tmp_path, trials=3), card=card)

    with pytest.raises(RuntimeError, match="mid-payload"):
        session.run()

    words = _words(session.directory)
    assert words == card.codes and words[-2] == TRIAL_NUMBER
    events = _decoded([(row["at"], row["word"]) for row in _rows(session.directory)])
    assert events == _decoded([(0.0, word) for word in card.codes])
    assert events[-1][0] == "DecodeError" and events[-1][4] == "truncated TRIAL_NUMBER payload"
    numbered = [event for event in events if event[2] is not None and int(event[2]) == TRIAL_NUMBER]
    assert len(numbered) == 1, "the first trial's number, and no second one invented"


def test_no_file_is_opened_during_a_trials_frames(tmp_path, monkeypatch):
    """**Hot-path discipline** (Global Constraints): no file is opened while a trial's frames
    run; the words are written at the boundaries, and the log is still whole."""
    in_frames = [False]
    real_trial, real_open, real_path_open = taskd.run_trial, builtins.open, Path.open

    def run_trial(*args, **kwargs):
        in_frames[0] = True
        try:
            return real_trial(*args, **kwargs)
        finally:
            in_frames[0] = False

    def guarded(real):
        def opened(*args, **kwargs):
            if in_frames[0]:
                raise AssertionError(f"a file was opened in a trial's frames: {args[:1]}")
            return real(*args, **kwargs)
        return opened

    monkeypatch.setattr(taskd, "run_trial", run_trial)
    monkeypatch.setattr(builtins, "open", guarded(real_open))
    monkeypatch.setattr(Path, "open", guarded(real_path_open))
    session = _session(_spec(tmp_path, trials=3))

    session.run()
    monkeypatch.undo()

    assert _words(session.directory) == session.card.codes != []


def test_a_failed_write_is_said_once_and_the_session_goes_on(tmp_path, monkeypatch):
    """**Lab time never refuses an animal's session** (Global Constraints; Task 2's carry): a
    disk that refuses the log's writes stops nothing. The run finishes, the changes feed says so
    once, as a `warning` naming the file, however many boundaries fail; once the disk takes
    writes again the words held are written first, and every word is on disk, `n` unbroken."""
    real_append, failing = codelog._append, [True]

    def append(directory, text):
        if failing[0]:
            raise OSError(28, "No space left on device")
        real_append(directory, text)

    monkeypatch.setattr(codelog, "_append", append)
    session = _session(_spec(tmp_path, trials=3))

    session.run()

    said = [said for kind, _, _, said in session.controls
            if kind == "warning" and codelog.WORDS in said]
    assert len(said) == 1 and "No space left on device" in said[0], session.controls
    assert _rows(session.directory) == []
    failing[0] = False
    session.end()
    rows = _rows(session.directory)
    assert [row["word"] for row in rows] == session.card.codes
    assert [row["n"] for row in rows] == list(range(len(rows)))


# --- `wlx run` ----------------------------------------------------------------------------------


@_decodes
def test_wlx_run_writes_words(tmp_path, monkeypatch):
    """`wlx run` in process, as `tests/test_cli.py` drives it: the log exists, its words are the
    card's, and the run's end is in it -- the end's flush wrote what followed the last trial."""
    from test_cli import _hhmm, _run_args  # noqa: PLC0415 -- the one driver of `wlx run`

    seen: list[Session] = []
    real = taskd.Session.run

    def run(self):
        seen.append(self)
        return real(self)

    monkeypatch.setattr(taskd.Session, "run", run)
    assert main(_run_args(tmp_path, "--out-of-cage-at", _hhmm())) == 0

    (session,) = seen
    rows = _rows(session.directory)
    assert rows, "the file exists"
    assert [row["word"] for row in rows] == session.card.inner.codes
    events = _decoded([(row["at"], row["word"]) for row in rows])
    assert ("SimpleEvent", RUN_END_MARKER, None, None, None) in events, "the run's end is logged"


# --- `wlx taskd` --------------------------------------------------------------------------------


class _Wall:
    """The service's wall: `_sessions.WALL`, the instant `typed` departures are given from."""

    def __call__(self) -> float:
        return WALL


def _service(tmp_path) -> Service:
    """An in-process `wlx taskd` on `link.Simulated`, as `tests/test_service.py`'s `_service`."""
    subjects, tasks, root = tmp_path / "subjects", tmp_path / "tasks", tmp_path / "sessions"
    (subjects / "REFERENCE").mkdir(parents=True)
    shutil.copy("tasks/eight_hour_bounds.py", subjects / "REFERENCE" / "bounds.py")
    shutil.copy("tasks/reference_subject.py", subjects / "REFERENCE" / "settings.py")
    tasks.mkdir()
    shutil.copy("tasks/fixation_detection.py", tasks / "fixation_detection.py")
    root.mkdir()
    return Service(
        rig=RIG, rig_path=RIG_FILE, subjects=subjects, tasks=tasks,
        allocation=_load_allocation(Path("tasks/allocation.py")),
        allocation_path="tasks/allocation.py", root=root, link=Simulated(), seed=lambda: 7,
        wall_clock=_Wall(), sync_box=_sync.box(root),
    )


def _open() -> OpenSession:
    """A rig open: it names no number, which comes from the service's sync box (XC-460;
    `tests/_sync.py`, its first, `2027-01-14_01`)."""
    return OpenSession(
        by=BY, session_id="", animal="REFERENCE", deployment="rig_fixed",
        view="direct", session_kind="training", departure=typed(60), delivered_today=0.0,
        answer=None, amend_to=None, amend_reason="", accepted=OPEN_ACCEPTED,
    )


def test_wlx_taskd_writes_words_between_runs(tmp_path):
    """A head-fixed service session: its `HEAD_FIXED`, strobed as it opens, is on disk once the
    open's step has published, and a mark stamped between runs once the next step has."""
    service = _service(tmp_path)
    service.link.queue(_open())
    service.step()
    session = service.session
    assert _words(session.directory) == [HEAD_FIXED]
    assert session.card.inner.codes == [HEAD_FIXED]

    service.link.marks.append(4)
    service.step()

    assert _words(session.directory) == [HEAD_FIXED, MARK_CODE]
    assert session.card.inner.codes == [HEAD_FIXED, MARK_CODE]


# --- Review Focus 5: two threads, one log --------------------------------------------------------


class _Broken:
    """A pump that fails its first delivery: the run faults and leaves the head fixed, so
    `await_return` releases it on its own thread (`tests/test_taskd.py`'s pattern)."""

    def deliver(self, ml: float) -> None:
        raise RuntimeError("solenoid did not answer")


def test_await_returns_thread_and_end_write_each_word_once(tmp_path, monkeypatch):
    """**Review Focus 5.** `wlx run`'s waiter thread (`await_return`) releases the head and
    flushes at its publish while the main thread records the return, stamps a mark and ends the
    session. The waiter's first write is held open on an event while the main thread's word is
    sent, then let go as the main thread ends the session, which flushes too. Every word is
    written once: `n` runs 0..N-1 with no gap and no repeat, and the words are the card's.
    **And the `close` row is last** (the whole-build review's M4): the waiter's `closed` frame,
    held until `end` has returned and with a pair then due on the wall, writes no pair after
    it."""
    shift = [0.0]
    session = _session(_spec(tmp_path, trials=200), pump=_Broken(),
                       wall_clock=lambda: WALL_NOW + shift[0])
    with pytest.raises(RuntimeError, match="solenoid"):
        session.run()
    assert session.welfare.released_wall_at is None, "the fault left the head fixed"
    shift[0] = hostclock.PAIR_EVERY_S                  # a pair due at the waiter's first frame

    main_thread = threading.current_thread()
    in_write, go = threading.Event(), threading.Event()
    real_append = codelog._append

    def append(directory, text):
        if threading.current_thread() is not main_thread and not in_write.is_set():
            in_write.set()
            assert go.wait(5.0), "the main thread never let the waiter's write go"
        real_append(directory, text)

    monkeypatch.setattr(codelog, "_append", append)
    ended, after_end = threading.Event(), []
    real_lab_time = session._lab_time

    def lab_time() -> None:
        if (threading.current_thread() is not main_thread
                and session.welfare.returned_wall_at is not None):
            # The waiter's `closed` frame: held until `end` has returned, then with a pair due.
            assert ended.wait(5.0), "the main thread never ended the session"
            shift[0] += 2 * hostclock.PAIR_EVERY_S
            after_end.append(session.ended_wall_at)
        real_lab_time()

    monkeypatch.setattr(session, "_lab_time", lab_time)
    give_up, failed = threading.Event(), []

    def wait() -> None:
        try:
            session.await_return(give_up, heartbeat=0.01)
        except BaseException as exc:  # noqa: BLE001 -- handed to the main thread
            failed.append(exc)

    thread = threading.Thread(target=wait)
    thread.start()
    try:
        assert in_write.wait(5.0), "the waiter never flushed"
        assert session.welfare.released_wall_at is not None, "released before its flush"
        session.returned_to_cage(session.wall_now(), by=BY)
        session.stamp(3)
        go.set()
        session.end()
        ended.set()
        thread.join(5.0)
    finally:
        go.set()
        ended.set()
        give_up.set()
        thread.join(5.0)
    assert not thread.is_alive() and not failed, failed

    rows = _rows(session.directory)
    codes = session.card.inner.codes
    assert [row["n"] for row in rows] == list(range(len(codes)))
    assert [row["word"] for row in rows] == codes
    assert codes[-1] == MARK_CODE

    assert after_end and after_end[0] is not None, "the waiter's closed frame came after end"
    kinds = [json.loads(line)["kind"]
             for line in (session.directory / hostclock.CLOCK).read_text().splitlines()]
    assert kinds[-1] == "close" and kinds.count("close") == 1, kinds
