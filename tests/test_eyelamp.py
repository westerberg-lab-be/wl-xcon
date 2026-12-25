"""**The rule on the lamp at the animal's eye** (`eyelamp`), held against a stand-in that can really
keep a lamp lit: random orders of presses, answers late or lost, silences, power cuts, sessions left
from before and kills of our own program. After every step:

1. the stand-in's eye lamp is lit with no permission only while something that darkens it is on its way
   at the next possible moment;
2. the page never says that it is off while it is lit;
3. nothing that lights has left without a permission on the disk.

Then the rule's own pieces, one by one. **More orders**: `EYELAMP_SEEDS=1000:200000 pytest
tests/test_eyelamp.py -k orders`."""

from __future__ import annotations

import json
import os
import random
import subprocess
import sys

import pytest

from wl_xcon import eyelamp, xgaze
from wl_xcon.actor import Box
from wl_xcon.eyelamp import FIXED, FREE, Permission, Permit
from wl_xcon.xgaze import GO, NoAnswer, State, Tracker
from wl_xcon.xgazesim import Simulated

KIT = Box("Kit")
#: Seeds of the suite's own run, and a longer one's by the environment.
FROM, TO = (int(part) for part in os.environ.get("EYELAMP_SEEDS", "0:400").split(":"))


class Booth(Simulated):
    """The stand-in, with a wire that loses and delays: each ask as `wire` says for its command, once.
    `late`: what was sent and lands only after its asker gave up, none older than the contract lets
    it."""

    def __init__(self, clock):
        super().__init__()
        self.clock, self.wire_says, self.late = clock, {}, []
        self.behavior_released = True
        self.unpermitted: list = []
        self.may = lambda: True
        self.doubled = False

    def ask(self, command, fields, reply_s, dropped):
        how = self.wire_says.pop(command, "") or self.wire_says.get("*", "")
        lit = command in ("open", "head") and fields.get("head") == FIXED and not fields.get(
            "without_eyes") and not (self.held or {}).get("without_eyes")
        if lit and not self.may():
            self.unpermitted.append((command, dict(fields)))
        if how == "lost":
            raise NoAnswer("lost")
        if how == "late":
            if self.after <= eyelamp.TOO_OLD_S or not eyelamp.lights(command, fields):
                self.late.append((self.clock() + self.after, command, dict(fields)))
            raise NoAnswer("no answer came")
        if how == "mute":
            super().ask(command, fields, reply_s, dropped)
            raise NoAnswer("no answer came")
        if how == "twice":
            super().ask(command, fields, reply_s, dropped)
        if how == "not known" and command in ("head", "close"):
            return {"session_is": "not known"}
        if how == "busy" and command not in ("state",):
            return self._refused("busy")
        return super().ask(command, fields, reply_s, dropped)

    after = 1.0

    def land(self):
        """What is due of what was late, taken by the tracker as it comes, its answer lost; what could
        light and is over the contract's 5 s is refused by its age."""
        for one in [one for one in self.late if one[0] <= self.clock()]:
            self.late.remove(one)
            try:
                self.take(one[1], one[2])
            except NoAnswer:
                pass


