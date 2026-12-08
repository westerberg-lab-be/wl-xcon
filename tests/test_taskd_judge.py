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


def _widened(task, values, *_, **__) -> list:
    """`check.beyond_range` as it was before every declared bound became a hard limit (XC-516): a
    value outside its range only warns, saying which are outside and the ring's radius it was
    judged with, so what it was judged over shows in the words."""
    from wl_xcon.check import _outside
    from wl_xcon.findings import SESSION_KINDS, Finding

    declared = {param.name: param for param in task.params}
    outside = sorted(name for name, value in values.items()
                     if name in declared and _outside(declared[name], value))
    if not outside:
        return []
    return [Finding("widened", f"{', '.join(outside)} outside, ring_radius at "
                    f"{values.get('ring_radius'):g}", blocking=False, accepted_in=SESSION_KINDS)]


#: The drafts a widened check warns of, each with the warnings the judge says of it: a value judged
#: over the draft's values ahead of it, a draw's ends over all of the draft's (the ring's radius
#: after the draw), and a draw both of whose ends warn alike, said once. The session's ring is 8.
_WIDENED = {
    "ahead": (_values(("ring_radius", 6), ("set_size", 40)),
              ["widened: set_size outside, ring_radius at 6"]),
    "after": (lambda by: (*_drawn("fix_hold", -0.1, 0.5)(by), *_draft(("ring_radius", 6), by=by)),
              ["widened: fix_hold outside, ring_radius at 6"]),
    "both ends": (_drawn("fix_hold", -0.2, -0.1), ["widened: fix_hold outside, ring_radius at 8"]),
}


@pytest.mark.parametrize("draft", sorted(_WIDENED))
def test_a_judge_warns_over_the_drafts_own_values_as_a_real_change_does(
        tmp_path, monkeypatch, draft):
    """`_judged`'s `note` and `Session._ahead_with` (sweep 47076395914, shard 31: NOT COVERED).
    Since XC-516 every value past a declared bound is refused first, so nothing reaches them unless
    the widened check only warns, as `_widened` does here: then the judge says each warning not yet
    accepted, once, `code: detail`, judged over what applying the draft would hold -- the values
    ahead of it in the draft, and for a draw's ends every value of the draft -- and a real
    `ApplyMany` of the same draft at the same boundary writes exactly those to `warnings.jsonl`."""
    monkeypatch.setattr(Session, "JUDGE_WHILE_RUNNING", True)
    monkeypatch.setattr("wl_xcon.taskd.beyond_range", _widened)
    made, said = _WIDENED[draft]
    judged, _ = _judged_at(tmp_path / "a", made(DRAFT))
    assert judged.state == "judged" and judged.refused is None, judged
    assert [one for one in judged.new if one.startswith("widened:")] == said

    rows = {}
    link = _Boundary({AT: [ApplyMany(changes=made(JAKE), cid="draft", by=JAKE)]},
                     before=lambda s: rows.__setitem__("before", len(_warned(s))))
    real = _session(tmp_path / "b", link)
    assert not [why for (_, _, why), (cid, _) in zip(real.refusals, real.answers) if cid == "draft"]
    assert [f"{row['code']}: {row['detail']}" for row in _warned(real)[rows["before"]:]] == list(
        judged.new)


def test_a_judge_leaves_out_a_warning_already_accepted(tmp_path, monkeypatch):
    """A warning the session has accepted already is not new (`note`'s `_warnings`): a set size
    of 40 applied before the boundary, the same 40 judged again says nothing of it."""
    monkeypatch.setattr(Session, "JUDGE_WHILE_RUNNING", True)
    monkeypatch.setattr("wl_xcon.taskd.beyond_range", _widened)
    first = ApplyMany(changes=_draft(("set_size", 40), by=JAKE), cid="first", by=JAKE)
    judged, session = _judged_at(tmp_path, _draft(("set_size", 40)), script={1: [first]})
    assert judged.state == "judged" and judged.refused is None, judged
    accepted = "widened: set_size outside, ring_radius at 8"
    assert accepted in [f"{row['code']}: {row['detail']}" for row in _warned(session)]
    assert accepted not in judged.new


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
    """With `JUDGE_WHILE_RUNNING` false and `JUDGE_WHILE_PAUSED` true: a running rig answers
    `paused-only`, judging nothing; a paused one judges."""
    monkeypatch.setattr(Session, "JUDGE_WHILE_PAUSED", True)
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


