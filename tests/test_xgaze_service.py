"""**The eye tracker through `wlx taskd`** (XC-958; `xgaze`): a session opened, run, released and ended
over the link as the page sends it, against the stand-in (`xgazesim.Simulated`), its lamps read there."""

from __future__ import annotations

import _thread
import json
import math
import threading
import time

import pytest

import test_service
from _bounds import bounded  # noqa: F401 -- holds for every test here
from _eyes import killed
from _sync import number
from test_service import (
    BY, UNKNOWN, VALUES, TASK, _folders, _open, _refused, _Script, _start, _step, _end, typed,
)
from wl_xcon import eyelamp, taskd, xgaze, xgazelink
from wl_xcon.cli import main
from wl_xcon.link import Idle, Resume, ResumeSession, Stop, Telemetry, TrackerCommand
from wl_xcon.xgazesim import Simulated

ONE = number(1)
#: The service of the test that goes on, if any.
RUNNING: list = []


def _made(*args, **named):
    """`wlx taskd` started, or started again: the one of this test that ran before is killed, once the disk
    has what was pressed (a kill in the milliseconds before that loses it: `tests/test_xgaze.py`)."""
    while RUNNING:
        before = RUNNING.pop().tracker
        limit = time.monotonic() + 5
        while before.permission.owed and not before.permission.refused and time.monotonic() < limit:
            time.sleep(0.002)
        killed(before)
    sim = named.get("eye_tracker")
    if sim is not None and sim.highest is None and not named.pop("very_first", False):
        sim.highest = 0  # One that ran before: at its very first start "free" goes first.
    service = test_service._made(*args, **named)
    if service.tracker is not None:
        RUNNING.append(service)
    return service


def _open_now(service, **over):
    """The page's *open session*, clicked on things as they are now."""
    return _open(**{"confirmed": eyelamp.PageShown(service.tracker.changes), **over})


def act(name, eye=None):
    return TrackerCommand(by=BY, act=name, eye=eye)


def fixed(service):
    """"The head is fixed", confirmed on a page that shows things as they are as this is made."""
    return TrackerCommand(by=BY, act="fixed", confirmed=eyelamp.PageShown(service.tracker.changes))


def asked_and_paused(frame):
    return frame.paused_at is not None and frame.tracker.question == "head"


def lit_and_paused(frame):
    return frame.paused_at is not None and frame.tracker.question == "" and (
        frame.tracker.eye_lamp == "on")


def person(link, monkeypatch, *steps):
    """A person at the page in a run: each step is `(when, act)`, done once five frames in a row have
    shown what `when` asks for. A pause waits a moment, as the rig's does, so what is out is answered."""
    left, since, drain, idle = list(steps), [len(link.published)], link.drain, link.idle

    def drained():
        shown = link.published[since[0]:][-5:]
        if left and len(shown) == 5 and all(isinstance(f, Telemetry) and left[0][0](f) for f in shown):
            since[0] = len(link.published)
            return [*drain(), left.pop(0)[1]()]
        return drain()

    def waited(seconds):
        time.sleep(0.001)
        return idle(seconds)

    monkeypatch.setattr(link, "drain", drained)
    monkeypatch.setattr(link, "idle", waited)
    return left


def until(service, holds, seconds=10.0, commands=()):
    """Housekeeping passes until `holds(frame)`; the frame."""
    frame = _step(service, *commands)
    limit = time.monotonic() + seconds
    while not holds(frame):
        assert time.monotonic() < limit, getattr(frame, "tracker", frame)
        time.sleep(0.005)
        frame = _step(service)
    return frame


def ready(service):
    """The cameras' counts checked, and nothing left lit from before this service: a session may open."""
    until(service, lambda f: f.tracker.check == "passed" and service.tracker.may_open,
          commands=[act("check")])


def opened(tmp_path, sim=None, *, link=None, folders=None, **over):
    sim = sim or Simulated()
    service = _made(folders or _folders(tmp_path), link=link, eye_tracker=sim)
    ready(service)
    until(service, lambda f: isinstance(f, Telemetry) and f.tracker.phase not in (
        "opening", "looking"), commands=[_open_now(service, **over)])
    return service, sim


@pytest.fixture(autouse=True)
def quick(monkeypatch, tmp_path_factory):
    """`state` asked every 20 ms, so no test waits a second for it."""
    monkeypatch.setattr(xgaze, "LOOK_EVERY_S", 0.02)
    monkeypatch.setattr(xgaze, "ORDER_FILE", tmp_path_factory.mktemp("tracker") / "order")
    monkeypatch.setattr(xgaze, "LOCKS", tmp_path_factory.mktemp("locks"))
    monkeypatch.setattr(eyelamp, "REPEAT_S", 0.02)
    monkeypatch.setattr(eyelamp, "WATCH_S", 0.005)
    monkeypatch.setattr(eyelamp, "TOO_OLD_S", 0.05)


def rows(service, name=xgaze.ROWS, session=ONE):
    path = service.root / session / "xcon" / name
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def trials(service):
    return [row for row in rows(service, "trials.jsonl") if row.get("kind") != "start"]


def test_the_forms_choice_is_what_is_sent_and_only_head_fixed_lights(tmp_path):
    service, sim = opened(tmp_path / "a")
    (sent,) = sim.names("open")
    assert (sent["head"], sent["session"], sent["animal"], sent["who"]) == (
        "fixed", ONE, "testmonk", "jake")
    assert sim.eye_lamp and _step(service).tracker.eye_lamp == "on"
    service, sim = opened(tmp_path / "b", deployment="rig_chaired")
    assert sim.names("open")[0]["head"] == "free" and not sim.eye_lamp
    assert _step(service).tracker.eye_lamp == "off"


def test_nothing_is_sent_before_our_own_open_went_through(tmp_path):
    sim = Simulated()
    service = _made(_folders(tmp_path), eye_tracker=sim)
    ready(service)
    frame = _step(service, _open_now(service, accepted=()))
    assert isinstance(frame, Idle) and _refused(frame) and sim.names("open") == []


def test_a_cage_session_and_a_demo_open_nothing_there(tmp_path):
    sim = Simulated()
    service = _made(_folders(tmp_path), eye_tracker=sim)
    ready(service)
    service.session = None
    from wl_xcon.service import Service

    class Fake:
        pass

    for demo, deployment in ((object(), "RIG_FIXED"), (None, "CAGE_SIDE")):
        session = Fake()
        session.spec = Fake()
        session.spec.demo = demo
        session.spec.deployment = taskd.Deployment[deployment]
        session.tracker = None
        service.session = session
        Service._tracker_opened(service, _open())
        assert session.tracker is None
    service.session = None
    assert sim.names("open") == []


def test_a_run_plays_with_apply_between_its_trials_and_nothing_in_one(tmp_path, monkeypatch):
    service, sim = opened(tmp_path)
    in_trial, seen = [], []
    real = taskd.run_trial

    def watched(*args, **kwargs):
        before = len(sim.asked)
        result = real(*args, **kwargs)
        in_trial.append(len(sim.asked) - before)
        seen.append([t.name for t in threading.enumerate() if "eye tracker" in t.name])
        return result

    monkeypatch.setattr(taskd, "run_trial", watched)
    frame = until(service, lambda f: f.phase == "between_runs" and f.trials, commands=[_start()])
    assert len(in_trial) == 3 and in_trial == [0, 0, 0] and seen == [[], [], []]
    # Before the first, and as each of the three was over.
    assert len(sim.names("apply")) == 4 and frame.stop_kind == "completed"


def test_the_run_is_refused_while_a_person_has_a_choice(tmp_path):
    sim = Simulated()
    sim.refuse["open"] = ["box_silent"]
    service, sim = opened(tmp_path, sim)
    frame = _step(service, _start())
    assert frame.tracker.question == "choose" and "eye tracker" in _refused(frame)[-1]
    assert not rows(service, "runs.jsonl")
    until(service, lambda f: f.tracker.phase == "open", commands=[fixed(service)])
    assert sim.eye_lamp and len(sim.names("open")) == 2
    until(service, lambda f: f.phase == "between_runs" and f.trials, commands=[_start()])


def test_going_on_without_eyes_runs_what_reads_none(tmp_path, monkeypatch):
    sim = Simulated()
    sim.box = False
    service, sim = opened(tmp_path, sim)
    frame = until(service, lambda f: f.tracker.phase == "open", commands=[act("without_eyes")])
    assert not sim.eye_lamp and frame.tracker.eye_lamp == "not known"
    assert "reads the eyes" in _refused(_step(service, _start()))[-1]
    monkeypatch.setattr(taskd, "_reads_gaze", lambda task: False)
    until(service, lambda f: f.phase == "between_runs" and f.trials, commands=[_start()])
    chosen = [row for row in rows(service, "eye_tracker.jsonl") if row.get("chosen")]
    assert chosen[0]["by"]["name"] == "jake" and chosen[0]["looked_for"] is False


def test_an_eye_that_cannot_be_trusted_pauses_and_a_person_goes_on(tmp_path, monkeypatch):
    """"off" pauses with a warning; a resume alone pauses again; the eye started, it goes on."""
    link = _Script({})
    service, sim = opened(tmp_path, link=link)
    sim.doubt, sim.ends = ("left",), "off"

    def held(frame):
        return frame.paused_at is not None and frame.tracker.doubted == ("left",)

    person(link, monkeypatch, (held, lambda: Resume(by=BY)),
           (held, lambda: act("start_eye", "left")),
           (lambda f: f.paused_at is not None and not f.tracker.doubted, lambda: Resume(by=BY)))
    real = sim._start_eye
    sim._start_eye = lambda fields: (setattr(sim, "ends", "known"), real(fields))[1]
    before = len(link.published)
    until(service, lambda f: f.phase == "between_runs" and f.trials, commands=[_start()])
    paused = [f for f in link.published[before:] if getattr(f, "paused_at", None) is not None]
    assert ("left",) in {f.tracker.doubted for f in paused}
    controls = rows(service, "controls.jsonl")
    pauses = [row for row in controls if row["kind"] == "pause"]
    assert len(pauses) == 2 and pauses[0]["by"] == {"kind": "system", "name": "eye tracker"}
    assert "the left eye" in [r["why"] for r in rows(service) if r["what"] == "paused"][0]
    assert any(c.kind == "warning" and "waiting for the eye tracker: the left eye" in c.said
               for f in link.published[before:] for c in getattr(f, "controls", ()))
    assert len(trials(service)) == 3
    assert [r["command"] for r in rows(service) if r["what"] == "asked"] == ["open", "start_eye"]


