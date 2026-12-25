"""**A `taskd.Session` as one animal's lane of a kiosk session** (the kiosk plan's Task 4; its Calls
1-4; the design's §5.2): a session whose `SessionSpec.lane` names its animal writes under that
animal's folder, shares the kiosk's card, word log, clock and trial counter and writes no log of
its own, and runs a trial at a time as a generator (`Session.trials`) the kiosk resumes when that
animal is at the screen, parked between with its state untouched. `Session.run` drives the same
generator and plays as it did before (`test_run_behaves_as_before`). A trial ends on the frame
the kiosk's hook raises `run.Interrupted`, as `animal_changed` or `left`."""

from __future__ import annotations

import itertools
import json
import re
from pathlib import Path

import pytest

import _sessions
import _unchanged
from _rig import DIRECT
from wl_xcon import codelog, task as tasks
from wl_xcon.actor import Box
from wl_xcon.bounds import Bounds, Ceiling, Floor
from wl_xcon.cli import _load_task
from wl_xcon.check import SETTLE_SWALLOWS_HOLD
from wl_xcon.codes import PROVISIONAL, TRIAL_END
from wl_xcon.dio import Simulated as Card
from wl_xcon.encode import TRIAL_NUMBER, words_for
from wl_xcon.link import SetParameter, Simulated
from wl_xcon.photometry import SRGB
from wl_xcon.run import Interrupted, Scripted
from wl_xcon.scheduler import EVERY_TRIAL
from wl_xcon.task import (
    FIXATION_SETTLE,
    Block,
    Condition,
    Family,
    Outcome,
    SaccadeTo,
    Staircase,
    staircase_verdict,
)
from wl_xcon.taskd import Session, SessionSpec, Turn
from wl_xcon.welfare import Deployment, Simulated as Pump

SID = "2027-01-14_01"
WALL = 1_800_000_000.0
FRAMES = 240
JAKE = Box("jake")
SEARCH = "tasks/visual_search.py"
((RED, GREEN, _),) = [p.choices for p in _load_task(Path(SEARCH)).params
                      if p.name == "target_appearance"]
#: `visual_search`'s starting values but its set size, which the lane's staircase gives.
SEARCHED = {**{name: value for name, value in _sessions.SEARCH_VALUES.items()
               if name != "set_size"},
            "target_appearance": RED, "distractor_appearance": GREEN}
#: A ring of 4 to 12 objects, easiest first.
CROWD = (4, 6, 8, 10, 12)
#: A frame of a scripted `visual_search` trial after its array is on and before its answer.
AFTER_THE_ARRAY = 95
#: `codes.py`'s `TRIAL_ABORT` marker, which the two new outcomes strobe.
TRIAL_ABORT = 36
#: An assignment as `assignment.recorded` writes one: what the lane's `config.json` holds.
ASSIGNED = {"task": "visual_search.py", "plan": None, "start_block": None, "values": {},
            "acknowledged": [], "approved_by": {"kind": "box", "name": "jake"},
            "approved_at": "2027-01-14T09:00:00+01:00", "version": 3}


class _Clock:
    """The kiosk's anchored clock, as a lane is given it: a constant wall that counts its reads."""

    def __init__(self) -> None:
        self.reads = 0

    def now(self) -> float:
        self.reads += 1
        return WALL


class _Kiosk:
    """What a kiosk shares with its lanes: one card under one word log, one clock, one counter."""

    def __init__(self) -> None:
        self.card = Card()
        self.clock = _Clock()
        self.words = codelog.Timed(self.card, clock=self.clock.now, capacity=4096)
        self.counter = itertools.count(1)
        self.pump = Pump()

    def next_index(self) -> int:
        return next(self.counter)


class _Drained(Simulated):
    """A link that queues `script[n]` as the `n`th drain begins, as `test_staircase`'s does."""

    def __init__(self, script=None):
        super().__init__()
        self.script, self.drains = dict(script or {}), 0

    def drain(self) -> list:
        self.drains += 1
        assert self.drains <= 200, "the lane is not ending"
        for command in self.script.get(self.drains, ()):
            self.queue(command)
        return super().drain()