# --- on the wire, answered at the boundary (the plan's Task 3; Calls 3 and 4) -----------------------
#
# A `Judge` reaches the session through its link as a console's command does and is answered in
# `Session._publish`, which every frame path calls: the run loop's `publish` at each boundary, the
# paused loop's inside `_hold`, and the service's between runs. One judge per publish, newest per
# asker, askers served oldest-asked first; each asker's latest answer rides every frame.


class _Wired(_Boundary):
    """`_Boundary`, keeping each frame with the drain it followed (`frames[n]`, those published
    after the `n`th drain), its `Stop` at drain `stop_at`."""

    def __init__(self, script=None, *, stop_at: int):
        super().__init__(script, at=stop_at - 2)
        self.frames: dict[int, list] = {}

    def publish(self, telemetry) -> None:
        super().publish(telemetry)
        self.frames.setdefault(self.drains, []).append(telemetry)


def _wired(tmp_path, script, *, stop_at: int) -> _Wired:
    tmp_path.mkdir(parents=True, exist_ok=True)
    link = _Wired(script, stop_at=stop_at)
    _session(tmp_path, link)
    return link


def _ask(asker: str = ASKER, seq: int = 1, changes: tuple | None = None) -> Judge:
    return Judge(asker=asker, seq=seq, changes=changes or _draft(("fix_hold", 0.4)))


def _said(frame) -> tuple:
    """Whose draft, and which, each answer on `frame` is, in the frame's order."""
    return tuple((answer.asker, answer.seq) for answer in getattr(frame, "judged", ()))


def _at(link: _Wired, drain: int):
    """The boundary's frame published after `drain`."""
    return link.frames[drain][0]


A, B = "a" * 16, "b" * 16


def test_one_judge_per_boundary_newest_per_asker(tmp_path, monkeypatch):
    """Asker A's drafts 1, 2 and 3 and B's draft 1 in one drain: that boundary's frame holds A's 3
    alone, judged; the next adds B's 1; A's 1 and 2 are never answered."""
    monkeypatch.setattr(Session, "JUDGE_WHILE_RUNNING", True)
    link = _wired(tmp_path, {AT: [_ask(A, 1), _ask(A, 2), _ask(A, 3), _ask(B, 1)]}, stop_at=6)

    assert _said(_at(link, AT)) == ((A, 3),)
    assert _said(_at(link, AT + 1)) == ((A, 3), (B, 1))
    assert {answer.state for answer in _at(link, AT + 1).judged} == {"judged"}
    every = {said for frames in link.frames.values() for frame in frames for said in _said(frame)}
    assert (A, 1) not in every and (A, 2) not in every


def test_two_askers_are_answered_in_turn(tmp_path, monkeypatch):
    """Two pages drafting at once (Review Focus 3): A and B ask, and A asks again at the next
    boundary; B is answered there and A's newest after it, one judge a boundary, so A asking on
    never keeps B waiting. Each answer is its own draft's: A's set size past its limit is refused,
    B's is not."""
    monkeypatch.setattr(Session, "JUDGE_WHILE_RUNNING", True)
    script = {AT: [_ask(A, 1, _draft(("set_size", 40))), _ask(B, 1, _draft(("set_size", 6)))],
              AT + 1: [_ask(A, 2, _draft(("set_size", 40)))]}
    link = _wired(tmp_path, script, stop_at=8)

    assert [_said(_at(link, n)) for n in (AT, AT + 1, AT + 2)] == [
        ((A, 1),), ((A, 1), (B, 1)), ((B, 1), (A, 2))]
    answers = {(answer.asker, answer.seq): answer for answer in _at(link, AT + 2).judged}
    assert "set_size" in answers[A, 2].refused
    assert answers[B, 1].refused is None


