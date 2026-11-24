"""The rig's judge of an unsent draft (the setting drawings design's §5.5; its plan's Task 1 and
Calls 4 and 5): `Session._judge` checks a `link.Judge`'s changes exactly as a real `ApplyMany` of
them would be checked -- each change on its own, each value as `set` judges it, each value or end
outside its declared range, the run with all of it, then the layout it leaves -- **while writing
nothing**: nothing staged, recorded, put on the feed or accepted into `warnings.jsonl`, and never
through `Session.set` or `bounds`. A reward size is never judged.

Each session is the wl-xtasks pop-out's, built as `tests/test_page_browser.py::_popout_session`
builds it, run on simulators through `link.Simulated`, nobody looking; the judge is asked at a
boundary from the link's own publish, where `Session._publish` will ask it (the plan's Call 4).
Engine test material, run only in the simulator: no number here is a timing claim about the rig.
"""

from __future__ import annotations

import json
import math

import pytest

import _sessions
from _demo import ALLOCATION, POPOUT, xtasks_or_skip
from _rig import DIRECT
from wl_xcon.actor import Box
from wl_xcon.bounds import Bounds
from wl_xcon.dio import Simulated as Card
from wl_xcon.link import (
    DRAFT, JUDGED_STATES, ApplyMany, Judge, Pause, Resume, SetForm, SetParameter, Simulated, Stop,
)
from wl_xcon.photometry import SRGB
from wl_xcon.run import Scripted
from wl_xcon.taskd import REWARD_SENT_ALONE, Session, SessionSpec
from wl_xcon.welfare import Deployment, Simulated as Pump

WALL_NOW = 1_700_000_000.0
JAKE = Box("jake")
ASKER = "0123456789abcdef"
SHARES = ("target_absent_percent", "odd_place_empty_percent", "distractor_alone_percent",
          "odd_one_alone_percent")
#: The boundary every test asks at: the third, two trials into the run.
AT = 3


class _Boundary(Simulated):
    """A link that queues `script[n]` as the `n`th drain begins, calls `before(session)` there too
    when `n` is `at`, and `after(session)` on the frame published after the `at`th drain, the
    boundary's own, once, and `later(session)` on the next boundary's, where what was staged at `at`
    is in force; and a `Stop` two boundaries after `at`, since the pop-out's training plan runs on
    past any trial count."""

    def __init__(self, script=None, *, at: int = AT, before=None, after=None, later=None):
        super().__init__()
        script = dict(script or {})
        script[at + 2] = [*script.get(at + 2, ()), Stop(by=JAKE)]
        self.script, self.at, self.before, self.after = script, at, before, after
        self.later, self.drains, self.session, self.done = later, 0, None, set()

    def drain(self) -> list:
        self.drains += 1
        if self.drains == self.at and self.before is not None:
            self.before(self.session)
        for command in self.script.get(self.drains, ()):
            self.queue(command)
        return super().drain()

    def publish(self, telemetry) -> None:
        super().publish(telemetry)
        for at, then in ((self.at, self.after), (self.at + 1, self.later)):
            if self.drains == at and then is not None and at not in self.done:
                self.done.add(at)
                then(self.session)


def _session(tmp_path, link=None) -> Session:
    """The pop-out search's session as `tests/test_page_browser.py::_popout_session` builds it, run
    on `link` until it stops (none: built and never run)."""
    spec = SessionSpec(
        task=str(xtasks_or_skip() / POPOUT), allocation=ALLOCATION, root=tmp_path,
        session_id="2027-01-14_01", subject="A", trials=6, frame_period=1 / 240, seed=1,
        values={"pairings": 66}, bounds=_sessions.bounds(), already_delivered_today=0.0,
        deployment=Deployment.RIG_FIXED, geometry=DIRECT, session_kind="training",
        calibration=SRGB, plan="training")
    session = Session(spec, card=Card(), pump=Pump(),
                      **({} if link is None else {"link": link}))
    if link is not None:
        link.session = session
        session.wall_clock = lambda: WALL_NOW + session.now()
        session.left_cage(at=WALL_NOW)
        session.head_fixed(at=session.wall_now())
        session.world = lambda trial, values, index: Scripted({})
        session.run()
    return session


def _draft(*pairs, by=DRAFT) -> tuple:
    return tuple(SetParameter(name=name, value=value, by=by) for name, value in pairs)


def _judge(changes: tuple, seq: int = 1) -> Judge:
    return Judge(asker=ASKER, seq=seq, changes=changes)


def _warned(session) -> list[dict]:
    path = session.directory / "warnings.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def _files(session) -> dict:
    return {path.relative_to(session.directory): path.read_bytes()
            for path in sorted(session.directory.rglob("*")) if path.is_file()}