def _search_trial(kind: str, values: dict) -> Scripted:
    """One `visual_search` trial: `right`, the fixation point held past its hold, then the target
    looked at and kept (`CORRECT`); `wrong`, a distractor looked at (`WRONG_TARGET`)."""
    held = round(values["fix_hold"] * FRAMES) + 20
    looks = {frame: "fix" for frame in range(1, held + 1)}
    if kind == "right":
        target = f"search.{values['target_index']}"
        return Scripted({SaccadeTo("search.target"): held + 10},
                        inside={**looks, **{f: target for f in range(held + 1, held + 400)}})
    assert kind == "wrong", kind
    return Scripted({SaccadeTo("search.distractor"): held + 10}, inside=looks)


def _bounds(animal: str) -> Bounds:
    """A cage-side bounded config: no out-of-cage ceiling, which `Welfare` refuses cage-side."""
    return Bounds(
        subject=animal,
        ceilings={"reward_correct": Ceiling(value=0.15, maximum=0.40, unit="mL")},
        minima={"daily_fluid": Floor(value=250.0, unit="mL")},
    )


def _spec(root: Path, animal: str, script: list[str], *, lane: str | None = None,
          assignment: dict | None = None) -> SessionSpec:
    """`animal`'s session of `visual_search`, one block of `len(script)` trials under a staircase
    on its set size, cage-side; its lane when `lane` is given."""
    return SessionSpec(
        task=SEARCH, allocation="tasks/allocation.py", root=root, session_id=SID,
        subject=animal, trials=len(script), frame_period=1 / FRAMES, seed=5,
        values=dict(SEARCHED), bounds=_bounds(animal), already_delivered_today=0.0,
        deployment=Deployment.CAGE_SIDE, geometry=DIRECT, session_kind="training",
        calibration=SRGB, lane=lane, assignment=assignment,
        blocks=[Block("crowd", [Condition("c", {}, target=len(script))], counting=EVERY_TRIAL,
                      staircase=Staircase("set_size", CROWD))],
    )


def _lane(root: Path, kiosk: _Kiosk, animal: str, script: list[str], *, link=None,
          assignment: dict | None = None) -> Session:
    """`animal`'s lane of `kiosk`, its animal playing `script[n]` as its `n`th trial."""
    session = Session(
        _spec(root, animal, script, lane=animal, assignment=assignment),
        pump=kiosk.pump, link=link if link is not None else Simulated(),
        words=kiosk.words, anchored=kiosk.clock, next_index=kiosk.next_index,
    )
    session.world = lambda trial, values, index: _search_trial(script[index], values)
    return session


@pytest.mark.parametrize("asked", [{}, {FIXATION_SETTLE: 0.1}], ids=["its start", "one given"])
def test_a_lane_is_not_offered_the_settle_of_a_code_it_never_strobes(tmp_path, asked):
    """**The merge review's M2** (2026-12-12): a kiosk's lane strobes no fixation, so the settle before
    `FIXATION_ACQUIRED` would change nothing there. The same task's session on a rig has the setting
    on its console and warns when a live hold is no longer than it; a lane has neither, refuses a
    live change of it as a setting it does not have, and has every other setting as the rig has.
    One an assignment gives changes nothing, and stops nothing."""
    said = {}
    for lane in (None, "ab01"):
        link = _Drained({2: [SetParameter("fix_hold", 0.04, JAKE),
                             SetParameter(FIXATION_SETTLE, 0.03, JAKE)]})
        spec = _spec(tmp_path / str(lane), "ab01", ["right"] * 4, lane=lane)
        spec.values.update(asked)
        shared = _Kiosk()
        session = Session(spec, pump=Pump(), link=link, **(
            dict(card=Card()) if lane is None else
            dict(words=shared.words, anchored=shared.clock, next_index=shared.next_index)))
        session.world = lambda trial, values, index: _search_trial("right", values)
        session.run()
        assert [line["params"]["fix_hold"] for line in _lines(session)][-1] == 0.04
        rows = [json.loads(line) for line in
                (session.directory / "warnings.jsonl").read_text().splitlines()]
        frame = [sent for sent in link.published if getattr(sent, "params", ())][-1]
        said[lane] = ({row.name for row in frame.params}, set(_lines(session)[0]["params"]),
                      {row["code"] for row in rows}, " ".join(map(str, session.refusals)))
    rig, lane = said[None], said["ab01"]
    assert FIXATION_SETTLE in rig[0] and lane[0] == rig[0] - {FIXATION_SETTLE}
    assert FIXATION_SETTLE in rig[1] and lane[1] == rig[1] - ({FIXATION_SETTLE} - set(asked))
    assert SETTLE_SWALLOWS_HOLD in rig[2] and SETTLE_SWALLOWS_HOLD not in lane[2]
    assert FIXATION_SETTLE not in rig[3] and FIXATION_SETTLE in lane[3]