def test_a_power_cut_in_a_run_pauses_and_asks_how_the_head_is(tmp_path, monkeypatch):
    link = _Script({})
    service, sim = opened(tmp_path, link=link)
    real = sim._apply
    cut = []

    def apply(fields):
        if len(sim.names("apply")) == 2 and not cut:
            cut.append(1)
            sim.held["head"] = "unknown"
            sim.eye_lamp = False
        return real(fields)

    sim._apply = apply
    person(link, monkeypatch, (asked_and_paused, lambda: fixed(service)),
           (lit_and_paused, lambda: Resume(by=BY)))
    # A simulated trial takes no time, so `state` is asked at every boundary.
    monkeypatch.setattr(xgaze, "LOOK_EVERY_S", 0.001)
    until(service, lambda f: f.phase == "between_runs" and f.trials, commands=[_start(trials=6)])
    assert [f["head"] for f in sim.names("head")] == ["fixed"] and sim.eye_lamp
    assert any("does not know how the head is" in row["why"]
               for row in rows(service) if row["what"] == "paused")
    assert len(trials(service)) == 6


def test_the_behavior_lamps_back_in_a_run_clear_no_pause_and_no_question(tmp_path, monkeypatch):
    """The box restarts in a run and its behavior lamps come back by themselves: a person's Resume
    alone pauses again, and only their word on the head lets a trial start."""
    link = _Script({})
    service, sim = opened(tmp_path, link=link)
    monkeypatch.setattr(xgaze, "LOOK_EVERY_S", 0.001)
    sim.behavior_released = True
    real, cut = sim._apply, []

    def apply(fields):
        if len(sim.names("apply")) == 2 and not cut:
            cut.append(1)
            sim.power_cut()
            sim.box_back()
        return real(fields)

    sim._apply = apply
    before = len(link.published)
    said = []

    def says():
        said.append(len(link.published))
        return fixed(service)

    person(link, monkeypatch, (asked_and_paused, lambda: Resume(by=BY)), (asked_and_paused, says),
           (lit_and_paused, lambda: Resume(by=BY)))
    until(service, lambda f: f.phase == "between_runs" and f.trials, commands=[_start(trials=6)])
    told = [f.tracker for f in link.published[before:said[0]]
            if f is not None and f.tracker.head == "unknown"]
    assert {(t.question, t.behavior_lamps) for t in told} == {("head", "on")}
    assert all("box_power_lost" in t.warning_codes for t in told)
    kinds = [row["kind"] for row in rows(service, "controls.jsonl")
             if row["kind"] in ("pause", "resume")]
    assert kinds == ["pause", "resume", "pause", "resume"] and len(trials(service)) == 6
    assert len(sim.names("head")) == 1 and sim.names("behavior_lamps") == []
    assert len(told) >= 10, "it stood paused before and after the Resume"


def test_released_in_a_run_goes_dark_and_no_eyes_trial_starts_after(tmp_path, monkeypatch):
    link = _Script({})
    service, sim = opened(tmp_path, link=link)
    sent = []
    person(link, monkeypatch,
           (lambda f: f.phase != "between_runs", lambda: (sent.append(len(trials(service))),
                                                          act("released"))[1]),
           (lambda f: f.paused_at is not None and f.tracker.eye_lamp == "off", lambda: Stop(by=BY)))
    until(service, lambda f: f.phase == "between_runs" and f.trials, commands=[_start(trials=50)])
    assert not sim.eye_lamp and [f["head"] for f in sim.names("head")] == ["free"]
    assert len(trials(service)) <= sent[0] + 1
    assert "reads the eyes" in _refused(_step(service, _start()))[-1] or "released" in _refused(
        _step(service, _start()))[-1]


def test_a_release_between_runs_names_no_run(tmp_path):
    service, sim = opened(tmp_path)
    until(service, lambda f: f.phase == "between_runs" and f.trials, commands=[_start()])
    until(service, lambda f: not sim.eye_lamp, commands=[act("released")])
    (released,) = [r for r in rows(service) if r.get("how") == "released"]
    assert (released["run"], released["trial"], released["by"]["name"]) == (None, None, "jake")
    assert released["during"] is False


def test_our_own_marks_of_a_release_are_never_sent(tmp_path):
    """A run that ends marks the head released in our record; the tracker hears nothing of it."""
    service, sim = opened(tmp_path)
    until(service, lambda f: f.phase == "between_runs" and f.trials, commands=[_start()])
    assert sim.names("head") == [] and sim.eye_lamp


def test_the_end_closes_there_before_the_files_are_handed_over(tmp_path):
    service, sim = opened(tmp_path)
    sim.hold["close"] = threading.Event()
    frame = _step(service, _end())
    assert isinstance(frame, Idle) and any("has not closed it yet" in said for said in frame.tracker.standing)
    until(service, lambda f: not sim.eye_lamp and f.tracker.eye_lamp == "off")  # However slow the close is.
    for _ in range(5):
        _step(service)
    assert not (service.root / ONE / "xcon" / "DONE").exists()
    sim.hold.pop("close").set()
    done = service.root / ONE / "xcon" / "DONE"
    until(service, lambda f: done.exists() and not f.tracker.may_be_on)
    assert not sim.eye_lamp and sim.names("close") == [
        {"session": ONE, "recording": 1, "over": True}]
    # The row that ends the permission is written beside, so it may be the last.
    last = [row for row in rows(service) if "command" in row][-1]
    assert last["command"] == "close" and last["answer"] == "yes"


def test_an_end_with_no_return_yet_darkens_at_once(tmp_path):
    service, sim = opened(tmp_path)
    until(service, lambda f: not sim.eye_lamp, commands=[_end(returned=None)])
    assert service.session is not None and service.session.phase == "awaiting_return"
    _step(service, _end())
    assert service.session is None and len(sim.names("close")) == 1


def test_a_close_that_is_not_answered_never_holds_up_the_end(tmp_path):
    service, sim = opened(tmp_path)
    sim.deaf |= {"close", "state"}
    done = service.root / ONE / "xcon" / "DONE"
    frame = until(service, lambda f: done.exists(), commands=[_end()])
    assert frame.tracker.may_be_on and frame.tracker.eye_lamp == "not known"
    assert any(xgaze.MAYBE_ON in row.said for row in frame.controls)
    assert len(sim.names("close")) >= 2
    assert [r["what"] for r in rows(service) if r.get("command") == "close"] == ["asked", "answered"]
    sim.deaf.clear()
    until(service, lambda f: not f.tracker.may_be_on)
    assert not sim.eye_lamp


@pytest.mark.parametrize("wrong", ["refused", "lost", "silent"])
def test_an_end_whose_close_goes_wrong_has_the_lamp_off_and_never_says_pull_the_plug(tmp_path, wrong):
    service, sim = opened(tmp_path)
    if wrong == "silent":
        sim.deaf |= {"close", "state"}
    else:
        sim.odd, sim.recorded = "A file there cannot be read.", False
        sim.mute |= {"close"} if wrong == "lost" else set()
    until(service, lambda f: not sim.eye_lamp, commands=[_end()])
    if wrong != "silent":  # With no `state` nothing can confirm it, and the page says so.
        until(service, lambda f: f.tracker.eye_lamp == "off" and len(sim.names("close")) >= 2)
        frame = _step(service)
        assert frame.tracker.eye_lamp == "off" and not frame.tracker.pull_plug and not frame.tracker.faults
    assert sim.held is not None and sim.names("head")[0]["head"] == "free"


def test_a_restart_of_ours_joins_and_an_ended_one_is_closed(tmp_path):
    folders = _folders(tmp_path)
    service, sim = opened(tmp_path, folders=folders)
    again = _made(folders, eye_tracker=sim)
    frame = until(again, lambda f: isinstance(f, Telemetry) and f.tracker.phase == "open",
                  commands=[ResumeSession(by=BY, session_id=ONE)])
    assert len(sim.names("open")) == 1 and sim.names("close") == [] and sim.eye_lamp
    assert frame.tracker.eye_lamp == "on"
    # Ended here with the tracker silent, then restarted: the lost close is sent again.
    sim.deaf |= {"head", "close", "state"}
    until(again, lambda f: (folders[2] / ONE / "xcon" / "DONE").exists(), commands=[_end()])
    sim.deaf.clear()
    assert sim.eye_lamp
    before = len(sim.names("close"))
    third = _made(folders, eye_tracker=sim)
    until(third, lambda f: sim.held is None and not sim.eye_lamp)
    assert {sent["over"] for sent in sim.names("close")[before:]} == {True}, "it knows that this one has ended"


def test_a_session_nobody_closed_stands_on_every_frame_with_its_animal_and_since_when(tmp_path):
    folders = _folders(tmp_path)
    service, sim = opened(tmp_path, folders=folders)
    began = time.strftime("on %Y-%m-%d at %H:%M", time.localtime(rows(service)[0]["at"]))
    named = f"Session {ONE} with testmonk, opened {began}, "
    (said,) = _step(service).tracker.standing
    assert said.startswith(named + "is open:") and "by themselves" in said
    sim.power_cut()  # And our computer with it.
    again = _made(folders, eye_tracker=sim)
    frame = _step(again)
    assert isinstance(frame, Idle) and frame.tracker.standing == (said,)
    frame = until(again, lambda f: isinstance(f, Telemetry), commands=[
        ResumeSession(by=BY, session_id=ONE)])
    assert frame.tracker.standing == (said,)
    sim.deaf |= {"close", "state"}
    frame = until(again, lambda f: isinstance(f, Idle), commands=[_end()])
    assert frame.tracker.standing[0].startswith(named + "has ended here")
    sim.deaf.clear()
    until(again, lambda f: f.tracker.standing == ())


def test_a_tracker_at_its_very_first_start_is_told_free_and_a_session_opens(tmp_path):
    sim = Simulated()
    service = _made(_folders(tmp_path), eye_tracker=sim, very_first=True)
    ready(service)
    until(service, lambda f: isinstance(f, Telemetry) and f.tracker.eye_lamp == "on",
          commands=[_open_now(service)])
    assert [name for name, _ in sim.asked if name in ("open", "head")] == ["head", "open"]


