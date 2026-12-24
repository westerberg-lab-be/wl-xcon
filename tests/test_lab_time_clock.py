"""Each process's open, its pairs and its close (lab-time spec §3.2-§3.3, plan Task 4; XC-392,
XC-393): `xcon/clock.jsonl`, one row as each process opens, a pair at a boundary once
`hostclock.PAIR_EVERY_S` has passed on the anchored clock since its last row, and one row as it
ends, each with the host clock's state.

**Paths, not pieces** (spec §10): every claim goes through `Session.open`, `Session.resume`,
`Session.run` and `Session.end`, never through `hostclock.write_row` alone. The tests that need
the readers' real order (`hostclock.for_row`) are marked `real_host_clock`, which the suite's
fixture leaves alone, and clear `WLX_HOST_CLOCK`, which `tests/conftest.py` sets for
subprocesses and which would otherwise make every entry point read nothing."""

from __future__ import annotations

import errno
import itertools
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

import threading

from test_lab_time_words import (
    BY,
    MARK_CODE,
    VALUES,
    WALL_NOW,
    _CutInTrialNumber,
    _decoded,
    _decodes,
    _spec,
)
from wl_xcon import codelog, handoff, hostclock, resume, taskd
from wl_xcon.codes import TRIAL_END, TRIAL_START
from wl_xcon.dio import Simulated as Card
from wl_xcon.encode import TRIAL_NUMBER
from wl_xcon.link import ManualReward, Pause, Simulated, Stop
from wl_xcon.record import WELFARE_NOTES
from wl_xcon.taskd import RunSpec, Session
from wl_xcon.welfare import Simulated as Pump

#: `SESSION_RESUMED` and `MANUAL_REWARD` (`tasks/allocation.py`).
SESSION_RESUMED, MANUAL_REWARD = 4137, 4134


@pytest.fixture(autouse=True)
def _no_wl_clock(monkeypatch):
    """No wl-clock installed (XC-930), whatever this computer has; a test that wants one says so."""
    monkeypatch.setattr(hostclock, "installed", lambda: None)


def _lines(directory: Path, name: str) -> list[str]:
    path = Path(directory) / name
    return path.read_text().splitlines() if path.exists() else []


def _clock(directory: Path) -> list[dict]:
    return [json.loads(line) for line in _lines(directory, hostclock.CLOCK)]


def _settled(session: Session) -> None:
    """The open's reading waited for (`hostclock.Opening`), then a boundary, which puts it in."""
    assert session._opening._read.wait(5.0)
    session._lab_time()
    assert session._opening is None


def _words(directory: Path, process: int | None = None) -> list[dict]:
    rows = [json.loads(line) for line in _lines(directory, codelog.WORDS)]
    return [row for row in rows if process is None or row["process"] == process]


def _notes(directory: Path, kind: str | None = None) -> list[dict]:
    rows = [json.loads(line) for line in _lines(directory, WELFARE_NOTES)]
    return [row for row in rows if kind is None or row["kind"] == kind]


def _run(trials: int = 2) -> RunSpec:
    return RunSpec(task="tasks/fixation_detection.py", trials=trials, seed=2, values=dict(VALUES))


def _opened(tmp_path, *, link=None) -> Session:
    """Process 0: a `wlx taskd` session, opened (`tests/test_taskd.py`'s `_service_session`),
    its wall following its frames."""
    session = Session(_spec(tmp_path, task="", trials=0, values={}), card=Card(), pump=Pump(),
                      link=link or Simulated(), service=True)
    session.wall_clock = lambda: WALL_NOW + session.now()
    session.left_cage(at=WALL_NOW)
    session.head_fixed(at=session.wall_now())
    session.open(how="wlx taskd")
    return session


def _resumed(tmp_path, before: Session, *, card=None) -> Session:
    """The next process over `before`'s folder, resumed from its record a minute after
    `before`'s last reading (`tests/test_taskd.py`'s `_resumed`). `before` is left as it is: a
    process killed, its folder as it left it."""
    restoration = resume.read(before.directory, before.welfare.left_cage_wall_at)
    again = Session(_spec(tmp_path, task="", trials=0, values={}), card=card or Card(),
                    pump=Pump(), link=Simulated(), service=True)
    later = before.wall_now() - WALL_NOW + 60.0
    again.wall_clock = lambda: WALL_NOW + later + again.now()
    again.resume(restoration, by=BY, how="test")
    return again


def _warnings(session: Session) -> list[str]:
    return [said for kind, _, _, said in session.controls if kind == "warning"]


# --- the open -----------------------------------------------------------------------------------


def test_the_open_row(tmp_path):
    """The open's row: `at` and `host` read as one moment, `a1 = wall; host; a2 = wall`, its
    `opened` the `session opened` note's `now`, and the fixture's reading as its `sync`."""
    hosted = [False]

    def wall() -> float:
        return 10.2 if hosted[0] else 10.0

    def host() -> float:
        hosted[0] = True
        return 99.0

    session = Session(_spec(tmp_path), card=Card(), pump=Pump(), wall_clock=wall,
                      host_time=host)
    session.open()
    _settled(session)

    (row,) = _clock(session.directory)
    (note,) = _notes(session.directory, "session opened")
    assert list(row) == ["kind", "process", "at", "host", "spread", "sync", "opened"]
    assert (row["kind"], row["process"]) == ("open", 0)
    assert row["at"] == 10.1
    assert row["spread"] == pytest.approx(0.2)
    assert row["host"] == 99.0
    assert row["opened"] == session.opened_wall_at == note["now"] == 10.0
    assert row["sync"] == {"source": "test", "synchronized": True, "offset": None,
                           "error": None, "read_at": pytest.approx(10.2, abs=1.0)}
    assert row["sync"]["read_at"] >= 10.2, "when it was taken, on the thread"


def test_a_resume_is_process_1_joined_to_its_note(tmp_path):
    """**A resume numbers its process** (spec §3.2): 1 here, its `open.opened` the `session
    resumed` note's `now`, and its words -- `SESSION_RESUMED` first -- carry `process: 1` with
    `n` from 0 (Task 3's carry: until the resume numbered it, a resumed session wrote none)."""
    first = _opened(tmp_path)
    first.run(_run())
    again = _resumed(tmp_path, first)
    again.publish()

    opens = [row for row in _clock(again.directory) if row["kind"] == "open"]
    (note,) = _notes(again.directory, "session resumed")
    assert [row["process"] for row in opens] == [0, 1]
    assert opens[1]["opened"] == note["now"] == again.opened_wall_at
    words = _words(again.directory, 1)
    assert [row["word"] for row in words] == again.card.inner.codes != []
    assert words[0]["word"] == SESSION_RESUMED
    assert [row["n"] for row in words] == list(range(len(words)))


