"""**The eye tracker's session, from our side** (`xgaze`; XC-958), against the stand-in
(`xgazesim.Simulated`): what may light a lamp, what is repeated, what a person is asked, and when a
trial may start. The path through `wlx taskd` is `tests/test_xgaze_service.py`'s, the page's
`tests/test_page_browser.py`'s."""

from __future__ import annotations

import inspect
import json
import math
import os
import re
import threading
import time
from pathlib import Path

import pytest

from _bounds import bounded  # noqa: F401 -- holds for every test here
from _eyes import killed
from wl_xcon import eyelamp, xgaze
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
        self.sim.highest = 0  # One that ran before: at its very first start "free" goes first.
        self.root = tmp_path
        #: The sessions that ended here, and the ones that wait to be taken up again.
        self.ended, self.waits = {}, {}
        self.unasked_s = None
        self.day = 0.0  # How far the wall clock has gone beyond the other: a sleep, or a clock set.
        self.tracker = None
        self.tracker = self.again()

    def again(self) -> Tracker:
        """`wlx taskd` started again. The keeper's steps are taken by `passes`, on this clock."""
        self.due = -1.0
        if self.tracker is not None:
            killed(self.tracker)
        return Tracker(self.sim, wall=lambda: 1.0 + self.clock.at, clock=self.clock,
                       ended_here=self.ended.get, waiting=lambda: self.waits, by_hand=True,
                       orders=self.root / "order", unasked_s=self.unasked_s, locks=self.root,
                       day=lambda: 1.0 + self.clock.at + self.day)

    def keep(self) -> None:
        """The keeper's steps that are due, as its thread takes them."""
        keeper, beside = self.tracker.keeper, self.tracker.beside
        beside.due()
        for _ in range(20):
            if not keeper._wake.is_set() and self.clock.at < self.due:
                return
            wait = keeper.due()
            self.due = math.inf if wait is None else self.clock.at + wait
        beside.due()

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
                self.keep()
                for lane in (self.tracker._acts, self.tracker._looks):
                    if lane.out is not None and lane._out.command not in self.sim.hold:
                        lane._out.thread.join(5)

    def checked(self):
        for _ in range(80):  # What was left from before is settled first.
            if self.tracker.may_open or "state" in self.sim.deaf:
                break
            self.settle(0.1)
        self.tracker.start_check(KIT)
        self.tracker._checks._out.thread.join(5)
        self.tracker.turn()
        assert self.tracker.check in ("passed", "failed")

    def open(self, head=FIXED, *, session=ONE, check=True):
        if check:
            self.checked()
        self.tracker.open(session, self.folder(session), "testmonk", head, KIT,
                          confirmed=eyelamp.PageShown(self.tracker.changes))
        self.settle(1.5)

    def fixed(self, by=None):
        """"The head is fixed", confirmed by a person who sees things as they are now."""
        return self.tracker.say_head(FIXED, by or KIT, confirmed=eyelamp.PageShown(self.tracker.changes))

    def before(self, reads=True, eyes=("left", "right"), passes=50):
        """`before_trial` asked until it does not say wait."""
        for _ in range(passes):
            said = self.tracker.before_trial(reads, eyes)
            self.keep()
            if said[0] != WAIT:
                return said
            self.clock.at += 0.1
            time.sleep(0.002)
        return said


@pytest.fixture
def rig(tmp_path):
    made = Rig(tmp_path)
    yield made
    for record in tmp_path.glob("*/xcon/" + xgaze.ROWS):  # Whatever a test did.
        if record.is_file():
            held_to_the_table(readable(record))


def readable(record):
    """The rows written by `Tracker`: neither a line a test cut short, nor one it wrote itself."""
    for text in record.read_text().splitlines():
        try:
            row = json.loads(text)
        except ValueError:
            continue
        if isinstance(row, dict) and "during" in row:
            yield row


def _acts(rig) -> list[str]:
    return [name for name, _ in rig.sim.asked if name not in ("state", "check")]


# ---- opening ----


def test_head_fixed_lights_the_eye_lamp_and_free_never_does(rig):
    rig.open(FIXED)
    assert rig.sim.eye_lamp is True
    (sent,) = rig.sim.names("open")
    assert sent["head"] == "fixed" and sent["who"] == "Kit" and "without_eyes" not in sent
    assert sent["session"] == ONE and sent["folder"] == str(rig.root / ONE / "xgaze")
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
    rig.settle(6 if word == "not_known" else 0)
    assert rig.tracker.visit.phase == "choose"
    assert rig.tracker.permission.held is None
    assert rig.tracker.run_refused(True) and rig.tracker.run_refused(False)
    assert rig.tracker.frame()["said"]
    assert rig.before(reads=False)[0] == PAUSE


def test_a_refusals_own_sentence_is_shown_but_for_the_agreed_one():
    assert xgaze.refusal({"refused": "busy", "why": "Theirs."}) == ("busy", "Theirs.")
    assert xgaze.refusal({"refused": "box_memory", "why": "Theirs."})[1].startswith(
        "The eye box cannot store the confirmation, so it does not light the lamps.")
    assert "new_word" in xgaze.refusal({"refused": "new_word"})[1]
    assert xgaze.refusal({"refused": 5}) is not None and xgaze.refusal({}) is None


#: A reason of the tracker's that this console has no word for, long, with its own sentence.
ODD = ("A file in this session's folder is of version 9, and this eye tracker reads versions 1 and 2 only: "
       "gaze_recordings.jsonl. " + "Start the newer eye tracker, or call whoever keeps it. " * 6 + "END")


def test_an_opening_refused_for_a_reason_not_known_here_shows_its_whole_sentence(rig):
    assert "odd_file" not in xgaze.REFUSALS
    rig.sim.odd = ODD
    rig.open(FIXED)
    frame = rig.tracker.frame()
    assert (frame["question"], frame["said"]) == ("choose", ODD) and not rig.sim.eye_lamp
    assert rig.rows("answered")[-1]["why"] == ODD
    rig.sim.odd = ""
    assert rig.fixed() is None
    rig.settle(1)
    assert rig.tracker.visit.phase == "open" and rig.sim.eye_lamp


def refused_at_the_end(rig):
    rig.open(FIXED)
    rig.sim.odd, rig.sim.recorded = ODD, False
    rig.tracker.ending(ONE, KIT)


def test_an_end_whose_close_is_refused_still_turns_the_eye_lamp_off(rig):
    refused_at_the_end(rig)
    rig.keep()
    assert not rig.sim.eye_lamp and rig.sim.held is not None, "in the same step of the keeper"
    assert rig.sim.names("head")[-1]["head"] == FREE
    rig.tracker.close(ONE, rig.folder())
    rig.settle(5)
    assert rig.tracker.eye_word() == "off" and not rig.tracker.permission.held
    assert len(rig.sim.names("head")) == 1 and len(rig.sim.names("close")) >= 4, "and `close` goes on"


def lose(sim, kind):
    """The tracker's answers go wrong in one way; what it is told to darken still arrives unless "deaf"."""
    sim.recorded = False  # Not since a restart of the tracker: a refused `close` leaves it open.
    if kind == "refused":
        sim.odd = ODD
    elif kind == "lost":
        sim.mute.add("close")
        sim.odd = ODD  # Refused, and even that never comes.
    elif kind == "unheard":
        sim.deaf.add("close")
    elif kind == "silent":
        sim.deaf |= {"close", "state"}
    elif kind == "all lost":
        sim.mute |= {"head", "close", "state"}
        sim.odd = ODD


WRONG = ["refused", "lost", "unheard", "silent", "all lost"]


@pytest.mark.parametrize("kind", WRONG)
@pytest.mark.parametrize("way", ["in a trial", "End", "ended", "restarted", "restarted, never pressed"])
def test_an_end_turns_the_eye_lamp_off_first_whatever_becomes_of_the_close(rig, kind, way):
    rig.open(FIXED)
    if way == "in a trial":
        assert rig.before() == (GO, "")
    if way.startswith("restarted"):
        rig.sim.deaf |= {"head", "close"}
    if way in ("in a trial", "End", "restarted"):
        if way != "restarted":
            lose(rig.sim, kind)
        assert rig.tracker.ending(ONE, KIT)
    elif way == "ended":
        lose(rig.sim, kind)
        rig.tracker.close(ONE, rig.folder())
    if way.startswith("restarted"):
        rig.keep()
        assert rig.sim.eye_lamp
        rig.ended[ONE] = rig.folder()
        rig.sim.deaf.clear()
        lose(rig.sim, kind)
        rig.tracker = rig.again()
        rig.tracker.turn()
    rig.keep()  # No pass of the trial loop is needed.
    assert not rig.sim.eye_lamp
    first = next((name, f.get("head"), f.get("who")) for name, f in rig.sim.asked if name in ("head", "close"))
    assert first == ("head", FREE, "wl-xcon")


def test_a_pass_waits_for_an_answer_or_for_its_time(rig, monkeypatch):
    assert 0 <= rig.tracker.within(0.5) <= 0.5
    monkeypatch.setattr(rig.tracker, "within", lambda most: most)
    rig.tracker._heard.clear()
    began = time.monotonic()
    rig.tracker.wait(0.05)
    assert 0.04 < time.monotonic() - began < 5
    rig.tracker._heard.set()
    began = time.monotonic()
    rig.tracker.wait(20)
    assert time.monotonic() - began < 5 and not rig.tracker._heard.is_set()


def test_the_stand_in_started_again_starts_both_eyes(rig):
    rig.sim.pulses = dict.fromkeys(xgaze.EYES, "known")
    rig.tracker.restart(KIT)
    until_asked = time.monotonic() + 5
    while not rig.sim.names("restart") and time.monotonic() < until_asked:
        time.sleep(0.005)
    assert rig.sim.pulses == dict.fromkeys(xgaze.EYES, "starting")


NONE_OPEN = {"ok": False, "why": "No session is open."}


@pytest.mark.parametrize("first", ["being closed", "at once"])
@pytest.mark.parametrize("state", ["answers", "silent"])
def test_a_close_answered_that_no_session_is_open_is_done(rig, monkeypatch, first, state):
    """The tracker refused the `close` and closed the session all the same, its recording ended; or
    `xgaze-run` answers, with no tracker behind it, and `state` may then be silent."""
    rig.open(FIXED)
    real, answers = rig.sim.take, [
        {"ok": False, "why": ODD},
        *([{"ok": False, "why": "The session is being closed already."}] * (first == "being closed"))]

    def take(command, fields):
        if command != "close":
            return real(command, fields)
        rig.sim.held, rig.sim.eye_lamp = None, False
        return answers.pop(0) if answers else dict(NONE_OPEN)

    monkeypatch.setattr(rig.sim, "take", take)
    if state == "silent":
        rig.sim.deaf.add("state")
    rig.tracker.close(ONE, rig.folder())
    rig.settle(6)
    said = [text for _, _, text in rig.tracker.heard()]
    count = len(rig.sim.names("close"))
    assert count <= 2 + (first == "being closed") and not rig.tracker.ended
    assert any("does not hold session" in text for text in said) and NONE_OPEN["why"] not in said
    assert rig.sim.names("head"), "the lamp first, as ever"
    rig.settle(5)
    assert len(rig.sim.names("close")) == count and rig.tracker.frame()["close_refused"] == ""
    assert rig.tracker.may_open == (state == "answers")
    assert (rig.tracker.eye_word() == "off") == (state == "answers"), "it says nothing of the lamp"


@pytest.mark.parametrize("running", [True, False])
@pytest.mark.parametrize("fixed", [True, False])
def test_a_refused_close_of_a_recorded_session_has_closed_it(rig, running, fixed):
    """wl-xgaze's table of 2026-12-27: by the tracker, and by `xgaze-run` where none runs."""
    rig.open(FIXED)
    rig.sim.odd, rig.sim.running = ODD, running
    rig.tracker.ending(ONE, KIT)
    rig.keep()
    assert rig.sim.held is None and not rig.sim.eye_lamp and rig.sim.names("head")
    if fixed:
        rig.sim.odd = ""
    rig.tracker.close(ONE, rig.folder())
    rig.settle(5)
    count, said = len(rig.sim.names("close")), [text for _, _, text in rig.tracker.heard()]
    assert not rig.tracker.ended and rig.tracker.may_open and rig.tracker.frame()["close_refused"] == ""
    assert any("not as finished" in text for text in said)
    rig.settle(5)
    assert len(rig.sim.names("close")) == count <= 3