def _lines(session: Session) -> list[dict]:
    path = session.directory / "trials.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def _sizes(session: Session) -> list:
    return [line["params"]["set_size"] for line in _lines(session)]


def _pass(turns) -> bool:
    """One pass of a lane's loop, from the top of a pass to the top of the next: `False` once the
    run has ended."""
    try:
        turns.send(Turn.RUN)
    except StopIteration:
        return False
    return True


#: Two animals' scripts, unlike each other, so a lane that played the other's state would show.
A_PLAYS = (["right"] * 4 + ["wrong"]) * 10
B_PLAYS = (["right"] * 7 + ["wrong", "wrong", "right"]) * 5


# --- Call 2: `run` is the generator, driven, and plays as it did --------------------------------


def test_run_behaves_as_before():
    """Call 2: `Session.run` drives `Session.trials` with `Turn.RUN`, and a session plays byte for
    byte as before. The existing suite is most of that proof; this is the rest -- two seeded
    simulated sessions' lines, wall-clock fields aside, and every word their cards strobed, equal
    to what they were at `a5f1b819`, `main` before the loop became a generator there
    (`tests/fixtures/run_before_a5f1b819.json`; `_unchanged` says how it was written)."""
    before = json.loads(_unchanged.FIXTURE.read_text(encoding="utf-8"))
    assert before.pop("commit") == "a5f1b819"

    now = _unchanged.sessions()

    def rounded(value):
        # To 9 places: the fixture was written on macOS, and a position's last bit may be
        # another platform's libm's.
        if isinstance(value, float):
            return round(value, 9)
        if isinstance(value, dict):
            return {k: rounded(v) for k, v in value.items()}
        if isinstance(value, list):
            return [rounded(v) for v in value]
        return value

    #: Keys every line has gained since the fixture, each null in these sessions, which have no
    #: gaze: `mapping_version` (the eye-calibration block's Task 8).
    since = ("mapping_version",)

    def aside(lines: list[dict]) -> list[dict]:
        for line in lines:
            for key in since:
                assert line.pop(key, None) is None, key
        return [rounded({k: v for k, v in line.items()
                         if k not in _unchanged.WALL_FIELDS + _unchanged.ADDED_FIELDS})
                for line in lines]

    assert set(now) == set(before) == {"detection", "staircase"}
    for name in before:
        assert not set(_unchanged.ADDED_FIELDS) & {k for line in before[name]["trials"] for k in line}
        # **And each is on every line now** (the final review's M-5), but the mark of a task amount
        # changed, which only a marked line carries, and the rig's reaction time, which only a line
        # that has one does (XC-953).
        for line in now[name]["trials"]:
            assert set(_unchanged.ADDED_FIELDS) - {
                "task_amounts_changed", "rig_rt_s"} <= set(line), name
        assert aside(now[name]["trials"]) == aside(before[name]["trials"]), name
        assert now[name]["codes"] == before[name]["codes"], name
    assert len(before["staircase"]["trials"]) == 24
    assert len({line["params"]["set_size"] for line in before["staircase"]["trials"]}) > 1