@_decodes
def test_two_resumes_after_a_cut_payload_number_and_decode(tmp_path):
    """**Review Focus 1.** A session resumed twice, its second process faulted mid-payload (its
    card raises between a `TRIAL_NUMBER` escape's words, so `run()`'s `finally` flushes, and the
    process is left as it is). Processes 0, 1 and 2 each count `n` from 0; process 1's words stop
    at the last word sent and decode under wl-preproc's `decode_stream` to a `DecodeError` at the
    cut, no event invented; process 2's `open.opened` is its `session resumed` row's `now`, and
    only it has a `close`. **A fault, not a kill**: a killed process runs no `finally` and loses
    the words since its last boundary (the whole-build review's I3),
    `test_a_killed_process_leaves_no_close_and_the_next_is_numbered`."""
    first = _opened(tmp_path)
    first.run(_run())
    cut = _CutInTrialNumber()
    second = _resumed(tmp_path, first, card=cut)
    with pytest.raises(RuntimeError, match="mid-payload"):
        second.run(_run(trials=3))
    third = _resumed(tmp_path, second)
    third.run(_run())
    third.end()
    directory = third.directory

    for process in (0, 1, 2):
        words = _words(directory, process)
        assert words and [row["n"] for row in words] == list(range(len(words))), process
    cut_rows = _words(directory, 1)
    assert [row["word"] for row in cut_rows] == cut.codes
    assert cut_rows[-2]["word"] == TRIAL_NUMBER, "the escape and its high word, sent last"
    events = _decoded([(row["at"], row["word"]) for row in cut_rows])
    assert events == _decoded([(0.0, word) for word in cut.codes])
    assert events[-1][0] == "DecodeError" and events[-1][4] == "truncated TRIAL_NUMBER payload"
    numbered = [event for event in events if event[2] is not None and int(event[2]) == TRIAL_NUMBER]
    assert len(numbered) == 1, "the first trial's number, and no second one invented"

    rows = _clock(directory)
    assert [(row["kind"], row["process"]) for row in rows] == [
        ("open", 0), ("open", 1), ("open", 2), ("close", 2)]
    resumed = _notes(directory, "session resumed")
    assert len(resumed) == 2
    assert rows[2]["opened"] == resumed[1]["now"] == third.opened_wall_at
    assert rows[1]["opened"] == resumed[0]["now"] == second.opened_wall_at


#: A process killed mid-trial (the whole-build review's I3): `_opened`'s session, on a card that
#: `os._exit`s as the second trial starts, so no `finally` runs. Before it dies it writes the
#: words the card was given and, for each flush, the words the log had taken by then.
_KILLED = r"""
import json, os, sys
from pathlib import Path

sys.path.insert(0, sys.argv[2])
import test_lab_time_clock as here
from wl_xcon import codelog
from wl_xcon.codes import TRIAL_START
from wl_xcon.dio import Simulated

flushed = []
real_flush = codelog.Timed.flush

def flush(self, directory, process):
    written = real_flush(self, directory, process)
    flushed.append(self.sent)
    return written

class Killed(Simulated):
    starts = 0

    def emit(self, code):
        super().emit(code)
        if code == TRIAL_START:
            Killed.starts += 1
            if Killed.starts == 2:
                Path(sys.argv[3]).write_text(json.dumps({"codes": self.codes, "flushed": flushed}))
                os._exit(9)

codelog.Timed.flush = flush
here.Card = Killed
session = here._opened(Path(sys.argv[1]))
session.run(here._run(trials=3))
raise SystemExit("the card was never killed")
"""


def test_a_killed_process_leaves_no_close_and_the_next_is_numbered(tmp_path):
    """**The whole-build review's I3.** A process killed mid-trial (`os._exit`, as SIGKILL, an
    OOM or a power cut would leave it) runs no `finally`: the words sent since its last boundary
    are lost, with no overflow row and no gap in `n`, because no flush follows. Its `clock.jsonl`
    has its `open` and no `close`, which is how a reader tells (the wl-preproc note); its words
    end at the last boundary's flush. The next resume is process 1, its `n` from 0."""
    script, side = tmp_path / "killed.py", tmp_path / "sent.json"
    script.write_text(_KILLED)
    root = Path(__file__).resolve().parents[1]
    # This checkout's `wl_xcon` first; and the killed process decodes nothing, so it does not
    # need wl-preproc, which `WLX_REQUIRE_PREPROC` would make its import of the helpers demand.
    env = {name: value for name, value in os.environ.items() if name != "WLX_REQUIRE_PREPROC"}
    env["PYTHONPATH"] = os.pathsep.join(filter(None, (str(root), env.get("PYTHONPATH"))))
    done = subprocess.run(
        [sys.executable, str(script), str(tmp_path), str(root / "tests"), str(side)],
        cwd=root, env=env, capture_output=True, text=True, timeout=300,
    )
    assert done.returncode == 9, done.stderr[-3000:]
    sent = json.loads(side.read_text())
    (directory,) = {path.parent for path in tmp_path.rglob(hostclock.CLOCK)}

    rows = _words(directory)
    assert all("lost" not in row for row in rows), "no overflow row tells of the loss"
    kept = sent["flushed"][-1]
    assert [row["word"] for row in rows] == sent["codes"][:kept], "words to the last boundary"
    assert 0 < kept < len(sent["codes"]), "and the words since it, lost"
    assert [row["n"] for row in rows] == list(range(kept)), "nor any gap in n"
    assert [(row["kind"], row["process"]) for row in _clock(directory)] == [("open", 0)], (
        "an open and no close: the sign of a killed process")

    restoration = resume.read(directory, WALL_NOW)
    again = Session(_spec(tmp_path, task="", trials=0, values={}), card=Card(), pump=Pump(),
                    link=Simulated(), service=True)
    again.wall_clock = lambda: WALL_NOW + 600.0 + again.now()
    again.resume(restoration, by=BY, how="test")
    again.publish()
    assert [(row["kind"], row["process"]) for row in _clock(directory)] == [
        ("open", 0), ("open", 1)]
    resumed = _words(directory, 1)
    assert resumed and [row["n"] for row in resumed] == list(range(len(resumed)))
    assert resumed[0]["word"] == SESSION_RESUMED