def test_another_session_open_there_is_named_on_the_page_whatever_state_says(rig):
    """`state` names it, and it is closed from here; where it does not, the refusal's own sentence does."""
    rig.checked()
    rig.sim.refuse["open"] = ["session_open"]
    real, why = rig.sim._refused, f"Session {TWO} is open already, and is not recorded."
    rig.sim._refused = lambda word: {**real(word), "why": why}
    rig.open(FIXED, check=False)
    frame = rig.tracker.frame()
    assert frame["question"] == "choose" and why in frame["said"] and frame["may_go_without"]
    rig.sim._refused = real
    rig.sim.held = {"session": TWO, "recording": 4, "head": FREE, "without_eyes": False}
    rig.sim.recorded = False
    rig.tracker._looked_at = -math.inf
    rig.tracker.turn()
    rig.tracker._looks._out.thread.join(5)
    rig.tracker.turn()
    assert any(TWO in text for text in rig.tracker.standing())
    rig.settle(3)
    assert rig.sim.held is None and rig.sim.names("close")[-1]["session"] == TWO


@pytest.mark.parametrize("state", ["answers", "silent"])
def test_a_close_never_goes_for_a_session_before_the_one_that_is_open(rig, state):
    """A tracker that goes by no name would end the open one."""
    rig.open(FIXED)
    rig.tracker.close(ONE, rig.folder())
    rig.settle(3)
    rig.open(FIXED, session=TWO)
    before, held = len(rig.sim.names("close")), dict(rig.sim.held)
    if state == "silent":
        rig.sim.deaf.add("state")
    rig.tracker.ended[ONE] = xgaze._Ended(rig.folder())
    rig.tracker.keeper.stir(("close", ONE, 1, None))
    rig.settle(5)
    assert len(rig.sim.names("close")) == before and rig.sim.held == held


def test_an_open_refused_in_words_alone_may_have_been_taken(rig):
    rig.checked()
    rig.sim.mute.add("open")
    real = rig.sim._carry

    def carried(command, fields, reply_s, dropped):
        try:
            return real(command, fields, reply_s, dropped)
        except xgaze.NoAnswer:
            return {"ok": False, "why": "The tracker stopped before it answered."}

    rig.sim._carry = carried
    rig.open(FIXED, check=False)
    rig.settle(3)
    assert rig.tracker.visit.phase == "open" and rig.sim.eye_lamp and len(rig.sim.names("open")) == 1


def test_a_session_not_recorded_since_a_restart_stays_open_until_it_is_closed_without_over(rig):
    refused_at_the_end(rig)
    rig.tracker.close(ONE, rig.folder())
    rig.settle(8)
    assert rig.sim.held is not None and ONE in rig.tracker.ended and not rig.tracker.may_open
    assert rig.tracker.close_unfinished(KIT) is None
    rig.settle(2)
    assert rig.sim.held is None and not rig.tracker.ended and rig.tracker.may_open


def test_a_close_said_to_be_under_way_already_offers_nothing_and_is_asked_again(rig):
    rig.open(FIXED)
    rig.sim.refuse["close"] = ["closing", "closing"]
    rig.tracker.close(ONE, rig.folder())
    for _ in range(8):
        rig.settle(0.1)
        assert rig.tracker.frame()["close_refused"] == ""
    rig.settle(3)
    assert rig.sim.held is None and len(rig.sim.names("close")) == 3


def test_a_session_closed_by_a_person_at_the_tracker_is_over_here_too(rig):
    rig.open(FIXED)
    rig.sim.deaf.add("close")
    rig.tracker.close(ONE, rig.folder())
    rig.settle(2)
    assert rig.tracker.ended and rig.tracker.frame()["standing"]
    rig.sim.held = None
    rig.settle(2)
    assert not rig.tracker.ended and rig.tracker.frame()["standing"] == () and rig.tracker.may_open
    assert any(f"does not hold session {ONE} any more" in text for _, _, text in rig.tracker.heard())


@pytest.mark.parametrize(("modes", "found"), [
    ({"/run/lock": 0o1777, "/Users/Shared": 0o1777}, "/run/lock"), ({"/Users/Shared": 0o1777}, "/Users/Shared"),
    ({"/run/lock": 0o755, "/Users/Shared": 0o1777}, "/Users/Shared"), ({"/run/lock": 0o755}, "/var/tmp"), ({}, "/var/tmp")])
def test_the_locks_are_where_every_account_may_write(monkeypatch, modes, found):
    import types

    def stat(folder):
        if folder not in modes:
            raise FileNotFoundError(folder)
        return types.SimpleNamespace(st_mode=modes[folder])

    with monkeypatch.context() as patched:
        patched.setattr(xgaze.os, "stat", stat)
        assert xgaze._locks() == Path(found)


@pytest.mark.parametrize("kind", ["refused", "lost", "unheard"])
def test_a_close_repeated_for_ever_leaves_the_lamp_confirmed_off(rig, kind):
    rig.open(FIXED)
    lose(rig.sim, kind)
    rig.tracker.ending(ONE, KIT)
    rig.settle(1)
    rig.tracker.close(ONE, rig.folder())
    closes = len(rig.sim.names("close"))
    for _ in range(60):
        rig.settle(0.1)
        assert rig.tracker.eye_word() == "off" and not rig.tracker.permission.unproved
        assert not rig.tracker.frame()["pull_plug"] and rig.tracker.frame()["faults"] == ()
    assert len(rig.sim.names("close")) > closes + 3
    assert rig.tracker.released_said() == (True, "The release was taken. The eye lamp is off.")


def test_a_free_is_repeated_until_a_state_shows_it_was_taken(rig):
    rig.open(FIXED)
    rig.sim.deaf |= {"head", "close"}
    rig.tracker.ending(ONE, KIT)
    rig.settle(4)
    assert rig.sim.eye_lamp and rig.tracker.eye_word() != "off" and len(rig.sim.names("head")) >= 3
    rig.sim.deaf = {"close"}
    rig.sim.mute.add("head")  # Taken, and its answer lost.
    rig.settle(2)
    sent = len(rig.sim.names("head"))
    assert not rig.sim.eye_lamp and rig.tracker.eye_word() == "off"
    rig.settle(5)
    assert len(rig.sim.names("head")) == sent, "seen to be taken, so it is not sent again"


def test_after_a_refused_close_free_and_close_take_turns_until_the_lamp_is_off(rig):
    rig.open(FIXED)
    rig.sim.odd, rig.sim.recorded = ODD, False
    rig.sim.refuse["head"] = ["busy", "busy"]
    rig.tracker.close(ONE, rig.folder())
    rig.settle(6)
    assert not rig.sim.eye_lamp
    sent = [name for name, _ in rig.sim.asked if name in ("head", "close")]
    assert sent[:5] == ["head", "close", "head", "close", "head"]


def test_a_session_whose_close_is_refused_counts_as_open_until_the_tracker_says(rig):
    refused_at_the_end(rig)
    rig.tracker.close(ONE, rig.folder())
    rig.settle(3)
    frame = rig.tracker.frame()
    assert frame["session"] == ONE and any(ONE in said for said in frame["standing"])
    assert ODD in frame["close_refused"] and frame["may_close_unfinished"]
    assert not rig.tracker.may_open and not rig.tracker.holds_files()
    rig.sim.odd = ""  # The file was seen to: the same `close` is taken.
    rig.settle(3)
    frame = rig.tracker.frame()
    assert rig.sim.names("close")[-1]["over"] is True and rig.sim.held is None and rig.tracker.may_open
    assert (frame["close_refused"], frame["may_close_unfinished"], frame["standing"]) == ("", False, ())


@pytest.mark.parametrize("when", ["ending", "ended", "restarted"])
def test_a_person_closes_without_over_what_the_tracker_will_not_finish(rig, when):
    refused_at_the_end(rig)
    rig.settle(1)
    if when != "ending":
        rig.tracker.close(ONE, rig.folder())
    if when == "restarted":
        rig.ended[ONE] = rig.folder()
        rig.tracker = rig.again()
    rig.settle(3)
    assert rig.tracker.frame()["may_close_unfinished"]
    assert all(sent["over"] for sent in rig.sim.names("close"))
    assert rig.tracker.close_unfinished(KIT) is None
    assert not rig.tracker.frame()["may_close_unfinished"]
    rig.settle(3)
    assert rig.sim.held is None and rig.sim.names("close")[-1] == {
        "session": ONE, "recording": 1, "over": False}
    assert rig.tracker.frame()["close_refused"] == "" and not rig.tracker.not_over
    if when == "ending":
        asked = [row for row in rig.rows("asked") if row["command"] == "close"]
        assert [(row["over"], row["by"] and row["by"]["name"]) for row in asked] == [
            (True, "Kit"), (False, "Kit")]
        assert rig.rows("answered")[-1]["answer"] == "yes"


def test_a_close_refused_without_over_too_shows_its_words_and_offers_nothing(rig):
    refused_at_the_end(rig)
    rig.settle(1)
    assert rig.tracker.close_unfinished(KIT) is None
    rig.sim.refuse["close"] = ["cannot_write"] * 50
    rig.settle(3)
    frame = rig.tracker.frame()
    assert xgaze.REFUSALS["cannot_write"] in frame["close_refused"] and not frame["may_close_unfinished"]
    assert rig.sim.held is not None and "nothing was sent" in rig.tracker.close_unfinished(KIT)


def test_nothing_is_closed_unfinished_where_nothing_was_refused(rig):
    rig.open(FIXED)
    assert "nothing was sent" in rig.tracker.close_unfinished(KIT)
    rig.settle(1)
    assert rig.sim.names("close") == [] and rig.sim.eye_lamp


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
    assert rig.tracker.frame()["said"] == "Going on without eye tracking."
    assert rig.tracker.run_refused(False) is None


def test_a_session_held_there_is_closed_before_anything_is_opened(rig):
    """Whoever's it is: no permission here covers it."""
    rig.sim.held = {"session": "2027-01-13_09", "recording": 7, "head": "fixed",
                    "without_eyes": False}
    rig.sim.eye_lamp = True
    rig.sim.refuse["close"] = ["busy"]
    rig.tracker.turn()
    rig.tracker._looks._out.thread.join(5)
    rig.tracker.turn()
    rig.tracker.check = "passed"
    rig.tracker.open(ONE, rig.folder(), "testmonk", FIXED, KIT, confirmed=eyelamp.PageShown(rig.tracker.changes))
    assert rig.sim.names("open") == [] and rig.tracker.visit.phase == "choose"
    rig.settle(8)
    assert [f["session"] for f in rig.sim.names("close")] == ["2027-01-13_09"] * 2
    assert not rig.sim.eye_lamp and rig.sim.names("open") == [], "a person chooses again"
    assert rig.fixed(LEE) is None
    rig.settle(1)
    assert rig.sim.eye_lamp and rig.tracker.visit.phase == "open"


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
    rig.sim.deaf |= {"open"}
    rig.open(FIXED)
    assert rig.tracker.frame()["may_go_without"] is False
    assert rig.tracker.without_eyes(KIT) and len(rig.sim.names("open")) == 1
    rig.sim.deaf.clear()
    rig.settle(6)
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
    assert rig.fixed(LEE) is None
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
    assert rig.tracker.say_head(head, LEE, confirmed=eyelamp.PageShown(rig.tracker.changes)) is None
    rig.settle(1.5)
    assert rig.tracker.frame()["question"] == "" and rig.sim.eye_lamp is (head == FIXED)
    assert rig.tracker.run_refused(False) is None


def test_fixed_unanswered_is_not_repeated_but_free_is(rig):
    rig.open(FIXED)
    rig.sim.power_cut()
    rig.settle(1.5)
    rig.sim.deaf.add("head")
    rig.fixed(KIT)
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
    assert rig.fixed(KIT) and rig.sim.names("head") == []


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
    assert rig.fixed(KIT) and len(rig.sim.names("head")) == 1
    said = [(row["head"], row["how"], row["by"]["name"]) for row in rig.rows("head")]
    assert said == [("fixed", "form", "Kit"), ("free", "released", "Lee")]


def test_a_release_while_the_open_is_out_goes_before_its_answer(rig):
    """And the open, taken after it, has the lower number: too old, so it lights nothing."""
    rig.sim.hold["open"] = threading.Event()
    rig.open(FIXED)
    until = time.monotonic() + 5
    while not rig.sim.names("open") and time.monotonic() < until:
        time.sleep(0.005)
    assert rig.tracker.visit.phase == "opening"
    assert rig.tracker.released(KIT) is None
    rig.keep()
    assert [f["head"] for f in rig.sim.names("head")] == ["free"], "no answer of the open awaited"
    out = rig.tracker._acts._out.thread
    rig.sim.hold.pop("open").set()
    out.join(5)
    assert not rig.sim.eye_lamp
    rig.settle(1)
    assert rig.tracker.visit.phase == "choose" and rig.tracker.visit.word == "too_old"


