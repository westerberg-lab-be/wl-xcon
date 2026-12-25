"""**The eye tracker through `wlx taskd`** (XC-958; `xgaze`): a session opened, run, released and ended
over the link as the page sends it, against the stand-in (`xgazesim.Simulated`), its lamps read there."""

from __future__ import annotations

import json
import threading
import time

import pytest

from _sync import number
from test_service import (
    BY, UNKNOWN, VALUES, TASK, _folders, _made, _open, _refused, _Script, _start, _step, _end,
)
from wl_xcon import taskd, xgaze
from wl_xcon.cli import main
from wl_xcon.link import Idle, Resume, ResumeSession, Stop, Telemetry, TrackerCommand
from wl_xcon.xgazesim import Simulated

ONE = number(1)


def act(name, eye=None):
    return TrackerCommand(by=BY, act=name, eye=eye)


def until(service, holds, seconds=10.0, commands=()):
    """Housekeeping passes until `holds(frame)`; the frame."""
    frame = _step(service, *commands)
    limit = time.monotonic() + seconds
    while not holds(frame):
        assert time.monotonic() < limit, getattr(frame, "tracker", frame)
        time.sleep(0.005)
        frame = _step(service)
    return frame


def opened(tmp_path, sim=None, *, link=None, folders=None, **over):
    sim = sim or Simulated()
    service = _made(folders or _folders(tmp_path), link=link, eye_tracker=sim)
    # A test does not wait a second for the next `state`.
    until(service, lambda f: f.tracker.check == "passed", commands=[act("check")])
    until(service, lambda f: isinstance(f, Telemetry) and f.tracker.phase not in (
        "opening", "looking"), commands=[_open(**over)])
    return service, sim


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    """`state` asked every 20 ms, so no test waits a second for it."""
    monkeypatch.setattr(xgaze, "LOOK_EVERY_S", 0.02)
    monkeypatch.setattr(xgaze, "REPEAT_S", 0.02)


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
    until(service, lambda f: f.tracker.check == "passed", commands=[act("check")])
    frame = _step(service, _open(accepted=()))
    assert isinstance(frame, Idle) and _refused(frame) and sim.names("open") == []


def test_a_cage_session_and_a_demo_open_nothing_there(tmp_path):
    sim = Simulated()
    service = _made(_folders(tmp_path), eye_tracker=sim)
    until(service, lambda f: f.tracker.check == "passed", commands=[act("check")])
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
    until(service, lambda f: f.tracker.phase == "open", commands=[act("fixed")])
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


def test_an_eye_that_cannot_be_trusted_pauses_and_a_person_goes_on(tmp_path):
    """"off" pauses with a warning; a resume alone pauses again; the eye started, it goes on."""
    link = _Script({})
    service, sim = opened(tmp_path, link=link)
    sim.doubt, sim.ends = ("left",), "off"
    n = link.drains
    link.script.update({n + 6: [Resume(by=BY)], n + 12: [act("start_eye", "left")],
                        n + 20: [Resume(by=BY)]})
    real = sim._start_eye
    sim._start_eye = lambda fields: (setattr(sim, "ends", "known"), real(fields))[1]
    before = len(link.published)
    until(service, lambda f: f.phase == "between_runs" and f.trials, commands=[_start()])
    held = [f for f in link.published[before:] if getattr(f, "paused_at", None) is not None]
    assert ("left",) in {f.tracker.doubted for f in held}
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
    n = link.drains
    real = sim._apply
    cut = []

    def apply(fields):
        if len(sim.names("apply")) == 2 and not cut:
            cut.append(1)
            sim.held["head"] = "unknown"
            sim.eye_lamp = False
        return real(fields)

    sim._apply = apply
    link.script.update({n + 14: [act("fixed")], n + 18: [Resume(by=BY)]})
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
    asked, said = [Resume(by=BY), act("fixed"), Resume(by=BY)], []
    drain = link.drain

    def answering():
        """Each of `asked`, once the run has stood paused for five frames."""
        last = link.published[-5:]
        if asked and len(last) == 5 and all(getattr(f, "paused_at", None) is not None for f in last):
            link.published.append(None)  # The next waits for five more.
            if asked[0].KIND == "tracker":
                said.append(len(link.published))
            return [*drain(), asked.pop(0)]
        return drain()

    monkeypatch.setattr(link, "drain", answering)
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