def test_the_judged_answer_rides_every_frame_until_replaced(tmp_path, monkeypatch):
    """Latest-wins telemetry never loses an answer: draft 1's rides every frame after it, the same
    answer, through the wire too, until draft 2's replaces it."""
    monkeypatch.setattr(Session, "JUDGE_WHILE_RUNNING", True)
    from wl_xcon.link import decode, encode

    link = _wired(tmp_path, {AT: [_ask(seq=1)], AT + 3: [_ask(seq=2)]}, stop_at=8)

    first = _at(link, AT).judged
    assert _said(_at(link, AT)) == ((ASKER, 1),)
    assert all(_at(link, n).judged == first for n in (AT + 1, AT + 2))
    assert decode(encode(_at(link, AT + 2))).judged == first
    assert _said(_at(link, AT + 3)) == _said(_at(link, AT + 4)) == ((ASKER, 2),)


def test_a_fifth_asker_drops_the_oldest_answer(tmp_path, monkeypatch):
    """Five askers, one a boundary: the frame keeps at most `JUDGE_ASKERS` (4) answers, the
    oldest-answered dropped for the fifth."""
    monkeypatch.setattr(Session, "JUDGE_WHILE_RUNNING", True)
    from wl_xcon.taskd import JUDGE_ASKERS

    askers = [f"{n:016x}" for n in range(1, 6)]
    link = _wired(tmp_path, {AT + n: [_ask(asker)] for n, asker in enumerate(askers)}, stop_at=10)

    assert JUDGE_ASKERS == 4
    assert [len(_said(_at(link, AT + n))) for n in range(5)] == [1, 2, 3, 4, 4]
    assert [asker for asker, _ in _said(_at(link, AT + 4))] == askers[1:]


def test_at_most_four_askers_wait(tmp_path, monkeypatch):
    """Five askers in one drain: at most `JUDGE_ASKERS` wait, the oldest-asked dropped unanswered,
    so a peer inventing askers grows nothing without bound; the four are answered in turn."""
    monkeypatch.setattr(Session, "JUDGE_WHILE_RUNNING", True)
    askers = [f"{n:016x}" for n in range(1, 6)]
    link = _wired(tmp_path, {AT: [_ask(asker) for asker in askers]}, stop_at=9)

    assert [asker for asker, _ in _said(_at(link, AT + 3))] == askers[1:]
    every = {said for frames in link.frames.values() for frame in frames for said in _said(frame)}
    assert (askers[0], 1) not in every


def test_a_judge_is_answered_at_the_boundary_never_in_a_frame(tmp_path, monkeypatch):
    """`run.run_trial` marked while it runs, and the judge failing if it runs then: three drafts
    asked across three trials are each answered, at the boundary after the trial they arrived in."""
    monkeypatch.setattr(Session, "JUDGE_WHILE_RUNNING", True)
    import wl_xcon.taskd as taskd

    inside, judged = [], []
    real_trial, real_judge = taskd.run_trial, Session._judge

    def trial(*args, **kwargs):
        inside.append(True)
        try:
            return real_trial(*args, **kwargs)
        finally:
            inside.pop()

    def judge(self, ask):
        assert not inside, "a draft was judged inside a trial"
        judged.append(ask.seq)
        return real_judge(self, ask)

    monkeypatch.setattr(taskd, "run_trial", trial)
    monkeypatch.setattr(Session, "_judge", judge)
    link = _wired(tmp_path, {AT: [_ask(seq=1)], AT + 1: [_ask(seq=2)], AT + 2: [_ask(seq=3)]},
                  stop_at=7)

    assert judged == [1, 2, 3]
    assert [_said(_at(link, AT + n)) for n in range(3)] == [
        ((ASKER, 1),), ((ASKER, 2),), ((ASKER, 3),)]
    assert [_at(link, AT + n).judged[0].at_trial for n in range(3)] == [
        _at(link, AT + n).trial_index for n in range(3)]