def test_a_torn_line_never_refuses_a_resume(tmp_path):
    """**Lab time never refuses an animal's session** (Global Constraints): a half line at the
    end of `clock.jsonl` and another at the end of `words.jsonl`, as a process killed mid-write
    leaves them. The resume goes ahead numbered from the largest readable row (0) plus 1, never
    from the torn rows' 9; the feed holds one `warning` naming each file and line; and the new
    process's rows start on lines of their own, so none is lost to the torn one."""
    first = _opened(tmp_path)
    first.run(_run())
    directory = first.directory
    clock_torn = len(_lines(directory, hostclock.CLOCK)) + 1
    words_torn = len(_lines(directory, codelog.WORDS)) + 1
    with open(directory / hostclock.CLOCK, "a", encoding="utf-8") as out:
        out.write('{"kind": "pair", "process": 9, "at": 17')
    with open(directory / codelog.WORDS, "a", encoding="utf-8") as out:
        out.write('{"process": 9, "n": 4')

    again = _resumed(tmp_path, first)
    again.publish()

    said = [why for why in _warnings(again)
            if hostclock.CLOCK in why or codelog.WORDS in why]
    assert len(said) == 2, said
    (clock_said,) = [why for why in said if hostclock.CLOCK in why]
    (words_said,) = [why for why in said if codelog.WORDS in why]
    # Each file is read from its end (the whole-build review's M6): the torn line is its last.
    assert f"line 1 from the end of {hostclock.CLOCK} " in clock_said
    assert f"line 1 from the end of {codelog.WORDS} " in words_said
    clock = _lines(directory, hostclock.CLOCK)
    words = _lines(directory, codelog.WORDS)
    assert clock[clock_torn - 1].startswith('{"kind": "pair", "process": 9')
    assert words[words_torn - 1] == '{"process": 9, "n": 4'
    after = [json.loads(line) for line in clock[clock_torn:]]
    assert [(row["kind"], row["process"]) for row in after] == [("open", 1)]
    resumed_words = [json.loads(line) for line in words[words_torn:]]
    assert [row["word"] for row in resumed_words] == again.card.inner.codes != []
    assert {row["process"] for row in resumed_words} == {1}
    assert [row["n"] for row in resumed_words] == list(range(len(resumed_words)))


# --- the pairs ----------------------------------------------------------------------------------


def test_one_pair_at_the_boundary_after_60_s(tmp_path, monkeypatch):
    """A wall that crosses 60 s inside the second trial (it steps by a minute as that trial's
    frames begin, and ticks a millisecond a read, so every instant is its own): exactly one
    `pair`, written at the boundary after that trial -- after its `TRIAL_END`, before the next
    trial's `TRIAL_START` -- and none inside any trial."""
    trials = [0]
    real = taskd.run_trial

    def run_trial(*args, **kwargs):
        trials[0] += 1
        return real(*args, **kwargs)

    monkeypatch.setattr(taskd, "run_trial", run_trial)
    ticks = itertools.count()

    def wall() -> float:
        return WALL_NOW + next(ticks) * 0.001 + (60.0 if trials[0] >= 2 else 0.0)

    session = Session(_spec(tmp_path, trials=4), card=Card(), pump=Pump(), wall_clock=wall)
    session.left_cage(at=WALL_NOW)
    session.head_fixed(at=session.wall_now())
    session.run()

    rows = _clock(session.directory)
    (opened,) = [row for row in rows if row["kind"] == "open"]
    (pair,) = [row for row in rows if row["kind"] == "pair"]
    words = _words(session.directory)
    starts = [row["at"] for row in words if row["word"] == TRIAL_START]
    ends = [row["at"] for row in words if row["word"] == TRIAL_END]
    assert len(starts) == len(ends) == 4
    assert starts[1] - opened["at"] < hostclock.PAIR_EVERY_S <= ends[1] - opened["at"], (
        "the wall crosses 60 s inside the second trial"
    )
    last_of_second = max(row["at"] for row in words if row["at"] <= ends[1])
    assert last_of_second == ends[1]
    assert ends[1] < pair["at"] < starts[2], "at the boundary after the second trial"
    assert not any(start < pair["at"] < end for start, end in zip(starts, ends))
    assert pair["process"] == 0 and pair["sync"]["source"] == "test"


class _PressAndStop(Simulated):
    """A link whose first paused wait moves the wall past a pair's due time and brings a
    manual reward and then a `Stop`, all for that one pass."""

    def __init__(self, jump: list, pump: Pump) -> None:
        super().__init__()
        self.jump, self.pump = jump, pump
        self.waits = 0
        self.before = None

    def idle(self, timeout: float) -> int:
        self.waits += 1
        if self.waits > 1:
            raise RuntimeError("a second paused pass: the Stop was not taken in the first")
        self.before = len(self.pump.delivered)
        self.jump[0] = hostclock.PAIR_EVERY_S + 1.0
        self.queue(ManualReward(by=BY))
        self.queue(Stop(by=BY))
        return super().idle(timeout)