def test_an_open_not_sent_yet_as_the_head_is_released_is_not_sent(rig):
    rig.checked()
    rig.tracker.permission.give = lambda *a: True  # Ended before the open's own thread looks.
    rig.tracker.open(ONE, rig.folder(), "testmonk", FIXED, KIT, confirmed=eyelamp.PageShown(rig.tracker.changes))
    rig.settle(1)
    assert rig.sim.names("open") == [] and rig.tracker.visit.word == "released"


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
    rig.fixed(KIT)
    rig.settle(1.5)
    frame = rig.tracker.frame()
    assert frame["said"] == xgaze.REFUSALS["box_memory"] and frame["may_go_without"]
    assert not frame["may_fix"] and rig.fixed(KIT)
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
    assert rig.tracker.frame()["eyes_back"] and rig.fixed(KIT) is None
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
    assert rig.tracker.visit.phase == "open" and rig.tracker.frame()["question"] == "still"
    assert "still fixed" in rig.tracker.run_refused(True) and rig.tracker.run_refused(False) is None
    assert rig.fixed(LEE) is None
    rig.settle(1)
    assert _acts(rig) == asked and rig.sim.eye_lamp and rig.tracker.run_refused(True) is None
    assert rig.rows("head")[-1]["by"]["name"] == "Lee"
    assert rig.rows("head")[-1]["how"] == "still fixed, after a restart"


def test_a_resume_compares_with_the_head_last_sent_and_not_refused(rig):
    rig.open(FIXED)
    rig.tracker.released(KIT)
    rig.settle(1.5)
    assert xgaze.read_back(rig.folder() / xgaze.ROWS) == xgaze.Back(FREE, released=True)
    rig.sim.held["head"], rig.sim.eye_lamp = "fixed", True
    rig.tracker = rig.again()
    rig.tracker.resume(ONE, rig.folder(), "testmonk")
    rig.settle(3)
    assert not rig.sim.eye_lamp and rig.tracker.run_refused(True)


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
    assert not rig.sim.eye_lamp and rig.tracker.eye_word() == "off", "the lamp does not wait for it"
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


def test_a_session_that_waits_here_is_left_as_it_was_said(rig):
    """7.1 point 5 and 7.3 point 8: killed with a session open, its lamps stay as they are, and it is
    joined; unless its permission had ended."""
    rig.open(FIXED)
    rig.waits[ONE] = rig.folder()
    rig.tracker = rig.again()
    rig.settle(10)
    assert rig.sim.eye_lamp and _acts(rig) == ["open"] and not rig.tracker.keeper.busy
    rig.tracker.permission.end(rig.folder() / xgaze.ROWS, {"why": "released", "by": None, "at": 1.0})
    rig.settle(2)
    assert not rig.sim.eye_lamp and _acts(rig) == ["open", "head"]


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
    assert rig.fixed(KIT) and rig.sim.names("open") == []
    rig.checked()
    assert rig.fixed(KIT) is None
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
    assert rig.fixed(KIT) is None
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


def test_nothing_is_sent_in_a_trial_but_what_darkens(rig):
    """And that waits for no trial: this one is never over, and its loop asks for nothing."""
    rig.open(FIXED)
    assert rig.before()[0] == GO
    rig.tracker.trial_begins()
    sent, threads = len(rig.sim.asked), threading.active_count()
    rig.clock.at += 100
    rig.tracker.turn(between_runs=False)
    assert rig.tracker.start_check(KIT) and rig.tracker.restart(KIT)
    assert rig.fixed() == xgaze.IN_TRIAL
    rig.tracker.turn(between_runs=False)
    assert len(rig.sim.asked) == sent and threading.active_count() == threads
    with pytest.raises(RuntimeError):
        rig.tracker._act("restart", {})
    rig.tracker.release(LEE)
    assert rig.tracker.permission.held is None, "what the trial looks at once a frame"
    rig.keep()
    assert rig.sim.eye_lamp is False
    assert [name for name, _ in rig.sim.asked[sent:]] == ["head", "state"]
    rig.tracker.trial_over()
    assert rig.before(reads=True)[0] == PAUSE
    (row,) = rig.rows("head")[1:]
    assert (row["how"], row["by"]["name"]) == ("released", "Lee")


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
    real = rig.sim._carry

    def slow(command, *rest):
        if command == "state":
            rig.clock.at += 1.5
        return real(command, *rest)

    monkeypatch.setattr(rig.sim, "_carry", slow)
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


def test_nothing_is_queued(rig):
    rig.sim.hold["restart"] = threading.Event()
    rig.tracker.restart(KIT)
    with pytest.raises(RuntimeError):
        rig.tracker._act("apply", {})
    rig.sim.hold["restart"].set()


LIT = {"session": ONE, "animal": "testmonk", "who": "Kit", "folder": "x", "head": FIXED}


def _sends(lane):
    return lambda tracker, fields: getattr(tracker, lane).send("open", fields, 1.0)


def _held_by_hand(tracker, fields):
    tracker.permission.held = eyelamp.Permit(ONE, 1, "Kit", 1.0)
    tracker._act("open", fields)


def _given_by_hand(tracker, fields):
    permission = tracker.permission
    permission.give(tracker.visit.rows, eyelamp.Permit(ONE, 1, "Kit", 1.0), {"at": 1.0}, permission.ends,
                    ("open", fields))
    tracker._act("open", fields)


def _given_again(tracker, fields):
    tracker._given(None, KIT, "", ("open", fields))
    tracker._act("open", fields)


def _by_another_name(tracker, fields):
    there = tracker.wire
    there.ask("open", {**fields, "order": 2**62}, 1.0, threading.Event())


#: A plain mistake each, in code to come: a way to the tracker round what decides about light.
ROUND = {
    "the acts' lane": _sends("_acts"), "the lane of looks": _sends("_looks"),
    "the lane of checks": _sends("_checks"),
    "_ask": lambda tracker, fields: tracker._ask("open", fields, 1.0, threading.Event()),
    "_act": lambda tracker, fields: tracker._act("open", fields),
    "_act, a head": lambda tracker, fields: tracker._act("head", {"session": ONE, "recording": 1, "head": FIXED,
                                                                "confirmed": True}),
    "a level": lambda tracker, fields: tracker._act("lamp", {"eye": "left", "w_m2": 2.0}),
    "the behavior lamps": lambda tracker, fields: tracker._act("behavior_lamps", {"w_m2": 1.0}),
    "a command nobody knows": lambda tracker, fields: tracker._act("lamps_on", {}),
    "the wire, as the service has it": lambda tracker, fields: tracker.wire.ask(
        "open", {**fields, "order": 2**62}, 1.0, threading.Event()),
    "the wire by another name": _by_another_name,
    "a permission set by hand": _held_by_hand, "a permission given by hand": _given_by_hand,
    "a second caller of _given": _given_again,
    "an open with no click": lambda tracker, fields: tracker._send_open(FIXED, KIT, without=False),
    "said to light nothing": lambda tracker, fields: (tracker.permission.unlit("open", fields, True),
                                                      tracker._act("open", fields)),
}


@pytest.mark.parametrize("way", ROUND)
def test_no_way_round_lights_a_lamp(rig, way):
    rig.sim.behavior_released = True
    rig.checked()
    rig.tracker.open(ONE, rig.folder(), "testmonk", FIXED, KIT, ask="Asked.")
    rig.settle(1)
    assert rig.tracker.may_open
    try:
        ROUND[way](rig.tracker, dict(LIT))
    except (AttributeError, TypeError):
        pass  # As loud as can be, and nothing left.
    for lane in (rig.tracker._acts, rig.tracker._looks, rig.tracker._checks):
        if lane._out is not None:
            lane._out.thread.join(5)
    rig.settle(1)
    assert not [name for name, fields in rig.sim.asked if name not in ("state", "check", "close")
                and (name, fields.get("head")) != ("head", FREE)]
    assert not rig.sim.eye_lamp and not rig.sim.behavior_lamps and rig.sim.held is None


@pytest.mark.parametrize("other", [{}, {"session": "2027-01-14_02"}, {"head": "unknown"}, {"animal": "other"},
                                   {"more": 1}, "late", "released", "being released", "a head"])
def test_a_pass_is_for_one_request_once_and_soon(rig, other):
    tracker, cut = rig.tracker, threading.Event()
    rig.checked()
    tracker.open(ONE, rig.folder(), "testmonk", FIXED, KIT, ask="Asked.")
    fields = {**LIT, "folder": str(rig.folder())}
    assert tracker._given(tracker._clicked(eyelamp.PageShown(tracker.changes)), KIT, "", ("open", fields))
    command, sent = "open", {**fields, "order": 2**62}
    if other == "late":
        rig.clock.at += eyelamp.PASS_S + 0.1
    elif other == "released":
        tracker.release(LEE)
    elif other == "being released":  # `Permission.end` on another thread, still waiting for the lock.
        tracker.permission._held = None
    elif other == "a head":
        command = "head"
    elif other:
        assert tracker.wire.ask("open", {**sent, **other}, 1.0, cut) == {"refused": "released"}
        assert "recording" in tracker.wire.ask("open", sent, 1.0, cut), "its own is still good"
        return
    else:
        assert "recording" in tracker.wire.ask("open", sent, 1.0, cut)
        rig.sim.held = None
    asked = len(rig.sim.asked)
    assert tracker.wire.ask(command, sent, 1.0, cut) == {"refused": "released"}
    assert len(rig.sim.asked) == asked


@pytest.mark.parametrize("how", ["a release", "another click", "nothing named"])
def test_a_click_from_before_makes_no_permission(rig, how):
    """The one place a click is compared: with nothing else in its way, an old one gives nothing."""
    tracker = rig.tracker
    rig.checked()
    tracker.open(ONE, rig.folder(), "testmonk", FIXED, KIT, ask="Asked.")
    drawn, click = tracker.changes, tracker._clicked(eyelamp.PageShown(tracker.changes))
    if how == "a release":
        tracker.released(LEE)
        assert tracker._clicked(eyelamp.PageShown(drawn)) is None
    elif how == "another click":
        assert tracker._given(click, KIT, "")
    else:
        click = tracker._clicked(None)
        assert click is None
    assert not tracker._given(click, KIT, "", ("open", dict(LIT)))
    assert not tracker.permission.lets("open", dict(LIT))


def test_a_wire_that_does_not_say_how_it_carries_or_renews_fails_out_loud():
    """The two things each wire must bring itself. One left out would lose an `off` and say nothing."""
    bare = type("Bare", (eyelamp.Wire,), {})()
    with pytest.raises(NotImplementedError):
        bare.ask("lamp", {"w_m2": 0}, None, threading.Event())
    with pytest.raises(NotImplementedError):
        bare.renew()


def test_every_wire_has_the_one_door():
    with pytest.raises(TypeError, match="says only how it carries"):
        type("Mine", (eyelamp.Wire,), {"ask": lambda self, *a: {}})
    sent = []
    alone = type("Mine", (eyelamp.Wire,), {"_carry": lambda self, *a: sent.append(a)})()
    assert alone.ask("open", dict(LIT), 1.0, None) == {"refused": "released"} and sent == []


def test_an_address_is_refused_until_the_commands_exist():
    assert isinstance(xgaze.named("simulated"), Simulated)
    with pytest.raises(xgaze.Unwired):
        xgaze.named("booth:9100")


# ---- the number on each request, and the connection ----


def test_every_act_carries_a_rising_number_and_nothing_else_does(rig):
    seen, real = [], rig.sim._carry
    rig.sim._carry = lambda command, fields, *a: (seen.append((command, fields.get("order"))),
                                               real(command, fields, *a))[1]
    rig.open(FIXED)
    rig.tracker.released(LEE)
    rig.settle(1)
    rig.tracker.close(ONE, rig.folder())
    rig.settle(1)
    numbered = [(name, order) for name, order in seen if order is not None]
    assert [name for name, _ in numbered] == ["open", "head", "head", "close"]
    orders = [order for _, order in numbered]
    assert orders == sorted(set(orders)) and orders[0] >= 1


def test_with_no_room_for_the_number_nothing_lights_and_a_release_still_goes(rig, tmp_path):
    rig.open(FIXED)
    (tmp_path / "file").write_text("")
    rig.tracker.orders.path = tmp_path / "file" / "order"
    rig.tracker.released(LEE)
    rig.settle(1)
    assert not rig.sim.eye_lamp and rig.sim.orders[-1] == rig.sim.orders[-2] + 1, "one kept for it"
    rig.tracker.close(ONE, rig.folder())
    rig.settle(1)
    rig.open(FIXED, session="2027-01-14_02")
    assert not rig.sim.eye_lamp and len(rig.sim.names("open")) == 1, "it was not sent"
    assert "Make room on the disk" in rig.tracker.frame()["said"]