class Lab:
    """One rig over a whole order: our program, killed and started again, and the booth."""

    def __init__(self, root, seed):
        self.root, self.draw = root, random.Random(seed)
        root.mkdir(parents=True, exist_ok=True)
        self.at, self.count, self.steps = 1000.0, 0, []
        self.booth = Booth(lambda: self.at)
        self.booth.may = self.permitted
        self.open_here: str | None = None
        #: Sessions left open by a kill, and those that ended.
        self.waits, self.over = {}, {}
        self.orders, self.behind = root / "order", 0.0
        #: Another process of this computer.
        self.other = eyelamp.Orders(self.orders, lambda: self.at - self.behind)
        self.trial = None
        self.start()

    # ---- our program ----

    def start(self):
        self.due, self.trial = self.at, None
        self.tracker = Tracker(self.booth, orders=self.orders, wall=lambda: self.at - self.behind,
                               clock=lambda: self.at,
                               ended_here=self.over.get, waits_here=self.waits.get,
                               keep=lambda run: None)

    def folder(self, session):
        folder = self.root / session / "xcon"
        folder.mkdir(parents=True, exist_ok=True)
        return folder

    def permitted(self) -> bool:
        """On the disk, for the session held here or the one to be opened."""
        session = self.open_here or next(iter(self.waits), None)
        return session is not None and Permission.read(self.folder(session) / xgaze.ROWS) is not None

    def pump(self):
        """What threads do by themselves in no time: the keeper's due steps, the lanes' answers, and,
        where no trial runs, the session thread's passes."""
        for _ in range(12):
            self.booth.land()
            keeper = self.tracker.keeper
            if keeper.busy and (keeper._wake.is_set() or self.at >= self.due):
                wait = keeper.step()
                self.due = self.at + (wait or 0.0)
            if self.trial is None:
                self.tracker.turn()
                for lane in (self.tracker._acts, self.tracker._looks, self.tracker._checks):
                    if lane.out is not None:
                        lane._out.thread.join(5)

    # ---- what happens ----

    def step(self):
        do = self.draw.choice(self.CHOICES)
        self.steps.append(do)
        getattr(self, do)()
        self.steps[-1] = (do, self.steps[-1] if self.steps[-1] != do else "")
        # Before anything reacts: what the page says now.
        self.page()
        self.pump()
        self.page()
        self.rule()

    def time(self):
        gone = self.draw.choice([0.05, 0.3, 1.0, 1.1, 2.5, 6.0, 30.0])
        for _ in range(max(1, round(gone / 0.5))):
            self.at += min(gone, 0.5)
            self.page()
            self.pump()
            self.page()

    def new(self):
        if self.open_here is None and not self.waits and self.trial is None:
            self.count += 1
            session = f"S{self.count}"
            if self.draw.random() < 0.95:
                self.tracker.start_check(KIT)
                self.pump()
            self.open_here = session
            self.tracker.open(session, self.folder(session), "testmonk",
                              self.draw.choice([FIXED, FIXED, FREE]), KIT,
                              ask="Asked again." if self.draw.random() < 0.1 else "")

    def take_up(self):
        if self.open_here is None and self.waits and self.trial is None:
            session = next(iter(self.waits))
            self.open_here = session
            self.tracker.resume(session, self.waits.pop(session), "testmonk")

    def end(self):
        if self.trial is not None:  # The End's press goes ahead of the trial; the end waits for it.
            self.tracker.ending(self.open_here, KIT)
        elif self.open_here is not None:
            session, self.open_here = self.open_here, None
            self.over[session] = self.folder(session)
            self.tracker.close(session, self.folder(session))
        elif self.waits:  # A stranded one's return recorded: it is over.
            session = next(iter(self.waits))
            self.over[session] = self.waits.pop(session)

    def kill(self):
        if self.open_here is not None:
            self.waits[self.open_here] = self.folder(self.open_here)
            self.open_here = None
        for lane in (self.tracker._acts, self.tracker._looks, self.tracker._checks):
            if lane.out is not None:
                lane._out.thread.join(5)
        self.start()

    def release(self):
        self.tracker.release(KIT)

    def fixed(self):
        """From a page as it is now, or from one of before."""
        self.tracker.say_head(FIXED, KIT, confirmed=self.tracker.changes - self.draw.choice([0, 0, 1]))

    def goes_well(self):
        """Everything answers, and a person says that the head is fixed."""
        self.heard_again()
        self.booth.memory = self.booth.box = True
        self.trial_ends()
        for _ in range(8):
            self.at += 1.0
            self.pump()
            self.page()
        self.new()
        self.pump()
        self.tracker.say_head(FIXED, KIT, confirmed=self.tracker.changes)

    def free(self):
        self.tracker.say_head(FREE, KIT)

    def without(self):
        if self.trial is None:
            self.tracker.without_eyes(KIT)

    def check(self):
        self.tracker.start_check(KIT)

    def restart(self):
        self.tracker.restart(KIT)

    def trial_starts(self):
        """One that reads the eyes, or one that does not and is not over for long."""
        if self.trial is None and self.open_here is not None:
            reads = self.draw.random() < 0.5
            said = self.tracker.before_trial(reads, ("left", "right"))
            for lane in (self.tracker._acts, self.tracker._looks):
                if lane.out is not None:
                    lane._out.thread.join(5)
            if said[0] == GO:
                assert not reads or self.tracker.permission.held is not None
                self.tracker.trial_begins()
                self.trial = reads

    def trial_ends(self):
        if self.trial is not None:
            self.trial = None
            self.tracker.trial_over()

    def wire(self):
        command = self.draw.choice(["open", "head", "close", "state", "state"])
        how = self.draw.choice(["lost", "late", "mute", "twice", "not known", "busy"])
        self.booth.after = self.draw.choice([0.2, 1.0, 4.9, 40.0])
        self.booth.wire_says[command] = how
        self.steps[-1] = (command, how)

    def silence(self):
        self.booth.wire_says["*"] = "lost"

    def heard_again(self):
        self.booth.wire_says.clear()

    def box_off(self):
        self.booth._box = False

    def box_on(self):
        self.booth.box = True

    def power(self):
        self.booth.power_cut()

    def power_back(self):
        self.booth.box = True
        self.booth.box_back()

    def memory(self):
        self.booth.memory = not self.booth.memory

    def left_behind(self):
        """A session of nobody's, held there with its lamp lit, from while our program was not running:
        nothing else lights one that we did not ask for."""
        self.kill()
        if self.booth.held is None and self.booth.box:
            self.booth.recordings += 1
            self.booth.held = {"session": "X9", "recording": self.booth.recordings,
                               "head": FIXED, "without_eyes": False}
            self.booth._light()

    def forgets(self):
        """Their program loses its session, and the lamp stays as it was until it is told."""
        self.booth.held = None

    def they_lose_the_number(self):
        self.booth.highest = None

    def we_lose_the_number(self):
        self.orders.unlink(missing_ok=True)

    def clock_set_back(self):
        self.behind += 1e6

    def another_process(self):
        """It takes numbers of its own, and tells the tracker to close a session that is not there."""
        self.booth.take("close", {"session": "Z1", "recording": 1, "order": self.other.next()})

    CHOICES = (["they_lose_the_number", "we_lose_the_number", "clock_set_back", "another_process",
                "another_process"] + ["goes_well"] * 5 + ["time"] * 7 + ["new"] * 4 + ["take_up"] * 3 + ["end"] * 2 + ["kill"] * 2
               + ["release"] * 3 + ["fixed"] * 4 + ["free", "without", "check", "restart"]
               + ["trial_starts"] * 3 + ["trial_ends"] * 3 + ["wire"] * 5 + ["silence"]
               + ["heard_again"] * 3 + ["box_off"] + ["box_on"] * 2 + ["power", "power_back", "memory", "forgets"]
               + ["left_behind"] * 2)

    # ---- what must hold ----

    def page(self):
        if self.booth.eye_lamp:
            frame = self.tracker.frame()
            assert frame["eye_lamp"] != "off", self.told("the page says off while the lamp is lit")
            text = " ".join([frame["said"], frame["not_looked_for"], frame["check_why"],
                             *(said for _, _, said in self.tracker._said)])
            for word in ("dark", "is off"):
                assert word not in text, self.told(text)

    def rule(self):
        assert self.booth.unpermitted == [], self.told("lit without a permission on the disk")
        if self.booth.eye_lamp and not self.permitted():
            keeper = self.tracker.keeper
            # In a trial nobody but the keeper looks; between trials the next `state` is due at once.
            assert keeper.busy or self.trial is None and (
                self.at - self.tracker._looked_at <= xgaze.LOOK_EVERY_S + 1e-6
            ), self.told("lit, and nothing is on its way")
        if self.trial and self.tracker.permission.held is None:
            self.trial_ends()  # Its next frame: what `taskd.Session._play` does.

    def calm(self):
        """The wire and the box well again: within seconds nothing is lit that may not be, and the page
        says what is."""
        self.booth.wire_says.clear()
        self.booth.box = True
        trial = self.trial
        for _ in range(16):
            self.at += 0.5
            self.pump()
            self.page()
        assert not self.booth.eye_lamp or self.permitted(), self.told("still lit")
        if trial is None:
            assert self.tracker.frame()["eye_lamp"] == (
                "on" if self.booth.eye_lamp else "off"), self.told("the page does not say it")

    def told(self, why):
        return f"{why}\n{self.steps}\nheld {self.booth.held} asked {self.booth.asked[-8:]}\n" + str(
            self.tracker.visit)