def test_a_judge_while_paused_is_answered_at_the_next_pass(tmp_path, monkeypatch):
    """Paused, with judging while running off as measured and judging while paused on: a draft
    drained by the paused loop (`_hold`, unchanged) is judged at that pass's frame, and rides the
    next pass's."""
    assert Session.JUDGE_WHILE_RUNNING is False
    monkeypatch.setattr(Session, "JUDGE_WHILE_PAUSED", True)
    link = _wired(tmp_path, {AT: [Pause(by=JAKE)],
                             AT + 1: [_ask(seq=1, changes=_draft(("set_size", 36)))]}, stop_at=7)

    held = _at(link, AT + 1)
    assert held.paused_at is not None
    assert _said(_at(link, AT)) == ()
    assert _said(held) == ((ASKER, 1),)
    assert held.judged[0].state == "judged"
    assert held.judged[0].new, "36 discs on the 8-degree ring crowd the array"
    assert _at(link, AT + 2).judged == held.judged


def test_a_running_rig_answers_paused_only_through_the_wire(tmp_path, monkeypatch):
    """With judging while running off, as measured (`JUDGE_WHILE_RUNNING` False), and judging while
    paused on: a draft sent through the wire's codec to a running, unpaused rig is answered
    `paused-only`, on a frame that crosses the wire."""
    from wl_xcon.link import _decode_command, _encode_command, decode, encode

    assert Session.JUDGE_WHILE_RUNNING is False
    monkeypatch.setattr(Session, "JUDGE_WHILE_PAUSED", True)
    sent = _decode_command(_encode_command(_ask(seq=5)))
    link = _wired(tmp_path, {AT: [sent]}, stop_at=5)

    frame = decode(encode(_at(link, AT)))
    assert [(answer.asker, answer.seq, answer.state) for answer in frame.judged] == [
        (ASKER, 5, "paused-only")]


def test_a_judge_between_runs_says_no_run(tmp_path, monkeypatch):
    """A `wlx taskd` service with a session open and no run, the rig judging drafts: a draft is
    answered `no-run` on the next frame, and nothing is refused."""
    monkeypatch.setattr(Session, "JUDGE_WHILE_PAUSED", True)
    from test_service import _folders, _made, _open, _step

    from wl_xcon.link import Telemetry

    service = _made(_folders(tmp_path))
    opened = _step(service, _open())
    assert isinstance(opened, Telemetry) and opened.phase == "between_runs"

    frame = _step(service, _ask(seq=4))
    assert [(answer.asker, answer.seq, answer.state)
            for answer in getattr(frame, "judged", ())] == [(ASKER, 4, "no-run")]
    assert frame.refusals == opened.refusals


def test_a_judge_with_no_session_is_dropped_unrefused(tmp_path):
    """No session open: a draft is dropped, the idle frame's refusals as they were."""
    from test_service import _folders, _made, _step

    from wl_xcon.link import Idle

    service = _made(_folders(tmp_path))
    before = _step(service)
    after = _step(service, _ask())

    assert isinstance(after, Idle)
    assert (after.refusals, after.refusals_dropped) == (before.refusals, before.refusals_dropped)


def test_a_judge_never_delays_a_command(tmp_path, monkeypatch):
    """A draft ahead of a real `SetParameter` in one drain: the set is staged at that boundary, and
    in force at the next, exactly as with no draft beside it; the draft is answered too."""
    monkeypatch.setattr(Session, "JUDGE_WHILE_RUNNING", True)
    change = SetParameter(name="fix_hold", value=0.4, by=JAKE)
    alone = _wired(tmp_path / "alone", {AT: [change]}, stop_at=6)
    beside = _wired(tmp_path / "beside",
                    {AT: [_ask(changes=_draft(("fix_hold", 0.5))), change]}, stop_at=6)

    def values(frame) -> dict:
        return {row.name: row.value for row in frame.params}

    assert _at(beside, AT).staged, "the set is staged at the boundary that drained it"
    for n in (AT, AT + 1):
        assert _at(beside, n).staged == _at(alone, n).staged
        assert values(_at(beside, n)) == values(_at(alone, n))
    assert values(_at(beside, AT + 1))["fix_hold"] == 0.4
    assert _said(_at(beside, AT)) == ((ASKER, 1),)