def _state(session) -> tuple:
    return (list(session._staged), list(session._pending), dict(session._warnings),
            session.controls, list(session.refusals), list(session.answers), session._answering,
            session._warned_now)


def _judged_at(tmp_path, changes: tuple, *, script=None, monkeypatch=None, during=None):
    """`changes` judged at boundary `AT` of a run of the pop-out, `script` drained before it;
    `during(session)` run first, and `monkeypatch` undone after. Returns the answer and the
    session."""
    got = {}

    def after(session):
        if during is not None:
            during(session)
        try:
            got["judged"] = session._judge(_judge(changes))
            got["laid"] = list(session._laid or ())
        finally:
            if monkeypatch is not None:
                monkeypatch.undo()

    link = _Boundary(script, after=after)
    session = _session(tmp_path, link)
    assert "judged" in got, "the run never reached the boundary the judge was asked at"
    session.judged_laid = got.get("laid", [])
    return got["judged"], session


# --- writing nothing ----------------------------------------------------------------------------


def test_a_judge_writes_nothing(tmp_path, monkeypatch):
    """A draft of a crowded array on a far ring with the special trials past 100%, judged at a
    boundary: every file in the session folder byte-identical after it, and the session's staged,
    pending, accepted, fed and refused lists equal before and after."""
    monkeypatch.setattr(Session, "JUDGE_WHILE_RUNNING", True)
    seen = {}
    changes = _draft(("set_size", 36), ("ring_radius", 30), *((n, 30) for n in SHARES))

    def after(session):
        seen["before"] = (_files(session), _state(session))
        seen["judged"] = session._judge(_judge(changes))
        seen["after"] = (_files(session), _state(session))

    _session(tmp_path, _Boundary(after=after))
    assert seen["judged"].state == "judged"
    assert seen["judged"].new or seen["judged"].refused
    assert seen["before"][0], "the session's folder holds its record as it is judged"
    assert seen["after"][0] == seen["before"][0]
    assert seen["after"][1] == seen["before"][1]


def test_a_judge_never_reaches_set_or_bounds(tmp_path, monkeypatch):
    """`Session.set` and `Bounds.validate` replaced by a failure while the judge runs: a draft of
    three values is judged all the same."""
    monkeypatch.setattr(Session, "JUDGE_WHILE_RUNNING", True)

    def boom(*args, **kwargs):
        raise AssertionError("the judge reached a write path")

    def during(session):
        monkeypatch.setattr(Session, "set", boom)
        monkeypatch.setattr(Bounds, "validate", boom)

    judged, _ = _judged_at(tmp_path, _draft(("set_size", 6), ("fix_hold", 0.4),
                                            ("target_absent_percent", 10)),
                           monkeypatch=monkeypatch, during=during)
    assert judged.state == "judged", judged
    assert judged.refused is None, judged.refused


# --- finding what a real change would ----------------------------------------------------------

def _drawn(name: str, low: float, high: float):
    """A person's uniform draw of `name`, as a draft's change by whoever is given."""
    return lambda by: (SetForm(name=name, shape="uniform", numbers={"low": low, "high": high},
                               by=by),)


def _values(*pairs):
    return lambda by: _draft(*pairs, by=by)


#: Twelve discs on a 2-degree ring, applied ahead of a draft: the array crowds.
_CROWDED = ApplyMany(changes=_draft(("set_size", 12), ("ring_radius", 2), by=JAKE), cid="first",
                     by=JAKE)

#: The drafts (the plan's Task 1): D1 a crowded array; D2 a set size past its declared highest
#: (36, `past-limit`), the builder's pick; D3 the special trials past 100%; D4 a pool naming no
#: pairing; D5 the ring raised to 6 degrees after 12 discs on a 2-degree ring were applied, which
#: clears the crowding: `check._crowded`'s rule, adjacent centers `2 asin(sin R sin(pi/n))` apart
#: against twice the windows' 1.5-degree radius, gives 12 discs 3.10 degrees apart at 6 (they crowd
#: below about 5.8). And, the builder's: D6 a draw of `fix_hold` reaching below its 0
#: (`past-limit`), the ranges' ends judged over every value of the draft; D7 a crowded array with a
#: draw of `fix_hold` inside its range; D8 the set size lowered to 4 on that 2-degree ring, where 4
#: discs still crowd the array (2.83 degrees apart), so nothing is cleared.
DRAFTS = {
    "D1": ([_values(("set_size", 36))], {}),
    "D2": ([_values(("set_size", 40))], {}),
    "D3": ([_values(*((name, 30) for name in SHARES))], {}),
    "D4": ([_values(("pairings", 0))], {}),
    "D5": ([_values(("ring_radius", 6))], {1: [_CROWDED]}),
    "D6": ([_drawn("fix_hold", -0.1, 0.5)], {}),
    "D7": ([_values(("set_size", 36)), _drawn("fix_hold", 0.3, 0.6)], {}),
    "D8": ([_values(("set_size", 4))], {1: [_CROWDED]}),
}