@pytest.mark.parametrize("command", ["open", "head"])
def test_an_unanswered_request_that_lights_closes_its_connection_for_good(rig, command):
    if command == "head":
        rig.open(FIXED)
        rig.sim.power_cut()
        rig.settle(2)
    else:
        rig.checked()
    rig.sim.deaf.add(command)
    if command == "head":
        assert rig.fixed(LEE) is None
    else:
        rig.open(FIXED, check=False)
    rig.settle(1)
    assert rig.sim.renewed == 1
    rig.sim.deaf |= {"head", "close"}
    rig.tracker.released(LEE)
    rig.settle(4)
    assert rig.sim.renewed == 1, "what darkens goes on, over and over"


def test_a_late_open_after_the_close_lights_nothing_and_is_never_repeated(rig):
    rig.checked()
    late, real = [], rig.sim._carry

    def slow(command, fields, *more):
        if command == "open" and not late:
            late.append(fields)
            raise xgaze.NoAnswer("no answer came")
        return real(command, fields, *more)

    rig.sim._carry = slow
    rig.open(FIXED, check=False)
    rig.tracker.close(ONE, rig.folder())
    rig.sim.held = {"session": "X", "recording": 9, "head": "free", "without_eyes": False}
    rig.settle(2)  # Something that darkens was answered since.
    assert rig.sim.names("close")
    assert rig.sim.take("open", late[0]) == rig.sim._refused("too_old") and not rig.sim.eye_lamp


def test_too_old_is_a_persons_to_choose_again(rig):
    rig.checked()
    rig.sim.highest = 2**62
    rig.open(FIXED, check=False)
    rig.settle(10)
    if not rig.sim.eye_lamp:  # Its highest was not heard before the open went.
        assert len(rig.sim.names("open")) == 1 and rig.tracker.visit.phase == "choose"
        assert rig.fixed(LEE) is None
        rig.settle(1)
    assert rig.sim.eye_lamp


def test_a_tracker_that_lost_its_number_is_sent_free_once_before_anything_opens(rig):
    rig.sim.highest = None
    rig.checked()
    assert rig.sim.names("head") == [{"head": "free", "who": "wl-xcon"}] and rig.sim.highest
    rig.open(FIXED, check=False)
    assert rig.sim.eye_lamp and len(rig.sim.names("open")) == 1


def test_a_release_before_a_trial_and_one_after_it_are_not_during_it(rig):
    rig.open(FIXED)
    rig.tracker.turn(2, 12, between_runs=False)
    seen = [rig.tracker.moment()[1:]]
    rig.tracker.trial_begins()
    seen.append(rig.tracker.moment()[1:])
    rig.tracker.trial_over()
    seen.append(rig.tracker.moment()[1:])
    assert seen == [(2, 12, False), (2, 12, True), (2, 13, False)]


def test_every_row_has_the_fields_the_document_names(rig):
    """`docs/pending-wl-preproc-amendments.md`'s table is what wl-xsavefile reads."""
    text = (Path(xgaze.__file__).parents[1] / "docs/pending-wl-preproc-amendments.md").read_text()
    table = text[text.index("| `what` | Its own fields | It says |"):].split("\n\n")[0]
    named = {}
    for line in table.splitlines()[2:]:
        _, kind, fields, *_ = line.split("|")
        named[kind.strip().strip("`")] = set(re.findall(r"`(\w+)`", fields))
    assert named == {kind: set(fields) for kind, fields in xgaze.FIELDS.items()}
    words = set(re.findall(r'"(\w+)"', next(
        line for line in table.splitlines() if line.startswith("| `eyes`")).split("|")[2]))
    assert words == set(xgaze.EYES_WHY)


def held_to_the_table(rows):
    common = {"at", "run", "trial", "during", "by", "what"}
    for row in rows:
        assert set(row) == common | set(xgaze.FIELDS[row["what"]]), row
        assert row["what"] != "eyes" or row["why"] in xgaze.EYES_WHY


def test_a_change_says_when_the_former_value_was_last_asked_for(rig):
    rig.tracker.wall = lambda: 1000 + rig.clock.at
    rig.open(FIXED)
    first = rig.rows("lamps")[-1]
    rig.settle(7)
    rig.sim.power_cut()
    cut = 1000 + rig.clock.at
    rig.settle(3)
    row = next(r for r in rig.rows("lamps") if r["at"] > cut)
    assert first["at"] < row["not_before"] <= cut < row["at"], "asked again and again since the first"
    assert rig.rows("pulses")[0]["not_before"] is None and rig.rows("lamps")[0]["not_before"] is None


def test_a_record_cut_anywhere_in_its_last_row_loses_no_row_after_it(rig, tmp_path):
    rig.open(FIXED)
    rows = rig.folder() / xgaze.ROWS
    whole = rows.read_bytes()
    before = whole[:whole.rstrip(b"\n").rindex(b"\n") + 1]
    last = json.loads(whole.splitlines()[-1])
    for cut in range(len(before), len(whole) + 1):
        rows.write_bytes(whole[:cut])
        rig.tracker = rig.again()
        rig.tracker.resume(ONE, rig.folder(), "testmonk")
        rig.tracker.release(LEE)
        rig.tracker.beside.due()
        kept = []
        for text in rows.read_bytes()[len(before):].decode().splitlines():
            try:
                kept.append(json.loads(text))
            except ValueError:
                assert cut < len(whole) - 1 and text.encode() == whole[len(before):cut]
        if cut >= len(whole) - 1:
            assert kept.pop(0) == last
        assert [row["what"] for row in kept][-2:] == ["joining", "eye_lamp"]
        assert not on_disk(rig)


def test_a_permission_the_disk_did_not_take_for_sure_is_ended_on_it(rig, monkeypatch):
    """Its line may be there all the same, and would hold after a restart of ours."""
    rig.checked()
    real, failed = eyelamp.os.fsync, []

    def fails(file):
        if not failed and on_disk(rig, ".word.new"):
            failed.append(1)
            raise OSError("no")
        return real(file)

    monkeypatch.setattr(eyelamp.os, "fsync", fails)
    rig.open(FIXED, check=False)
    assert failed and rig.sim.names("open") == [] and not on_disk(rig)


def test_with_no_number_on_either_side_free_is_sent_once_and_not_for_ever(tmp_path):
    rig = Rig(tmp_path)
    (tmp_path / "file").write_text("")
    rig.tracker.orders.path = tmp_path / "file" / "order"
    rig.tracker.orders._spare = (1, 0)  # Nothing could be stored as it started either.
    rig.sim.highest = None
    rig.settle(10)
    assert len(rig.sim.names("head")) == 1 and rig.sim.orders == [None]
    assert rig.sim.highest is None and rig.tracker.eye_word() == "off"


def test_a_session_nobody_wants_is_closed_as_we_start_with_none_open(rig):
    """This computer was off for long: its eye lamp is dark, and its behavior lamps come back by
    themselves for as long as it is open."""
    rig.sim.held = {"session": "2026-12-01_01", "recording": 4, "head": "fixed", "without_eyes": False}
    rig.sim.behavior_released = rig.sim.behavior_lamps = True
    rig.sim.deaf |= {"state"}
    rig.settle(30)
    assert rig.sim.names("close") == []
    rig.sim.deaf.clear()
    rig.settle(2)
    assert rig.sim.names("close") == [{"session": "2026-12-01_01", "recording": 4, "over": False}]
    assert rig.sim.held is None and not rig.sim.behavior_lamps
    assert rig.tracker.permission.held is None and rig.sim.names("open") == []


def test_the_trackers_own_warnings_are_shown_as_they_come(rig):
    rig.sim.warnings = [("The programs were silent for 70 s.", "a_code_of_their_own")]
    rig.settle(2)
    assert rig.tracker.frame()["warnings"] == ("The programs were silent for 70 s.",)


# ---- the review of 2026-12-25, case by case ----

TWO = "2027-01-14_02"


def restarted(rig, session=ONE):
    """Killed with `session` open here, started again, and the session taken up again."""
    rig.waits[session] = rig.folder(session)
    rig.tracker = rig.again()
    rig.settle(0.5)
    rig.tracker.resume(session, rig.waits.pop(session), "testmonk")


def on_disk(rig, end=".word"):
    """Whether the last word that is on the disk says that the head is fixed."""
    path = rig.tracker.permission.path
    try:
        return json.loads(path.with_name(path.name.removesuffix(".word") + end).read_text())["fixed"]
    except (OSError, ValueError):
        return False


def dark(rig):
    return not rig.sim.eye_lamp and rig.tracker.run_refused(True) is not None


def test_as_we_start_a_lamp_is_not_called_off_while_a_dead_programs_open_may_come(tmp_path):
    rig = Rig(tmp_path)  # As `again` makes one after a kill: what was sent before it is not known.
    rig.settle(4)
    assert rig.tracker.eye_word() == "not known" and not rig.tracker.may_open
    rig.settle(1.5)
    assert rig.tracker.eye_word() == "off" and rig.tracker.may_open


def test_a_head_the_box_does_not_know_ends_the_permission_on_the_disk(rig):
    rig.open(FIXED)
    assert on_disk(rig)
    rig.sim.power_cut()
    rig.settle(1.5)
    assert rig.tracker.permission.held is None and not on_disk(rig)


def test_an_old_sessions_lamp_goes_dark_before_the_next_animals_session_opens(rig):
    rig.open(FIXED)
    rig.sim.deaf |= {"close", "head", "state", "check"}
    rig.ended[ONE] = rig.folder()
    rig.tracker.close(ONE, rig.folder())
    rig.settle(3)
    rig.tracker = rig.again()
    rig.settle(3)
    rig.tracker.check = "passed"
    rig.tracker.open(TWO, rig.folder(TWO), "testmonk", FREE, KIT)
    rig.settle(1)
    assert rig.sim.eye_lamp and rig.tracker.frame()["eye_lamp"] == "not known"
    rig.sim.deaf.clear()
    rig.settle(3)
    assert dark(rig) and rig.sim.held is None and rig.tracker.visit.phase == "choose"
    assert rig.sim.names("close")[-1]["over"] is True


@pytest.mark.parametrize("answer", ["busy", "lost", "late open"])
def test_a_release_outlives_a_restart_of_ours(rig, answer):
    if answer == "late open":
        rig.checked()
        gate = rig.sim.hold["open"] = threading.Event()
        rig.tracker.open(ONE, rig.folder(), "testmonk", FIXED, KIT, confirmed=eyelamp.PageShown(rig.tracker.changes))
        until = time.monotonic() + 5
        while not rig.sim.names("open") and time.monotonic() < until:
            time.sleep(0.005)
        rig.tracker.release(LEE)
        old = rig.tracker._acts._out.thread
        gate.set()
        old.join(5)
    else:
        rig.open(FIXED)
        rig.sim.refuse["head"] = ["busy"] * 9 if answer == "busy" else []
        rig.sim.deaf |= {"head"} if answer == "lost" else set()
        rig.tracker.release(LEE)
        rig.tracker.keeper.step()
    assert rig.sim.eye_lamp
    rig.tracker.beside.due()
    rig.sim.deaf.clear()
    rig.sim.refuse.clear()
    restarted(rig)
    rig.settle(8)
    assert dark(rig)


def test_an_end_outlives_a_restart_of_ours(rig):
    rig.open(FIXED)
    rig.sim.deaf |= {"head", "close"}
    rig.tracker.close(ONE, rig.folder())
    rig.settle(2)
    assert rig.sim.eye_lamp
    rig.sim.deaf.clear()
    restarted(rig)
    rig.settle(8)
    assert dark(rig)


def test_a_release_while_a_person_must_choose_counts_when_the_open_lands_late(rig):
    rig.checked()
    rig.sim.deaf.add("open")
    rig.open(FIXED, check=False)
    rig.tracker.release(LEE)
    rig.sim.deaf.clear()
    rig.sim._open(rig.sim.names("open")[0])
    assert rig.sim.eye_lamp
    rig.settle(8)
    assert dark(rig) and rig.tracker.frame()["eye_lamp"] == "off"


@pytest.mark.parametrize("command", ["open", "head"])
def test_the_page_says_nothing_of_a_lamp_whose_answer_is_still_out(rig, command):
    if command == "open":
        rig.checked()
    else:
        rig.open(FIXED)
        rig.sim.power_cut()
        rig.settle(2)
    assert rig.tracker.frame()["eye_lamp"] == "off"
    acted, go, real = threading.Event(), threading.Event(), getattr(rig.sim, f"_{command}")

    def slow(fields):
        answer = real(fields)
        acted.set()
        go.wait(5)
        return answer

    setattr(rig.sim, f"_{command}", slow)
    if command == "open":
        rig.tracker.open(ONE, rig.folder(), "testmonk", FIXED, KIT, confirmed=eyelamp.PageShown(rig.tracker.changes))
    else:
        assert rig.fixed(LEE) is None
    assert acted.wait(5) and rig.sim.eye_lamp
    frame = rig.tracker.frame()
    go.set()
    assert frame["eye_lamp"] == "not known" and frame["may_be_on"] and frame["may_release"]