def test_released_in_a_run_goes_dark_and_no_eyes_trial_starts_after(tmp_path):
    link = _Script({})
    service, sim = opened(tmp_path, link=link)
    n = link.drains
    link.script.update({n + 4: [act("released")], n + 10: [Stop(by=BY)]})
    until(service, lambda f: f.phase == "between_runs" and f.trials, commands=[_start(trials=50)])
    assert not sim.eye_lamp and [f["head"] for f in sim.names("head")] == ["free"]
    assert len(trials(service)) < 5
    assert "reads the eyes" in _refused(_step(service, _start()))[-1] or "released" in _refused(
        _step(service, _start()))[-1]


def test_a_release_between_runs_names_no_run(tmp_path):
    service, sim = opened(tmp_path)
    until(service, lambda f: f.phase == "between_runs" and f.trials, commands=[_start()])
    until(service, lambda f: not sim.eye_lamp, commands=[act("released")])
    (released,) = [r for r in rows(service) if r.get("how") == "released"]
    assert (released["run"], released["trial"], released["by"]["name"]) == (None, None, "jake")


def test_our_own_marks_of_a_release_are_never_sent(tmp_path):
    """A run that ends marks the head released in our record; the tracker hears nothing of it."""
    service, sim = opened(tmp_path)
    until(service, lambda f: f.phase == "between_runs" and f.trials, commands=[_start()])
    assert sim.names("head") == [] and sim.eye_lamp


def test_the_end_closes_there_before_the_files_are_handed_over(tmp_path):
    service, sim = opened(tmp_path)
    sim.hold["close"] = threading.Event()
    frame = _step(service, _end())
    assert isinstance(frame, Idle) and frame.tracker.may_be_on
    for _ in range(5):
        _step(service)
    assert not (service.root / ONE / "xcon" / "DONE").exists()
    sim.hold.pop("close").set()
    done = service.root / ONE / "xcon" / "DONE"
    until(service, lambda f: done.exists() and not f.tracker.may_be_on)
    assert not sim.eye_lamp and sim.names("close") == [
        {"session": ONE, "recording": 1, "over": True}]
    assert rows(service)[-1]["command"] == "close" and rows(service)[-1]["answer"] == "yes"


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


def test_a_restart_of_ours_joins_and_an_ended_one_is_closed(tmp_path):
    folders = _folders(tmp_path)
    service, sim = opened(tmp_path, folders=folders)
    again = _made(folders, eye_tracker=sim)
    frame = until(again, lambda f: isinstance(f, Telemetry) and f.tracker.phase == "open",
                  commands=[ResumeSession(by=BY, session_id=ONE)])
    assert len(sim.names("open")) == 1 and sim.names("close") == [] and sim.eye_lamp
    assert frame.tracker.eye_lamp == "on"
    # Ended here with the tracker silent, then restarted: the lost close is sent again.
    sim.deaf |= {"close", "state"}
    until(again, lambda f: (folders[2] / ONE / "xcon" / "DONE").exists(), commands=[_end()])
    sim.deaf.clear()
    assert sim.eye_lamp
    third = _made(folders, eye_tracker=sim)
    until(third, lambda f: not sim.eye_lamp)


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
                        lambda self, index: self.tracker._act("lamp", {}) or True)
    sim.hold["lamp"] = threading.Event()
    played = []
    monkeypatch.setattr(taskd, "run_trial", lambda *a, **k: played.append(1))
    try:
        _step(service, _start())
    except RuntimeError:
        pass
    sim.hold["lamp"].set()
    assert played == []


def test_the_preflight_still_says_where_the_gaze_comes_from(tmp_path):
    from wl_xcon.link import CheckRun

    service, _ = opened(tmp_path)
    frame = _step(service, CheckRun(by=BY, task=TASK, values=dict(VALUES)))
    item = {one.name: one for one in frame.preflight.items}[UNKNOWN[2]]
    assert item.result == "unknown" and "simulated animal" in item.said