def _changes(draft: str, by) -> tuple:
    return tuple(change for made in DRAFTS[draft][0] for change in made(by))


@pytest.mark.parametrize("draft", sorted(DRAFTS))
def test_a_judge_finds_what_a_real_change_would(tmp_path, monkeypatch, draft):
    """Each draft judged in session A, and sent as one `ApplyMany` to an identical session B at the
    same boundary: the judge refuses exactly where B refuses, with B's own sentence where the draft
    is one change, its new warnings are those B wrote to `warnings.jsonl`, and **each warning it
    says the draft clears is gone from B's layout once B's change is in force**: no finding there
    has its code and one of its subjects (or, about nothing, its code)."""
    monkeypatch.setattr(Session, "JUDGE_WHILE_RUNNING", True)
    script = DRAFTS[draft][1]
    changes = _changes(draft, DRAFT)
    judged, judging = _judged_at(tmp_path / "a", changes, script=script)
    assert judged.state == "judged", judged
    assert judged.at_trial == AT - 1

    rows = {}

    def later(session):
        session._layout_change()
        rows["in force"] = list(session._laid)

    link = _Boundary({**script, AT: [ApplyMany(changes=_changes(draft, JAKE), cid="draft",
                                               by=JAKE)]},
                     before=lambda s: rows.__setitem__("before", len(_warned(s))), later=later)
    real = _session(tmp_path / "b", link)
    refusals = [why for (_, _, why), (cid, _) in zip(real.refusals, real.answers)
                if cid == "draft"]
    written = [row["code"] for row in _warned(real)[rows["before"]:]]

    assert (judged.refused is None) == (not refusals), (judged.refused, refusals)
    if refusals and len(changes) == 1:
        assert judged.refused == refusals[0]
    assert sorted(said.split(":")[0] for said in judged.new) == sorted(written)
    cleared = [f for f in judging.judged_laid if f"{f.code}: {f.detail}" in judged.cleared]
    assert len(cleared) == len(judged.cleared)
    if not refusals:
        stands = {(f.code, subject) for f in rows["in force"] for subject in f.subjects}
        about_nothing = {f.code for f in rows["in force"] if not f.subjects}
        for finding in cleared:
            assert (finding.code not in about_nothing if not finding.subjects else
                    not any((finding.code, subject) in stands for subject in finding.subjects)), (
                f"'{finding.code}' is said cleared and stands once the change is in force")
    if draft == "D2":
        assert "past-limit" in judged.refused
    if draft == "D3":
        assert "specials-over-100" in [said.split(":")[0] for said in judged.new]
    if draft == "D5":
        assert "crowded-array" in [said.split(":")[0] for said in judged.cleared]
        assert not judged.new
    if draft == "D8":
        assert "crowded-array" not in [said.split(":")[0] for said in judged.cleared]
        assert "crowded-array" in [f.code for f in rows["in force"]]
    if draft == "D6":
        assert judged.refused.startswith("'fix_hold' is not drawn as asked: ")
        assert "past-limit" in judged.refused
    if draft == "D7":
        assert "crowded-array" in [said.split(":")[0] for said in judged.new]


def test_a_judge_refuses_as_set_does(tmp_path, monkeypatch):
    """What `set` itself refuses of a value, the judge refuses in `set`'s own sentence without
    calling it: a name the task does not declare, a choice it does not offer, a word for a number,
    and a number that is no finite one."""
    monkeypatch.setattr(Session, "JUDGE_WHILE_RUNNING", True)
    drafts = {"undeclared": (("no_such_setting", 1.0),), "choice": (("fix_look", "a star"),),
              "word": (("set_size", "four"),), "nan": (("fix_hold", math.nan),)}
    got = {}

    def after(session):
        got.update({key: session._judge(_judge(_draft(*pairs))) for key, pairs in drafts.items()})

    _session(tmp_path / "a", _Boundary(after=after))
    real = _session(tmp_path / "b", _Boundary({AT: [
        ApplyMany(changes=_draft(*pairs, by=JAKE), cid=key, by=JAKE)
        for key, pairs in drafts.items()]}))
    said = {cid: why for (_, _, why), (cid, _) in zip(real.refusals, real.answers)}
    for key in drafts:
        assert got[key].state == "judged"
        assert got[key].refused == said[key], key