@pytest.mark.parametrize("answer", [
    {"session_is": "not known"}, {"session_is": "open", "why": xgaze.MAYBE_ON}])
def test_a_free_that_was_answered_is_no_word_that_it_is_dark(rig, answer):
    rig.open(FIXED)
    if "why" in answer:
        rig.sim._box = False
    rig.sim._head = lambda fields: dict(answer)
    rig.tracker.release(LEE)
    rig.tracker.keeper._send("head", ONE, 1, LEE)
    assert rig.tracker.frame()["eye_lamp"] != "off"
    rig.settle(1)
    said = " ".join(text for _, _, text in rig.tracker.heard())
    assert "dark" not in said and (rig.sim.eye_lamp is False
                                   or rig.tracker.frame()["eye_lamp"] != "off")


def test_an_open_beside_a_restart_that_is_out_is_a_persons_to_choose_again(rig):
    rig.checked()
    gate = rig.sim.hold["restart"] = threading.Event()
    assert rig.tracker.restart(KIT) is None
    rig.tracker.check = "passed"
    rig.tracker.open(ONE, rig.folder(), "testmonk", FIXED, KIT, confirmed=eyelamp.PageShown(rig.tracker.changes))
    assert rig.tracker.visit.phase == "choose" and rig.sim.names("open") == []
    gate.set()
    rig.sim.hold.clear()
    rig.settle(3)
    assert rig.fixed(KIT) is None
    rig.settle(1)
    assert rig.tracker.visit.phase == "open" and rig.sim.eye_lamp


def test_fixed_on_one_page_then_free_on_another_is_dark(rig):
    rig.sim.refuse["open"] = ["busy"]
    rig.open(FIXED)
    assert rig.fixed(KIT) is None
    rig.tracker.say_head(FREE, LEE)
    rig.settle(8)
    assert dark(rig)


def test_the_plug_is_to_be_pulled_once_a_release_is_not_proved(rig):
    rig.open(FIXED)
    rig.sim.box = False
    rig.tracker.release(LEE)
    rig.settle(0.4)
    assert rig.tracker.frame()["may_be_on"] and not rig.tracker.frame()["pull_plug"]
    rig.settle(0.3)
    assert rig.tracker.frame()["pull_plug"] and rig.sim.eye_lamp
    rig.sim.box = True
    rig.settle(3)
    assert not rig.tracker.frame()["pull_plug"] and rig.tracker.frame()["eye_lamp"] == "off"


def test_a_lamp_may_be_on_with_no_session_and_no_answer(rig):
    rig.open(FIXED)
    rig.waits[ONE] = rig.folder()
    rig.tracker = rig.again()
    rig.settle(2)
    rig.sim.deaf.add("state")
    rig.settle(3)
    frame = rig.tracker.frame()
    assert frame["eye_lamp"] == "not known" and frame["may_be_on"] and frame["may_release"]


def test_killed_after_box_memory_a_person_still_chooses(rig):
    rig.open(FIXED)
    rig.sim.power_cut()
    rig.sim.memory = False
    rig.settle(2)
    assert rig.fixed(KIT) is None
    rig.settle(2)
    assert rig.before(False)[0] == PAUSE
    restarted(rig)
    rig.settle(2)
    assert rig.before(False)[0] == PAUSE


def test_a_state_of_nonsense_is_read_and_raises_nothing(rig):
    real = rig.sim._state
    for bad in ({"lamp_w_m2": 10**400}, {"head": ["a"]}, {"pulses": [1]}, {"warnings": 3},
                {"highest_order": "x"}, {"highest_order": -1}, {"highest_order": 2**70}):
        rig.sim._state = lambda fields, bad=bad: {**real(fields), **bad}
        rig.settle(2)
        assert rig.tracker.frame()["level_w_m2"] is None


def test_a_passed_check_ends_with_the_program_that_passed_it(rig):
    rig.checked()
    assert rig.tracker.restart(KIT) is None and rig.tracker.check == ""
    rig.settle(1)
    rig.checked()
    rig.sim.deaf.add("state")
    rig.settle(2)
    assert rig.tracker.check == ""


def test_a_check_that_has_not_ended_has_not_passed(rig):
    rig.sim.checking = 3
    rig.tracker.start_check(KIT)
    rig.settle(2)
    assert rig.tracker.check == "running"
    rig.settle(3)
    assert rig.tracker.check == "passed"
    assert xgaze._passed({"passed": True, "eyes": {"left": {"passed": None}}})[0] is None
    assert xgaze._passed({"passed": True, "eyes": {"left": {"passed": False}}}) == (False, ["left"])


def test_a_far_departures_form_never_says_the_head(rig):
    rig.checked()
    rig.tracker.open(ONE, rig.folder(), "testmonk", FIXED, KIT, ask="Look at the head now.")
    rig.settle(1)
    assert rig.sim.names("open") == [] and rig.tracker.frame()["said"] == "Look at the head now."
    assert rig.tracker.say_head(FIXED, LEE, "the rig PC's page",
                                confirmed=eyelamp.PageShown(rig.tracker.changes)) is None
    rig.settle(1)
    assert rig.sim.eye_lamp
    (row,) = [r for r in rig.rows("eye_lamp") if r["may_be_lit"]]
    assert (row["by"]["name"], row["where"]) == ("Lee", "the rig PC's page")


@pytest.mark.parametrize("since", ["released", "power cut", "silence"])
def test_fixed_from_a_page_of_before_is_refused(rig, since):
    rig.open(FIXED)
    rig.sim.power_cut()
    rig.settle(2)
    shown = rig.tracker.changes
    if since == "released":
        rig.tracker.release(LEE)
    elif since == "power cut":
        rig.sim.warnings = []
        rig.settle(2)
        rig.sim.power_cut()
    else:
        rig.sim.deaf.add("state")
        rig.settle(2)
        rig.sim.deaf.clear()
    rig.settle(2)
    assert rig.tracker.say_head(FIXED, KIT, confirmed=eyelamp.PageShown(shown)) == xgaze.LOOK_AGAIN
    assert rig.tracker.say_head(FIXED, KIT) and not rig.sim.eye_lamp


def test_no_text_of_ours_says_dark_or_off():
    """Only `eyelamp.lamp_word` says that a lamp is off."""
    import re
    from pathlib import Path

    texts = [*xgaze.REFUSALS.values(), xgaze.MAYBE_ON, xgaze.PULL_PLUG, xgaze.LOOK_AGAIN]
    texts += re.findall(r'"([^"\n]*)"', re.sub(r'""".*?"""', "", Path(xgaze.__file__).read_text(),
                                              flags=re.S))
    for text in texts:
        # `released_said`, on `lamp_word`'s own word; and the tracker's sentence for a refusal that comes
        # only once the box has put every lamp out, which stands on the page only while `lamp_word` says
        # so of both (`test_a_confirmation_while_the_box_restarts`).
        # And `LEFT_LIT`, which says that nobody confirmed it.
        if text != "The eye lamp is off." and "never confirmed that it is off" not in text \
                and not text.startswith(("Not confirmed: ", "too. Confirm")):
            assert not re.search(r"\b(dark|is off|are off|goes out)\b", text), text


# ---- the second review of 2026-12-25 ----


def unresumed(rig, session=ONE):
    """Killed with `session` open here, started again, and nobody has taken it up."""
    rig.waits[session] = rig.folder(session)
    rig.tracker = rig.again()
    rig.settle(0.5)


def taken_up(rig, session=ONE):
    rig.tracker.resume(session, rig.waits.pop(session), "testmonk")
    rig.settle(8)


def test_a_release_before_the_resume_outlives_another_kill(rig):
    rig.open(FIXED)
    unresumed(rig)
    rig.sim.deaf |= {"head", "state", "close"}
    rig.tracker.release(LEE)
    rig.settle(3)
    unresumed(rig)
    assert rig.sim.eye_lamp and not on_disk(rig)
    assert rig.rows("eye_lamp")[-1]["by"]["name"] == "Lee", "and in the session's own record"
    rig.sim.deaf.clear()
    rig.settle(3)
    assert not rig.sim.eye_lamp
    taken_up(rig)
    assert dark(rig) and rig.tracker.visit.phase == "open" and not rig.tracker.may_fix


@pytest.mark.parametrize("answered", [False, True])
@pytest.mark.parametrize("word", ["release", "ending"])
def test_a_word_after_the_click_on_the_form_is_the_last(rig, answered, word):
    """While our own opening goes through, whatever takes its time there."""
    rig.checked()
    shown = rig.tracker.changes
    rig.tracker.release(LEE) if word == "release" else rig.tracker.ending(None, LEE)
    if answered:
        rig.settle(1)
    rig.tracker.open(ONE, rig.folder(), "testmonk", FIXED, KIT, confirmed=eyelamp.PageShown(shown))
    rig.settle(2)
    assert rig.sim.names("open") == [] and not rig.sim.eye_lamp
    frame = rig.tracker.frame()
    assert frame["question"] == "choose" and "after the form was sent" in frame["said"]
    assert frame["may_fix"] and rig.fixed() is None
    rig.settle(2)
    assert rig.sim.eye_lamp, "and it can be said again, by somebody who looks"


def test_a_form_with_no_word_on_what_it_showed_lights_nothing(rig):
    rig.checked()
    rig.tracker.open(ONE, rig.folder(), "testmonk", FIXED, KIT)
    rig.settle(2)
    assert not rig.sim.eye_lamp and rig.tracker.visit.word == "ask"


@pytest.mark.parametrize("limit", [None, math.inf])
def test_a_release_neither_heard_nor_written_darkens_at_the_restart(rig, monkeypatch, limit):
    """Each restart began the ten minutes anew, and the lamp was lit after four of them."""
    rig.unasked_s = limit
    rig.open(FIXED)
    monkeypatch.setattr(eyelamp.Permission, "_put", lambda self, word: False)
    rig.sim.deaf |= {"head", "state"}
    rig.tracker.release(LEE)
    rig.settle(2)
    unresumed(rig)
    assert rig.sim.eye_lamp
    rig.sim.deaf.clear()
    rig.settle(2)
    assert not rig.sim.eye_lamp and rig.tracker.visit is None
    said = rig.sim.names("head")[-1]
    assert (said["head"], said["who"]) == (FREE, "wl-xcon")
    assert any(xgaze.WORD_LOST[eyelamp.UNKEPT] in text for _, _, text in rig.tracker.heard())
    assert xgaze.NOT_KEPT in rig.tracker.frame()["faults"]
    rig.tracker.resume(ONE, rig.folder(), "testmonk")
    rig.settle(2)
    assert not rig.sim.eye_lamp and rig.tracker.permission.held is None


def test_a_release_the_disk_did_not_take_lights_for_ten_minutes_at_most_after_a_kill(rig, monkeypatch):
    rig.open(FIXED)
    monkeypatch.setattr(eyelamp.Permission, "_put", lambda self, word: False)
    rig.sim.deaf |= {"head", "state"}
    rig.tracker.release(LEE)
    rig.settle(2)
    assert xgaze.NOT_KEPT in rig.tracker.frame()["faults"]
    assert [text for kind, _, text in rig.tracker.heard() if text == xgaze.NOT_KEPT] == [xgaze.NOT_KEPT]
    monkeypatch.undo()  # There is room again just as our program is killed.
    unresumed(rig)
    rig.sim.deaf.clear()
    rig.settle(30)
    assert rig.sim.eye_lamp and rig.tracker.frame()["dark_in_s"] > 500, "nobody can know better"
    assert rig.tracker.frame()["may_release"] and "resume the session" in rig.tracker.frame()["said"]
    rig.settle(eyelamp.UNASKED_S)
    assert not rig.sim.eye_lamp


def test_a_word_not_kept_is_kept_later_and_the_alert_ends(rig, monkeypatch):
    rig.open(FIXED)
    monkeypatch.setattr(eyelamp.Permission, "_put", lambda self, word: False)
    rig.tracker.release(LEE)
    rig.settle(2)
    assert not rig.sim.eye_lamp and xgaze.NOT_KEPT in rig.tracker.frame()["faults"] and on_disk(rig)
    monkeypatch.undo()
    rig.settle(2)
    assert rig.tracker.frame()["faults"] == () and not on_disk(rig)