@pytest.mark.parametrize("given, kept, said", [
    ([], 600.0, "for 600 s with nobody saying"), (["--eye-lamp-limit", "90"], 90.0, "for 90 s"),
    (["--eye-lamp-limit", "none"], math.inf, "with no limit")])
def test_the_limit_after_a_restart_is_a_setting_and_can_be_none(
        tmp_path, monkeypatch, capsys, given, kept, said):
    held = []
    monkeypatch.setattr(test_service.Service, "serve", lambda self, stop: held.append(
        self.tracker.permission.unasked_s))
    assert main(test_service._taskd_args(_folders(tmp_path), "--allocation", test_service.ALLOCATION,
                                         "--eye-tracker", "simulated", *given)) == 0
    assert held == [kept] and said in capsys.readouterr().out


def test_a_stranded_session_ended_closes_there_too(tmp_path):
    folders = _folders(tmp_path)
    _, sim = opened(tmp_path, folders=folders)
    again = _made(folders, eye_tracker=sim)
    for _ in range(5):
        _step(again)
    assert sim.eye_lamp, "not while its animal's return is not recorded"
    until(again, lambda f: not sim.eye_lamp, commands=[_end(session_id=ONE)])


def test_with_no_tracker_named_every_act_is_refused_saying_so(tmp_path):
    service = _made(_folders(tmp_path))
    frame = _step(service, act("fixed"))
    assert frame.tracker is None and _refused(frame)[-1] == xgaze.NOT_NAMED
    frame = _step(service, _open())
    assert isinstance(frame, Telemetry) and frame.tracker is None
    assert not (service.root / ONE / "xcon" / xgaze.ROWS).exists()


def test_a_fault_in_our_side_of_it_never_ends_the_service_and_shows_no_lamp_as_off(
        tmp_path, monkeypatch):
    service, sim = opened(tmp_path)
    monkeypatch.setattr(xgaze.Tracker, "_hear_look", lambda self: 1 / 0)
    frame = _step(service)
    assert frame.tracker.eye_lamp == "not known" and not frame.tracker.answers
    assert sum(xgaze.MAYBE_ON in row.said for row in _step(service).controls) == 1


@pytest.mark.parametrize(("more", "said"), [
    (["--eye-tracker", "booth:9100"], "cannot be reached yet"),
    (["--eye-tracker-state-timeout", "2"], "with no --eye-tracker"),
    (["--eye-tracker", "simulated", "--eye-tracker-reply-timeout", "0"], "above 0"),
    (["--eye-tracker", "simulated", "--eye-tracker-reply-timeout", "nan"], "above 0"),
    (["--eye-tracker", "simulated", "--demo", "DEMO"], "a demo lights no lamp"),
    (["--eye-lamp-limit", "none"], "with no --eye-tracker"),
    (["--eye-tracker", "simulated", "--eye-lamp-limit", "0"], "above 0, or none"),
    (["--eye-tracker", "simulated", "--eye-lamp-limit", "nan"], "above 0, or none"),
    (["--eye-tracker", "simulated", "--eye-tracker-reply-timeout", "inf"], "above 0"),
])
def test_wlx_taskd_refuses_what_it_cannot_do(tmp_path, more, said):
    from _rig import PATH

    with pytest.raises(SystemExit) as refused:
        main(["taskd", "--rig", str(PATH), "--tasks", str(tmp_path), "--link", "tcp://x,tcp://y",
              *[str(tmp_path / one) if one == "DEMO" else one for one in more]])
    assert said in str(refused.value) and list(tmp_path.iterdir()) == []


def test_the_trial_is_refused_if_an_ask_is_out(tmp_path, monkeypatch):
    """The path's own guard: were the boundary's question skipped, the run ends before its frames."""
    service, sim = opened(tmp_path)
    monkeypatch.setattr(taskd.Session, "_tracker_ready",
                        lambda self, index: self.tracker._act("restart", {}) or True)
    sim.hold["restart"] = threading.Event()
    played = []
    monkeypatch.setattr(taskd, "run_trial", lambda *a, **k: played.append(1))
    try:
        _step(service, _start())
    except RuntimeError:
        pass
    sim.hold["restart"].set()
    assert played == []


def test_the_preflight_still_says_where_the_gaze_comes_from(tmp_path):
    from wl_xcon.link import CheckRun

    service, _ = opened(tmp_path)
    frame = _step(service, CheckRun(by=BY, task=TASK, values=dict(VALUES)))
    item = {one.name: one for one in frame.preflight.items}[UNKNOWN[2]]
    assert item.result == "unknown" and "simulated animal" in item.said


# ---- a trial that never ends (XC-973) ----


@pytest.fixture
def listening():
    """`Listener`s and `Releases` a test made, closed after it."""
    made = []
    yield made
    for one in reversed(made):
        one.close()


def line(service, listening):
    """The rig's own socket for a release, and a console's end of it: `(tell, port)`."""
    listener = xgazelink.Listener(service.tracker, "tcp://127.0.0.1:1")
    releases = xgazelink.Releases("tcp://127.0.0.1:1")
    listening += [listener, releases]
    return lambda command: releases.tell(command, listener.port)


def endless(monkeypatch, at=3):
    """The run's trials, whose frame `at` comes again and again until `over` is set, or 10 s: `(over, frames)`."""
    over, frames, real = threading.Event(), [], taskd.run_trial

    def play(*args, each_frame, **kwargs):
        def held(frame):
            each_frame(frame)
            limit = time.monotonic() + 10  # It fails then, rather than hang.
            while frame == at and not over.is_set() and time.monotonic() < limit:
                frames.append(time.monotonic())
                time.sleep(0.001)
                each_frame(frame)

        return real(*args, each_frame=held, **kwargs)

    monkeypatch.setattr(taskd, "run_trial", play)
    return over, frames


def pressing(frames, press):
    """`press()` once a trial is under way, on a thread of its own; its thread and what it gave."""
    gave = []

    def run():
        until = time.monotonic() + 20
        while len(frames) < 20 and time.monotonic() < until:
            time.sleep(0.002)
        try:
            gave.append(press())
        except BaseException as broken:  # noqa: BLE001 -- shown by the test
            gave.append(broken)

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    return thread, gave


def test_a_release_in_a_trial_that_never_ends_darkens_at_once(tmp_path, monkeypatch, listening):
    """One that reads no eyes goes on; nobody waits for it."""
    service, sim = opened(tmp_path)
    monkeypatch.setattr(taskd, "_reads_gaze", lambda task: False)
    tell, (over, frames) = line(service, listening), endless(monkeypatch)

    def press():
        try:
            answer = tell(act("released"))
            lit, count = sim.eye_lamp, len(frames)
            time.sleep(0.1)
            return answer, lit, len(frames) - count
        finally:
            over.set()

    thread, gave = pressing(frames, press)
    until(service, lambda f: f.phase == "between_runs" and f.trials, commands=[_start(trials=1)])
    thread.join(20)
    answer, lit, more = gave[0]
    assert answer == {"taken": True, "off": True,
                      "said": "The release was taken. The eye lamp is off."}
    assert not lit and more > 5, "dark while the trial went on"
    (row,) = [r for r in rows(service) if r.get("how") == "released"]
    assert row["by"]["name"] == "jake"


def test_the_record_says_that_a_release_came_during_a_trial_and_not_before_it(
        tmp_path, monkeypatch, listening):
    """As `docs/pending-wl-preproc-amendments.md` tells wl-xsavefile: `eye_lamp` in the trial, the rest
    after it, each with the moment it happened at."""
    service, sim = opened(tmp_path)
    monkeypatch.setattr(taskd, "_reads_gaze", lambda task: False)
    tell, (over, frames) = line(service, listening), endless(monkeypatch)

    def press():
        try:
            before = service.wall_now()
            tell(act("released"))
            # Its row is written beside the release, never waited for: the disk may be later than the answer.
            late = time.monotonic() + 5
            while (sim.eye_lamp or rows(service)[-1]["what"] != "eye_lamp") and time.monotonic() < late:
                time.sleep(0.002)
            return before, service.wall_now(), rows(service)
        finally:
            time.sleep(0.05)
            over.set()

    thread, gave = pressing(frames, press)
    until(service, lambda f: f.phase == "between_runs" and f.trials and f.tracker.eye_lamp == "off",
          commands=[_start(trials=2)])
    thread.join(20)
    before, after, inside = gave[0]
    assert inside[-1]["what"] == "eye_lamp" and inside[-1]["may_be_lit"] is False
    assert not any(row["during"] for row in inside[:-1])
    late = rows(service)[len(inside):]
    assert [row["what"] for row in late[:3]] == ["head", "asked", "answered"]
    told = [inside[-1], *late[:3]]
    place = [(row["run"], row["trial"], row["during"]) for row in told]
    assert place == [(place[0][0], 0, True)] * 4 and place[0][0] is not None
    assert told[0]["at"] == told[1]["at"] and [r["at"] for r in told] == sorted(r["at"] for r in told)
    assert before <= told[0]["at"] and told[3]["at"] <= after, "the press, not the trial's end"
    assert told[3]["answer"] == "yes"
    (lamps,) = [row for row in late if row["what"] == "lamps" and row["eye_lamp_on"] is False][:1]
    assert lamps["during"] is False and lamps["at"] >= told[3]["at"]
    assert lamps["not_before"] <= told[0]["at"], "last seen lit before the trial"
    assert [row["by"] and row["by"]["name"] for row in told] == ["jake", "jake", "jake", None]
    assert not any(row["during"] for row in late[3:])


def test_a_trial_that_reads_the_eyes_ends_on_the_frame_after_a_release(tmp_path, monkeypatch, listening):
    service, sim = opened(tmp_path)
    tell, (over, frames) = line(service, listening), endless(monkeypatch)
    thread, gave = pressing(frames, lambda: tell(act("released")))
    link = service.link
    frame = _step(service, _start(trials=1))  # Back only once its trial has ended, which nobody else does.
    assert not over.is_set() and not sim.eye_lamp
    thread.join(20)
    assert gave[0]["taken"] is True
    first = trials(service)[0]
    assert frames[-1] - frames[0] < 5
    assert first["outcome"] == "tracker_lost"
    assert service.tracker.permission.held is None and frame is not None and link is not None