def test_the_generator_yields_each_passs_trial_index_before_its_drain(tmp_path):
    """Call 2: `trials` yields at the top of each pass, before the drain, the index of the trial
    that pass runs, and returns the run's census when it ends; what it is sent is a `Turn`, and
    anything else ends the run as a fault saying so."""
    link = _Drained()
    session = Session(_spec(tmp_path, "A", ["right"] * 3), card=Card(), pump=Pump(), link=link)
    session.wall_clock = lambda: WALL
    session.world = lambda trial, values, index: _search_trial("right", values)

    turns = session.trials()
    yielded = [next(turns)]
    assert link.drains == 0, "the first pass has not drained yet"
    with pytest.raises(StopIteration) as ended:
        while True:
            yielded.append(turns.send(Turn.RUN))

    assert yielded == [0, 1, 2, 3]
    assert link.drains == 4
    assert ended.value.value == session._tally.census()
    assert [line["outcome"] for line in _lines(session)] == ["correct"] * 3

    other = Session(_spec(tmp_path / "other", "A", ["right"] * 3), card=Card(), pump=Pump())
    other.wall_clock = lambda: WALL
    other.world = session.world
    turns = other.trials()
    next(turns)
    with pytest.raises(TypeError, match="Turn"):
        turns.send("run")
    assert other.stop_kind == "fault"


class _InterruptedBetween:
    """A lane's generator as `run` sees it, but a Ctrl-C arrives in `run`'s own code after its
    `at`-th pass returned and before it sends the next (`run` in the driver's window)."""

    def __init__(self, turns, at: int) -> None:
        self.turns, self.at, self.passes = turns, at, 0

    @property
    def gi_frame(self):
        return self.turns.gi_frame

    def send(self, turn):
        value = self.turns.send(turn)
        self.passes += 1
        if self.passes == self.at:
            raise KeyboardInterrupt
        return value

    def throw(self, exc):
        return self.turns.throw(exc)


def test_an_interrupt_between_two_passes_is_an_operators_stop(tmp_path, monkeypatch):
    """`run`'s own code between two passes is no gap for a Ctrl-C: one arriving there goes into
    the loop at the boundary it is parked at, whose handler names it an operator's stop and writes
    the run's end row, as one arriving in the loop's own code always has."""
    session = Session(_spec(tmp_path, "A", ["right"] * 5), card=Card(), pump=Pump())
    session.wall_clock = lambda: WALL
    session.world = lambda trial, values, index: _search_trial("right", values)
    made = Session.trials
    monkeypatch.setattr(Session, "trials",
                        lambda self, *a, **k: _InterruptedBetween(made(self, *a, **k), 3))

    with pytest.raises(KeyboardInterrupt):
        session.run()

    assert (session.stop_kind, session.stopped_because) == ("operator", "interrupted at the terminal")
    ends = [json.loads(line) for line in (session.directory / "runs.jsonl").read_text().splitlines()
            if json.loads(line)["event"] == "end"]
    assert [(row["stop_kind"], row["presentations"]) for row in ends] == [("operator", 2)]


# --- Call 1: a lane writes under its animal and shares the kiosk's ------------------------------


def test_a_lane_writes_under_its_animal(tmp_path):
    """The design's §5.7: `<sid>/<animal>/xcon/`, its `config.json` naming that animal as its
    subject and holding its assignment as it stood, its lines beside it; nothing at `<sid>/xcon/`.
    A session that is no lane writes no `assignment` key at all, as before."""
    kiosk = _Kiosk()
    lane = _lane(tmp_path, kiosk, "ab01", ["right"] * 2, assignment=ASSIGNED)

    lane.run()

    assert lane.directory == tmp_path / SID / "ab01" / "xcon"
    config = json.loads((lane.directory / "config.json").read_text())
    assert config["subject"] == "ab01"
    assert config["assignment"] == ASSIGNED
    assert [line["subject"] for line in _lines(lane)] == ["ab01", "ab01"]
    assert (lane.directory / "welfare_notes.jsonl").is_file()
    assert not (tmp_path / SID / "xcon").exists()

    rig = _sessions.session(tmp_path / "rig")
    rig.open()
    assert "assignment" not in json.loads((rig.directory / "config.json").read_text())