def test_after_a_restart_nobody_asked_for_ten_minutes_free_goes_and_it_is_said(rig):
    rig.open(FIXED)
    unresumed(rig)
    rig.settle(eyelamp.UNASKED_S - 5)
    assert rig.sim.eye_lamp and 0 < rig.tracker.frame()["dark_in_s"] < 5
    rig.settle(6)
    frame = rig.tracker.frame()
    assert not rig.sim.eye_lamp and rig.sim.held["head"] == "free"
    assert xgaze.unasked_said(600) in frame["faults"] and frame["dark_in_s"] is None
    assert ("warning", None, xgaze.unasked_said(600)) in rig.tracker.heard()
    assert rig.rows("eye_lamp")[-1]["why"] == xgaze.UNASKED
    taken_up(rig)
    assert rig.tracker.visit.phase == "choose" and rig.tracker.may_fix, "opened anew, by a person"
    assert rig.fixed() is None
    rig.settle(2)
    assert rig.sim.eye_lamp and rig.tracker.run_refused(True) is None


def test_the_ten_minutes_go_on_over_the_resume_and_in_a_trial(rig):
    rig.open(FIXED)
    unresumed(rig)
    rig.settle(300)
    taken_up(rig)
    assert rig.tracker.frame()["question"] == "still" and rig.tracker.frame()["dark_in_s"] < 300
    assert rig.before(reads=False)[0] == GO
    rig.tracker.trial_begins()
    rig.clock.at += 300
    rig.keep()
    assert not rig.sim.eye_lamp, "from its own thread, whatever goes on"
    rig.tracker.trial_over()
    rig.settle(3)
    assert rig.tracker.visit.phase == "choose" and "10 minutes" in rig.tracker.visit.why


def test_said_to_be_still_fixed_the_time_ends_and_nothing_is_sent(rig):
    rig.open(FIXED)
    asked = _acts(rig)
    restarted(rig)
    rig.settle(8)
    stale = rig.tracker.changes - 1
    assert rig.tracker.say_head(FIXED, LEE, confirmed=eyelamp.PageShown(stale)) == xgaze.LOOK_AGAIN
    assert rig.fixed(LEE) is None and on_disk(rig)
    assert rig.tracker.frame()["question"] == "" and rig.tracker.frame()["dark_in_s"] is None
    rig.settle(eyelamp.UNASKED_S + 10)
    assert rig.sim.eye_lamp and _acts(rig) == asked and rig.before()[0] == GO


def test_said_to_be_free_after_a_restart_is_a_release(rig):
    rig.open(FIXED)
    restarted(rig)
    rig.settle(8)
    assert rig.tracker.say_head(FREE, LEE) is None
    rig.settle(1)
    assert dark(rig) and rig.tracker.frame()["question"] == ""


def test_a_page_from_before_a_restart_never_matches(rig):
    rig.open(FIXED)
    shown = {rig.tracker.changes + n for n in range(-20, 20)}
    seen = set()
    for _ in range(4):
        restarted(rig)
        seen.add(rig.tracker.changes)
    assert not seen & shown and len(seen) == 4


def test_a_copy_of_the_record_put_back_lights_for_no_trial_and_not_for_long(rig):
    rig.open(FIXED)
    word = rig.tracker.permission.path
    old, record = word.read_bytes(), (rig.folder() / xgaze.ROWS).read_bytes()
    rig.sim.deaf |= {"head", "state"}
    rig.tracker.release(LEE)
    rig.settle(1)
    rig.waits[ONE] = rig.folder()
    killed(rig.tracker)
    word.write_bytes(old)
    (rig.folder() / xgaze.ROWS).write_bytes(record)
    rig.tracker = rig.again()
    rig.sim.deaf.clear()
    taken_up(rig)
    assert rig.tracker.run_refused(True)
    rig.settle(eyelamp.UNASKED_S)
    assert not rig.sim.eye_lamp


def test_a_second_program_for_the_same_tracker_is_none_and_closes_nothing(rig):
    rig.open(FIXED)
    asked = list(rig.sim.asked)
    with pytest.raises(eyelamp.TrackerTaken, match=f"process {os.getpid()}"):
        Tracker(rig.sim, wall=time.time, orders=rig.root / "order", locks=rig.root)
    with pytest.raises(eyelamp.TrackerTaken):  # Another account, whose own folder is elsewhere.
        Tracker(rig.sim, wall=time.time, orders=rig.root / "another home" / "order", locks=rig.root)
    assert rig.sim.eye_lamp and rig.sim.asked == asked
    other = Simulated()
    other.address = "another tracker"
    killed(Tracker(other, wall=time.time, by_hand=True, orders=rig.root / "order", locks=rig.root))


def test_a_disk_that_hangs_holds_up_nothing_that_darkens(tmp_path, monkeypatch):
    """On the threads as they are, from the thread the press came on."""
    sim, go = Simulated(), threading.Event()
    tracker = Tracker(sim, wall=time.time, orders=tmp_path / "order", locks=tmp_path)
    tracker.lighting = eyelamp.Lighting()
    folder = tmp_path / ONE / "xcon"
    folder.mkdir(parents=True)

    def until(holds):
        limit = time.monotonic() + 10
        while not holds():
            assert time.monotonic() < limit
            tracker.turn()
            time.sleep(0.005)

    until(lambda: tracker.may_open)
    tracker.check = "passed"
    tracker.open(ONE, folder, "testmonk", FIXED, KIT, confirmed=eyelamp.PageShown(tracker.changes))
    until(lambda: tracker.visit.phase == "open")
    hangs = lambda *a, **k: go.wait(20)  # noqa: E731
    for owner, name in ((eyelamp, "_write"), (eyelamp, "append"), (eyelamp.Permission, "_put"),
                        (eyelamp.Orders, "next")):
        monkeypatch.setattr(owner, name, hangs)
    monkeypatch.setattr(tracker, "ended_here", hangs)
    try:
        began = time.monotonic()
        tracker.release(LEE)
        while sim.eye_lamp:
            assert time.monotonic() - began < 1
            time.sleep(0.002)
        assert tracker.permission.owed
        sim.held, sim.eye_lamp = {"session": "X9", "recording": 9, "head": "fixed", "without_eyes": False}, True
        tracker.keeper.stir()
        while sim.eye_lamp:
            assert time.monotonic() - began < 5, "whoever's session it is"
            time.sleep(0.002)
    finally:
        go.set()
        killed(tracker)


@pytest.mark.parametrize("which", ["keeper", "beside"])
def test_no_trial_starts_without_what_darkens_and_its_end_is_an_alert(rig, monkeypatch, which):
    rig.open(FIXED)
    assert rig.before()[0] == GO
    rig.tracker.trial_over()
    worker = getattr(rig.tracker, which)
    worker._by_hand = False  # It had a thread, and that has ended.
    monkeypatch.setattr(threading.Thread, "start", lambda self: (_ for _ in ()).throw(RuntimeError("no")))
    assert rig.tracker.before_trial(True, ("left", "right")) == (PAUSE, xgaze.NO_KEEPER)
    assert rig.tracker.before_trial(False, ()) == (PAUSE, xgaze.NO_KEEPER)
    assert xgaze.NO_KEEPER in rig.tracker.frame()["faults"] and not rig.tracker.may_open
    said = [text for _, _, text in rig.tracker.heard()]
    assert said.count(xgaze.NO_KEEPER) == 1
    if which == "keeper":
        rig.tracker.release(LEE)
        assert not rig.sim.eye_lamp, "sent from the thread it was pressed on, with no other to be had"


def test_what_darkens_runs_from_the_start_and_is_started_again(tmp_path):
    tracker = Tracker(Simulated(), wall=time.time, orders=tmp_path / "order")
    try:
        assert tracker.keeper.alive and tracker.beside.alive, "before anything needs it"
        dead = threading.Thread(target=lambda: None)
        dead.start()
        dead.join()
        tracker.keeper._thread = dead
        tracker.turn()
        assert tracker.keeper.alive and tracker.frame()["faults"] == ()
        assert any("was started again" in text for _, _, text in tracker.heard())
    finally:
        tracker.gone()
    limit = time.monotonic() + 5
    while tracker.keeper.alive or tracker.beside.alive:
        assert time.monotonic() < limit
        time.sleep(0.005)


def test_a_last_word_is_on_the_disk_before_the_program_is_gone(tmp_path):
    tracker = Tracker(Simulated(), wall=time.time, orders=tmp_path / "order")
    tracker.release(LEE)
    tracker.gone()
    assert not tracker.permission.owed
    assert json.loads(tracker.permission.path.read_text())["why"] == "released"


def test_a_state_asked_just_before_the_release_was_taken_closes_no_session(rig):
    """It was asked after the release left, and says "fixed" all the same: the session's own thread took
    that for another head than was said, once in ten runs of the test through `wlx taskd`."""
    rig.open(FIXED)
    real, tracker = rig.sim._carry, rig.tracker

    def crossed(command, fields, *rest):
        if command != "head":
            return real(command, fields, *rest)
        rig.sim._carry = real
        tracker._looked_at = -math.inf
        tracker._looks.drop()
        tracker._look()
        tracker._looks._out.thread.join(5)
        assert tracker._looks._out.answer["head"] == "fixed"
        return real(command, fields, *rest)

    rig.sim._carry = crossed
    tracker.release(LEE)
    rig.settle(2)
    assert dark(rig) and tracker.visit.phase == "open" and rig.sim.names("close") == []
    assert rig.rows("mismatch") == []


# ---- the contract as built at wl-xgaze's 2419076 (2026-12-25) ----


def said_of(rig, kind="warning"):
    return [text for one, _, text in rig.tracker.heard() if one == kind]


def test_a_tracker_that_never_ran_is_told_free_first_and_then_opens(rig):
    """Its `highest_order` is null, so it lights nothing until something that darkens gave it one."""
    rig.sim.highest = None
    rig.open(FIXED)
    assert _acts(rig) == ["head", "open"] and rig.sim.names("head") == [{"head": FREE, "who": "wl-xcon"}]
    assert rig.sim.eye_lamp and rig.sim.highest


def test_an_open_beside_an_open_session_changes_nothing_whatever_its_number(rig):
    rig.open(FIXED)
    before = rig.sim.highest
    fields = {"session": "X", "folder": str(rig.root), "who": "Kit", "head": FIXED}
    for order in (1, before + 5):
        assert rig.sim.take("open", {**fields, "order": order})["refused"] == "session_open"
    assert rig.sim.highest == before and rig.sim.held["session"] == ONE


def test_a_confirmation_while_the_box_restarts(rig):
    """At the opening and in the session: said, and confirmed again by a person, never by itself."""
    rig.sim.behavior_released = True
    rig.checked()
    rig.sim.box_restarts()
    rig.open(FIXED, check=False)
    frame = rig.tracker.frame()
    assert frame["question"] == "choose" and rig.tracker.visit.word == "box_restarting"
    assert frame["said"] == xgaze.NOT_CONFIRMED, "no lamp is said to be dark on no word of the box"
    assert any(xgaze.REFUSALS["box_restarting"] in text for text in said_of(rig))
    rig.sim.box_started()
    rig.settle(20)
    assert len(rig.sim.names("open")) == 1 and rig.tracker.frame()["said"] == (
        xgaze.REFUSALS["box_restarting"]), "both lamps are off by a `state` of after it"
    assert rig.fixed() is None
    rig.settle(2)
    assert rig.sim.eye_lamp
    rig.sim.power_cut()
    rig.settle(1.5)
    rig.sim.box_restarts()
    assert rig.fixed() is None
    rig.settle(2)
    assert rig.tracker.visit.word == "box_restarting" and not on_disk(rig)
    rig.sim.box_started()
    rig.settle(20)
    frame = rig.tracker.frame()
    assert not rig.sim.eye_lamp and rig.sim.behavior_lamps and frame["question"] == "head"
    assert frame["said"] == xgaze.NOT_CONFIRMED, "the behavior lamps are on again"
    assert rig.fixed() is None
    rig.settle(2)
    assert rig.sim.eye_lamp and rig.tracker.frame()["said"] == ""


def test_the_lamps_come_back_after_two_short_restarts_and_wait_for_a_person_at_the_third(rig):
    rig.sim.behavior_released = True
    rig.open(FIXED)
    for _ in range(2):
        rig.sim.box_restarts()
        rig.settle(3)
        assert rig.tracker.frame()["eye_lamp"] == "not known"
        rig.sim.box_started()
        rig.settle(3)
        assert rig.sim.eye_lamp and rig.tracker.frame()["eye_lamp"] == "on"
        assert rig.tracker.permission.held and rig.tracker.run_refused(True) is None
    assert _acts(rig) == ["open"], "nothing is sent for either"
    shown = rig.tracker.changes
    rig.sim.box_restarts()
    rig.settle(1)
    rig.sim.box_started()
    rig.settle(3)
    frame = rig.tracker.frame()
    assert not rig.sim.eye_lamp and rig.sim.behavior_lamps and frame["question"] == "head"
    assert "box_restarts" in frame["warning_codes"] and _acts(rig) == ["open"] and not on_disk(rig)
    assert rig.tracker.say_head(FIXED, KIT, confirmed=eyelamp.PageShown(shown)) == xgaze.LOOK_AGAIN