@pytest.mark.parametrize("wrong", ["refused", "lost", "slow", "silent"])
def test_an_end_in_a_trial_has_the_lamp_off_whatever_becomes_of_the_close(
        tmp_path, monkeypatch, listening, wrong):
    service, sim = opened(tmp_path)
    monkeypatch.setattr(taskd, "_reads_gaze", lambda task: False)
    tell, (over, frames) = line(service, listening), endless(monkeypatch)
    slow = threading.Event()

    def press():
        try:
            sim.odd, sim.recorded = "A file there cannot be read.", False
            sim.mute |= {"close"} if wrong == "lost" else set()
            sim.deaf |= {"state"} if wrong == "silent" else set()
            if wrong == "slow":
                sim.hold["close"] = slow
            tell(_end())
            limit = time.monotonic() + 5
            while sim.eye_lamp and time.monotonic() < limit:
                time.sleep(0.002)
            return sim.held is not None, sim.eye_lamp
        finally:
            over.set()

    thread, gave = pressing(frames, press)
    until(service, lambda f: f.phase == "between_runs" and f.trials, commands=[_start(trials=1)])
    thread.join(20)
    sim.hold.clear()
    slow.set()
    assert gave[0] == (True, False)


def test_an_end_in_a_trial_that_never_ends_darkens_at_once(tmp_path, monkeypatch, listening):
    service, sim = opened(tmp_path)
    monkeypatch.setattr(taskd, "_reads_gaze", lambda task: False)
    tell, (over, frames) = line(service, listening), endless(monkeypatch)

    def press():
        try:
            answer = tell(_end())
            limit = time.monotonic() + 5
            while sim.held is not None and time.monotonic() < limit:
                time.sleep(0.002)
            return answer, sim.held, sim.eye_lamp
        finally:
            over.set()

    thread, gave = pressing(frames, press)
    until(service, lambda f: f.phase == "between_runs" and f.trials, commands=[_start(trials=1)])
    thread.join(20)
    assert gave[0] == ({"taken": True, "off": False, "said": ""}, None, False)
    assert sim.names("close") == [{"session": ONE, "recording": 1, "over": True}]
    assert service.session is not None, "our own session ends as it always did"
    _step(service, _end())
    assert service.session is None and len(sim.names("close")) == 1


def test_a_release_whose_answer_never_comes_holds_up_no_frame(tmp_path, monkeypatch, listening):
    """The hot path: the trial waits for no lock and no answer of the eye tracker's."""
    service, sim = opened(tmp_path)
    monkeypatch.setattr(taskd, "_reads_gaze", lambda task: False)
    sim.hold["head"] = threading.Event()
    tell, (over, frames) = line(service, listening), endless(monkeypatch)

    def press():
        with service.tracker.permission._lock:
            count = len(frames)
            time.sleep(0.1)
            locked = len(frames) - count
        try:
            count, answer = len(frames), tell(act("released"))
            return locked, answer, len(frames) - count
        finally:
            over.set()

    thread, gave = pressing(frames, press)
    until(service, lambda f: f.phase == "between_runs" and f.trials, commands=[_start(trials=1)])
    thread.join(20)
    sim.hold.pop("head").set()
    locked, answer, more = gave[0]
    assert locked > 5 and more > 50 and answer["off"] is False
    assert answer["said"].endswith(xgaze.PULL_PLUG)


def test_only_what_darkens_is_taken_beside_the_commands(tmp_path, listening):
    service, sim = opened(tmp_path)
    tell = line(service, listening)
    sim.power_cut()
    until(service, lambda f: f.tracker.question == "head")
    for command in (fixed(service), act("restart"), _start(), Stop(by=BY)):
        assert tell(command)["taken"] is False
    assert not sim.eye_lamp and sim.names("head") == []
    assert _step(service).tracker.release_port == listening[0].port


def test_a_release_and_free_are_never_refused(tmp_path, listening):
    """With no session, with one that has no eye tracker, and while a person must choose."""
    sim = Simulated()
    service = _made(_folders(tmp_path), eye_tracker=sim)
    until(service, lambda f: f.tracker.answers)
    frame = _step(service, act("released"))
    assert not _refused(frame)
    until(service, lambda f: sim.names("head"))
    assert sim.names("head")[0] == {"head": "free", "who": "jake"}


@pytest.mark.parametrize("answer", ["confirm", "amend"])
def test_a_far_departures_answer_never_sends_the_forms_head(tmp_path, answer):
    """Whatever did or did not happen since: the person is asked for the head as it is now."""
    sim = Simulated()
    service = _made(_folders(tmp_path), eye_tracker=sim)
    ready(service)
    far = typed(3 * 3600)
    asked = _step(service, _open(departure=far))
    assert asked.question.mark == "departure" and service.session is None
    more = {} if answer == "confirm" else {"amend_to": typed(600), "amend_reason": "typed wrong"}
    frame = _step(service, _open(departure=far, answer=answer, **more))
    assert isinstance(frame, Telemetry) and frame.tracker.question == "choose"
    assert "Look at the head now" in frame.tracker.said and not sim.eye_lamp
    until(service, lambda f: f.tracker.eye_lamp == "on", commands=[fixed(service)])
    assert len(sim.names("open")) == 1


@pytest.mark.parametrize("deployment, head", [("rig_fixed", "fixed"), ("rig_chaired", "free")])
def test_the_form_says_of_the_head_exactly_what_was_chosen(tmp_path, deployment, head):
    service = _made(_folders(tmp_path), eye_tracker=Simulated())
    ready(service)
    sim = service.tracker.wire
    frame = until(service, lambda f: isinstance(f, Telemetry) and f.tracker.phase == "open",
                  commands=[_open_now(service, deployment=deployment)])
    assert [one["head"] for one in sim.names("open")] == [head] == [frame.tracker.head]
    assert sim.eye_lamp is (head == "fixed")
    assert [row["head"] for row in rows(service) if row["what"] == "head"] == [head]


def test_a_far_departures_click_reaches_nothing_that_could_light(tmp_path, monkeypatch):
    """`Tracker.open` that did not heed why it is to ask would have lit on it."""
    service = _made(_folders(tmp_path), eye_tracker=Simulated())
    ready(service)
    far, given = typed(3 * 3600), []
    monkeypatch.setattr(xgaze.Tracker, "open", lambda self, *args, **named: given.append(named))
    _step(service, _open_now(service, departure=far))
    _step(service, _open_now(service, departure=far, answer="confirm"))
    assert [(one["confirmed"], bool(one["ask"])) for one in given] == [(None, True)]


# ---- a lamp left on, and a start that does not name the eye tracker ----


def without(tmp_path, folders):
    """`wlx taskd` started again, with no `--eye-tracker`."""
    while RUNNING:
        killed(RUNNING.pop().tracker)
    return _made(folders)


@pytest.mark.parametrize("last", ["fixed", "asked", "torn", "confirmed", "none"])
def test_a_start_without_the_eye_tracker_warns_of_a_lamp_left_on(tmp_path, last):
    from _frames import view

    from wl_xcon.web import fragments

    folders = _folders(tmp_path)
    service, sim = opened(tmp_path, folders=folders)
    (word,) = xgaze.ORDER_FILE.parent.glob("*.word")
    if last in ("asked", "confirmed"):
        if last == "asked":
            sim.deaf |= {"head", "close", "state"}
        until(service, lambda f: not service.tracker.permission.owed
              and service.tracker.permission.unproved == (last == "asked")
              and json.loads(word.read_text())["fixed"] is False, commands=[act("released")])
        until(service, lambda f: json.loads(word.read_text())["dark"] == (last == "confirmed"))
    elif last == "torn":
        word.write_text("{")
    elif last == "none":
        word.unlink()
    asked = len(sim.asked)
    again = without(tmp_path, folders)
    frame = _step(again)
    warned = last in ("fixed", "asked", "torn")
    assert (frame.lamp_left == xgaze.LEFT_LIT) is warned
    said = fragments(frame, view())["standing"]
    assert ("If it is on: pull the eye box" in said and "or start with the eye tracker." in said) is warned
    if not warned:
        assert frame.lamp_left == "" and "asked about here" in _refused(_step(again, act("said_off")))[-1]
        return
    frame = until(again, lambda f: isinstance(f, Telemetry), commands=[ResumeSession(by=BY, session_id=ONE)])
    assert frame.lamp_left == xgaze.LEFT_LIT, "in a session too"
    assert ">The lamp is off</button>" in fragments(frame, view())["standing"]
    assert without(tmp_path, folders).lamp_left, "each start says it, until somebody says that it is off"
    frame = _step(again, act("said_off"))
    assert frame.lamp_left == "" and fragments(frame, view())["standing"] == ""
    assert any(row.by == BY and "says that the eye lamp, which may have been left on, is off" in row.said for row in frame.controls)
    kept = json.loads(word.read_text())
    assert kept["said_off"]["by"] == "jake" and (kept["fixed"] or kept["dark"] is False), "the word stays"
    assert without(tmp_path, folders).lamp_left == ""
    assert len([name for name, _ in sim.asked[asked:] if name != "state"]) <= (last == "asked") * 99


def test_a_later_start_with_the_eye_tracker_ends_the_warning(tmp_path):
    folders = _folders(tmp_path)
    service, sim = opened(tmp_path, folders=folders)
    assert test_service._made(folders).lamp_left == "", "another program uses it now, and sees to it"
    warned = without(tmp_path, folders)
    assert warned.lamp_left
    _step(warned, act("said_off"))
    again = _made(folders, eye_tracker=sim)
    assert again.lamp_left == "" and again.tracker.permission.left is not None
    assert without(tmp_path, folders).lamp_left, "it was in use again since that person said so"
    again = _made(folders, eye_tracker=sim)
    until(again, lambda f: f.tracker.eye_lamp == "off" and not again.tracker.permission.unproved
          and not again.tracker.permission.owed, commands=[act("released")])
    assert without(tmp_path, folders).lamp_left == ""


@pytest.mark.parametrize("last", ["a person's word", "a start that has no answer yet", "a release not confirmed",
                                  "confirmed", "torn"])
def test_a_program_that_only_tries_keeps_no_warning_back(tmp_path, last):
    folders = _folders(tmp_path)
    opened(tmp_path, folders=folders)  # It has the eye tracker's lock.
    (path,) = xgaze.ORDER_FILE.parent.glob("*.word")
    word = json.loads(path.read_text())
    path.write_text("{" if last == "torn" else json.dumps({**word, **{
        "a person's word": {}, "a start that has no answer yet": {"since": 1.0, "steady": 1.0},
        "a release not confirmed": {"fixed": False, "dark": False},
        "confirmed": {"fixed": False, "dark": True}}[last]}))
    assert bool(test_service._made(folders).lamp_left) is (last not in ("a person's word", "confirmed"))