@pytest.mark.real_host_clock
def test_a_pair_due_in_a_paused_pass_never_reads_chrony(tmp_path, monkeypatch):
    """**Review Focus 3.** A pause; then, in one paused pass, the wall past a pair's due time, a
    manual reward and a `Stop`. The reward is given and the session stops in that same pass,
    and the one `pair` written reads the kernel alone: `hostclock.chrony`, a spy that raises
    once the run is under way, is read for the open and the close and never in between."""
    monkeypatch.delenv(hostclock.ENV, raising=False)
    armed, asked = [False], []

    def chrony(read_at, *args, **kwargs):
        asked.append(armed[0])
        if armed[0]:
            raise AssertionError("chrony was read during a run")
        return hostclock.Reading("chrony", True, 0.0, 0.001, read_at)

    monkeypatch.setattr(hostclock, "chrony", chrony)
    monkeypatch.setattr(hostclock, "kernel",
                        lambda read_at: hostclock.Reading("kernel", True, None, 0.002, read_at))
    jump, pump, card = [0.0], Pump(), Card()
    # The steady clock the held reading's age is counted on follows the wall's jump.
    monkeypatch.setattr(hostclock, "_monotonic", lambda: jump[0])
    link = _PressAndStop(jump, pump)
    session = Session(_spec(tmp_path, trials=5), card=card, pump=pump, link=link,
                      wall_clock=lambda: WALL_NOW + session.now() + jump[0])
    session.left_cage(at=WALL_NOW)
    session.head_fixed(at=session.wall_now())
    ran = [0]

    def observe(condition, values, result) -> None:
        ran[0] += 1
        if ran[0] == 1:
            link.queue(Pause(by=BY))

    session.observe = observe
    session.open()
    armed[0] = True
    session.run()
    armed[0] = False

    assert link.waits == 1, "the session stopped in the pass the Stop came in"
    assert session.stop_kind == "operator"
    assert len(pump.delivered) == link.before + 1 and card.codes.count(MANUAL_REWARD) == 1
    (pair,) = [row for row in _clock(session.directory) if row["kind"] == "pair"]
    assert pair["sync"] == {"source": "chrony", "synchronized": True, "offset": None,
                            "error": 0.001, "read_at": pytest.approx(pair["at"] - jump[0])}, (
        "the open's chrony reading, held and taken, not read: its own instant, offset null")
    assert pair["at"] >= WALL_NOW + hostclock.PAIR_EVERY_S
    assert asked == [False], "chrony read for the open alone"

    session.end()
    assert asked == [False, False], "and for the close"
    assert _clock(session.directory)[-1]["sync"]["source"] == "chrony"


@pytest.mark.real_host_clock
def test_a_chronyd_that_stops_answering_turns_pairs_unsynchronized(tmp_path, monkeypatch):
    """**The whole-build review's I1, the path.** A session's pairs, a minute apart, through
    `Session.publish`, with chrony and the kernel on seams and the steady clock the test's. While
    chronyd answers, each pair carries chrony's reading held from the open (`source` chrony,
    chrony's bound). Then chronyd stops answering, mid-run, where no background reader reads
    again: once the held reading is `HELD_CHRONY_MAX_AGE_S` old the pairs read the kernel,
    whose `maxerror` chronyd no longer refreshes and the kernel grows by
    `KERNEL_MAXERROR_GROWTH` a second (Linux's `second_overflow`). From
    `STOPPED_DAEMON_SHOWS_WITHIN_S` after chronyd's last update every pair is not
    synchronized, its `error` the grown bound, long before the kernel's own `STA_UNSYNC` at
    16 s. No pair reads chrony."""
    monkeypatch.delenv(hostclock.ENV, raising=False)
    steady, stopped_at = [0.0], [None]
    monkeypatch.setattr(hostclock, "_monotonic", lambda: steady[0])
    chrony_asked = []

    def chrony(read_at, *args, **kwargs):
        chrony_asked.append(steady[0])
        if stopped_at[0] is not None:
            return hostclock.Reading("chrony", None, None, None, read_at)
        return hostclock.Reading("chrony", True, 2e-4, 5e-3, read_at)

    def adjtimex():
        # chronyd writes `maxerror` as it updates the clock (chrony's `set_sync_status`); once
        # it stops, the kernel adds `MAXFREQ` a second to it (Linux's `second_overflow`).
        since = 0.0 if stopped_at[0] is None else steady[0] - stopped_at[0]
        return 0, 0, 0, round(5000 + since * hostclock.KERNEL_MAXERROR_GROWTH * 1e6), 800

    real_kernel = hostclock.kernel
    monkeypatch.setattr(hostclock, "chrony", chrony)
    monkeypatch.setattr(hostclock, "kernel", lambda read_at: real_kernel(read_at, call=adjtimex))
    session = Session(_spec(tmp_path, task="", trials=0, values={}, bounds=_far_bounds()),
                      card=Card(), pump=Pump(), link=Simulated(), service=True)
    jump = [0.0]
    session.wall_clock = lambda: WALL_NOW + session.now() + jump[0]
    session.left_cage(at=WALL_NOW)
    session.head_fixed(at=session.wall_now())
    session.open(how="wlx taskd")
    assert chrony_asked == [0.0]

    step = hostclock.PAIR_EVERY_S
    for minute in range(1, 41):
        steady[0] = jump[0] = minute * step
        if minute == 2:
            stopped_at[0] = steady[0]
        session.publish()

    rows = _clock(session.directory)
    opened, pairs = rows[0], [row for row in rows if row["kind"] == "pair"]
    assert len(pairs) == 40 and chrony_asked == [0.0], "every pair taken, none read chrony"
    for minute, pair in enumerate(pairs, start=1):
        sync, now = pair["sync"], minute * step
        assert sync["offset"] is None, minute
        if now <= hostclock.HELD_CHRONY_MAX_AGE_S:
            assert (sync["source"], sync["synchronized"], sync["error"]) == ("chrony", True, 5e-3)
            assert sync["read_at"] == pytest.approx(pair["at"] - now), "its own instant"
            assert sync["read_at"] == pytest.approx(opened["sync"]["read_at"], abs=1e-3)
        else:
            assert sync["source"] == "kernel", minute
            grown = 5e-3 + (now - stopped_at[0]) * hostclock.KERNEL_MAXERROR_GROWTH
            assert sync["error"] == pytest.approx(grown, abs=1e-6), minute
        if now - stopped_at[0] >= hostclock.STOPPED_DAEMON_SHOWS_WITHIN_S:
            assert sync["synchronized"] is False, minute
    assert pairs[-1]["sync"]["synchronized"] is False
    assert 40 * step - stopped_at[0] >= hostclock.STOPPED_DAEMON_SHOWS_WITHIN_S, "it was reached"
    assert hostclock.STOPPED_DAEMON_SHOWS_WITHIN_S == 2000.0
    assert hostclock.KERNEL_MAXERROR_GROWTH == 500e-6