def test_a_lamp_that_comes_back_after_a_release_is_told_free_again(rig):
    """The box restarts as the head is released, and it comes back lit all the same."""
    rig.open(FIXED)
    rig.tracker.release(LEE)
    rig.settle(1)
    assert not rig.sim.eye_lamp
    count = len(rig.sim.names("head"))
    rig.sim.eye_lamp = True
    rig.settle(2)
    assert not rig.sim.eye_lamp and len(rig.sim.names("head")) == count + 1


def never_taken(rig):
    """A session without eyes, opened while the box is unplugged."""
    rig.sim._box = False
    rig.open(FIXED)
    assert rig.tracker.visit.word == "box_silent" and rig.tracker.without_eyes(KIT) is None
    rig.settle(2)
    assert rig.tracker.visit.phase == "open" and rig.sim.held["without_eyes"]
    rig.tracker.heard()


def test_a_free_the_box_cannot_answer_is_said_once_and_not_repeated(rig):
    never_taken(rig)
    count = len(rig.sim.names("head"))
    rig.tracker.release(LEE)
    rig.settle(30)
    assert len(rig.sim.names("head")) == count + 1, "taken, so it is not sent for ever"
    assert said_of(rig) == [xgaze.UNPROVED]
    frame = rig.tracker.frame()
    assert (frame["eye_lamp"], frame["may_be_on"], frame["pull_plug"]) == ("not known", True, True)
    assert rig.tracker.released_said() == (False, "The release was taken. " + xgaze.PULL_PLUG)
    row = [row for row in rig.rows("answered") if row["command"] == "head"][-1]
    assert (row["answer"], row["why"]) == ("yes", xgaze.UNPROVED)


def test_after_a_free_with_no_word_on_the_lamps_one_seen_lit_is_told_free_again(rig):
    never_taken(rig)
    rig.tracker.release(LEE)
    rig.settle(3)
    count = len(rig.sim.names("head"))
    rig.sim._box, rig.sim.eye_lamp, rig.sim.held["taken"] = True, True, True
    rig.settle(2)
    assert len(rig.sim.names("head")) == count + 1 and rig.sim.names("close") == []
    assert not rig.sim.eye_lamp and rig.tracker.frame()["eye_lamp"] == "off"


@pytest.mark.parametrize("dark", ["missing", False, "yes", 1])
def test_a_free_whose_answer_does_not_say_what_the_lamps_do_is_repeated(rig, dark):
    rig.open(FIXED)
    rig.sim._head = lambda fields: {"session_is": "open"} | ({} if dark == "missing" else
                                                             {"lamps_dark": dark})
    rig.tracker.release(LEE)
    rig.settle(5)
    assert len(rig.sim.names("head")) + len(rig.sim.names("close")) >= 3
    assert xgaze.NO_WORD in [row["why"] for row in rig.rows("answered")]


@pytest.mark.parametrize("answer, came", [
    (None, False), ({"refused": "busy", "why": "x"}, False), ({"lamps_dark": True}, True),
    ({"lamps_dark": None}, None), ({"lamps_dark": False}, False), ({}, False),
    ({"session_is": "open", "lamps_dark": None}, None), ({"session_is": "not known"}, True),
    ({"session_is": "closed"}, True), ({"lamps_dark": 1}, False)])
def test_only_lamps_dark_true_proves_a_free(answer, came):
    assert xgaze.taken("head", answer) is came
    assert xgaze.taken("close", answer) is (came if answer is None or "refused" in answer else True)


def test_a_number_the_trackers_disk_cannot_take_lights_nothing_and_darkens_all_the_same(rig):
    rig.checked()
    rig.sim.disk = False
    rig.open(FIXED, check=False)
    assert not rig.sim.eye_lamp and rig.tracker.visit.word == "cannot_write"
    assert not on_disk(rig) and rig.tracker.visit.phase == "choose"
    rig.sim.disk = True
    assert rig.fixed() is None
    rig.settle(2)
    assert rig.sim.eye_lamp
    rig.sim.disk = False
    rig.tracker.release(LEE)
    rig.settle(3)
    assert not rig.sim.eye_lamp and rig.tracker.eye_word() == "off", "`state` confirms it, whatever the answer"
    rig.sim.disk = True
    rig.settle(3)
    assert not rig.tracker.keeper.busy and rig.tracker.frame()["eye_lamp"] == "off"


def test_a_free_that_nobody_pressed_names_this_program_and_never_a_person(rig):
    rig.open(FIXED)
    unresumed(rig)
    rig.settle(eyelamp.UNASKED_S + 2)
    rig.sim.held = {"session": "X9", "recording": 7, "head": FIXED, "without_eyes": False}
    rig.sim._light()
    rig.settle(3)
    rig.sim.eye_lamp = True
    rig.settle(3)
    own = [fields for name, fields in rig.sim.asked if name in ("head", "close") and "who" in fields]
    assert own and {fields["who"] for fields in own} == {"wl-xcon"}
    assert [fields["who"] for fields in rig.sim.names("open")] == ["Kit"]


def test_with_no_limit_the_lamp_stays_until_somebody_says_and_no_trial_reads_the_eyes(rig):
    rig.unasked_s = math.inf
    rig.open(FIXED)
    unresumed(rig)
    rig.settle(5)
    rig.clock.at += 3 * 86400
    rig.settle(5)
    frame = rig.tracker.frame()
    assert rig.sim.eye_lamp and frame["dark_in_s"] is None and frame["faults"] == ()
    assert rig.tracker.keeper.due() is None, "nothing is due, and nothing waits for ever by a number"
    taken_up(rig)
    assert rig.tracker.frame()["question"] == "still" and rig.tracker.run_refused(True)
    assert rig.fixed() is None and rig.tracker.run_refused(True) is None
    unresumed(rig)
    rig.tracker.release(LEE)
    rig.settle(1)
    assert not rig.sim.eye_lamp, "and a release counts as always"


def test_another_limit_is_the_one_that_is_kept_and_said(rig):
    rig.unasked_s = 120.0
    rig.open(FIXED)
    unresumed(rig)
    rig.settle(115)
    assert rig.sim.eye_lamp and rig.tracker.frame()["dark_in_s"] < 5
    rig.settle(6)
    assert not rig.sim.eye_lamp and rig.tracker.frame()["faults"] == (xgaze.unasked_said(120),)
    assert "within 2 minutes" in xgaze.unasked_said(120)


def test_the_standing_sign_names_every_session_nobody_closed(rig):
    """With its animal and since when; after a restart of ours, a night without power, and once it has
    ended here but is not closed there."""
    assert rig.tracker.frame()["standing"] == ()
    rig.open(FIXED)
    (rig.folder() / "config.json").write_text('{"subject": "testmonk"}')
    began = rig.rows()[0]["at"]
    when = time.strftime("on %Y-%m-%d at %H:%M", time.localtime(began))
    (said,) = rig.tracker.frame()["standing"]
    assert said.startswith(f"Session {ONE} with testmonk, opened {when}, is open:")
    rig.clock.at += 9 * 3600
    rig.sim.power_cut()
    unresumed(rig)
    assert rig.tracker.frame()["standing"] == (said,), "with nobody at it, and since the same time"
    taken_up(rig)
    assert rig.tracker.frame()["standing"] == (said,)
    rig.sim.deaf |= {"close", "state"}
    rig.ended[ONE] = rig.folder()
    rig.tracker.close(ONE, rig.folder())
    rig.settle(2)
    (said,) = rig.tracker.frame()["standing"]
    assert "with testmonk" in said and "has not closed it yet" in said and xgaze.MAYBE_ON in said
    rig.sim.deaf.clear()
    rig.settle(3)
    assert rig.tracker.frame()["standing"] == ()


def test_the_standing_sign_where_the_record_says_little(rig):
    (rig.folder("2027-01-13_01") / xgaze.ROWS).write_text("torn")
    rig.folder("2027-01-12_01")
    rig.waits.update({name: rig.folder(name) for name in ("2027-01-12_01", "2027-01-13_01")})
    (said,) = rig.tracker.frame()["standing"]
    assert said.startswith("Session 2027-01-13_01 with an animal not known, opened at a time not known, is")
    rig.sim.held = {"session": "X9", "recording": 7, "head": FREE, "without_eyes": False}
    rig.sim.deaf.add("close")
    rig.settle(2)
    assert any("holds session X9, which is not open here" in text
               for text in rig.tracker.frame()["standing"])


# ---- what a start finds (the review of 2026-12-25) ----


def never_lit(rig):
    """Whatever a person tries: no lamp of this rig is lit, and none was asked to be."""
    before = len(rig.sim.names("open"))
    rig.tracker.start_check(KIT)
    rig.settle(2)
    rig.tracker.open("2027-01-14_02", rig.folder("2027-01-14_02"), "testmonk", FIXED, KIT,
                     confirmed=eyelamp.PageShown(rig.tracker.changes))
    rig.settle(2)
    rig.fixed()
    rig.settle(2)
    rig.tracker.without_eyes(KIT)
    rig.settle(8)
    assert not rig.sim.eye_lamp and not rig.sim.names("open")[before:]


@pytest.mark.parametrize("limit", [None, math.inf])
def test_a_folder_that_may_not_be_written_starts_all_the_same_darkens_and_lights_nothing(rig, limit):
    rig.unasked_s = limit
    rig.root = home = rig.root / "home"
    home.mkdir()
    rig.tracker = rig.again()
    rig.open(FIXED)
    assert rig.sim.eye_lamp
    home.chmod(0o555)
    for path in home.glob("order*"):
        path.chmod(0o444)
    try:
        again(rig)
        rig.settle(2)
        assert not rig.sim.eye_lamp
        assert {xgaze.NOT_KEPT, xgaze.NOT_STORED} <= set(rig.tracker.frame()["faults"])
        (home / ONE).chmod(0o755)
        rig.sim.held = None
        home.chmod(0o755)
        rig.folder("2027-01-14_02")
        home.chmod(0o555)
        never_lit(rig)
    finally:
        home.chmod(0o755)
        for path in home.glob("order*"):
            path.chmod(0o644)
    rig.settle(4)
    assert rig.tracker.frame()["faults"] == (), "it is tried again until it goes"


def again(rig):
    """Killed, and started again, with its session waiting here."""
    rig.waits[ONE] = rig.folder()
    rig.tracker = rig.again()


def test_the_time_goes_on_from_start_to_start_until_the_computer_starts_again(rig, monkeypatch):
    rig.open(FIXED)
    for _ in range(2):
        again(rig)
        rig.settle(1)
        assert rig.sim.eye_lamp and rig.tracker.permission.time_left() > 500
    monkeypatch.setattr(eyelamp, "this_boot", lambda: "another start of this computer")
    again(rig)
    rig.settle(1)
    assert not rig.sim.eye_lamp


@pytest.mark.parametrize("limit", [None, math.inf])
def test_with_no_lock_to_be_had_it_starts_darkens_and_lights_nothing(rig, monkeypatch, limit):
    rig.unasked_s = limit
    rig.open(FIXED)
    monkeypatch.setattr(eyelamp, "only_one", lambda *a: (_ for _ in ()).throw(PermissionError(13, "no")))
    again(rig)
    rig.settle(2)
    assert not rig.sim.eye_lamp and xgaze.NOT_ALONE in rig.tracker.frame()["faults"]
    rig.tracker.close(ONE, rig.folder())
    rig.settle(2)
    never_lit(rig)
    rig.tracker.gone()


def test_a_word_that_cannot_be_read_darkens_at_once_and_says_why(rig):
    rig.open(FIXED)
    rig.tracker.permission.path.write_text("{torn")
    again(rig)
    rig.settle(2)
    assert not rig.sim.eye_lamp
    assert any(xgaze.WORD_LOST[eyelamp.UNREAD] in text for _, _, text in rig.tracker.heard())


def test_a_computer_that_slept_after_a_restart_darkens_as_it_wakes(rig):
    rig.open(FIXED)
    again(rig)
    rig.settle(8)
    assert rig.sim.eye_lamp and rig.tracker.frame()["dark_in_s"] > 500
    rig.day += 8 * 3600
    assert rig.tracker.frame()["dark_in_s"] == 0
    rig.settle(1.5)
    assert not rig.sim.eye_lamp


def test_its_clock_goes_on_while_the_computer_sleeps():
    """So a sleep counts though the wall clock is set back before anybody looks."""
    from wl_xcon import welfare

    assert inspect.signature(xgaze.Tracker).parameters["clock"].default is welfare.steady_seconds


def test_with_no_limit_a_night_asleep_leaves_the_lamp_as_it_was(rig):
    rig.unasked_s = math.inf
    rig.open(FIXED)
    again(rig)
    rig.day += 8 * 3600
    rig.settle(5)
    assert rig.sim.eye_lamp and rig.tracker.frame()["dark_in_s"] is None