@pytest.mark.parametrize("change, said", [
    ({"lane": "cd02"}, "lane 'cd02' is for animal 'cd02', and this session is for subject 'ab01'"),
    ({"lane": "../x", "subject": "../x"}, "lane '../x' is not an animal ID"),
    ({"words": None}, "this one has no words"),
    ({"anchored": None}, "this one has no anchored"),
    ({"next_index": None}, "this one has no next_index"),
    ({"lane": None}, "words, anchored, next_index are given only to a lane"),
])
def test_a_lane_is_its_animals_and_is_given_the_kiosks_log_clock_and_counter(tmp_path, change,
                                                                            said):
    """Call 1: a lane names its animal, as an ID, and is that session's subject; it is given the
    kiosk's word log, clock and trial counter, all three, since a lane that made its own would
    strobe words no file ever holds and number trials another lane numbers too; and they are
    given to a lane alone, so a rig's session is as it was."""
    kiosk = _Kiosk()
    spec = _spec(tmp_path, change.get("subject", "ab01"), ["right"],
                 lane=change.get("lane", "ab01"))
    given = {"words": kiosk.words, "anchored": kiosk.clock, "next_index": kiosk.next_index}
    given.update({k: v for k, v in change.items() if k in given})

    with pytest.raises(ValueError, match=re.escape(said)):
        Session(spec, pump=kiosk.pump, **given)


def test_a_lane_writes_no_words_or_clock_file(tmp_path):
    """Call 1; the design's §5.7: the word log and the clock log are the kiosk's, in `<sid>/kiosk/`,
    written by the kiosk: a lane writes neither, at its open, its boundaries or its end, and every
    word it strobed is in the kiosk's log, unwritten until the kiosk writes it."""
    kiosk = _Kiosk()
    lane = _lane(tmp_path, kiosk, "ab01", ["right"] * 3)

    lane.run()
    lane.end()

    assert sorted(p.name for p in tmp_path.rglob("words.jsonl")) == []
    assert sorted(p.name for p in tmp_path.rglob("clock.jsonl")) == []
    assert lane.card is kiosk.words
    assert kiosk.words.sent == len(kiosk.card.codes) > 0


def test_two_lanes_share_one_card_and_one_clock(tmp_path):
    """Call 1: both lanes strobe through the kiosk's one word log onto its one card, in the order
    their trials ran, and read the kiosk's one anchored clock for every welfare instant."""
    kiosk = _Kiosk()
    a = _lane(tmp_path, kiosk, "ab01", ["right"] * 2)
    b = _lane(tmp_path, kiosk, "cd02", ["right"] * 2)
    assert a.card is b.card is kiosk.words
    assert a.rig.card is b.rig.card is kiosk.words

    turns = {name: lane.trials() for name, lane in (("a", a), ("b", b))}
    for each in turns.values():
        next(each)
    for name in ("a", "b", "a", "b"):
        assert _pass(turns[name])
    reads = kiosk.clock.reads
    assert a.wall_now() == b.wall_now() == WALL
    assert kiosk.clock.reads == reads + 2

    escapes = [words_for(TRIAL_NUMBER, n) for n in (1, 2, 3, 4)]
    codes = kiosk.card.codes
    found = [next(i for i in range(len(codes)) if codes[i:i + 4] == escape)
             for escape in escapes]
    assert found == sorted(found)
    assert [line["trial_number"] for line in _lines(a)] == [1, 3]
    assert [line["trial_number"] for line in _lines(b)] == [2, 4]
    assert kiosk.words.sent == len(codes)


# --- Call 2: a parked lane keeps its state ------------------------------------------------------