def test_a_look_the_disk_did_not_take_leaves_the_warning(tmp_path, monkeypatch):
    folders = _folders(tmp_path)
    opened(tmp_path, folders=folders)
    again = without(tmp_path, folders)
    monkeypatch.setattr(eyelamp, "_whole", raises(OSError))
    frame = _step(again, act("said_off"))
    assert "the warning stays" in _refused(frame)[-1] and frame.lamp_left == xgaze.LEFT_LIT


def test_a_fixed_from_another_computer_is_recorded_as_that(tmp_path):
    """And one without a person's confirmation, or a name, never goes."""
    from wl_xcon import link

    class Came:
        def __init__(self, peer):
            self.peer = peer

        def get(self, name):
            return self.peer

    assert link.came_from("the rig PC's page", Came("127.0.0.1")) == "the rig PC's page"
    assert link.came_from("the rig PC's page", Came("10.0.0.9")) == (
        "another computer, 10.0.0.9, which says: the rig PC's page")
    assert link.came_from("", Came("10.0.0.9")) == "another computer, 10.0.0.9"
    service, sim = opened(tmp_path)
    sim.power_cut()
    until(service, lambda f: f.tracker.question == "head")
    assert "confirms it" in _refused(_step(service, act("fixed")))[-1] and not sim.eye_lamp
    import dataclasses

    until(service, lambda f: f.tracker.eye_lamp == "on", commands=[
        dataclasses.replace(fixed(service), where="another computer, 10.0.0.9")])
    (row,) = [r for r in rows(service) if r["what"] == "head" and "asked for" in r["how"]]
    assert (row["where"], row["by"]["name"]) == ("another computer, 10.0.0.9", "jake")
    lit = [r for r in rows(service) if r["what"] == "eye_lamp" and r["may_be_lit"]]
    assert lit[-1]["where"] == "another computer, 10.0.0.9"


def test_who_stops_the_service_reads_that_the_lamp_stays_on(tmp_path, capsys):
    service, sim = opened(tmp_path)
    service.tracker_left()
    assert "stopping wlx taskd does not turn it off" in capsys.readouterr().err and sim.eye_lamp
    until(service, lambda f: f.tracker.eye_lamp == "off", commands=[act("released")])
    service.tracker_left()
    assert capsys.readouterr().err == ""


# ---- a new process of ours after one that was killed ----


def test_a_sessions_files_wait_for_the_row_that_ends_its_permission(tmp_path, monkeypatch):
    """It is written beside, on a thread of its own: landing while `DONE` was being written, it kept the
    session from having one until the next start."""
    folders = _folders(tmp_path)
    service, sim = opened(tmp_path, folders=folders)
    until(service, lambda f: not service.tracker.permission.owed)
    slow, write = threading.Event(), eyelamp.Permission.write_owed
    monkeypatch.setattr(eyelamp.Permission, "write_owed", lambda self: slow.wait(20) and write(self))
    xcon = folders[2] / ONE / "xcon"
    until(service, lambda f: not service.tracker.ended, commands=[_end()])
    for _ in range(40):
        _step(service)
    assert not (xcon / "DONE").exists()
    slow.set()
    until(service, lambda f: (xcon / "DONE").exists())
    assert '"why": "ended"' in (xcon / "eye_tracker.jsonl").read_text()


def test_a_lamp_left_on_by_an_ended_session_is_dark_before_the_next_animals_opens(tmp_path):
    folders = _folders(tmp_path)
    service, sim = opened(tmp_path, folders=folders)
    sim.deaf |= {"close", "head", "state", "check"}
    until(service, lambda f: (folders[2] / ONE / "xcon" / "DONE").exists(), commands=[_end()])
    again = _made(folders, eye_tracker=sim)
    frame = _step(again)
    assert sim.eye_lamp and frame.tracker.eye_lamp == "not known" and frame.tracker.may_be_on
    sim.deaf.clear()
    until(again, lambda f: f.tracker.eye_lamp == "off")
    assert sim.held is None and not sim.eye_lamp and sim.names("open")[1:] == []


def test_a_session_that_waits_for_its_return_is_taken_up_again_dark(tmp_path):
    folders = _folders(tmp_path)
    service, sim = opened(tmp_path, folders=folders)
    sim.deaf.add("close")
    _step(service, _end(returned=None))
    again = _made(folders, eye_tracker=sim)
    sim.deaf.clear()
    until(again, lambda f: not sim.eye_lamp and f.tracker.eye_lamp == "off",
          commands=[ResumeSession(by=BY, session_id=ONE)])
    assert again.tracker.permission.held is None


def test_a_release_as_it_opened_holds_after_a_restart_of_ours(tmp_path):
    folders, sim = _folders(tmp_path), Simulated()
    service = _made(folders, eye_tracker=sim)
    ready(service)
    real, took, go = sim._open, threading.Event(), threading.Event()

    def slow(fields):
        answer = real(fields)
        took.set()
        go.wait(5)
        return answer

    sim._open = slow
    sim.deaf.add("head")
    _step(service, _open_now(service))
    assert took.wait(5) and sim.eye_lamp
    _step(service, act("released"))
    sim.deaf.clear()
    again = _made(folders, eye_tracker=sim)
    go.set()
    until(again, lambda f: isinstance(f, Telemetry) and not sim.eye_lamp,
          commands=[ResumeSession(by=BY, session_id=ONE)])
    assert again.tracker.permission.held is None
    assert _refused(_step(again, _start()))


def test_no_file_of_the_session_has_a_persons_name_outside_by_for_the_eye_tracker(
        tmp_path, monkeypatch, listening):
    """Every press on the eye tracker by one person, a release and an End in a trial among them."""
    import dataclasses

    from wl_xcon.actor import Box

    by, name = Box("Zebulon"), "Zebulon"
    service, sim = opened(tmp_path)
    monkeypatch.setattr(taskd, "_reads_gaze", lambda task: False)
    tell = line(service, listening)

    def press(name_of, **more):
        return dataclasses.replace(act(name_of), by=by, where="the rig PC's page", **more)

    sim.power_cut()
    until(service, lambda f: f.tracker.question == "head")
    until(service, lambda f: f.tracker.eye_lamp == "on",
          commands=[press("fixed", confirmed=eyelamp.PageShown(service.tracker.changes))])
    over, frames = endless(monkeypatch)

    def both():
        try:
            tell(press("released"))
            return tell(dataclasses.replace(_end(), by=by))
        finally:
            over.set()

    thread, _ = pressing(frames, both)
    until(service, lambda f: f.phase == "between_runs" and f.trials, commands=[_start(trials=1)])
    thread.join(20)
    _step(service, press("without_eyes"), press("restart"))
    for _ in range(20):
        _step(service)
        time.sleep(0.005)

    def words(value, path=()):
        if isinstance(value, dict):
            return [w for key, one in value.items() for w in words(one, (*path, key))]
        if isinstance(value, list):
            return [w for one in value for w in words(one, path)]
        return [path] if name in str(value) else []

    folder, seen = service.root / ONE, []
    for file in folder.rglob("*.json*"):
        for text in file.read_text().splitlines() if file.suffix == ".jsonl" else [file.read_text()]:
            seen += [(file.name, *path) for path in words(json.loads(text))]
    assert {path[-2:] for path in seen} == {("by", "name")}, seen
    for row in rows(service):
        assert set(xgaze.FIELDS[row["what"]]) == set(row) - {"at", "run", "trial", "during", "by", "what"}
    commands = {(r["what"], r.get("command")) for r in rows(service) if r["by"] and r["by"]["name"] == name}
    assert commands >= {("head", None), ("eye_lamp", None), ("asked", "head"), ("asked", "close")}


# ---- the second review of 2026-12-25 ----


def test_a_release_while_our_own_session_opens_is_the_last_word(tmp_path, monkeypatch, listening):
    """The sync box takes a moment to open its session, and the head is released meanwhile."""
    from wl_xcon import syncbox

    service = _made(_folders(tmp_path), eye_tracker=Simulated())
    sim = service.tracker.wire
    ready(service)
    tell, real, told = line(service, listening), syncbox.Simulated.open, []

    def slow(self, *args, **named):
        told.append(tell(act("released")))
        return real(self, *args, **named)

    monkeypatch.setattr(syncbox.Simulated, "open", slow)
    frame = until(service, lambda f: isinstance(f, Telemetry) and f.tracker.question == "choose",
                  commands=[_open_now(service)])
    assert told[0]["taken"] and sim.names("open") == [] and not sim.eye_lamp
    assert "after the form was sent" in frame.tracker.said
    until(service, lambda f: f.tracker.eye_lamp == "on", commands=[fixed(service)])


def test_a_release_before_the_resume_outlives_two_kills(tmp_path, listening):
    folders = _folders(tmp_path)
    service, sim = opened(tmp_path, folders=folders)
    again = _made(folders, eye_tracker=sim)
    until(again, lambda f: f.tracker.eye_lamp == "on")
    assert _step(again).tracker.dark_in_s > 500 and "resume the session" in _step(again).tracker.said
    sim.deaf |= {"head", "state", "close"}
    assert line(again, listening)(act("released"))["taken"]
    until(again, lambda f: not again.tracker.permission.owed)
    third = _made(folders, eye_tracker=sim)
    assert sim.eye_lamp
    sim.deaf.clear()
    until(third, lambda f: not sim.eye_lamp)
    frame = until(third, lambda f: isinstance(f, Telemetry) and f.tracker.phase == "open",
                  commands=[ResumeSession(by=BY, session_id=ONE)])
    assert not sim.eye_lamp and frame.tracker.question == ""


def test_after_a_restart_a_person_says_that_the_head_is_still_fixed_and_the_run_plays(tmp_path):
    folders = _folders(tmp_path)
    _, sim = opened(tmp_path, folders=folders)
    again = _made(folders, eye_tracker=sim)
    until(again, lambda f: isinstance(f, Telemetry) and f.tracker.question == "still",
          commands=[ResumeSession(by=BY, session_id=ONE)])
    refused = _step(again, _start(trials=1))
    assert any("still fixed" in row.said for row in refused.controls) or _refused(refused)
    assert trials(again) == [] and sim.eye_lamp
    until(again, lambda f: f.tracker.question == "", commands=[fixed(again)])
    until(again, lambda f: f.phase == "between_runs" and f.trials, commands=[_start(trials=1)])
    assert len(trials(again)) == 1 and len(sim.names("open")) == 1 and sim.names("head") == []
    (said,) = [r for r in rows(again) if r["what"] == "head" and "restart" in r["how"]]
    assert said["by"]["name"] == "jake"