@pytest.mark.parametrize("when", ["as the permission ends", "as it is compared"])
def test_a_state_judged_as_a_release_is_pressed_closes_nothing(rig, monkeypatch, when):
    """The press comes on a thread of its own, in the middle of the session thread's `_judge`."""
    rig.open(FIXED)
    permission, judge = rig.tracker.permission, rig.tracker._judge
    if when == "as the permission ends":
        end = permission.end
        monkeypatch.setattr(permission, "end", lambda *a: (end(*a), judge()))
        rig.tracker.release(LEE)
    else:
        covers = permission.covers

        def pressed(session):
            monkeypatch.setattr(permission, "covers", covers)
            rig.tracker.release(LEE)
            return covers(session)

        monkeypatch.setattr(permission, "covers", pressed)
        judge()
    assert rig.tracker.visit.phase == "open" and rig.rows("mismatch") == []
    monkeypatch.undo()
    rig.settle(2)
    assert not rig.sim.eye_lamp and rig.tracker.visit.phase == "open" and rig.sim.names("close") == []


def test_a_start_that_failed_tells_it_that_the_head_is_free_and_keeps_the_session(rig, monkeypatch):
    rig.open(FIXED)
    killed(rig.tracker)
    monkeypatch.setattr(eyelamp, "TOO_OLD_S", 0.05)
    tracker = Tracker(rig.sim, wall=time.time, orders=rig.root / "order", locks=rig.root)
    off = tracker.no_start()
    tracker.gone()
    assert not rig.sim.eye_lamp and off is True and rig.sim.names("close") == []
    assert rig.sim.names("head")[-1]["who"] == "wl-xcon"
    rig.waits[ONE] = rig.folder()
    rig.tracker = rig.again()
    assert rig.tracker.permission.left is None, "the next start finds none"


def word(rig):
    (path,) = rig.root.glob("order.*.word")
    return json.loads(path.read_text())


@pytest.mark.parametrize("how", ["killed", "the computer too", "a failed start", "never killed"])
def test_a_release_the_tracker_never_confirmed_goes_on_until_it_is(rig, how, monkeypatch):
    rig.open(FIXED)
    rig.waits[ONE] = rig.folder()
    rig.sim.deaf |= {"head", "close", "state"}
    rig.tracker.release(LEE)
    rig.settle(1)
    assert word(rig)["fixed"] is False and word(rig)["dark"] is False
    assert xgaze.UNCONFIRMED in rig.tracker.frame()["faults"]
    if how == "a failed start":
        monkeypatch.setattr(eyelamp, "NO_START_S", 0.1)
        killed(rig.tracker)
        for _ in range(2):  # The first is not heard either, so the second tells it too.
            asked = len(rig.sim.names("head"))
            tracker = Tracker(rig.sim, wall=time.time, orders=rig.root / "order", locks=rig.root)
            assert tracker.no_start() is False and len(rig.sim.names("head")) > asked
            tracker.gone()
    elif how != "never killed":
        if how == "the computer too":
            rig.clock.at = 5.0  # Its steady clock begins anew.
        rig.tracker = rig.again()
    if how == "a failed start":
        rig.tracker = rig.again()
    for _ in range(3):
        asked = len(rig.sim.names("head"))
        rig.settle(3)
        assert xgaze.UNCONFIRMED in rig.tracker.frame()["faults"] and rig.sim.eye_lamp
        assert len(rig.sim.names("head")) > asked, "it goes on"
    rig.sim.deaf.clear()
    rig.settle(6)
    assert not rig.sim.eye_lamp and xgaze.UNCONFIRMED not in rig.tracker.frame()["faults"]
    assert word(rig)["dark"] is True
    asked = len(rig.sim.names("head"))
    rig.tracker = rig.again()
    rig.settle(6)
    assert len(rig.sim.names("head")) == asked, "confirmed, so the next start says nothing"
    killed(rig.tracker)
    rig.sim.eye_lamp = True  # Another computer's.
    tracker = Tracker(rig.sim, wall=time.time, orders=rig.root / "order", locks=rig.root)
    assert tracker.no_start() is None and len(rig.sim.names("head")) == asked
    tracker.gone()


def test_a_release_in_a_session_the_box_never_took_is_sent_and_said_once_a_start(rig):
    """The contract's rule for a null answer. It is no word that the lamp is dark, so it never counts as
    one, and the next start asks once more."""
    rig.open(FIXED)
    rig.sim.held["taken"] = rig.sim.box = rig.sim.eye_lamp = False
    rig.tracker.release(LEE)
    rig.settle(8)
    assert len(rig.sim.names("head")) == 1 and rig.tracker.frame()["eye_lamp"] == "not known"
    assert [text for _, _, text in rig.tracker.heard()].count(xgaze.UNPROVED) == 1
    assert word(rig)["dark"] is False and xgaze.UNCONFIRMED in rig.tracker.frame()["faults"]
    rig.waits[ONE] = rig.folder()
    rig.tracker = rig.again()
    rig.settle(8)
    assert len(rig.sim.names("head")) == 2
    rig.sim.box = True  # It answers again, and shows the lamp off.
    rig.settle(4)
    assert len(rig.sim.names("head")) == 2
    assert word(rig)["dark"] is True and xgaze.UNCONFIRMED not in rig.tracker.frame()["faults"]


def test_the_folder_is_named_from_the_disks_root_on(rig, monkeypatch):
    """The eye tracker runs on another computer's disk or in another folder: a relative one is no name."""
    monkeypatch.chdir(rig.folder().parents[1])
    rig.checked()
    rig.tracker.open(ONE, Path(ONE) / "xcon", "testmonk", FIXED, KIT,
                     confirmed=eyelamp.PageShown(rig.tracker.changes))
    rig.settle(2)
    (sent,) = rig.sim.names("open")
    assert Path(sent["folder"]).is_absolute() and Path(sent["folder"]).parts[-2:] == (ONE, "xgaze")
    assert Path(sent["folder"]).parent.samefile(rig.folder().parent)


def test_a_number_that_no_request_carried_is_no_click(rig):
    """A caller that hands in what holds now, instead of what its person's page showed."""
    rig.checked()
    rig.tracker.open(ONE, rig.folder(), "testmonk", FIXED, KIT, confirmed=rig.tracker.changes)
    rig.settle(2)
    assert rig.tracker.visit.word == "ask" and not rig.sim.eye_lamp and not rig.sim.names("open")
    assert rig.tracker.say_head(FIXED, KIT, confirmed=rig.tracker.changes) == xgaze.LOOK_AGAIN
    assert rig.tracker._clicked(eyelamp.PageShown(rig.tracker.changes) + 0) is None, "nor one made of it"
    rig.settle(2)
    assert not rig.sim.eye_lamp


def test_what_a_page_showed_is_made_where_its_request_is_read_and_nowhere_else():
    import ast

    made = [(path.name, inner.name) for path in sorted((Path(xgaze.__file__).parent).glob("*.py"))
            for inner in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
            if isinstance(inner, ast.FunctionDef)
            for call in ast.walk(inner)
            if isinstance(call, ast.Call) and "PageShown" in ast.unparse(call.func).split(".")]
    assert made == [("link.py", "_confirmed")]


def test_a_state_from_before_the_release_confirms_nothing(rig):
    """The box starting again: its lamp is off, and comes back by itself for a head held as fixed."""
    rig.open(FIXED)
    tracker = rig.tracker
    asked = rig.clock.at
    rig.clock.at += 0.1
    tracker.release(LEE)
    dark = eyelamp.State.read({**rig.sim._state({}), "eye_lamp_on": False})
    after = eyelamp.replace(dark, head=FREE)
    tracker._see(eyelamp.Seen(after, asked, tracker.last_sent))
    assert tracker.permission.unproved, "asked before it"
    tracker._see(eyelamp.Seen(dark, rig.clock.at, tracker.last_sent))
    assert tracker.permission.unproved, "a head held as fixed there"
    tracker._see(eyelamp.Seen(after, rig.clock.at, object()))
    assert tracker.permission.unproved, "from before our last message"
    tracker._see(eyelamp.Seen(after, rig.clock.at, tracker.last_sent))
    assert not tracker.permission.unproved


@pytest.mark.filterwarnings("ignore::pytest.PytestUnhandledThreadExceptionWarning")
def test_what_goes_on_telling_it_never_runs_out_of_numbers_nor_of_a_thread(rig, monkeypatch):
    rig.open(FIXED)
    killed(rig.tracker)
    # As few as show that new ones are stored, and as many as last while a loaded machine stores them late:
    # used up, the last is given again, as it is meant to be.
    for name, value in (("NO_START_S", 0.1), ("REPEAT_S", 0.01), ("DARK_AGAIN_S", 0.1), ("SPARE", 150)):
        monkeypatch.setattr(eyelamp, name, value)
    rig.sim.deaf |= {"head", "close", "state"}
    before = len(rig.sim.orders)
    tracker = rig.tracker = Tracker(rig.sim, wall=time.time, orders=rig.root / "order", locks=rig.root)
    assert tracker.no_start() is False
    until = time.monotonic() + 60
    assert tracker.goes_on(lambda: len(rig.sim.orders) > before + 500 or time.monotonic() > until) is False
    sent = rig.sim.orders[before:]
    assert len(sent) > 500 and sent == sorted(set(sent)), "a new one each time"
    assert max(sent) <= int((rig.root / "order").read_text()), "each on the disk before it"
    thread = tracker.keeper._thread
    monkeypatch.setattr(tracker.keeper, "due", lambda: 1 / 0)  # Its thread ends.
    thread.join(5)
    monkeypatch.undo()
    monkeypatch.setattr(eyelamp, "DARK_AGAIN_S", 0.1)
    rig.sim.deaf.clear()
    assert not thread.is_alive()
    assert tracker.goes_on(lambda: time.monotonic() > until) and not rig.sim.eye_lamp


def test_a_lamp_that_is_off_and_may_come_back_is_not_confirmed(rig, monkeypatch):
    """The box restarts: its lamps are off, and the tracker, which takes no "free", still has the head fixed."""
    rig.open(FIXED)
    killed(rig.tracker)
    for name, value in (("NO_START_S", 0.3), ("REPEAT_S", 0.01), ("TOO_OLD_S", 0.05)):
        monkeypatch.setattr(eyelamp, name, value)
    rig.sim.deaf |= {"head", "close"}
    rig.sim.eye_lamp = False
    tracker = rig.tracker = Tracker(rig.sim, wall=time.time, orders=rig.root / "order", locks=rig.root)
    send = tracker.keeper._send
    # The time runs out between a `state` that shows the lamp off and the next "free".
    monkeypatch.setattr(tracker.keeper, "_send", lambda *args: (time.sleep(0.2), send(*args))[1])
    monkeypatch.setattr(eyelamp.time, "monotonic", lambda real=time.monotonic: real() + 1e6 * (
        tracker.eye_word() == "off"))
    assert tracker.no_start() is False
    monkeypatch.undo()
    rig.sim.eye_lamp = True
    rig.sim.deaf.clear()
    until = time.monotonic() + 10
    assert tracker.goes_on(lambda: time.monotonic() > until) and not rig.sim.eye_lamp
    assert rig.sim.held["head"] == FREE


def test_once_it_is_gone_nothing_of_it_is_out_or_leaves(rig, monkeypatch):
    """A late "free" would darken what a person has said since to the next program."""
    rig.open(FIXED)
    killed(rig.tracker)
    monkeypatch.setattr(eyelamp, "NO_START_S", 0.2)
    rig.sim.hold["head"], out, real = threading.Event(), [], rig.sim._carry

    def carry(*args):
        out.append(1)
        try:
            return real(*args)
        finally:
            time.sleep(0.1)
            out.pop()

    monkeypatch.setattr(rig.sim, "_carry", carry)
    tracker = Tracker(rig.sim, wall=time.time, orders=rig.root / "order", locks=rig.root)
    assert tracker.no_start() is False and out, "one is out, and is not answered"
    tracker.gone()
    asked = len(rig.sim.asked)
    assert out == []
    time.sleep(0.3)
    assert len(rig.sim.asked) == asked and rig.sim.eye_lamp
    rig.tracker = tracker


def test_a_start_that_failed_and_is_not_heard_says_so_in_time(rig, monkeypatch):
    rig.open(FIXED)
    killed(rig.tracker)
    monkeypatch.setattr(eyelamp, "NO_START_S", 0.2)
    rig.sim.deaf |= {"head", "state"}
    tracker = Tracker(rig.sim, wall=time.time, orders=rig.root / "order", locks=rig.root)
    began = time.monotonic()
    assert tracker.no_start() is False and time.monotonic() - began < 2
    rig.tracker = tracker