# --- the paused pass, a person's press, and the budget (the PI, 2026-11-25) ----------------------
#
# "Make it fast or turn it off": the judge's budget (`JUDGE_BUDGET_S`) binds the paused pass, since
# a judge there lengthens a pause's response to Stop, Resume and a manual reward. Whatever the rig
# may judge, a press drained in a pass is acted on in that pass, before any draft is judged.


def _given_at(link: _Wired, before: int) -> int | None:
    """The drain after which a frame first shows more fluid given today than the frame after drain
    `before`."""
    was = _at(link, before).fluid_today_ml
    return next((n for n in sorted(link.frames) if n > before
                 and link.frames[n][0].fluid_today_ml > was), None)


def test_a_manual_reward_in_a_pause_is_given_in_the_same_pass_with_asks_waiting(
        tmp_path, monkeypatch):
    """Paused, judging on (the costliest case), four pages' drafts waiting and one judged each
    pass: a manual reward drained in a pass is given in that same pass, as with no draft waiting,
    and the drafts still waiting are judged in the passes after it."""
    from wl_xcon.link import ManualReward

    monkeypatch.setattr(Session, "JUDGE_WHILE_PAUSED", True)
    asks = [_ask(f"{n:016x}", 1, _draft(("set_size", 30 + n))) for n in range(1, 5)]
    alone = _wired(tmp_path / "alone", {AT: [Pause(by=JAKE)], AT + 1: [ManualReward(by=JAKE)]},
                   stop_at=AT + 5)
    beside = _wired(tmp_path / "beside",
                    {AT: [Pause(by=JAKE), *asks[:2]], AT + 1: [*asks[2:], ManualReward(by=JAKE)]},
                    stop_at=AT + 5)

    assert _at(alone, AT + 1).paused_at is not None and _at(beside, AT + 1).paused_at is not None
    assert _given_at(alone, AT) == AT + 1
    assert _given_at(beside, AT) == AT + 1, "the reward waited behind the drafts"
    assert _at(beside, AT + 1).fluid_today_ml == _at(alone, AT + 1).fluid_today_ml
    answered = [len(_said(_at(beside, n))) for n in (AT, AT + 1, AT + 2, AT + 3)]
    assert answered == [1, 2, 3, 4], "one draft judged a pass, the rest waiting"


def test_a_rig_that_may_not_judge_answers_estimate_only_and_never_judges(tmp_path, monkeypatch):
    """The PI, 2026-11-25, "Make it fast or turn it off", and the measurement that followed
    (`docs/measurements/dev-machine/2026-11-25-draft-check.md`, verdict over): the rig as shipped
    judges no draft, paused or running (`JUDGE_WHILE_PAUSED` and `JUDGE_WHILE_RUNNING` false). A
    draft asked while trials run and one asked in a pause are each answered `estimate-only`, on a
    frame that crosses the wire, and `_judge` is never called."""
    from wl_xcon.link import _decode_command, _encode_command, decode, encode

    assert Session.JUDGE_WHILE_PAUSED is False and Session.JUDGE_WHILE_RUNNING is False

    def judged(self, ask):
        raise AssertionError("a rig that may not judge judged a draft")

    monkeypatch.setattr(Session, "_judge", judged)
    sent = _decode_command(_encode_command(_ask(seq=5)))
    link = _wired(tmp_path, {AT: [sent], AT + 1: [Pause(by=JAKE)], AT + 2: [_ask(seq=6)]},
                  stop_at=AT + 4)

    running = decode(encode(_at(link, AT)))
    paused = decode(encode(_at(link, AT + 2)))
    assert running.paused_at is None and paused.paused_at is not None
    assert [(a.seq, a.state) for a in running.judged] == [(5, "estimate-only")]
    assert [(a.seq, a.state) for a in paused.judged] == [(6, "estimate-only")]
    assert all((a.new, a.cleared, a.refused) == ((), (), None) for a in paused.judged)