def test_nobody_says_so_and_the_lamp_goes_after_the_time_that_is_left(tmp_path, monkeypatch):
    folders = _folders(tmp_path)
    _, sim = opened(tmp_path, folders=folders)
    monkeypatch.setattr(eyelamp, "UNASKED_S", 0.3)
    again = _made(folders, eye_tracker=sim)
    limit = time.monotonic() + 10
    while sim.eye_lamp:  # No pass is taken: a long trial, or a service that waits for something.
        assert time.monotonic() < limit
        time.sleep(0.01)
    frame = until(again, lambda f: f.tracker.faults)
    assert frame.tracker.faults == (xgaze.unasked_said(0.3),)


def test_a_second_wlx_taskd_for_the_same_tracker_is_refused_and_says_who_has_it(tmp_path):
    service, sim = opened(tmp_path / "a")
    asked = len([1 for name, _ in sim.asked if name != "state"])
    with pytest.raises(SystemExit, match="another wlx taskd on this computer uses this eye tracker .process"):
        test_service._made(_folders(tmp_path / "b"), eye_tracker=sim)
    assert sim.eye_lamp and len([1 for name, _ in sim.asked if name != "state"]) == asked
    assert _step(service).tracker.eye_lamp == "on"


def test_a_disk_that_hangs_at_a_release_holds_up_no_frame_and_the_lamp_goes(tmp_path, monkeypatch, listening):
    service, sim = opened(tmp_path)
    monkeypatch.setattr(taskd, "_reads_gaze", lambda task: False)
    tell, (over, frames) = line(service, listening), endless(monkeypatch)
    go, hung = threading.Event(), []
    real = eyelamp.Permission._put

    def hangs(self, word):
        hung.append(1)
        go.wait(20)
        return real(self, word)

    def press():
        monkeypatch.setattr(eyelamp.Permission, "_put", hangs)
        try:
            answer = tell(act("released"))
            lit, count = sim.eye_lamp, len(frames)
            time.sleep(0.1)
            return answer, lit, len(frames) - count, len(hung)
        finally:
            over.set()
            go.set()

    thread, gave = pressing(frames, press)
    until(service, lambda f: f.phase == "between_runs" and f.trials, commands=[_start(trials=1)])
    thread.join(20)
    answer, lit, more, waiting = gave[0]
    assert answer and answer["off"] is True and not lit and more > 5 and waiting == 1
    until(service, lambda f: not service.tracker.permission.owed)


# ---- no start ends with a lamp left lit (the review of 2026-12-25) ----


@pytest.fixture
def left_lit(tmp_path, monkeypatch):
    """A lamp lit in a session whose `wlx taskd` was killed, and `--eye-tracker simulated` naming the
    tracker that holds it; its folders."""
    folders = _folders(tmp_path)
    service, sim = opened(tmp_path, folders=folders)
    killed(RUNNING.pop().tracker)
    monkeypatch.setattr(xgaze, "named", lambda name: sim)
    assert sim.eye_lamp
    return folders, sim


def start(folders, *more, **named):
    return main(test_service._taskd_args(folders, "--allocation", test_service.ALLOCATION,
                                         "--eye-tracker", "simulated", *more, **named))


def raises(kind):
    def fails(*args, **named):
        raise kind("made to fail")
    return fails


def soon(true, within=10.0):
    limit = time.monotonic() + within
    while not true():
        assert time.monotonic() < limit
        time.sleep(0.01)


def dark_with_its_session(sim, capsys):
    assert not sim.eye_lamp and sim.held["session"] == ONE and sim.names("close") == []
    assert len(sim.names("open")) == 1
    said = capsys.readouterr().err
    assert "did not start, so the eye tracker was told that the head is free. The eye lamp is off." in said


@pytest.mark.parametrize("owner, name, kind", [
    ("cli", "_require_file", SystemExit), ("service", "_bridge_refused", SystemExit),
    ("service", "_tracker_refused", ValueError), ("service", "_load_rig", SystemExit),
    ("service", "_load_allocation", SystemExit), ("service", "_sync_refused", SystemExit),
    ("cli", "_trial_stream_key", SystemExit), ("service", "lock_rig", OSError),
    ("link", "ZmqLink", OSError), ("cli", "_open_trial_stream", OSError),
    ("service", "_sync_box", OSError), ("service", "display_for", RuntimeError),
    ("stranded", "find", OSError), ("service", "_demo_folder_split", OSError),
    ("kiosk", "open_kiosks", OSError), ("handoff", "owed", PermissionError),
    ("hostclock", "for_warning", RuntimeError), ("service.Service", "__init__", MemoryError),
    ("xgazelink", "Listener", OSError), ("service", "_say_started", BrokenPipeError),
    ("service.Service", "_refresh_host_clock", RuntimeError), ("service.Service", "publish", None),
])
def test_whatever_ends_a_start_the_lamp_goes_dark(left_lit, monkeypatch, capsys, owner, name, kind):
    """Each thing a start does before the eye tracker's first pass, made to fail."""
    import importlib

    folders, sim = left_lit
    module, _, cls = owner.partition(".")
    target = importlib.import_module(f"wl_xcon.{module}")
    target = getattr(target, cls) if cls else target
    if kind is None:  # From the first pass on it is the running program's: 7.3 point 8.
        monkeypatch.setattr(target, name, raises(RuntimeError))
        with pytest.raises(RuntimeError):
            start(folders)
        assert sim.eye_lamp and "may still be on" in capsys.readouterr().err
        return
    monkeypatch.setattr(target, name, raises(kind))
    with pytest.raises(kind):
        start(folders, "--demo-root", str(folders[2].parent / "demos"))
    dark_with_its_session(sim, capsys)


@pytest.mark.parametrize("more, over", [
    (["--eye-lamp-limit", "0"], {}), (["--eye-tracker-state-timeout", "nan"], {}), (["--kiosk"], {}),
    (["--sync-token-file", "x"], {}), (["--eye-source", "nonsense"], {}), ([], {"link": "tcp://127.0.0.1:0"}),
    ([], {"link": "tcp://10.1.2.3:0,tcp://10.1.2.3:0"}), (["--demo-root", "FILE"], {}),
    (["--eye-lamp-limit", "none", "--kiosk"], {}), (["--demo", "DEMO"], {})])
def test_a_start_that_is_refused_darkens(left_lit, tmp_path, capsys, more, over):
    folders, sim = left_lit
    (tmp_path / "FILE").write_text("")
    with pytest.raises(SystemExit):
        start(folders, *[str(tmp_path / one) if one in ("FILE", "DEMO") else one for one in more], **over)
    dark_with_its_session(sim, capsys)


def test_a_start_that_waits_for_a_demo_to_end_darkens_first(left_lit, monkeypatch, capsys):
    from wl_xcon import service as module

    folders, sim = left_lit
    seen = []

    def lock(*, exclusive, wait=False):
        if wait:
            seen.append(sim.eye_lamp)
            raise KeyboardInterrupt
        return None

    monkeypatch.setattr(module, "lock_rig", lock)
    assert start(folders) == 130 and seen == [False]


def test_a_start_that_hangs_darkens_once_the_time_is_over(left_lit, monkeypatch, capsys):
    from wl_xcon import service as module

    folders, sim = left_lit
    limit = time.monotonic() + 10

    def hangs(path):
        while sim.eye_lamp:
            assert time.monotonic() < limit
            time.sleep(0.01)
        raise SystemExit("and gave up")

    monkeypatch.setattr(module, "_load_rig", hangs)
    with pytest.raises(SystemExit, match="and gave up"):
        start(folders, "--eye-lamp-limit", "0.2")
    assert not sim.eye_lamp


@pytest.mark.parametrize("before", ["a start stopped", "a computer started again", "a release not confirmed"])
def test_starts_that_hang_one_after_another_put_the_darkening_off_no_longer(left_lit, monkeypatch, capsys,
                                                                            before):
    """Each counted its own ten minutes, so one stopped and started again every nine left the lamp lit."""
    from wl_xcon import service as module

    folders, sim = left_lit
    monkeypatch.setattr(module, "_load_rig", raises(KeyboardInterrupt))
    with pytest.raises(KeyboardInterrupt):  # As if killed: a person's stop darkens nothing.
        start(folders)
    (path,) = xgaze.ORDER_FILE.parent.glob("*.word")
    word = json.loads(path.read_text())
    assert sim.eye_lamp and word["since"] is not None, "the first start began the count, however far it came"
    path.write_text(json.dumps({**word, **{
        "a start stopped": {"since": word["since"] - 599.8, "steady": word["steady"] - 599.8},
        "a computer started again": {"boot": "another"},
        "a release not confirmed": {"fixed": False, "dark": False}}[before]}))
    limit = time.monotonic() + 10

    def hangs(path):
        while sim.eye_lamp and time.monotonic() < limit:
            time.sleep(0.01)
        raise KeyboardInterrupt

    monkeypatch.setattr(module, "_load_rig", hangs)
    with pytest.raises(KeyboardInterrupt):
        start(folders)
    assert not sim.eye_lamp


@pytest.fixture
def told(monkeypatch):
    """What a start says, each as it is said. **Not `capsys`**: it loses what another thread prints while it
    is read (`getvalue`, then `truncate`)."""
    from wl_xcon import service as module

    said, real = [], module._tell
    monkeypatch.setattr(module, "_tell", lambda one: (real(one), said.append(one)))
    return said


@pytest.fixture
def silent(left_lit, monkeypatch):
    """The eye tracker answers nothing, and what is said of it is short of patience."""
    folders, sim = left_lit
    monkeypatch.setattr(eyelamp, "NO_START_S", 0.2)
    monkeypatch.setattr(eyelamp, "DARK_AGAIN_S", 0.2)
    monkeypatch.setattr(eyelamp, "REPEAT_S", 0.05)
    sim.deaf |= {"head", "close", "state"}
    late = threading.Timer(15.0, sim.deaf.clear)  # So that a test that fails ends, too.
    late.start()
    yield folders, sim
    late.cancel()