def test_a_parked_generator_keeps_its_values_scheduler_and_staged_edits(tmp_path):
    """The design's §5.2: "Lanes that are not running keep their state in memory, untouched."
    Two lanes alternated a trial at a time, 50 times each: each lane's lines -- its staircase's
    set sizes, its outcomes, its values, a change staged at its tenth boundary and applied at its
    eleventh with the other lane's trial between -- equal those of the same lane run alone, its
    trial numbers aside, which the kiosk's one counter gives."""
    edit = {10: [SetParameter(name="response_deadline", value=0.7, by=JAKE)]}
    kiosk = _Kiosk()
    a = _lane(tmp_path / "both", kiosk, "ab01", A_PLAYS, link=_Drained(edit))
    b = _lane(tmp_path / "both", kiosk, "cd02", B_PLAYS, link=_Drained())

    turns = [a.trials(), b.trials()]
    for each in turns:
        next(each)
    for _ in range(50):
        for each in turns:
            assert _pass(each)
    assert [_pass(each) for each in turns] == [False, False]

    alone = {}
    for animal, plays, link in (("ab01", A_PLAYS, _Drained(edit)), ("cd02", B_PLAYS, _Drained())):
        lane = _lane(tmp_path / animal, _Kiosk(), animal, plays, link=link)
        lane.run()
        alone[animal] = lane

    def numbered_aside(session: Session) -> list[dict]:
        return [{k: v for k, v in line.items() if k != "trial_number"} for line in _lines(session)]

    for lane in (a, b):
        assert lane.refusals == []
        assert numbered_aside(lane) == numbered_aside(alone[lane.spec.lane])
        assert len(_lines(lane)) == 50
    assert _sizes(a) != _sizes(b)
    assert len(set(_sizes(a))) > 1 and len(set(_sizes(b))) > 1
    deadlines = [line["params"]["response_deadline"] for line in _lines(a)]
    assert deadlines == [0.6] * 10 + [0.7] * 40
    assert {line["params"]["response_deadline"] for line in _lines(b)} == {0.6}
    assert sorted(line["trial_number"] for lane in (a, b) for line in _lines(lane)) == list(
        range(1, 101))


def test_edits_staged_while_parked_apply_before_the_lanes_next_trial(tmp_path):
    """The design's §5.2 ("edit one lane's assignment, which takes effect at its next trial"): a
    value staged on a parked lane (`Session.set`, the one write path) applies at the top of that
    lane's next pass, before its next trial, while the other lane's trials run on their own values
    in between."""
    kiosk = _Kiosk()
    a = _lane(tmp_path, kiosk, "ab01", ["right"] * 3)
    b = _lane(tmp_path, kiosk, "cd02", ["right"] * 3)
    turns_a, turns_b = a.trials(), b.trials()
    next(turns_a)
    next(turns_b)
    assert _pass(turns_a)

    a.set("response_deadline", 0.8, by=JAKE)
    assert [(row[0], row[2]) for row in a.staged] == [("response_deadline", 0.8)]
    assert b.staged == ()
    assert _pass(turns_b)
    assert _pass(turns_a)

    assert [line["params"]["response_deadline"] for line in _lines(a)] == [0.6, 0.8]
    assert [line["params"]["response_deadline"] for line in _lines(b)] == [0.6]
    assert a.staged == ()


# --- the trial number's hook --------------------------------------------------------------------


def test_trial_numbers_come_from_the_hook(tmp_path):
    """The design's §5.7: trial numbers are unique across the kiosk session, from one counter, so
    each trial a lane starts takes its number from `next_index` -- its `TRIAL_NUMBER` escape, its
    start row and its line -- as it starts; a number not above the lane's last one is refused, a
    trial numbered twice in one recording."""
    kiosk = _Kiosk()
    given = iter([101, 205, 300])
    lane = Session(_spec(tmp_path, "ab01", ["right"] * 3, lane="ab01"), pump=kiosk.pump,
                   words=kiosk.words, anchored=kiosk.clock, next_index=lambda: next(given))
    lane.world = lambda trial, values, index: _search_trial("right", values)

    lane.run()

    assert [line["trial_number"] for line in _lines(lane)] == [101, 205, 300]
    starts = [json.loads(row)["trial_number"]
              for row in (lane.directory / "trial_starts.jsonl").read_text().splitlines()]
    assert starts == [101, 205, 300]
    codes = kiosk.card.codes
    assert all(any(codes[i:i + 4] == words_for(TRIAL_NUMBER, n) for i in range(len(codes)))
               for n in (101, 205, 300))
    assert [line["trial_in_run"] for line in _lines(lane)] == [1, 2, 3]

    again = iter([7, 7])
    twice = Session(_spec(tmp_path / "twice", "ab01", ["right"] * 2, lane="ab01"),
                    pump=Pump(), words=kiosk.words, anchored=kiosk.clock,
                    next_index=lambda: next(again))
    twice.world = lane.world
    with pytest.raises(RuntimeError, match="trial number 7, not above this lane's last, 7"):
        twice.run()
    assert [line["trial_number"] for line in _lines(twice)] == [7]