@pytest.mark.parametrize("part", range(8))
def test_random_orders_hold_the_rule(tmp_path, part, monkeypatch):
    monkeypatch.setattr(eyelamp.os, "fsync", lambda handle: None)
    lit = stray = 0
    for seed in range(FROM + part, TO, 8):
        lab = Lab(tmp_path / str(seed), seed)
        try:
            for _ in range(45):
                lab.step()
                lit += lab.booth.eye_lamp
                stray += lab.booth.eye_lamp and not lab.permitted()
            lab.calm()
        except AssertionError as broken:
            raise AssertionError(f"seed {seed}: {broken}") from broken
    print(f"lit after {lit} steps, {stray} of them with no permission")
    assert lit > (TO - FROM) / 8 * 4 and stray > 2, (
        f"the lamp was hardly ever lit ({lit}, {stray}), so nothing was tried")


# ---- the rule's pieces ----


def _row(**more):
    return {"at": 1.0, "by": {"kind": "box", "name": "Kit"}, **more}


def _permit(session="S1"):
    return Permit(session, 1, "Kit", 1.0)


def test_a_permission_is_on_the_disk_before_it_holds_and_its_end_before_anything_goes(tmp_path):
    path, permission = tmp_path / "rows.jsonl", Permission()
    assert permission.give(path, _permit(), _row(), 0) and permission.held == Permission.read(path)
    permission.end(path, _row(why="released"))
    assert permission.held is None and Permission.read(path) is None and permission.ends == 1