def told_again(sim, times=4):
    """`times` more of "free", each with a number of its own; and that it answers again."""
    asked = len(sim.names("head"))
    soon(lambda: len(sim.names("head")) >= asked + times)
    assert sim.eye_lamp and len(set(sim.orders[-times:])) == times and sim.orders[-times:] == sorted(sim.orders[-times:])
    sim.deaf.clear()
    soon(lambda: not sim.eye_lamp)


def test_a_start_that_hangs_tells_a_silent_eye_tracker_until_it_confirms(silent, monkeypatch, told):
    from wl_xcon import service as module

    folders, sim = silent

    def hangs(path):
        # A fast computer had its four tries within the first wait, and was confirmed with one message.
        soon(lambda: len(told) == 1)
        assert "does not confirm" in told[0]
        told_again(sim)
        soon(lambda: len(told) == 2)
        soon(lambda: not module._TRACKER_MADE.lock.locked())  # It has let go.
        asked = len(sim.asked)
        time.sleep(0.4)
        assert len(sim.asked) == asked, "confirmed, so nothing more is sent"
        raise KeyboardInterrupt

    monkeypatch.setattr(module, "_load_rig", hangs)
    with pytest.raises(KeyboardInterrupt):
        start(folders, "--eye-lamp-limit", "0.1")
    assert len(told) == 2 and "told that the head is free" in told[0] and "has confirmed it now" in told[1]
    assert sim.renewed <= 2, "one connection for all of it"


@pytest.mark.parametrize("how", ["answers", "one answer lost", "answers, and one lost later", "the box is back"])
def test_whenever_the_eye_tracker_answers_again_it_is_confirmed_and_said(silent, monkeypatch, how):
    """At each point between a "free" asked for, its number on the disk, sent, answered, and `state` read."""
    import types

    from wl_xcon import service as module

    folders, sim = silent
    for name, value in (("NO_START_S", 0.03), ("REPEAT_S", 0.002), ("WATCH_S", 0.002), ("TOO_OLD_S", 0.02),
                        ("DARK_AGAIN_S", 0.01)):
        monkeypatch.setattr(eyelamp, name, value)
    (path,) = xgaze.ORDER_FILE.parent.glob("*.word")
    word, held, said = path.read_text(), dict(sim.held), []
    monkeypatch.setattr(module, "_tell", said.append)
    count = at = 0
    lose = []

    def point(where):
        nonlocal count
        count += 1
        if count == at:
            sim.deaf.clear()
            sim.box = True
            if how == "one answer lost":
                lose.append(1)
        elif count == at + 3 and how == "answers, and one lost later":
            lose.append(1)

    def around(owner, name):
        real = getattr(owner, name)

        def wrapped(*args, **named):
            point(name)
            try:
                return real(*args, **named)
            finally:
                point(name)

        monkeypatch.setattr(owner, name, wrapped)

    carry = sim._carry

    def carried(*args):
        point("sent")
        answer = carry(*args)
        point("answered")
        if lose:
            lose.pop()
            raise xgaze.NoAnswer("no answer came")
        return answer

    monkeypatch.setattr(sim, "_carry", carried)
    for owner, name in ((eyelamp.Orders, "dark"), (eyelamp.Orders, "next"), (eyelamp, "_whole"),
                        (xgaze.Tracker, "_see"), (eyelamp.Permission, "proved"), (eyelamp.Permission, "end"),
                        (eyelamp.Keeper, "step"), (eyelamp.Gate, "goes_on"), (eyelamp.Gate, "eye_word")):
        around(owner, name)
    for at in [*range(1, 60), *range(60, 400, 9)]:
        path.write_text(word)
        sim.held, sim.eye_lamp, sim.box, count = dict(held), True, how != "the box is back", 0
        sim.deaf |= {"head", "close", "state"} if how != "the box is back" else set()
        said.clear()
        start_ = module._Start()
        thread = threading.Thread(target=module._go_dark, args=(types.SimpleNamespace(
            eye_tracker="simulated", start=start_),), daemon=True)
        thread.start()
        thread.join(5)
        ended = not thread.is_alive()
        start_.over.set()
        assert ended and not sim.eye_lamp and said[-1].endswith("The eye lamp is off."), (at, said)
        assert len(said) <= 2 and json.loads(path.read_text())["dark"] is True, (at, said, path.read_text())
        assert sim.held["head"] == "free", at


@pytest.mark.parametrize("disk", ["slow", "never"])
def test_off_is_said_once_the_disk_has_the_word_that_says_so(silent, monkeypatch, disk):
    """A disk that stood still for longer than a program is given to end left the word "fixed" there, although
    "off" had been said: the next start then asked about a lamp that was off."""
    import types

    from wl_xcon import service as module

    folders, sim = silent
    sim.deaf.clear()
    said, whole = [], eyelamp._whole
    (path,) = xgaze.ORDER_FILE.parent.glob("*.word")
    monkeypatch.setattr(eyelamp, "KEPT_S", 10.0 if disk == "slow" else 0.1)

    def stands_still(where, word):
        if disk == "never":
            raise OSError("no room")
        time.sleep(0.3)  # Far above `REPEAT_S` here.
        whole(where, word)

    monkeypatch.setattr(eyelamp, "_whole", stands_still)
    monkeypatch.setattr(module, "_tell", lambda one: said.append((one, json.loads(path.read_text()))))
    module._go_dark(types.SimpleNamespace(eye_tracker="simulated", start=module._Start()))
    ((text, word),) = said
    assert "The eye lamp is off." in text and not sim.eye_lamp
    assert (word.get("dark") is True) == (disk == "slow") == (module._NOT_KEPT not in text)


def test_what_the_eye_tracker_says_in_a_run_is_on_the_feed_in_that_run(tmp_path, monkeypatch):
    link = _Script({})
    service, sim = opened(tmp_path, link=link)
    turn, told = service.tracker.trial_over, []

    def over():
        turn()
        if not told:
            told.append(service.tracker._say("note", "said after the first trial"))

    monkeypatch.setattr(service.tracker, "trial_over", over)
    until(service, lambda f: f.phase == "between_runs" and f.trials, commands=[_start(trials=3)])
    assert any(row.said == "said after the first trial" for f in link.published
               if isinstance(f, Telemetry) and f.phase == "running" for row in f.controls)


def test_an_eye_tracker_that_answers_in_the_first_wait_is_said_once(silent, monkeypatch, told):
    from wl_xcon import service as module

    folders, sim = silent
    monkeypatch.setattr(eyelamp, "NO_START_S", 10.0)

    def hangs(path):
        told_again(sim)
        soon(lambda: told)
        soon(lambda: not module._TRACKER_MADE.lock.locked())
        raise KeyboardInterrupt

    monkeypatch.setattr(module, "_load_rig", hangs)
    with pytest.raises(KeyboardInterrupt):
        start(folders, "--eye-lamp-limit", "0.1")
    assert len(told) == 1 and told[0].endswith("told that the head is free. The eye lamp is off.")


def test_a_start_stopped_while_it_hangs_sends_nothing_after_it(silent, monkeypatch):
    from wl_xcon import service as module

    folders, sim = silent

    def hangs(path):
        soon(lambda: len(sim.names("head")) > 2)
        raise KeyboardInterrupt

    monkeypatch.setattr(module, "_load_rig", hangs)
    with pytest.raises(KeyboardInterrupt):
        start(folders, "--eye-lamp-limit", "0.1")
    soon(lambda: not module._TRACKER_MADE.lock.locked())  # It has let go by itself.
    asked = len(sim.asked)
    time.sleep(0.4)
    assert len(sim.asked) == asked


def test_a_start_that_goes_on_is_not_held_up_and_its_person_has_the_last_word(silent, monkeypatch):
    """The darkening lets go at once, the service's own goes on with it, and what a person then says stays."""
    from wl_xcon import service as module

    folders, sim = silent
    load, took, last = module._load_rig, [], []

    def loads(path):
        soon(lambda: len(sim.names("head")) > 2)
        took.append(time.monotonic())
        return load(path)

    def serves(self, stop):
        took.append(time.monotonic())
        soon(lambda: self.tracker.permission.unproved and len(sim.names("head")) > 5)
        sim.deaf.clear()
        soon(lambda: not self.tracker.permission.unproved)
        assert not sim.eye_lamp
        asked = len(sim.names("head"))
        permission = self.tracker.permission
        time.sleep(0.6)
        last.append((len(sim.names("head")) == asked, permission.unproved))

    monkeypatch.setattr(module, "_load_rig", loads)
    monkeypatch.setattr(test_service.Service, "serve", serves)
    assert start(folders, "--eye-lamp-limit", "0.1") == 0
    assert took[1] - took[0] < 5 and last == [(True, False)], "nothing of the darkening is left"


@pytest.mark.parametrize("stopped", [False, True])
def test_a_start_that_fails_ends_once_the_eye_tracker_confirms(silent, monkeypatch, capsys, stopped):
    from wl_xcon import service as module

    folders, sim = silent
    real = eyelamp.Gate.goes_on
    monkeypatch.setattr(module, "_seen", lambda: True)
    monkeypatch.setattr(module, "UNSEEN_S", 0.1)

    def goes_on(self, stop):
        assert len(self.keeper.told) <= 1
        if stopped:
            threading.Timer(0.5, _thread.interrupt_main).start()
            return real(self, stop)
        threading.Thread(target=told_again, args=(sim,), daemon=True).start()
        return real(self, stop)

    monkeypatch.setattr(eyelamp.Gate, "goes_on", goes_on)
    monkeypatch.setattr(module, "_load_rig", raises(SystemExit))
    with pytest.raises(SystemExit, match="made to fail"):
        start(folders)
    said = capsys.readouterr().err
    assert sim.eye_lamp is stopped and ("has confirmed it now" in said) is not stopped
    assert said.count("The eye lamp may still be on, and the eye tracker does not confirm that it is off. Trying "
                      "again every second. If the lamp is on: pull the eye box's plug. To work without the eye "
                      "tracker: press Ctrl-C, then start without --eye-tracker. Why it did not start: made to "
                      "fail\n") == 1
    (path,) = xgaze.ORDER_FILE.parent.glob("*.word")
    if stopped:
        soon(lambda: json.loads(path.read_text())["fixed"] is False)
        assert json.loads(path.read_text())["dark"] is False
        assert test_service._made(folders).lamp_left == xgaze.LEFT_LIT, "started without it, as it says"