@pytest.mark.real_host_clock
def test_a_pair_is_written_while_a_chrony_read_is_under_way(tmp_path, monkeypatch):
    """**A pair never waits on chrony** (I1's ruling), on the path: while `wlx taskd`'s
    background reader is held inside `chronyc` on its own thread, a boundary's pair is written
    at once, from the reading held before (the open's)."""
    monkeypatch.delenv(hostclock.ENV, raising=False)
    monkeypatch.setattr(hostclock, "_monotonic", lambda: 0.0)
    inside, go, calls = threading.Event(), threading.Event(), []

    def chrony(read_at, *args, **kwargs):
        calls.append(threading.current_thread().name)
        if len(calls) > 1:
            inside.set()
            assert go.wait(5.0), "the test never let chronyc answer"
        return hostclock.Reading("chrony", True, 2e-4, 5e-3, read_at)

    monkeypatch.setattr(hostclock, "chrony", chrony)
    monkeypatch.setattr(hostclock, "kernel", hostclock.unread)
    session, jump = _moved(tmp_path)
    _settled(session)
    reader = threading.Thread(target=hostclock.for_warning, args=(WALL_NOW,), name="reader")
    reader.start()
    try:
        assert inside.wait(5.0)
        jump[0] = hostclock.PAIR_EVERY_S
        boundary = threading.Thread(target=session.publish)
        boundary.start()
        boundary.join(5.0)
        waited = boundary.is_alive()
    finally:
        go.set()
        reader.join(5.0)
        boundary.join(5.0)
    assert not waited, "the boundary waited on chronyc"
    assert calls == ["wlx open's host clock", "reader"], "the open's read, then the reader's; no pair's"
    kinds = [(row["kind"], row["sync"]["source"]) for row in _clock(session.directory)]
    assert kinds == [("open", "chrony"), ("pair", "chrony")]


def _far_bounds():
    """`_bounds` with an out-of-cage ceiling past the 40 minutes a test runs its wall."""
    from test_lab_time_words import _bounds

    return _bounds(out_of_cage=100_000.0)


# --- the close ----------------------------------------------------------------------------------


def test_the_close_is_last(tmp_path, monkeypatch):
    """`end` writes `close` after the last word flush, as the last row. A process abandoned
    without `end` (a kill, its folder left as it is) has no `close`, and the next resume's
    `open` follows its last row."""
    first = _opened(tmp_path)
    first.run(_run())
    again = _resumed(tmp_path, first)
    again.stamp(3)
    order = []
    real_append, real_row = codelog._append, hostclock.write_row

    def append(directory, text):
        order.append("words")
        real_append(directory, text)

    def write_row(directory, kind, *args, **kwargs):
        order.append(kind)
        return real_row(directory, kind, *args, **kwargs)

    monkeypatch.setattr(codelog, "_append", append)
    monkeypatch.setattr(hostclock, "write_row", write_row)
    again.end()

    assert order == ["words", "close"]
    rows = _clock(again.directory)
    assert [(row["kind"], row["process"]) for row in rows] == [
        ("open", 0), ("open", 1), ("close", 1)]
    words = _words(again.directory, 1)
    assert words[-1]["word"] == MARK_CODE
    assert rows[-1]["at"] >= words[-1]["at"]


@pytest.mark.real_host_clock
def test_a_hanging_chronyc_never_holds_the_welfare_note(tmp_path, monkeypatch):
    """**Review Focus 2.** A `chronyc` on `PATH` that sleeps far past `CHRONY_TIMEOUT_S` (0.2 s
    here), `for_row` real and the kernel reading nothing. The open's and the end's welfare notes
    are on disk before chrony is asked; each read is cut off at the bound, so its row's `sync`
    is unknown with its source named; and the open and the end complete."""
    monkeypatch.delenv(hostclock.ENV, raising=False)
    binary = tmp_path / "bin"
    binary.mkdir()
    fake = binary / "chronyc"
    fake.write_text("#!/bin/sh\nexec sleep 30\n")
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", f"{binary}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setattr(hostclock, "CHRONY_TIMEOUT_S", 0.2)
    monkeypatch.setattr(hostclock, "kernel", hostclock.unread)
    real_chrony, notes_then, cut_at = hostclock.chrony, [], []

    def run(*args, **kwargs):
        try:
            return subprocess.run(*args, **kwargs)
        except subprocess.TimeoutExpired as expired:
            cut_at.append(expired.timeout)
            raise

    def chrony(read_at, *args, **kwargs):
        notes_then.append([row["kind"] for row in _notes(session.directory)])
        return real_chrony(read_at, run=run)

    monkeypatch.setattr(hostclock, "chrony", chrony)
    session = Session(_spec(tmp_path), card=Card(), pump=Pump(), wall_clock=lambda: WALL_NOW)

    began = time.monotonic()
    session.open()
    assert time.monotonic() - began < 30, "the open did not wait for chronyc's sleep"
    _settled(session)

    assert notes_then == [["session opened"]]
    assert cut_at == [0.2], "the fake chronyc ran, and was cut off at the bound"
    (row,) = _clock(session.directory)
    assert row["sync"]["source"] == "none" and row["sync"]["synchronized"] is None
    assert session._process == 0 and (session.directory / "config.json").exists()

    session.end()
    assert notes_then[-1] == ["session opened", "session ended"]
    assert cut_at == [0.2, 0.2]
    close = _clock(session.directory)[-1]
    assert close["kind"] == "close" and close["sync"]["source"] == "none"
    assert session.ended_wall_at is not None


@pytest.mark.real_host_clock
def test_a_hanging_wl_clock_never_holds_the_welfare_note(tmp_path, monkeypatch):
    """**The path** (XC-930): a wl-clock that hangs is asked only once the open's and the end's
    welfare notes are on disk; chrony then gives the state, and each row says wl-clock gave no
    answer. A pair in the run asks neither."""
    monkeypatch.delenv(hostclock.ENV, raising=False)
    fake = tmp_path / "wl-clock"
    fake.write_text("#!/bin/sh\nexec sleep 30\n")
    fake.chmod(0o755)
    monkeypatch.setattr(hostclock, "installed", lambda: str(fake))
    monkeypatch.setattr(hostclock, "WL_CLOCK_TIMEOUT_S", 0.2)
    real_wl_clock, notes_then = hostclock.wl_clock, []

    def wl_clock(read_at, program):
        notes_then.append([row["kind"] for row in _notes(session.directory)])
        return real_wl_clock(read_at, program)

    monkeypatch.setattr(hostclock, "wl_clock", wl_clock)
    monkeypatch.setattr(hostclock, "chrony",
                        lambda read_at: hostclock.Reading("chrony", True, 2e-4, 5e-3, read_at))
    jump = [0.0]
    session = Session(_spec(tmp_path), card=Card(), pump=Pump(),
                      wall_clock=lambda: WALL_NOW + jump[0])
    session.open()
    _settled(session)
    jump[0] = hostclock.PAIR_EVERY_S
    session._pair()
    assert notes_then == [["session opened"]], "the pair asked nothing"
    session.end()
    assert notes_then == [["session opened"], ["session opened", "session ended"]]

    rows = _clock(session.directory)
    assert [row["kind"] for row in rows] == ["open", "pair", "close"]
    for row in rows:
        sync = row["sync"]
        assert (sync["source"], sync["synchronized"]) == ("chrony", True)
        assert (sync["verdict"], sync["reason"]) == ("unknown", "wl-clock gave no answer")
        assert ("wl_clock_report" in sync) == (row["kind"] != "pair")