def test_a_permission_that_cannot_be_written_or_was_ended_meanwhile_is_none(tmp_path):
    permission = Permission()
    assert not permission.give(tmp_path / "no" / "rows.jsonl", _permit(), _row(), 0)
    assert permission.held is None
    ends = permission.ends
    permission.end(None, _row())  # Pressed on another thread, after the head was asked for.
    assert not permission.give(tmp_path / "rows.jsonl", _permit(), _row(), ends)
    assert permission.held is None and not (tmp_path / "rows.jsonl").exists()


def test_a_program_that_hangs_with_the_numbers_keeps_nothing_from_going_dark(tmp_path):
    import fcntl

    orders = eyelamp.Orders(tmp_path / "order", lambda: 100.0)
    first = orders.next()
    with open(tmp_path / "order") as held:
        fcntl.flock(held, fcntl.LOCK_EX)
        assert orders.next() is None, "what darkens then goes without one"
    assert orders.next() == first + 1


def test_a_session_that_is_over_is_given_none(tmp_path):
    (tmp_path / "DONE").write_text("")
    permission = Permission()
    assert not permission.give(tmp_path / "rows.jsonl", _permit(), _row(), 0)
    permission.end(tmp_path / "rows.jsonl", _row())
    assert permission.write_owed() and not (tmp_path / "rows.jsonl").exists()


def test_an_end_that_cannot_be_written_holds_and_is_written_later(tmp_path):
    path, permission = tmp_path / "gone" / "rows.jsonl", Permission()
    permission.held = _permit()
    permission.end(path, _row(why="released"))
    assert permission.held is None and not permission.write_owed()
    path.parent.mkdir()
    path.write_text(json.dumps(_row(what="eye_lamp", may_be_lit=True, session="S1", opening=1)) + "\n")
    assert permission.write_owed() and Permission.read(path) is None


@pytest.mark.parametrize("last", ["{torn", '{"what": "eye_lamp"}', "[]", "7", '{"what": "eye_lamp", '
                                  '"may_be_lit": "yes", "session": "S1", "opening": 1, "at": 1}'])
def test_a_line_that_cannot_be_read_leaves_no_permission(tmp_path, last):
    path, permission = tmp_path / "rows.jsonl", Permission()
    permission.give(path, _permit(), _row(), 0)
    with path.open("a") as handle:
        handle.write(last + "\n")
    assert Permission.read(path) is None and Permission.read(tmp_path / "none") is None


def _state(**fields):
    return State.read({"session": {"session": "S1", "recording": 1}, "head": "fixed", "eye_lamp_on": True,
                       "behavior_lamps_lit": False, "without_eyes": False, **fields})


@pytest.mark.parametrize(("fields", "ours", "permitted", "act"), [
    ({}, True, True, None),
    ({}, True, False, "head"),
    ({}, False, False, "close"),
    ({"eye_lamp_on": False}, True, False, "head"),
    ({"eye_lamp_on": None}, True, False, "head"),
    ({"eye_lamp_on": False, "head": "free"}, True, False, None),
    ({"eye_lamp_on": True, "head": "free"}, True, False, "head"),
    ({"eye_lamp_on": True, "head": "unknown"}, True, False, "head"),
    ({"eye_lamp_on": False}, False, False, "close"),
    ({"eye_lamp_on": False, "recording": {"closing": True}}, False, False, None),
    ({"eye_lamp_on": True, "recording": {"closing": True}}, False, False, "close"),
    ({"session": None, "head": None}, False, False, "head"),
    ({"session": None, "head": None, "eye_lamp_on": False}, False, False, None),
])
def test_what_is_told_to_go_dark(fields, ours, permitted, act):
    assert eyelamp.uncovered(_state(**fields), ours, permitted) == act