@pytest.mark.parametrize("before", [False, True])
def test_a_start_that_fails_with_no_terminal_ends_by_itself_and_the_next_one_tells_it(
        silent, monkeypatch, capsys, before):
    """`before`: while its time was over already, so that another thread was at it."""
    from wl_xcon import service as module

    folders, sim = silent
    monkeypatch.setattr(module, "UNSEEN_S", 1.0)
    warned = []

    def fails(path):
        if before:
            soon(lambda: len(sim.names("head")) > 2)
        threading.Timer(0.6, lambda: warned.append(len(xgaze.left_lit()))).start()
        raise SystemExit("made to fail")

    monkeypatch.setattr(module, "_load_rig", fails)
    began = time.monotonic()
    with pytest.raises(SystemExit) as ended:
        start(folders, *(["--eye-lamp-limit", "0.05"] if before else []))
    assert ended.value.code == module.UNCONFIRMED and 1.0 <= time.monotonic() - began < 10
    said = capsys.readouterr().err
    assert "made to fail" in said and said.count("Not tried any more after 1 s") == 1
    last = said.splitlines()[-1]
    assert last.endswith("To work without the eye tracker: start without --eye-tracker.") and sim.eye_lamp
    assert "Ctrl-C" not in last, "it has ended"
    assert warned == [1], "a start that only tries keeps no warning back"
    (path,) = xgaze.ORDER_FILE.parent.glob("*.word")
    word = json.loads(path.read_text())
    assert word["fixed"] is False and word["dark"] is False
    sim.deaf.clear()
    monkeypatch.setattr(module, "_load_rig", raises(SystemExit))
    with pytest.raises(SystemExit, match="made to fail"):
        start(folders)
    assert not sim.eye_lamp


def test_no_terminal_is_one_that_shows_nothing(monkeypatch):
    import types

    from wl_xcon import service as module

    for stream, seen in ((None, False), (types.SimpleNamespace(isatty=lambda: True), True),
                         (types.SimpleNamespace(isatty=lambda: False), False)):
        monkeypatch.setattr(module.sys, "stderr", stream)
        assert module._seen() is seen


def test_a_start_that_waits_for_a_demo_goes_on_telling_it(silent, monkeypatch):
    from wl_xcon import service as module

    folders, sim = silent

    def lock(*, exclusive, wait=False):
        if wait:
            told_again(sim)
            raise KeyboardInterrupt
        return None

    monkeypatch.setattr(module, "lock_rig", lock)
    assert start(folders) == 130 and not sim.eye_lamp


def test_a_darkening_that_breaks_is_tried_again(silent, monkeypatch, capsys):
    from wl_xcon import service as module

    folders, sim = silent
    sim.deaf.clear()
    real, broken = module._xgaze.Tracker, []

    def breaks(*args, **named):
        if len(broken) < 3:
            broken.append(1)
            raise RuntimeError("no thread to be had")
        return real(*args, **named)

    monkeypatch.setattr(module._xgaze, "Tracker", breaks)
    monkeypatch.setattr(module, "_load_rig", raises(SystemExit))
    with pytest.raises(SystemExit):
        start(folders)
    assert not sim.eye_lamp and capsys.readouterr().err.count("could not be told") == 1


def test_a_start_that_hangs_once_it_has_the_eye_tracker_goes_on_telling_it(silent, monkeypatch):
    """Before its first pass between runs."""
    from wl_xcon import service as module

    folders, sim = silent
    (path,) = xgaze.ORDER_FILE.parent.glob("*.word")
    path.write_text(json.dumps({**json.loads(path.read_text()), "fixed": False, "dark": False}))

    def hangs(*args, **named):
        told_again(sim)
        raise KeyboardInterrupt

    monkeypatch.setattr(module, "_say_started", hangs)
    start(folders, "--eye-lamp-limit", "none")
    assert not sim.eye_lamp


def test_a_start_that_cannot_tell_how_long_is_left_takes_it_that_none_is(left_lit, monkeypatch, capsys):
    from wl_xcon import service as module

    folders, sim = left_lit
    limit = time.monotonic() + 10

    def hangs(path):
        while sim.eye_lamp and time.monotonic() < limit:
            time.sleep(0.01)
        raise KeyboardInterrupt

    monkeypatch.setattr(xgaze, "time_left", raises(RuntimeError))
    monkeypatch.setattr(module, "_load_rig", hangs)
    with pytest.raises(KeyboardInterrupt):
        start(folders)
    assert not sim.eye_lamp


def test_a_start_that_hangs_with_no_limit_leaves_the_lamp(left_lit, monkeypatch, capsys):
    from wl_xcon import service as module

    folders, sim = left_lit

    def hangs(path):
        time.sleep(0.5)
        raise KeyboardInterrupt

    monkeypatch.setattr(module, "_load_rig", hangs)
    with pytest.raises(KeyboardInterrupt):
        start(folders, "--eye-lamp-limit", "none")
    assert sim.eye_lamp


def test_a_start_that_fails_as_its_time_runs_out_ends_only_once_the_lamp_was_seen_to(
        left_lit, monkeypatch, capsys):
    """The thread that darkens after the limit goes with the program: it is waited for."""
    from wl_xcon import service as module

    folders, sim = left_lit
    real, begun = xgaze.Tracker.no_start, threading.Event()

    def slow(self, stop):
        begun.set()
        time.sleep(0.3)
        return real(self, stop)

    def hangs(path):
        assert begun.wait(10)
        raise SystemExit("and gave up")

    monkeypatch.setattr(xgaze.Tracker, "no_start", slow)
    monkeypatch.setattr(module, "_load_rig", hangs)
    with pytest.raises(SystemExit, match="and gave up"):
        start(folders, "--eye-lamp-limit", "0.2")
    assert not sim.eye_lamp and "The eye lamp is off." in capsys.readouterr().err


def test_a_start_that_goes_on_after_its_time_ran_out_waits_for_its_own_darkening(
        left_lit, monkeypatch, capsys):
    """Not "another wlx taskd": it is this one's own thread."""
    from wl_xcon import service as module

    folders, sim = left_lit
    real, load, begun, served = xgaze.Tracker.no_start, module._load_rig, threading.Event(), []

    def slow(self, stop):
        begun.set()
        time.sleep(0.5)
        return real(self, stop)

    def loads(path):
        assert begun.wait(10)
        return load(path)

    monkeypatch.setattr(xgaze.Tracker, "no_start", slow)
    monkeypatch.setattr(module, "_load_rig", loads)
    monkeypatch.setattr(test_service.Service, "serve", lambda self, stop: (
        served.append(self.tracker), soon(lambda: not sim.eye_lamp)))
    assert start(folders, "--eye-lamp-limit", "0.2") == 0
    assert served and served[0].permission.left is None and not sim.eye_lamp


@pytest.mark.parametrize("last", ["none", "released", "asked", "fixed", "torn"])
@pytest.mark.parametrize("late", [False, True])
def test_a_start_that_fails_darkens_only_what_this_computer_left_lit(left_lit, monkeypatch, capsys, last,
                                                                     late):
    """The session may be another computer's. `late`: after our service has read the last word itself."""
    from wl_xcon import service as module

    folders, sim = left_lit
    (word,) = xgaze.ORDER_FILE.parent.glob("*.word")
    if last == "none":
        word.unlink()
    elif last in ("released", "asked"):  # Confirmed by the eye tracker, or not.
        word.write_text(json.dumps({**json.loads(word.read_text()), "fixed": False, "why": "released",
                                    "dark": last == "released"}))
    elif last == "torn":
        word.write_text("{torn")
    asked = len(sim.asked)
    monkeypatch.setattr(module, *(("_say_started", raises(OSError)) if late else
                                  ("_load_rig", raises(OSError))))
    with pytest.raises(OSError):
        start(folders)
    if last in ("asked", "torn"):  # No time is left, so whichever came first told it, the service's own too.
        assert not sim.eye_lamp and sim.held["session"] == ONE and sim.names("close") == []
        return
    if last == "fixed":
        return dark_with_its_session(sim, capsys)
    assert sim.eye_lamp and sim.held["session"] == ONE
    assert not [name for name, _ in sim.asked[asked:] if name != "state"]
    assert "was told" not in capsys.readouterr().err


def test_the_terminal_warns_of_a_lamp_left_on_by_an_eye_tracker_it_does_not_name(
        left_lit, monkeypatch, capsys):
    folders, sim = left_lit
    monkeypatch.setattr(test_service.Service, "serve", lambda self, stop: None)
    args = test_service._taskd_args(folders, "--allocation", test_service.ALLOCATION)
    assert main(args) == 0 and f"{xgaze.LEFT_LIT} {xgaze.LEFT_DO}" in capsys.readouterr().err
    assert start(folders) == 0 and xgaze.LEFT_LIT not in capsys.readouterr().err
    (word,) = xgaze.ORDER_FILE.parent.glob("*.word")
    word.unlink()
    assert main(args) == 0 and xgaze.LEFT_LIT not in capsys.readouterr().err


def test_a_start_refused_beside_another_wlx_taskd_sends_nothing(tmp_path, monkeypatch, capsys):
    folders = _folders(tmp_path)
    service, sim = opened(tmp_path, folders=folders)
    monkeypatch.setattr(xgaze, "named", lambda name: sim)
    asked = sim.names("head")
    for more in ([], ["--eye-lamp-limit", "0"]):
        with pytest.raises(SystemExit):
            start(folders, *more)
    assert sim.eye_lamp and sim.names("head") == asked
    assert "did not start" not in capsys.readouterr().err


def test_it_starts_with_a_folder_it_may_not_write_darkens_and_says_why(left_lit, monkeypatch):
    """`~/.wlx` read-only: it refused to start, sent nothing, and the lamp stayed lit."""
    folders, sim = left_lit
    home, shown = xgaze.ORDER_FILE.parent, []
    for path in home.iterdir():
        path.chmod(0o444)
    home.chmod(0o555)

    def serve(self, stop):
        limit = time.monotonic() + 10
        while sim.eye_lamp or not self.tracker.permission.refused:
            assert time.monotonic() < limit
            self.step()
        self.step()
        shown.append(self.tracker.frame())

    monkeypatch.setattr(test_service.Service, "serve", serve)
    try:
        assert start(folders) == 0
    finally:
        home.chmod(0o755)
    (frame,) = shown
    assert {xgaze.NOT_KEPT, xgaze.NOT_STORED} <= set(frame["faults"]) and frame["eye_lamp"] != "on"
    assert sim.held["session"] == ONE and len(sim.names("open")) == 1