# --- an open's reading, off the command path (XC-930) ----------------------------------------------


class _Hang:
    """`hostclock.for_row`, an open's held until `go` is set, on whatever thread asks; `inside` is
    set as it is asked. A close is answered at once."""

    def __init__(self, monkeypatch) -> None:
        self.inside, self.go, self.answered = threading.Event(), threading.Event(), []
        monkeypatch.setattr(hostclock, "for_row", self)

    def __call__(self, kind, read_at):
        if kind == "open":
            self.inside.set()
            self.go.wait(20.0)
            self.answered.append(read_at)
        return hostclock.Reading("wl-clock", True, -4e-7, 2e-5, read_at,
                                 hostclock.Judged("ok", "following", "locked", report={"k": kind}))


@pytest.fixture
def hang(monkeypatch):
    """wl-clock installed, and hanging at an open."""
    monkeypatch.setattr(hostclock, "installed", lambda: "/opt/wl-clock")
    monkeypatch.delenv(hostclock.ENV, raising=False)
    monkeypatch.setattr(hostclock, "kernel",
                        lambda at: hostclock.Reading("kernel", True, None, 4e-3, at))
    held = _Hang(monkeypatch)
    yield held
    held.go.set()


#: What an open's row says of the clock until its reading comes.
_NOT_YET = {"source": "kernel", "synchronized": True, "offset": None, "error": 4e-3,
            "verdict": "unknown", "reason": "wl-clock had not answered when this row was written",
            "state": None, "offset_ns": None, "bound_ns": None, "wl_clock": None,
            "wl_clock_report": None}


def _said(row) -> dict:
    return {key: value for key, value in row["sync"].items() if key != "read_at"}


def test_an_open_row_is_there_at_once_and_its_reading_is_put_in_it(tmp_path, hang):
    """The row is on disk, whole, as the open returns; boundaries go on beside the reader; and the
    first after its answer puts the reading in that same row: one row, in its place before the pair
    written meanwhile, its `at`, `host`, `spread` and `opened` as they were."""
    session, jump = _moved(tmp_path)
    assert hang.inside.wait(5.0) and hang.answered == []
    (first,) = _clock(session.directory)
    assert _said(first) == _NOT_YET and first["opened"] == session.opened_wall_at
    session.publish()
    assert _clock(session.directory) == [first]
    jump[0] = hostclock.PAIR_EVERY_S
    session.publish()                                   # a pair, the reader still held
    assert hang.answered == [] and [row["kind"] for row in _clock(session.directory)] == [
        "open", "pair"]
    hang.go.set()
    _settled(session)
    opened, pair = _clock(session.directory)
    assert (opened["sync"]["source"], opened["sync"]["verdict"]) == ("wl-clock", "ok")
    assert opened["sync"]["wl_clock_report"] == {"k": "open"}
    assert opened["sync"]["read_at"] == hang.answered[0] >= first["sync"]["read_at"]
    assert {**opened, "sync": None} == {**first, "sync": None} and pair["kind"] == "pair"
    before = (session.directory / hostclock.CLOCK).read_bytes()
    session.publish()
    assert (session.directory / hostclock.CLOCK).read_bytes() == before, "once"


def test_a_close_before_the_reading_keeps_the_first_row(tmp_path, hang):
    """`end` while the open's reading is still held: the close is written with its own, never waiting
    for the open's, and what comes later changes nothing."""
    session = _opened(tmp_path)
    assert hang.inside.wait(5.0)
    opening = session._opening
    session.end()
    assert hang.answered == [], "the close did not wait for the open's reading"
    opened, close = _clock(session.directory)
    assert (opened["kind"], _said(opened)) == ("open", _NOT_YET)
    assert (close["kind"], close["sync"]["verdict"]) == ("close", "ok")
    before = (session.directory / hostclock.CLOCK).read_bytes()
    hang.go.set()
    assert opening._read.wait(5.0)
    session._lab_time()
    assert (session.directory / hostclock.CLOCK).read_bytes() == before, "nothing after the close"


def test_a_close_after_the_reading_and_before_a_boundary_puts_it_in(tmp_path, hang):
    session = _opened(tmp_path)
    hang.go.set()
    assert session._opening._read.wait(5.0)
    session.end()
    assert [(row["kind"], row["sync"]["wl_clock_report"]) for row in _clock(session.directory)] == [
        ("open", {"k": "open"}), ("close", {"k": "close"})]


def _full(monkeypatch, kind: str) -> None:
    """The disk full for a clock row of `kind`, and for no other."""
    append = codelog.append_lines

    def full(path, text):
        if f'"kind": "{kind}"' in text:
            raise OSError(errno.ENOSPC, "No space left on device")
        return append(path, text)

    monkeypatch.setattr(codelog, "append_lines", full)


def test_a_close_that_could_not_be_written_ends_the_log_too(tmp_path, hang, monkeypatch):
    """The `close` row lost to a full disk while the open's reading is still held: what comes after
    `end` changes nothing, the disk writable again or not."""
    session = _opened(tmp_path)
    assert hang.inside.wait(5.0)
    opening = session._opening
    _full(monkeypatch, "close")
    session.end()
    before = (session.directory / hostclock.CLOCK).read_bytes()
    assert [row["kind"] for row in _clock(session.directory)] == ["open"]
    hang.go.set()
    assert opening._read.wait(5.0)
    session.publish()
    session._lab_time()
    assert (session.directory / hostclock.CLOCK).read_bytes() == before