def test_off_only_from_an_answer_asked_after_our_last_message_and_of_our_session():
    last, before = object(), object()
    sent = eyelamp.Lighting(10.0, 11.0)
    word = lambda lit, asked, after, session="S1", lighting=sent: eyelamp.lamp_word(  # noqa: E731
        lit, eyelamp.Seen(_state(), asked, after), last, lighting, session)
    assert word(False, 12.0, last) == "off" and word(True, 12.0, last) == "on"
    assert word(None, 12.0, last) == "not known"
    assert word(False, 12.0, before) == word(True, 12.0, before) == "not known"
    assert word(False, 10.5, last) == "not known", "asked before the message was answered"
    assert word(False, 12.0, last, session="S2") == "not known"
    late = eyelamp.Lighting(10.0)
    assert word(False, 14.9, last, lighting=late) == "not known"
    assert word(False, 15.0, last, lighting=late) == "off"
    assert eyelamp.lamp_word(False, eyelamp.Seen(None, 12.0, last), last, sent, None) == "not known"


def test_the_numbers_rise_over_a_restart_a_clock_set_back_and_a_lost_file(tmp_path):
    path, wall = tmp_path / "sub" / "order", [1000.0]
    orders = eyelamp.Orders(path, lambda: wall[0])
    one, two = orders.next(), orders.next()
    assert (one, two) == (1_000_000_000, 1_000_000_001)
    wall[0] = 1.0
    again = eyelamp.Orders(path, lambda: wall[0])
    assert again.next() == two + 1
    path.unlink()
    assert again.next() == two + 2, "this process still knows its last"
    path.write_text("not a number")
    lost = eyelamp.Orders(path, lambda: wall[0])
    lost.heard(5_000_000_000)  # The tracker's own highest, from `state`.
    lost.heard(3)
    assert lost.next() == 5_000_000_001
    path.write_text(str(eyelamp.MOST))
    assert again.next() is None and path.read_text() == str(eyelamp.MOST)


def test_two_processes_at_once_never_share_a_number(tmp_path):
    code = ("import sys; from pathlib import Path; from wl_xcon.eyelamp import Orders\n"
            "o = Orders(Path(sys.argv[1]), lambda: 1.0)\n"
            "print(*[o.next() for _ in range(200)])")
    runs = [subprocess.Popen([sys.executable, "-c", code, str(tmp_path / "order")], text=True,
                             stdout=subprocess.PIPE) for _ in range(3)]
    got = [[int(n) for n in run.communicate(timeout=60)[0].split()] for run in runs]
    assert all(each == sorted(each) for each in got)
    assert len({n for each in got for n in each}) == 600


def test_a_disk_that_cannot_take_the_number_sends_nothing_that_lights_and_all_that_darkens(tmp_path):
    (tmp_path / "file").write_text("")
    orders = eyelamp.Orders(tmp_path / "file" / "order", lambda: 1.0)
    assert orders.next() is None


@pytest.mark.parametrize(("command", "fields", "lit"), [
    ("open", {"head": FREE}, True), ("head", {"head": FIXED}, True), ("head", {"head": FREE}, False),
    ("head", {"head": "no animal"}, True), ("lamp", {"w_m2": 0}, False), ("lamp", {"w_m2": 0.1}, True),
    ("behavior_lamps", {}, True), ("close", {}, False), ("state", {}, False)])
def test_what_could_light(command, fields, lit):
    assert eyelamp.lights(command, fields) is lit


@pytest.mark.parametrize(("fields", "ours", "act"), [
    ({"session": None, "head": None, "eye_lamp_on": False}, False, "head"),
    ({"head": "unknown", "eye_lamp_on": False}, True, "close"),
    ({"head": "free", "eye_lamp_on": False}, True, None)])
def test_a_tracker_that_lost_its_number_is_given_one(fields, ours, act):
    assert eyelamp.uncovered(_state(highest_order=None, **fields), ours, False) == act
    assert eyelamp.uncovered(_state(highest_order=None), True, True) is None, "a session that goes on"