# --- Calls 3 and 4: a trial ended mid-way, and the two outcomes ---------------------------------


def test_animal_changed_and_left_strobe_trial_abort_and_stay_owed(tmp_path):
    """Calls 3-4: the kiosk's hook (`Session.each_frame_also`) raises a prebuilt
    `run.Interrupted` and the trial ends on that frame as its outcome: `animal_changed` and
    `left` each strobe `TRIAL_ABORT` before `TRIAL_END`, pay nothing, and leave their condition
    owed (`task.REPEATED`) though the array had appeared, so a block of two trials plays five
    lines; the instance raised
    twice keeps no traceback between trials."""
    changed, left = Interrupted(Outcome.ANIMAL_CHANGED), Interrupted(Outcome.LEFT)
    plan = [changed, left, changed, None, None]
    # Ended after the array is on (the hold done near frame 72, the eye on the target at 102), so
    # the stimulus appeared and only `REPEATED` owes the condition.
    kiosk = _Kiosk()
    lane = _lane(tmp_path, kiosk, "ab01", ["right"] * 5)
    # The structure's own table: a repeated outcome owed (a flat run's pays every trial).
    lane.spec.blocks = [Block("crowd", [Condition("c", {}, target=2)])]
    trials, frames = [], []
    lane.world = lambda trial, values, index: (trials.append(index),
                                               _search_trial("right", values))[1]

    def also(frame: int) -> None:
        frames.append(frame)
        raising = plan[trials[-1]]
        if raising is not None and frame == AFTER_THE_ARRAY:
            raise raising

    lane.each_frame_also = also
    lane.run()

    lines = _lines(lane)
    assert [line["outcome"] for line in lines] == ["animal_changed", "left", "animal_changed",
                                                   "correct", "correct"]
    assert [line["fluid_ml"] for line in lines] == [0.0, 0.0, 0.0, 0.15, 0.15]
    assert [line["counting"] for line in lines[:3]] == ["owed"] * 3
    codes = kiosk.card.codes
    ends = [i for i, code in enumerate(codes) if code == TRIAL_END]
    assert [codes[i - 1] for i in ends[:3]] == [TRIAL_ABORT] * 3
    assert changed.__traceback__ is None and left.__traceback__ is None
    assert frames.count(AFTER_THE_ARRAY) == 5 and max(frames) > AFTER_THE_ARRAY
    assert all(line["shown"] for line in lines), "ended after the array appeared"


def test_the_new_outcomes_have_their_families():
    """Call 4: `animal_changed` is the rig's (`Family.RIG`: who was at the screen changed, which
    is no answer of the animal's) and `left` no engagement; both repeated (`REPEATED`, owed as a
    fault is), both on `TRIAL_ABORT`, and neither moves a staircase."""
    assert (Outcome.ANIMAL_CHANGED.value, Outcome.ANIMAL_CHANGED.family) == (
        "animal_changed", Family.RIG)
    assert (Outcome.LEFT.value, Outcome.LEFT.family) == ("left", Family.NO_ENGAGEMENT)
    assert {Outcome.ANIMAL_CHANGED, Outcome.LEFT} <= tasks.REPEATED
    assert PROVISIONAL.outcomes[Outcome.ANIMAL_CHANGED] == TRIAL_ABORT
    assert PROVISIONAL.outcomes[Outcome.LEFT] == TRIAL_ABORT
    assert {staircase_verdict(o, True) for o in (Outcome.ANIMAL_CHANGED, Outcome.LEFT)} == {None}