def no_new_thread(monkeypatch, named: str) -> list:
    """A computer that can start no more threads, for the one `named` (`pthread_create` failing); the
    list holds each try."""
    start, tried = threading.Thread.start, []

    def refused(self):
        if self.name == named:
            tried.append(self.name)
            raise RuntimeError("can't start new thread")
        return start(self)

    monkeypatch.setattr(threading.Thread, "start", refused)
    return tried


def test_an_open_whose_reader_cannot_start_keeps_its_first_row(tmp_path, hang, monkeypatch):
    """Lab time never refuses a session: the open goes on, its row as first written, and so do its
    boundaries and its close."""
    tried = no_new_thread(monkeypatch, "wlx open's host clock")
    session = _opened(tmp_path)
    assert len(tried) == 1
    session.publish()
    assert session._opening is None, "nothing more is awaited"
    session.end()
    opened, close = _clock(session.directory)
    assert (opened["kind"], _said(opened), close["kind"]) == ("open", _NOT_YET, "close")
    assert hang.answered == []


def test_a_row_written_as_the_open_is_replaced_is_never_lost(tmp_path, hang, monkeypatch):
    """Another thread's row begun once the file has been read, before the new one is renamed over it:
    it waits, and is there after."""
    session = _opened(tmp_path)
    hang.go.set()
    assert session._opening._read.wait(5.0)
    replace, writers = hostclock._replace, []

    def slowly(path, held):
        writer = threading.Thread(target=lambda: hostclock.write_row(
            session.directory, "pair", 0, wall_now=time.time, host_time=time.time))
        writers.append(writer)
        writer.start()
        writer.join(0.5)                                # long enough to write it, were it not held
        replace(path, held)

    monkeypatch.setattr(hostclock, "_replace", slowly)
    _settled(session)
    (writer,) = writers
    writer.join(5.0)
    assert [(row["kind"], row["sync"]["verdict"]) for row in _clock(session.directory)] == [
        ("open", "ok"), ("pair", "ok")]


def test_the_new_log_is_on_the_disk_before_it_is_renamed(tmp_path, hang, monkeypatch):
    """Else a power cut after the rename can leave an empty log."""
    session = _opened(tmp_path)
    synced, renamed = {}, []
    fsync, replace = os.fsync, os.replace

    def syncs(fd):
        fsync(fd)
        synced[os.fstat(fd).st_ino] = os.fstat(fd).st_size

    def renames(source, target):
        if Path(target).name == hostclock.CLOCK:
            stat = os.stat(source)
            renamed.append((synced.get(stat.st_ino), stat.st_size))
        replace(source, target)

    monkeypatch.setattr(os, "fsync", syncs)
    monkeypatch.setattr(os, "replace", renames)
    hang.go.set()
    _settled(session)
    ((on_disk, size),) = renamed
    assert on_disk == size == (session.directory / hostclock.CLOCK).stat().st_size


_KILLED_AS_REPLACED = """
import os, signal, sys, threading
from pathlib import Path
sys.path.insert(0, sys.argv[2])
import test_lab_time_clock as here
from wl_xcon import hostclock

go = threading.Event()
def for_row(kind, read_at):
    if kind == "open":
        go.wait()
    return hostclock.Reading("wl-clock", True, 0.0, 1e-5, read_at,
                             hostclock.Judged("ok", "following", "locked", report={"k": kind}))
hostclock.installed = lambda: "/opt/wl-clock"
hostclock.for_row = for_row
os.environ.pop(hostclock.ENV, None)
session, jump = here._moved(Path(sys.argv[1]))
for i in (1, 2, 3):
    jump[0] = i * hostclock.PAIR_EVERY_S
    session.publish()

def die(*_):
    os.kill(os.getpid(), signal.SIGKILL)

if sys.argv[3] == "half written":
    def half(path, mode):
        out = open(path, mode)
        out.write((session.directory / hostclock.CLOCK).read_bytes()[:300])
        out.flush()
        die()
    hostclock.open = half
elif sys.argv[3] == "written":
    os.replace = die
else:
    renames = os.replace
    os.replace = lambda source, target: (renames(source, target), die())
go.set()
session._opening._read.wait(30)
session.publish()
raise SystemExit("never killed")
"""


@pytest.mark.parametrize("when, verdict", [("half written", "unknown"), ("written", "unknown"),
                                           ("renamed", "ok")])
def test_a_process_killed_as_the_open_is_replaced_loses_no_row(tmp_path, when, verdict):
    """SIGKILL at each step of the replacement, three pairs already in the log: the four rows whole and
    in order, the first in one form or the other; the temporary file one that `handoff` knows for our
    own and removes; and the next process is number 1."""
    script = tmp_path / "killed.py"
    script.write_text(_KILLED_AS_REPLACED)
    root = Path(__file__).resolve().parents[1]
    env = {name: value for name, value in os.environ.items() if name != "WLX_REQUIRE_PREPROC"}
    env["PYTHONPATH"] = os.pathsep.join(filter(None, (str(root), env.get("PYTHONPATH"))))
    done = subprocess.run([sys.executable, str(script), str(tmp_path), str(root / "tests"), when],
                          cwd=root, env=env, capture_output=True, text=True, timeout=300)
    assert done.returncode == -signal.SIGKILL, done.stderr[-3000:]
    (directory,) = {path.parent for path in tmp_path.rglob(hostclock.CLOCK)}
    rows = _clock(directory)
    assert [row["kind"] for row in rows] == ["open", "pair", "pair", "pair"]
    assert rows[0]["sync"]["verdict"] == verdict
    left = [path.name for path in directory.glob(".*")]
    assert len(left) == (0 if when == "renamed" else 1)
    handoff._tidied(directory, time.time)
    assert not list(directory.glob(".*")), left
    assert hostclock.next_process(directory) == (1, [])


_KILLED_AT_OPEN = """
import os, sys, threading
from pathlib import Path
sys.path.insert(0, sys.argv[2])
import test_lab_time_clock as here
from wl_xcon import hostclock

inside = threading.Event()
def for_row(kind, read_at):
    inside.set()
    threading.Event().wait()
hostclock.installed = lambda: "/opt/wl-clock"
hostclock.for_row = for_row
os.environ.pop(hostclock.ENV, None)
here._opened(Path(sys.argv[1]))
assert inside.wait(30)
os._exit(9)
"""