def test_a_ceiling_is_never_judged(tmp_path, monkeypatch):
    """A reward size in a draft, wherever it stands in it: refused with `REWARD_SENT_ALONE`'s words,
    `Bounds.validate`, `Bounds.value` and `Session.set` never called."""
    monkeypatch.setattr(Session, "JUDGE_WHILE_RUNNING", True)

    def boom(*args, **kwargs):
        raise AssertionError("a reward size was judged")

    got = {}

    def after(session):
        monkeypatch.setattr(Session, "set", boom)
        monkeypatch.setattr(Bounds, "validate", boom)
        monkeypatch.setattr(Bounds, "value", boom)
        try:
            got["alone"] = session._judge(_judge(_draft(("reward_correct", 0.2))))
            got["behind"] = session._judge(_judge(_draft(("pairings", 0), ("set_size", 6),
                                                         ("reward_correct", 0.2))))
        finally:
            monkeypatch.undo()

    _session(tmp_path, _Boundary(after=after))
    for key in ("alone", "behind"):
        assert got[key].state == "judged"
        assert got[key].refused == f"'reward_correct' {REWARD_SENT_ALONE}", got[key]
        assert got[key].new == () and got[key].cleared == ()


# --- when it judges -----------------------------------------------------------------------------


def test_paused_only_when_judging_while_running_is_off(tmp_path, monkeypatch):
    """With `JUDGE_WHILE_RUNNING` false: a running rig answers `paused-only`, judging nothing; a
    paused one judges."""
    monkeypatch.setattr(Session, "JUDGE_WHILE_RUNNING", False)
    changes = _draft(("set_size", 36))
    got = {}
    _session(tmp_path / "running", _Boundary(
        after=lambda s: got.__setitem__("running", s._judge(_judge(changes)))))
    _session(tmp_path / "paused", _Boundary(
        {AT - 1: [Pause(by=JAKE)], AT + 1: [Resume(by=JAKE)]},
        after=lambda s: got.__setitem__("paused", (s.paused_at, s._judge(_judge(changes))))))
    running = got["running"]
    assert (running.state, running.new, running.cleared, running.refused) == (
        "paused-only", (), (), None)
    paused_at, paused = got["paused"]
    assert paused_at is not None
    assert paused.state == "judged"
    assert "crowded-array" in [said.split(":")[0] for said in paused.new]
    assert {running.state, paused.state} <= set(JUDGED_STATES)
    assert (paused.asker, paused.seq) == (ASKER, 1)


def test_no_run_says_no_run(tmp_path, monkeypatch):
    """No run in progress -- a session never run, and one whose run has ended -- answers `no-run`,
    whatever `JUDGE_WHILE_RUNNING` says."""
    monkeypatch.setattr(Session, "JUDGE_WHILE_RUNNING", True)
    changes = _draft(("set_size", 36))
    never = _session(tmp_path / "never")
    ended = _session(tmp_path / "ended", _Boundary())
    for session in (never, ended):
        judged = session._judge(_judge(changes, seq=7))
        assert (judged.state, judged.new, judged.cleared, judged.refused) == (
            "no-run", (), (), None)
        assert (judged.asker, judged.seq) == (ASKER, 7)


def test_a_judge_that_cannot_check_says_so(tmp_path, monkeypatch):
    """A check that raises inside the judge refuses the draft, saying it could not be judged, and
    the judge never raises."""
    monkeypatch.setattr(Session, "JUDGE_WHILE_RUNNING", True)

    def broken(*args, **kwargs):
        raise RuntimeError("a check broke")

    got = {}

    def after(session):
        monkeypatch.setattr(Session, "_possible", broken)
        try:
            got["judged"] = session._judge(_judge(_draft(("set_size", 6))))
        finally:
            monkeypatch.undo()

    _session(tmp_path, _Boundary(after=after))
    assert got["judged"].state == "judged"
    assert got["judged"].refused == "the draft could not be judged (RuntimeError: a check broke)"


# --- the halves a real change is made of ----------------------------------------------------------


def test_laid_out_accepts_exactly_what_layout_change_finds_new(tmp_path):
    """A real `SetParameter` of `set_size` 36 at a boundary: the warnings it writes to
    `warnings.jsonl` and says on the feed are exactly the new findings `_layout_change` found for
    it at that boundary, before it was sent."""
    seen = {}

    def before(session):
        seen["change"] = session._layout_change({"set_size": 36})
        seen["rows"] = len(_warned(session))

    session = _session(tmp_path, _Boundary(
        {AT: [SetParameter(name="set_size", value=36, by=JAKE)]}, before=before))
    change = seen["change"]
    assert change.new, "set size 36 on the 8-degree ring crowds the array"
    assert change.refusing == ()
    written = [f"{row['code']}: {row['detail']}" for row in _warned(session)[seen["rows"]:]]
    assert written == [f"{finding.code}: {finding.detail}" for finding in change.new]
    fed = [said for kind, _, _, said in session.controls if kind == "warning"]
    assert [said for said in written if said in fed] == written
