"""**The eye tracker's session, from our side** (`xgaze`; XC-958), against the stand-in
(`xgazesim.Simulated`): what may light a lamp, what is repeated, what a person is asked, and when a
trial may start. The path through `wlx taskd` is `tests/test_xgaze_service.py`'s, the page's
`tests/test_page_browser.py`'s."""

from __future__ import annotations

import ast
import json
import threading
import time
from pathlib import Path

import pytest

from wl_xcon import xgaze
from wl_xcon.actor import Box
from wl_xcon.xgaze import FIXED, FREE, GO, PAUSE, WAIT, Tracker
from wl_xcon.xgazesim import Simulated

KIT, LEE = Box("Kit"), Box("Lee")
ONE = "2027-01-14_01"


class Clock:
    def __init__(self):
        self.at = 100.0

    def __call__(self):
        return self.at


class Rig:
    """A tracker, its stand-in, and a session's folder; `run` takes passes until all is quiet."""

    def __init__(self, tmp_path: Path):
        self.sim, self.clock = Simulated(), Clock()
        self.root = tmp_path
        self.ended = {}
        self.tracker = self.again()

    def again(self) -> Tracker:
        return Tracker(self.sim, wall=lambda: 1.0, clock=self.clock, ended_here=self.ended.get)

    def folder(self, session=ONE) -> Path:
        folder = self.root / session / "xcon"
        folder.mkdir(parents=True, exist_ok=True)
        return folder

    def rows(self, what=None, session=ONE) -> list[dict]:
        path = self.folder(session) / xgaze.ROWS
        found = [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []
        return [row for row in found if what is None or row["what"] == what]

    def settle(self, seconds=0.0) -> None:
        """Passes as housekeeping takes them, the clock moved `seconds` in tenths."""
        for _ in range(max(1, round(seconds / 0.1))):
            self.clock.at += 0.1
            for _ in range(4):
                self.tracker.turn()
                for lane in (self.tracker._acts, self.tracker._looks):
                    if lane.out is not None and lane._out.command not in self.sim.hold:
                        lane._out.thread.join(5)

    def checked(self):
        self.tracker.start_check(KIT)
        self.tracker._checks._out.thread.join(5)
        self.tracker.turn()
        assert self.tracker.check in ("passed", "failed")

    def open(self, head=FIXED, *, session=ONE, check=True):
        if check:
            self.checked()
        self.tracker.open(session, self.folder(session), "testmonk", head, KIT)
        self.settle(1.5)

    def before(self, reads=True, eyes=("left", "right"), passes=50):
        """`before_trial` asked until it does not say wait."""
        for _ in range(passes):
            said = self.tracker.before_trial(reads, eyes)
            if said[0] != WAIT:
                return said
            self.clock.at += 0.1
            time.sleep(0.002)
        return said


@pytest.fixture
def rig(tmp_path):
    return Rig(tmp_path)


def _acts(rig) -> list[str]:
    return [name for name, _ in rig.sim.asked if name not in ("state", "check")]


# ---- opening ----


def test_head_fixed_lights_the_eye_lamp_and_free_never_does(rig):
    rig.open(FIXED)
    assert rig.sim.eye_lamp is True
    (sent,) = rig.sim.names("open")
    assert sent["head"] == "fixed" and sent["who"] == "Kit" and "without_eyes" not in sent
    assert sent["session"] == ONE and sent["folder"] == str(rig.root / ONE / "xeyes")
    assert rig.tracker.visit.phase == "open" and rig.tracker.visit.recording == 1
    assert rig.tracker.frame()["eye_lamp"] == "on"


def test_a_free_head_opens_dark(rig):
    rig.open(FREE)
    assert rig.sim.eye_lamp is False and rig.tracker.frame()["eye_lamp"] == "off"
    assert rig.tracker.visit.phase == "open"
    assert "head is free" in rig.tracker.not_looked_for()


def test_an_open_unanswered_is_never_sent_again_and_is_joined_through_state(rig):
    rig.sim.mute.add("open")
    rig.open(FIXED)
    rig.settle(30)
    assert len(rig.sim.names("open")) == 1
    assert rig.tracker.visit.phase == "open" and rig.tracker.visit.recording == 1


def test_an_open_that_never_arrived_asks_a_person_from_empty(rig):
    rig.sim.deaf.add("open")
    rig.open(FIXED)
    rig.settle(30)
    assert len(rig.sim.names("open")) == 1, "never repeated by itself"
    frame = rig.tracker.frame()
    assert frame["question"] == "choose" and frame["may_go_without"] and frame["may_fix"]


def test_the_old_choice_is_never_sent_again(rig):
    """A refused "fixed", then "free" chosen: only "free" goes."""
    rig.sim.refuse["open"] = ["busy"]
    rig.open(FIXED)
    assert rig.tracker.visit.phase == "choose" and rig.sim.eye_lamp is False
    rig.settle(10)
    assert len(rig.sim.names("open")) == 1
    assert rig.tracker.say_head(FREE, LEE) is None
    rig.settle(1.5)
    assert [one["head"] for one in rig.sim.names("open")] == ["fixed", "free"]
    assert rig.sim.names("open")[1]["who"] == "Lee" and rig.sim.eye_lamp is False


def test_an_open_that_cannot_be_written_down_is_not_sent(rig):
    rig.checked()
    folder = rig.folder()
    (folder / xgaze.ROWS).mkdir()
    rig.tracker.open(ONE, folder, "testmonk", FIXED, KIT)
    rig.settle(3)
    assert rig.sim.names("open") == [] and rig.tracker.visit.phase == "choose"


@pytest.mark.parametrize("word", [*xgaze.REFUSALS, "a_word_nobody_knows"])
def test_every_refusal_is_shown_and_no_run_starts(rig, word):
    rig.sim.refuse["open"] = [word]
    rig.open(FIXED)
    assert rig.tracker.visit.phase == "choose"
    assert rig.tracker.run_refused(True) and rig.tracker.run_refused(False)
    assert rig.tracker.frame()["said"]
    assert rig.before(reads=False)[0] == PAUSE


def test_a_refusals_own_sentence_is_shown_but_for_the_agreed_one():
    assert xgaze.refusal({"refused": "busy", "why": "Theirs."}) == ("busy", "Theirs.")
    assert xgaze.refusal({"refused": "box_memory", "why": "Theirs."})[1].startswith(
        "The eye box cannot store the confirmation, so the lamps stay dark.")
    assert "new_word" in xgaze.refusal({"refused": "new_word"})[1]
    assert xgaze.refusal({"refused": 5}) is not None and xgaze.refusal({}) is None


def test_no_memory_offers_no_second_try(rig):
    rig.sim.memory = False
    rig.open(FIXED)
    frame = rig.tracker.frame()
    assert frame["question"] == "choose" and frame["may_go_without"]


# ---- going on without eyes ----


def test_without_eyes_is_offered_only_after_a_settled_refusal(rig):
    assert rig.tracker.without_eyes(KIT)
    rig.open(FIXED)
    assert not rig.tracker.may_go_without and rig.tracker.without_eyes(KIT)
    assert len(rig.sim.names("open")) == 1


def test_going_on_without_eyes_sends_one_open_more_and_the_lamp_stays_dark(rig):
    rig.sim.refuse["open"] = ["box_silent"]
    rig.open(FIXED)
    assert rig.tracker.without_eyes(LEE) is None
    rig.settle(1.5)
    sent = rig.sim.names("open")[1]
    assert sent["without_eyes"] is True and sent["head"] == "fixed" and sent["who"] == "Lee"
    assert rig.sim.eye_lamp is False and rig.tracker.visit.phase == "open"
    assert rig.tracker.run_refused(False) is None and rig.tracker.run_refused(True)
    (chosen,) = [row for row in rig.rows("eyes") if row.get("chosen")]
    assert chosen["by"]["name"] == "Lee" and chosen["looked_for"] is False


def test_never_a_third_open_by_itself(rig):
    rig.sim.refuse["open"] = ["box_silent", "busy", "busy"]
    rig.open(FIXED)
    rig.tracker.without_eyes(KIT)
    rig.settle(30)
    assert len(rig.sim.names("open")) == 2 and rig.tracker.visit.phase == "without"
    assert "without lamps" in rig.tracker.frame()["said"]
    assert rig.tracker.run_refused(False) is None


def test_after_session_open_nothing_is_sent(rig):
    rig.sim.held = {"session": "2027-01-13_09", "recording": 7, "head": "fixed",
                    "without_eyes": False}
    rig.open(FIXED)
    assert rig.tracker.visit.word == "session_open" and rig.tracker.may_go_without
    rig.tracker.without_eyes(KIT)
    rig.settle(5)
    assert _acts(rig) == ["open"] and rig.tracker.run_refused(False) is None


def test_a_dead_tracker_still_lets_a_task_without_eyes_run(rig):
    rig.sim.deaf |= {"open", "state", "check", "apply"}
    rig.open(FIXED)
    assert rig.tracker.check == "failed" and rig.sim.names("open") == []
    assert rig.tracker.without_eyes(KIT) is None
    rig.settle(2)
    assert rig.before(reads=False)[0] == GO
    assert rig.tracker.frame()["eye_lamp"] == "not known"


# ---- joining, and what is held there ----


def test_the_opposite_head_held_there_is_closed_and_asked_from_empty(rig):
    """The contract's case: a slow first "fixed", "free" chosen meanwhile, the first taken after
    all, so the lamp is lit for a head last said to be free."""
    rig.open(FREE)
    rig.sim.held["head"] = "fixed"
    rig.sim._light()
    assert rig.sim.eye_lamp is True
    rig.sim.refuse["close"] = ["busy", "busy"]
    rig.settle(5)
    assert len(rig.sim.names("close")) == 3, "until it is answered"
    assert rig.sim.eye_lamp is False
    assert rig.tracker.visit.phase == "choose" and rig.tracker.run_refused(False)
    assert len(rig.sim.names("open")) == 1


@pytest.mark.parametrize("held", [None, "sideways", 7])
def test_a_missing_or_unreadable_head_is_closed_too(rig, held):
    rig.open(FIXED)
    rig.sim.held["head"] = held
    rig.settle(3)
    assert len(rig.sim.names("close")) == 1 and rig.tracker.visit.phase == "choose"


def test_going_on_without_eyes_is_refused_until_a_refusal_is_settled(rig):
    """7.2b: not while an `open` is unanswered, nor in an open session, nor after a head that was not
    the one last sent; and a press there sends nothing."""
    rig.sim.deaf |= {"open", "state"}
    rig.open(FIXED)
    assert rig.tracker.frame()["may_go_without"] is False
    assert rig.tracker.without_eyes(KIT) and len(rig.sim.names("open")) == 1
    rig.sim.deaf.clear()
    rig.settle(3)
    assert rig.tracker.may_go_without, "`state` settled it: it is not open there"
    rig.tracker.close(ONE, rig.folder())
    rig.settle(1.5)
    rig.open(FIXED, session="2027-01-14_02")
    assert rig.tracker.visit.phase == "open"
    assert rig.tracker.frame()["may_go_without"] is False and rig.tracker.without_eyes(KIT)
    rig.sim.held["head"] = FREE
    rig.settle(3)
    assert rig.tracker.visit.word == "mismatch"
    assert rig.tracker.frame()["may_go_without"] is False and rig.tracker.without_eyes(KIT)


def test_an_unknown_head_is_asked_and_never_closed(rig):
    rig.open(FIXED)
    rig.sim.power_cut()
    rig.settle(1.5)
    assert rig.sim.names("close") == [] and rig.tracker.frame()["question"] == "head"
    assert rig.tracker.run_refused(False), "no run until a person says"
    rig.settle(20)
    assert rig.sim.names("head") == [] and rig.sim.eye_lamp is False, "nothing says it again"
    assert rig.tracker.say_head(FIXED, LEE) is None
    rig.settle(1.5)
    (sent,) = rig.sim.names("head")
    assert sent["confirmed"] is True and sent["who"] == "Lee" and sent["recording"] == 1
    assert rig.sim.eye_lamp is True and rig.tracker.run_refused(True) is None


@pytest.mark.parametrize("head", [FIXED, FREE])
def test_the_behavior_lamps_coming_back_are_no_word_on_the_head(rig, head):
    """The box restarts, three times and once hours later: its behavior lamps go off and come on by
    themselves each time. The question, its warning and the refused run stand until a person says."""
    rig.sim.behavior_released = True
    rig.open(head)
    for away in (1.5, 1.5, 1.5, 4 * 3600.0):
        rig.sim.power_cut()
        rig.settle(1.5)
        assert rig.tracker.frame()["behavior_lamps"] == "off"
        rig.clock.at += away
        rig.settle(1.5)
        rig.sim.box_back()
        rig.settle(3)
        frame = rig.tracker.frame()
        assert (frame["behavior_lamps"], frame["eye_lamp"]) == ("on", "off")
        assert frame["question"] == "head" and frame["head"] == "unknown" and frame["said"]
        assert "box_power_lost" in frame["warning_codes"]
        assert rig.tracker.run_refused(False) and rig.before(reads=False)[0] == PAUSE
    assert rig.sim.names("head") == [] and rig.sim.names("behavior_lamps") == []
    assert rig.tracker.say_head(head, LEE) is None
    rig.settle(1.5)
    assert rig.tracker.frame()["question"] == "" and rig.sim.eye_lamp is (head == FIXED)
    assert rig.tracker.run_refused(False) is None


def test_fixed_unanswered_is_not_repeated_but_free_is(rig):
    rig.open(FIXED)
    rig.sim.power_cut()
    rig.settle(1.5)
    rig.sim.deaf.add("head")
    rig.tracker.say_head(FIXED, KIT)
    rig.settle(20)
    assert len(rig.sim.names("head")) == 1
    assert rig.tracker.released(KIT) is None
    rig.settle(5)
    assert len(rig.sim.names("head")) >= 4
    rig.sim.deaf.clear()
    rig.settle(3)
    count = len(rig.sim.names("head"))
    rig.settle(5)
    assert len(rig.sim.names("head")) == count and rig.sim.held["head"] == "free"


def test_fixed_is_refused_where_nobody_is_asking(rig):
    rig.open(FIXED)
    assert rig.tracker.say_head(FIXED, KIT) and rig.sim.names("head") == []


def test_released_goes_dark_and_cannot_be_fixed_again_in_the_session(rig):
    rig.open(FIXED)
    assert rig.tracker.released(LEE) is None
    rig.settle(1.5)
    (sent,) = rig.sim.names("head")
    assert sent["head"] == "free" and "confirmed" not in sent
    assert rig.sim.eye_lamp is False
    assert rig.tracker.run_refused(True) and rig.tracker.run_refused(False) is None
    rig.sim.power_cut()
    rig.settle(1.5)
    assert rig.tracker.say_head(FIXED, KIT) and len(rig.sim.names("head")) == 1
    said = [(row["head"], row["how"], row["by"]["name"]) for row in rig.rows("head")]
    assert said == [("fixed", "form", "Kit"), ("free", "released", "Lee")]


def test_a_release_while_the_open_is_out_goes_as_soon_as_it_is_joined(rig):
    rig.sim.hold["open"] = threading.Event()
    rig.open(FIXED)
    assert rig.tracker.visit.phase == "opening"
    assert rig.tracker.released(KIT) is None
    rig.sim.hold.pop("open").set()
    time.sleep(0.05)
    rig.settle(3)
    assert [f["head"] for f in rig.sim.names("head")] == ["free"] and rig.sim.eye_lamp is False
    assert rig.tracker.visit.phase == "open"


def test_a_release_is_sent_though_the_record_cannot_be_written(rig):
    rig.open(FIXED)
    path = rig.folder() / xgaze.ROWS
    path.unlink()
    path.mkdir()
    rig.tracker.released(KIT)
    rig.settle(1.5)
    assert rig.sim.eye_lamp is False


def test_no_memory_in_an_open_session(rig):
    rig.open(FIXED)
    rig.sim.power_cut()
    rig.sim.memory = False
    rig.sim.warnings = [("No memory.", "box_memory")]
    rig.settle(1.5)
    rig.tracker.say_head(FIXED, KIT)
    rig.settle(1.5)
    frame = rig.tracker.frame()
    assert frame["said"] == xgaze.REFUSALS["box_memory"] and frame["may_go_without"]
    assert not frame["may_fix"] and rig.tracker.say_head(FIXED, KIT)
    assert rig.tracker.run_refused(False)
    assert rig.tracker.without_eyes(LEE) is None
    sent = _acts(rig)
    assert rig.tracker.run_refused(False) is None and rig.tracker.run_refused(True)
    rig.tracker.turn()
    assert rig.before(reads=False)[0] == GO
    rig.tracker.trial_begins(), rig.tracker.trial_over()
    rig.settle(5)
    assert _acts(rig) == sent, "nothing more until close"
    # The eyes come back: head is sent again, and may be refused again.
    rig.sim.warnings, rig.sim.memory = [], True
    rig.settle(1.5)
    assert rig.tracker.frame()["eyes_back"] and rig.tracker.say_head(FIXED, KIT) is None
    rig.settle(1.5)
    assert rig.sim.eye_lamp is True and rig.tracker.run_refused(True) is None
    eyes = [(row["looked_for"], row.get("chosen")) for row in rig.rows("eyes")]
    assert eyes[0] == (True, None) and (False, True) in eyes and eyes[-1] == (True, None)


def test_a_session_gone_from_there_pauses_and_tells(rig):
    rig.open(FIXED)
    rig.sim.held = None
    rig.settle(1.5)
    assert rig.tracker.visit.phase == "choose" and rig.tracker.run_refused(False)
    assert len(rig.sim.names("open")) == 1


# ---- a restart of ours ----


def test_a_session_taken_up_again_joins_and_sends_no_open(rig):
    rig.open(FIXED)
    asked = _acts(rig)
    rig.tracker = rig.again()
    rig.tracker.resume(ONE, rig.folder(), "testmonk")
    rig.settle(2)
    assert _acts(rig) == asked and rig.sim.eye_lamp is True
    assert rig.tracker.visit.phase == "open" and rig.tracker.run_refused(True) is None


def test_a_resume_compares_with_the_head_last_sent_and_not_refused(rig):
    rig.open(FIXED)
    rig.tracker.released(KIT)
    rig.settle(1.5)
    assert xgaze.read_back(rig.folder() / xgaze.ROWS) == (FREE, False, False)
    rig.sim.held["head"] = "fixed"
    rig.tracker = rig.again()
    rig.tracker.resume(ONE, rig.folder(), "testmonk")
    rig.settle(3)
    assert len(rig.sim.names("close")) == 1


def test_a_resume_with_no_record_closes_and_asks(rig):
    rig.open(FIXED)
    (rig.folder() / xgaze.ROWS).unlink()
    rig.tracker = rig.again()
    rig.tracker.resume(ONE, rig.folder(), "testmonk")
    rig.settle(3)
    assert rig.sim.eye_lamp is False and rig.tracker.visit.phase == "choose"


# ---- close ----


def test_close_is_repeated_until_answered_and_named(rig):
    rig.open(FIXED)
    rig.sim.deaf.add("close")
    rig.tracker.close(ONE, rig.folder())
    assert rig.tracker.holds_files()
    rig.settle(5)
    assert len(rig.sim.names("close")) >= 3 and not rig.tracker.holds_files()
    assert rig.tracker.frame()["may_be_on"]
    rig.sim.deaf.clear()
    rig.settle(3)
    assert rig.sim.held is None and rig.sim.eye_lamp is False
    assert not rig.tracker.frame()["may_be_on"]
    assert rig.sim.names("close")[-1] == {"session": ONE, "recording": 1, "over": True}


def test_a_close_lost_with_a_restart_of_ours_is_sent_again(rig):
    rig.open(FIXED)
    rig.ended[ONE] = rig.folder()
    rig.tracker = rig.again()
    rig.settle(2)
    assert rig.sim.held is None and len(rig.sim.names("close")) == 1


def test_a_session_not_ours_is_never_closed(rig):
    rig.sim.held = {"session": "2027-01-13_09", "recording": 7, "head": "fixed",
                    "without_eyes": False}
    rig.settle(5)
    assert _acts(rig) == []


def test_no_row_after_done(rig):
    rig.open(FIXED)
    count = len(rig.rows())
    (rig.folder() / "DONE").write_text("")
    rig.tracker.close(ONE, rig.folder())
    rig.settle(2)
    assert len(rig.rows()) == count and rig.sim.held is None


# ---- the count check ----


def test_no_open_goes_without_a_passed_check(rig):
    rig.open(FIXED, check=False)
    assert rig.sim.names("open") == []
    frame = rig.tracker.frame()
    assert frame["question"] == "choose" and frame["must_check"] and not frame["may_fix"]
    assert rig.tracker.say_head(FIXED, KIT) and rig.sim.names("open") == []
    rig.checked()
    assert rig.tracker.say_head(FIXED, KIT) is None
    rig.settle(1.5)
    assert rig.sim.eye_lamp is True


def test_a_pass_is_one_sessions(rig):
    rig.open(FIXED)
    rig.tracker.close(ONE, rig.folder())
    rig.settle(2)
    rig.open(FIXED, session="2027-01-14_02", check=False)
    assert len(rig.sim.names("open")) == 1


def test_a_failed_check_waits_for_a_person(rig):
    rig.sim.counts = False
    rig.open(FIXED)
    assert rig.sim.names("open") == [] and rig.tracker.may_go_without
    assert rig.tracker.for_an_eye("go_on_unmatched", "left", LEE) is None
    rig.settle(1.5)
    assert rig.tracker.say_head(FIXED, KIT) is None
    rig.settle(1.5)
    assert rig.sim.eye_lamp is True


def test_the_check_has_no_limit_of_ours_and_a_person_may_stop_waiting(rig):
    rig.sim.hold["check"] = threading.Event()
    rig.tracker.start_check(KIT)
    rig.settle(600)
    assert rig.tracker.check == "running" and rig.tracker.frame()["check_s"] > 500
    assert rig.tracker.stop_check(LEE) is None
    rig.sim.hold["check"].set()
    rig.settle(1)
    assert rig.tracker.check == "stopped", "a late pass counts for nothing"
    rig.open(FIXED, check=False)
    assert rig.sim.names("open") == []
    assert [(row["result"], row["by"]["name"]) for row in rig.rows("check")] == [("stopped", "Lee")]


def test_a_check_fails_once_state_stops_coming(rig):
    rig.sim.hold["check"] = threading.Event()
    rig.tracker.start_check(KIT)
    rig.settle(1)
    rig.sim.deaf.add("state")
    rig.settle(2)
    assert rig.tracker.check == "failed"


# ---- before a trial ----


def test_a_trial_starts_once_apply_is_answered(rig):
    rig.open(FIXED)
    assert rig.before()[0] == GO
    assert rig.sim.names("apply") == [{"session": ONE, "recording": 1}]
    rig.tracker.trial_begins(), rig.tracker.trial_over()
    assert len(rig.sim.names("apply")) == 1, "not before the next boundary asks"
    assert rig.before()[0] == GO and len(rig.sim.names("apply")) == 2


@pytest.mark.parametrize("ends", ["known", "off"])
def test_an_eye_started_again_holds_the_trial_until_state_says(rig, ends):
    rig.open(FIXED)
    rig.sim.doubt, rig.sim.starts, rig.sim.ends = ("left",), 5, ends
    said, why = rig.before()
    assert said == (GO if ends == "known" else PAUSE)
    looks = len(rig.sim.names("state"))
    assert looks >= 6
    if ends == "off":
        assert "left eye" in why
        assert rig.before()[0] == PAUSE, "asked again, still off"
        rig.sim.ends = "known"
        assert rig.tracker.for_an_eye("start_eye", "left", KIT) is None
        rig.settle(1)
        assert rig.before()[0] == GO


def test_no_time_out_of_ours_starts_a_trial(rig):
    rig.open(FIXED)
    rig.sim.doubt, rig.sim.starts = ("right",), 10**6
    assert rig.before(passes=400)[0] == WAIT
    assert rig.tracker.frame()["waited_s"] > 30


def test_an_eye_the_task_does_not_use_holds_nothing(rig):
    rig.open(FIXED)
    rig.sim.doubt, rig.sim.starts = ("right",), 10**6
    assert rig.before(eyes=("left",))[0] == GO


def test_unmatched_by_a_person_goes_on(rig):
    rig.open(FIXED)
    rig.sim.doubt, rig.sim.ends = ("left",), "off"
    assert rig.before()[0] == PAUSE
    rig.tracker.for_an_eye("go_on_unmatched", "left", LEE)
    rig.settle(1)
    assert rig.before()[0] == GO
    assert rig.rows("asked")[-1]["by"]["name"] == "Lee"


@pytest.mark.parametrize("reads", [True, False])
def test_a_run_of_long_trials_hears_state_before_each(rig, reads):
    """Trials longer than the pace of `state`: what happened in one is known before the next."""
    rig.open(FIXED)
    for _ in range(3):
        rig.clock.at += 5
        assert rig.before(reads)[0] == GO
        rig.tracker.trial_begins(), rig.tracker.trial_over()
    rig.sim.power_cut()
    rig.clock.at += 5
    said, why = rig.before(reads)
    assert said == PAUSE and "how the head is" in why


def test_no_state_counts_as_off_though_the_tracker_took_the_trials_end(rig):
    """`apply` was answered, and then `state` was not (7.4 point 5): the pause, saying so."""
    rig.open(FIXED)
    rig.sim.deaf.add("state")
    rig.clock.at += 5
    said, why = rig.before()
    assert said == PAUSE and "does not answer" in why
    assert rig.sim.names("apply"), "it answered this one"


@pytest.mark.parametrize("deaf", [{"apply"}, {"apply", "state"}])
def test_no_answer_pauses_a_task_that_reads_the_eyes(rig, deaf):
    rig.open(FIXED)
    rig.sim.deaf |= deaf
    assert rig.before()[0] == PAUSE
    rig.sim.deaf.clear()
    rig.settle(1.5)
    assert rig.before()[0] == GO


def test_an_unreadable_starting_counts_as_both_eyes(rig, monkeypatch):
    rig.open(FIXED)
    monkeypatch.setattr(rig.sim, "_apply", lambda fields: {"starting": ["middle"]})
    looks = len(rig.sim.names("state"))
    assert rig.before()[0] == GO and len(rig.sim.names("state")) > looks


def test_nothing_is_sent_in_a_trial_whatever_is_pressed(rig):
    rig.open(FIXED)
    assert rig.before()[0] == GO
    rig.tracker.trial_begins()
    sent, threads = len(rig.sim.asked), threading.active_count()
    rig.clock.at += 100
    rig.tracker.turn(between_runs=False)
    rig.tracker.released(KIT)
    assert rig.tracker.start_check(KIT) and rig.tracker.restart(KIT)
    rig.tracker.turn(between_runs=False)
    assert len(rig.sim.asked) == sent and threading.active_count() == threads
    with pytest.raises(RuntimeError):
        rig.tracker._act("lamp", {"w_m2": 2.0})
    rig.tracker.trial_over()
    assert rig.before(reads=True)[0] == PAUSE
    rig.settle(1)
    assert rig.sim.eye_lamp is False, "the release goes at the trial's end"


def test_no_trial_is_let_go_with_a_thread_alive(rig):
    rig.open(FIXED)
    rig.sim.hold["state"] = threading.Event()
    rig.clock.at += 2
    rig.tracker.turn()
    assert rig.tracker._looks.out == "state"
    said = rig.before(reads=False, passes=5000)
    assert said[0] == GO
    assert not [t for t in threading.enumerate() if t.name.startswith("wlx eye tracker")]
    rig.tracker.trial_begins()


def test_a_state_slower_than_its_pace_still_lets_a_trial_go(rig, monkeypatch):
    rig.open(FREE)
    real = rig.sim.ask

    def slow(command, *rest):
        if command == "state":
            rig.clock.at += 1.5
        return real(command, *rest)

    monkeypatch.setattr(rig.sim, "ask", slow)
    for _ in range(3):
        rig.clock.at += 5
        assert rig.before(reads=False)[0] == GO


def test_a_trial_cannot_begin_with_an_ask_out(rig):
    rig.open(FIXED)
    rig.sim.hold["state"] = threading.Event()
    rig.clock.at += 2
    rig.tracker.turn()
    with pytest.raises(RuntimeError):
        rig.tracker.trial_begins()
    rig.sim.hold["state"].set()


def test_a_silent_tracker_holds_no_task_without_eyes_at_each_boundary(rig):
    rig.open(FREE)
    rig.sim.deaf |= {"state", "apply"}
    rig.settle(1.5)
    looks = len(rig.sim.names("state"))
    for _ in range(20):
        assert rig.before(reads=False)[0] == GO
        rig.tracker.trial_begins(), rig.tracker.trial_over()
        rig.clock.at += 1
    assert len(rig.sim.names("state")) - looks <= 2


# ---- not known is never off ----


def test_not_known_is_shown_and_written_as_not_known(rig):
    rig.open(FIXED)
    rig.sim.box = False
    rig.settle(1.5)
    frame = rig.tracker.frame()
    assert (frame["eye_lamp"], frame["behavior_lamps"]) == ("not known", "not known")
    rig.sim.box = True
    rig.settle(1.5)
    rig.sim.deaf.add("state")
    rig.settle(1.5)
    frame = rig.tracker.frame()
    assert not frame["answers"] and frame["head"] == "not known"
    assert {frame[k] for k in ("eye_lamp", "behavior_lamps", "behavior_video")} == {"not known"}
    lamps = [(row["answered"], row["eye_lamp_on"]) for row in rig.rows("lamps")]
    assert lamps == [(True, True), (True, None), (True, True), (False, None)]


def test_the_two_kinds_of_lamp_are_told_apart(rig):
    rig.sim.behavior_released = True
    rig.open(FIXED)
    rig.sim.power_cut()
    rig.sim.behavior_lamps = True
    rig.settle(1.5)
    frame = rig.tracker.frame()
    assert (frame["eye_lamp"], frame["behavior_lamps"]) == ("off", "on")
    assert rig.sim.names("behavior_lamps") == []


def test_warnings_keep_their_codes_beside_them(rig):
    rig.open(FIXED)
    rig.sim.warnings = [("Soon.", "box_restart_soon"), ("Dim.", "")]
    rig.settle(1.5)
    row = rig.rows("warnings")[-1]
    assert row["warnings"] == ["Soon.", "Dim."] and row["warning_codes"] == ["box_restart_soon", ""]
    short = xgaze.State.read({"session": None, "warnings": ["a", "b"], "warning_codes": ["x"]})
    assert short.codes == ("x", "")


@pytest.mark.parametrize("answer", [{}, {"session": 5}, {"session": {"session": "a"}},
                                    {"session": {"session": "a", "recording": True}}])
def test_a_state_that_does_not_name_its_session_is_no_state(answer):
    assert xgaze.State.read(answer) is None


# ---- what lights a lamp, once ----


def test_lamp_and_behavior_lamps_go_once(rig):
    rig.sim.deaf |= {"lamp", "behavior_lamps"}
    rig.tracker.lamp(2.0, KIT)
    rig.settle(20)
    rig.tracker.behavior_lamps(True, KIT)
    rig.settle(20)
    assert _acts(rig) == ["lamp", "behavior_lamps"]


def test_nothing_is_queued(rig):
    rig.sim.hold["lamp"] = threading.Event()
    rig.tracker.lamp(2.0, KIT)
    with pytest.raises(RuntimeError):
        rig.tracker.behavior_lamps(True, KIT)
    rig.sim.hold["lamp"].set()


def test_acts_leave_from_one_place():
    """`_acts.send` is called in `_act` alone, so its guards hold for every act."""
    tree = ast.parse(Path(xgaze.__file__).read_text())
    found = [node.name for cls in tree.body if isinstance(cls, ast.ClassDef)
             for node in cls.body if isinstance(node, ast.FunctionDef)
             for call in ast.walk(node) if isinstance(call, ast.Call)
             and ast.unparse(call.func) == "self._acts.send"]
    assert found == ["_act"]


def test_an_address_is_refused_until_the_commands_exist():
    assert isinstance(xgaze.named("simulated"), Simulated)
    with pytest.raises(xgaze.Unwired):
        xgaze.named("booth:9100")