def test_a_process_killed_before_the_reading_leaves_one_row(tmp_path):
    """`os._exit` while the open's reading is awaited, as a SIGKILL or a power cut: one `open` row, its
    clock plainly unknown to wl-clock, no temporary file; and the resume is process 1, its own row
    after it."""
    script = tmp_path / "killed.py"
    script.write_text(_KILLED_AT_OPEN)
    root = Path(__file__).resolve().parents[1]
    env = {name: value for name, value in os.environ.items() if name != "WLX_REQUIRE_PREPROC"}
    env["PYTHONPATH"] = os.pathsep.join(filter(None, (str(root), env.get("PYTHONPATH"))))
    done = subprocess.run([sys.executable, str(script), str(tmp_path), str(root / "tests")],
                          cwd=root, env=env, capture_output=True, text=True, timeout=300)
    assert done.returncode == 9, done.stderr[-3000:]
    (directory,) = {path.parent for path in tmp_path.rglob(hostclock.CLOCK)}
    (row,) = _clock(directory)
    assert (row["kind"], row["process"], row["sync"]["reason"]) == (
        "open", 0, "wl-clock had not answered when this row was written")
    assert not list(directory.glob(".*"))

    again = Session(_spec(tmp_path, task="", trials=0, values={}), card=Card(), pump=Pump(),
                    link=Simulated(), service=True)
    again.wall_clock = lambda: WALL_NOW + 600.0 + again.now()
    again.resume(resume.read(directory, WALL_NOW), by=BY, how="test")
    _settled(again)
    assert [(r["kind"], r["process"]) for r in _clock(directory)] == [("open", 0), ("open", 1)]
    assert _clock(directory)[0] == row


def test_a_reading_that_cannot_be_put_in_leaves_the_first_row(tmp_path, hang, monkeypatch):
    """A disk that refuses the replacement: said once, the row as first written, nothing left beside
    it, and the session goes on."""
    session, jump = _moved(tmp_path)
    before = (session.directory / hostclock.CLOCK).read_bytes()
    hang.go.set()
    assert session._opening._read.wait(5.0)

    def full(*args):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(hostclock.os, "replace", full)
    session.publish()
    session.publish()
    monkeypatch.undo()
    assert (session.directory / hostclock.CLOCK).read_bytes() == before
    assert not list(session.directory.glob(".*"))
    said = [why for why in _warnings(session) if "open row stands without it" in why]
    assert len(said) == 1 and "No space left" in said[0]


def test_a_torn_line_before_it_is_left_as_it_is(tmp_path, hang):
    """The file is replaced in bytes: a line a kill left torn inside a character is kept."""
    first = _opened(tmp_path)
    with open(first.directory / hostclock.CLOCK, "ab") as out:
        out.write(b'{"kind": "pair", "x": "\xe2\x80')
    again = _resumed(tmp_path, first)
    hang.go.set()
    _settled(again)
    lines = (again.directory / hostclock.CLOCK).read_bytes().splitlines()
    assert len(lines) == 3 and lines[1] == b'{"kind": "pair", "x": "\xe2\x80'
    assert json.loads(lines[2])["sync"]["verdict"] == "ok"


# --- what never stops a session --------------------------------------------------------------------


def _moved(tmp_path) -> tuple[Session, list]:
    """Process 0, opened, on a wall that follows its frames plus `jump[0]`, which the test moves."""
    jump = [0.0]
    session = _opened(tmp_path)
    session.wall_clock = lambda: WALL_NOW + session.now() + jump[0]
    return session, jump


def test_a_pair_never_waits_on_the_close_nor_follows_it(tmp_path):
    """A boundary whose pair is due while the clock log is held -- as `end` holds it through its
    chrony read, while `wlx run`'s waiter thread publishes -- leaves the pair and goes on at once,
    never waiting. Once `end` has written the `close`, no pair is written after it, however
    late."""
    session, jump = _moved(tmp_path)
    jump[0] = hostclock.PAIR_EVERY_S
    session._clock_lock.acquire()
    boundary = threading.Thread(target=session.publish)
    try:
        boundary.start()
        boundary.join(5.0)
        waited = boundary.is_alive()
    finally:
        session._clock_lock.release()
        boundary.join(5.0)
    assert not waited, "the boundary waited on the clock log"
    assert [row["kind"] for row in _clock(session.directory)] == ["open"]

    session.publish()
    session.end()
    jump[0] += 2 * hostclock.PAIR_EVERY_S
    session.publish()

    assert [row["kind"] for row in _clock(session.directory)] == ["open", "pair", "close"]


def test_a_failed_clock_write_is_said_once_and_the_session_goes_on(tmp_path, monkeypatch):
    """**Lab time never refuses an animal's session** (Global Constraints): a disk that refuses
    `clock.jsonl` stops nothing. The open completes; the changes feed says so once, as a
    `warning` naming the file, however many rows fail, and again for a later outage; a failed
    row's next pair is due a minute after the try; the rows once the disk takes them are
    written, the close last."""
    real, failing = codelog.append_lines, [True]

    def append_lines(path, text):
        if failing[0] and Path(path).name == hostclock.CLOCK:
            raise OSError(28, "No space left on device")
        real(path, text)

    monkeypatch.setattr(codelog, "append_lines", append_lines)
    session, jump = _moved(tmp_path)

    def said() -> list[str]:
        return [why for why in _warnings(session) if hostclock.CLOCK in why]

    assert session._process == 0 and len(_notes(session.directory, "session opened")) == 1
    assert len(said()) == 1 and "No space left on device" in said()[0]
    jump[0] = hostclock.PAIR_EVERY_S
    session.publish()
    assert len(said()) == 1, "the second failed row is not said again"
    failing[0] = False
    jump[0] = 1.5 * hostclock.PAIR_EVERY_S
    session.publish()
    assert _clock(session.directory) == [], "due a minute after the failed try, not before"
    jump[0] = 2 * hostclock.PAIR_EVERY_S
    session.publish()
    failing[0] = True
    jump[0] = 3 * hostclock.PAIR_EVERY_S
    session.publish()
    assert len(said()) == 2, "a later outage is said again"
    failing[0] = False
    session.end()

    rows = _clock(session.directory)
    assert [(row["kind"], row["process"]) for row in rows] == [("pair", 0), ("close", 0)]
    assert session.ended_wall_at is not None
