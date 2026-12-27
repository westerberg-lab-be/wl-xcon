"""**The rule on the lamp at the animal's eye** (`eyelamp`), held against a stand-in that can really
keep a lamp lit: random orders of presses, answers late or lost, silences, a full disk, power cuts,
sessions left from before and kills of our own program. **What may be lit is said by a model of its own**
(`People`), which knows only what people said and in which order. After every step:

1. nothing that lights has left but on a click that still counted, and once for each;
2. the lamp is lit with nobody's word for seconds at most once wire and box are well, and not at all
   after a release or an End that finds them well;
3. no trial that reads the eyes begins, or goes on, without a word;
4. the page never says that the lamp is off while it is lit.

Then the rule's own pieces, one by one. **More orders**: `EYELAMP_SEEDS=1000:200000 pytest
tests/test_eyelamp.py -k orders`."""

from __future__ import annotations

import json
import math
import os
import random
import subprocess
import sys
import threading
import time

import pytest

from _bounds import bounded  # noqa: F401 -- holds for every test here
from _eyes import killed
from wl_xcon import eyelamp
from wl_xcon.actor import Box
from wl_xcon.eyelamp import FIXED, FREE, Permission, Permit
from wl_xcon.xgaze import GO, REFUSALS, NoAnswer, State, Tracker
from wl_xcon.xgazesim import Simulated

KIT = Box("Kit")
#: Seeds of the suite's own run, and a longer one's by the environment.
FROM, TO = (int(part) for part in os.environ.get("EYELAMP_SEEDS", "0:1600").split(":"))


class People:
    """**What the rule comes to, by itself**: what people said, in which order, and when our program was
    started again. **It asks none of our code and reads none of our files.**

    A word that darkens: a release, "free", an End, going on without eyes. A click on "fixed" counts only
    from a page drawn after the last of those, for the session it was made for, and lets one message
    leave that lights. After a restart of ours no click from before it lets anything leave, nor a trial
    that reads the eyes begin, and the lamp may stay on it for ten minutes."""

    LEFT_S = 600.0

    def __init__(self, clock):
        self.clock, self.now = clock, 0
        self.session = self.page = None
        self.used = self.before = False
        #: `until`: when the ten minutes end, `None` while no start has begun them.
        self.dark_at, self.until = 0, None
        #: An old copy of the last word was put back, so what darkened since is lost.
        self.lost = False

    def dark(self):
        self.now += 1
        self.dark_at, self.lost = self.now, False

    def fixed(self, session, page):
        """Clicked on a page drawn at `page`. One from before the last word is no word."""
        if session is not None and page >= self.dark_at:
            self.now += 1
            self.session, self.page, self.used, self.before = session, page, False, False
            self.until, self.lost = None, False

    def restarted(self, full=False, old_copy=False):
        """With a disk that takes nothing what was said before counts for nothing."""
        if old_copy:
            self.lost, self.until = True, None
        if full:
            self.dark()
        self.before = True
        if self.until is None:
            self.until = self.clock() + self.LEFT_S

    def computer_restarts(self):
        """Before our program starts again on it: ten minutes that had begun are over."""
        if self.until is not None:
            self.until = min(self.until, self.clock())

    @property
    def stands(self):
        return self.page is not None and self.page >= self.dark_at

    def may_leave(self, session):
        """A message that lights, for `session`, now; it uses the click up."""
        may = self.stands and not self.before and not self.used and session == self.session
        self.used = True
        return may

    def may_stay(self, held, slack=0.0):
        """The lamp, lit with `held` the tracker's session."""
        stands = self.lost or self.stands and held in (None, self.session)
        return stands and (self.until is None or self.clock() <= self.until + slack)

    @property
    def eyes(self):
        """A trial that reads them."""
        return self.stands and not self.before


class Booth(Simulated):
    """The stand-in, with a wire that loses and delays: each ask as `wire` says for its command, once.
    `late`: what was sent and lands only after its asker gave up, none older than the contract lets
    it."""

    def __init__(self, clock, people):
        super().__init__()
        self.clock, self.people, self.wire_says, self.late = clock, people, {}, []
        self.behavior_released = True
        self.wrong: list = []
        #: The highest number on anything our program sent since it was started.
        self.last_order = 0

    def _carry(self, command, fields, reply_s, dropped):
        how = self.wire_says.pop(command, "") or self.wire_says.get("*", "")
        if command in ("open", "head") and fields.get("head") == FIXED:
            unlit = fields.get("without_eyes") or command == "head" and (self.held or {}).get("without_eyes")
            if not unlit and not self.people.may_leave(fields["session"]):
                self.wrong.append(("nobody's word lets this leave", command, dict(fields)))
            if fields["order"] <= self.last_order:
                self.wrong.append(("its number is not above every one before it", command, dict(fields)))
        self.last_order = max(self.last_order, fields.get("order") or 0)
        if how == "lost":
            raise NoAnswer("lost")
        if how == "late":
            if self.after <= 5.0 or command != "open" and fields.get("head") != FIXED:
                self.late.append((self.clock() + self.after, command, dict(fields)))
            raise NoAnswer("no answer came")
        if how == "mute":
            super()._carry(command, fields, reply_s, dropped)
            raise NoAnswer("no answer came")
        if how == "twice":
            super()._carry(command, fields, reply_s, dropped)
        if how == "not known" and command in ("head", "close"):
            return {"session_is": "not known"}
        if how == "busy" and command not in ("state",):
            return self._refused("busy")
        return super()._carry(command, fields, reply_s, dropped)

    after = 1.0

    def land(self):
        """What is due of what was late, taken by the tracker as it comes, its answer lost."""
        for one in [one for one in self.late if one[0] <= self.clock()]:
            self.late.remove(one)
            try:
                self.take(one[1], one[2])
            except NoAnswer:
                pass


class Lab:
    """One rig over a whole order: our program, killed and started again, the booth, and people."""

    #: How often the computer started, which names this start of it (`eyelamp.this_boot`).
    boots = 0

    def __init__(self, root, seed):
        self.root, self.draw = root, random.Random(seed)
        root.mkdir(parents=True, exist_ok=True)
        self.at, self.count, self.steps = 1000.0, 0, []
        #: How long the computer has slept, which our clock counts too (`welfare.steady_seconds`).
        self.slept = 0.0
        #: When the computer started last, and what its clock on the wall said as it first did.
        self.booted, self.woke = 0.0, None
        self.people = People(lambda: self.at + self.slept)
        self.booth = Booth(lambda: self.at, self.people)
        self.open_here: str | None = None
        #: Sessions left open by a kill, and those that ended.
        self.waits, self.over = {}, {}
        self.orders, self.behind = root / "order", 0.0
        #: Another process of this computer.
        self.other = eyelamp.Orders(self.orders, lambda: self.at - self.behind)
        self.trial = self.tracker = None
        #: The disk takes nothing; and what presses "released" from another page as a number is stored, or
        #: as a word is written.
        self.full, self.meanwhile = False, ""
        self.copy: bytes | None = None
        #: Pages people have open: when each was drawn, its session, and what it gives back.
        self.pages: list = []
        #: Since when wire and box are well, and since when the lamp is lit with nobody's word.
        self.well_from, self.stray_from = self.at, None
        self.strays = 0
        #: An old copy of the last word was put back, and the lamp was lit, or could come back, ever since.
        self.mixed = False
        self.start()

    # ---- our program ----

    def start(self):
        self.due, self.trial, self.meanwhile, self.booth.last_order = self.at, None, "", 0
        if self.tracker is not None:
            killed(self.tracker)
        self.tracker = Tracker(self.booth, orders=self.orders, wall=lambda: self.at - self.behind,
                               clock=lambda: self.at + self.slept - self.booted, locks=self.root,
                               day=lambda: self.at + self.slept - self.behind,
                               ended_here=self.over.get, waiting=lambda: self.waits, by_hand=True)
        real = self.tracker.orders.next

        def number():
            order = real()
            self.sneaks("number")
            return order

        self.tracker.orders.next = number

    def fsync(self, _handle):
        if self.full:
            raise OSError("no room")
        self.sneaks("word")

    def sneaks(self, when):
        """Another page's release, in the middle of ours."""
        if self.meanwhile == when:
            self.meanwhile = ""
            self.steps.append(("released meanwhile", when))
            self.release()

    def folder(self, session):
        folder = self.root / session / "xcon"
        folder.mkdir(parents=True, exist_ok=True)
        return folder

    def pump(self):
        """What threads do by themselves in no time: the keeper's due steps, the writer's, the lanes'
        answers, and, where no trial runs, the session thread's passes."""
        for _ in range(12):
            self.booth.land()
            keeper = self.tracker.keeper
            if keeper._wake.is_set() or self.at >= self.due:
                wait = keeper.due()
                self.due = math.inf if wait is None else self.at + wait
            self.tracker.beside.due()
            if self.trial is None:
                self.tracker.turn()
                for lane in (self.tracker._acts, self.tracker._looks, self.tracker._checks):
                    if lane.out is not None:
                        lane._out.thread.join(5)

    # ---- what happens ----

    def step(self):
        do = self.draw.choice(self.CHOICES)
        self.steps.append(do)
        said = self.people.dark_at
        well = self.well()
        getattr(self, do)()
        # Before anything reacts: what the page says now.
        self.page()
        self.pump()
        self.page()
        if well and self.well() and self.people.dark_at != said and do in ("release", "end", "free"):
            assert not self.booth.eye_lamp, self.told("lit after a word that darkens, with all well")
        self.rule()
        self.pages = [*self.pages, self.shown()][-6:]

    def shown(self):
        return self.people.now, self.open_here, self.tracker.frame()["changes"]

    def well(self):
        booth = self.booth
        well = not booth.wire_says and booth.box and booth.disk and not booth.late
        if not well:
            self.well_from = None
        elif self.well_from is None:
            self.well_from = self.at
        return well

    def passes(self, seconds):
        self.at += seconds
        self.page()
        self.pump()
        self.page()
        self.rule()

    def time(self):
        gone = self.draw.choice([0.05, 0.3, 1.0, 1.1, 2.5, 6.0, 30.0])
        for _ in range(max(1, round(gone / 0.5))):
            self.passes(min(gone, 0.5))

    def long(self):
        for _ in range(self.draw.choice([40, 70])):
            self.passes(10.0)

    def new(self):
        if self.open_here is None and not self.waits and self.trial is None:
            self.count += 1
            session = f"S{self.count}"
            if self.draw.random() < 0.95:
                self.tracker.start_check(KIT)
                self.pump()
            head, ask = self.draw.choice([FIXED, FIXED, FREE]), self.draw.random() < 0.1
            drawn, _, changes = self.draw.choice([self.shown()] * 6 + self.pages[-1:])
            if head == FIXED and not ask:
                self.people.fixed(session, drawn)
            elif head == FREE:
                self.people.dark()
            if self.draw.random() < 0.15:  # Our own opening takes a while, and somebody else presses.
                self.steps.append("released while it opens")
                self.release()
                self.pump()
            self.open_here = session
            self.tracker.open(session, self.folder(session), "testmonk", head, KIT, confirmed=eyelamp.PageShown(changes),
                              ask="Asked again." if ask else "")

    def take_up(self):
        if self.open_here is None and self.waits and self.trial is None:
            session = next(iter(self.waits))
            self.open_here = session
            self.tracker.resume(session, self.waits.pop(session), "testmonk")

    def end(self):
        if self.open_here is not None or self.waits:
            self.people.dark()
        if self.trial is not None:  # The End's press goes ahead of the trial; the end waits for it.
            self.tracker.ending(self.open_here, KIT)
        elif self.open_here is not None:
            session, self.open_here = self.open_here, None
            self.over[session] = self.folder(session)
            self.tracker.close(session, self.folder(session))
        elif self.waits:  # A stranded one's return recorded: it is over.
            session = next(iter(self.waits))
            self.over[session] = self.waits.pop(session)
            self.tracker.close(session, self.over[session])

    def kill(self, old_copy=False):
        if self.open_here is not None:
            self.waits[self.open_here] = self.folder(self.open_here)
            self.open_here = None
        for lane in (self.tracker._acts, self.tracker._looks, self.tracker._checks):
            if lane.out is not None:
                lane._out.thread.join(5)
        self.people.restarted(self.full, old_copy)
        if old_copy:
            killed(self.tracker)
            self.tracker.permission.path.write_bytes(self.copy)
        self.start()

    def copied(self):
        """Somebody's copy of what our program keeps, put back later (`put_back`)."""
        path = self.tracker.permission.path
        if path.exists():
            self.copy = path.read_bytes()

    def put_back(self):
        if self.copy is not None:
            self.mixed = True
            self.kill(old_copy=True)

    def release(self):
        self.people.dark()
        self.tracker.release(KIT)

    def fixed(self):
        """From a page as it is now, or from one of before."""
        drawn, session, changes = self.draw.choice([self.shown()] * 6 + self.pages)
        if session == self.open_here:
            self.people.fixed(session, drawn)
            self.tracker.say_head(FIXED, KIT, confirmed=eyelamp.PageShown(changes))

    def crosses(self):
        """One page says that the head is fixed as another has just said that it is released."""
        page = self.shown()
        self.release()
        if self.draw.random() < 0.5:
            self.pump()
        if page[1] is not None and page[1] == self.open_here:
            self.people.fixed(page[1], page[0])
            self.tracker.say_head(FIXED, KIT, confirmed=eyelamp.PageShown(page[2]))

    def unheard(self):
        """A release, or an End, that the tracker never hears, and our program killed after it."""
        self.silence()
        self.draw.choice([self.release, self.end])()
        self.pump()
        self.kill()
        self.pump()
        self.heard_again()

    def stays_away(self):
        """Our program is started again and again, and nobody says anything."""
        for _ in range(4):
            self.kill()
            for _ in range(20):
                self.passes(10.0)

    def goes_well(self):
        """Everything answers, and a person says that the head is fixed."""
        self.heard_again()
        self.booth.memory = self.booth.box = self.booth.disk = True
        self.booth.restarting = self.full = False
        self.trial_ends()
        for _ in range(8):
            self.passes(1.0)
        self.new()
        self.pump()
        self.people.fixed(self.open_here, self.people.now)
        self.tracker.say_head(FIXED, KIT, confirmed=eyelamp.PageShown(self.tracker.changes))

    def free(self):
        if self.open_here is not None:
            self.people.dark()
            self.tracker.say_head(FREE, KIT)

    def without(self):
        if self.trial is None and self.tracker.without_eyes(KIT) is None:
            self.people.dark()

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
                assert not reads or self.people.eyes, self.told("a trial reads the eyes on nobody's word")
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
        self.booth.restarting, self.booth.box = False, True

    def power(self):
        self.booth.power_cut()

    def power_back(self):
        self.box_on()
        self.booth.box_back()

    def box_restarts(self):
        self.booth.box_restarts()

    def box_started(self):
        """The first two of ten minutes light again by themselves what a person's word still covers."""
        if self.booth.restarting:
            if self.draw.random() < 0.3:
                self.booth.restarts = 0
            self.booth.box_started()

    def their_disk(self):
        self.booth.disk = not self.booth.disk

    def unplugged(self):
        """A session without eyes that the box never took, and it is plugged in again."""
        self.box_off()
        self.new()
        for _ in range(3):
            self.passes(1.0)
        self.without()
        for _ in range(3):
            self.passes(1.0)
        self.draw.choice([self.release, self.end, self.box_on])()

    def memory(self):
        self.booth.memory = not self.booth.memory

    def disk(self):
        self.full = not self.full

    def meddles(self):
        self.meanwhile = self.draw.choice(["number", "word"])

    def left_behind(self):
        """A session of nobody's, held there with its lamp lit, from while our program was not running:
        nothing else lights one that we did not ask for."""
        self.kill()
        if self.draw.random() < 0.3:
            self.booth.held = None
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
        self.behind += self.draw.choice([1e6, 495.0, 60.0])

    def sleeps(self):
        """The computer, for a night, a while after our program was started again."""
        if self.draw.random() < 0.5:
            self.kill()
            self.passes(1.0)
        self.slept += 8 * 3600.0

    def computer(self):
        """It starts again, once or a few times over, now and then with a clock on its wall that says what
        it said the last time."""
        for _ in range(self.draw.choice([1, 1, 4])):
            Lab.boots += 1
            now = self.at + self.slept
            self.booted = now - self.draw.uniform(5.0, 100.0)
            if self.woke is None or self.draw.random() < 0.3:
                self.woke = now - self.behind
            else:
                self.behind = now - self.woke
            self.people.computer_restarts()
            self.kill()
            for _ in range(self.draw.choice([1, 20])):
                self.passes(10.0)

    def another_process(self):
        """It takes numbers of its own, and tells the tracker to close a session that is not there."""
        number = self.other.next()
        if number is not None:
            self.booth.take("close", {"session": "Z1", "recording": 1, "order": number})

    CHOICES = (["they_lose_the_number", "we_lose_the_number", "clock_set_back", "another_process",
                "another_process"] + ["goes_well"] * 6 + ["time"] * 7 + ["long"] + ["new"] * 4
               + ["take_up"] * 3 + ["end"] * 2 + ["kill"] * 3 + ["copied"] * 2 + ["put_back"]
               + ["release"] * 3 + ["crosses"] * 3 + ["unheard"] * 2 + ["stays_away"] + ["fixed"] * 5
               + ["free", "without", "check", "restart"]
               + ["trial_starts"] * 3 + ["trial_ends"] * 3 + ["wire"] * 5 + ["silence"]
               + ["heard_again"] * 3 + ["box_off"] + ["box_on"] * 2
               + ["power", "power_back", "memory", "forgets", "disk", "meddles", "meddles"]
               + ["left_behind"] * 2 + ["box_restarts"] * 2 + ["box_started"] * 3
               + ["their_disk", "unplugged"] + ["sleeps"] * 2 + ["computer"] * 2)

    # ---- what must hold ----

    def page(self):
        if self.booth.eye_lamp:
            frame = self.tracker.frame()
            assert frame["eye_lamp"] != "off", self.told("the page says off while the lamp is lit")
            text = " ".join([frame["said"], frame["not_looked_for"], frame["check_why"],
                             *frame["faults"], *(said for _, _, said in self.tracker._said
                               if REFUSALS["box_restarting"] not in said)])
            for word in ("dark", "is off"):
                assert word not in text, self.told(text)

    #: How long the lamp may be lit with nobody's word once wire and box are well: `state` is asked once a
    #: second, and what darkens is sent again after one more.
    SOON_S = 3.0

    def rule(self):
        booth, people = self.booth, self.people
        assert booth.wrong == [], self.told(str(booth.wrong))
        well = self.well()
        held = None if booth.held is None else booth.held["session"]
        if not booth.eye_lamp or people.may_stay(held):
            self.stray_from = None
        else:
            self.strays += 1
            self.stray_from = self.at if self.stray_from is None else self.stray_from
            assert not well or self.at - max(self.stray_from, self.well_from) <= self.SOON_S, self.told(
                "lit for too long on nobody's word")
        self.on_the_disk()
        if self.trial and self.tracker.permission.held is None:
            self.trial_ends()  # Its next frame: what `taskd.Session._play` does.
        assert not self.trial or people.eyes, self.told("a trial goes on reading the eyes on nobody's word")

    def on_the_disk(self):
        """What a start that fails would go by, were we killed now: while a lamp we lit is lit, the last
        word on the disk never says that the tracker has confirmed the dark."""
        held = self.booth.held or {}
        lit = self.booth.eye_lamp and held.get("session", "X9") != "X9"
        # Dark for a moment while the head is held as fixed there, it would come back.
        self.mixed = self.mixed and (lit or held.get("head") == FIXED)
        if lit and not self.mixed:
            try:
                word = json.loads(self.tracker.permission.path.read_text())
            except (OSError, ValueError):
                return
            assert word["fixed"] or word["dark"] is not True, self.told("confirmed while it is lit")

    def calm(self):
        """The wire, the box and the disk well again: within seconds nothing is lit that may not be, and
        the page says what is."""
        self.booth.wire_says.clear()
        self.booth.box = self.booth.disk = True
        self.booth.restarting = self.full = False
        trial = self.trial
        for _ in range(24):
            self.passes(0.5)
        if trial is None:
            assert self.tracker.frame()["eye_lamp"] == (
                "on" if self.booth.eye_lamp else "off"), self.told("the page does not say it")

    def told(self, why):
        return f"{why}\n{self.steps}\nheld {self.booth.held} asked {self.booth.asked[-8:]}\n" + str(
            self.tracker.visit) + f"\n{vars(self.people)} at {self.at}"


#: Seconds for each seed: 200 of them took 62 s in all on a loaded computer.
SEED_S = 2.0


@pytest.mark.bound(SEED_S * (TO - FROM) / 8)
@pytest.mark.parametrize("part", range(8))
def test_random_orders_hold_the_rule(tmp_path, part, monkeypatch):
    lit = stray = 0
    monkeypatch.setattr(eyelamp, "this_boot", lambda: f"boot {Lab.boots}")
    for seed in range(FROM + part, TO, 8):
        lab = Lab(tmp_path / str(seed), seed)
        monkeypatch.setattr(eyelamp.os, "fsync", lab.fsync)
        try:
            for _ in range(45):
                lab.step()
                lit += lab.booth.eye_lamp
            lab.calm()
        except AssertionError as broken:
            raise AssertionError(f"seed {seed}: {broken}") from broken
        finally:
            killed(lab.tracker)  # Its lock closed: a long run opens tens of thousands.
        stray += lab.strays
    print(f"lit after {lit} steps, {stray} of them on nobody's word")
    assert lit > (TO - FROM) / 8 * 4 and stray > 2, (
        f"the lamp was hardly ever lit ({lit}, {stray}), so nothing was tried")


# ---- the rule's pieces ----


def _row(**more):
    return {"at": 1.0, "by": {"kind": "box", "name": "Kit"}, **more}


def _permit(session="S1"):
    return Permit(session, 1, "Kit", 1.0)


class Kept:
    """A `Permission` on its own clock, and one more of the same file: our program started again."""

    def __init__(self, tmp_path):
        self.path, self.rows, self.at = tmp_path / "sub" / "word", tmp_path / "rows.jsonl", 1000.0
        self.back, self.limit, self.booted, self.boot = 0.0, None, 0.0, "boot 0"
        self.now = self.again()

    def again(self):
        self.now = Permission(self.path, lambda: self.at - self.back, lambda: self.at - self.booted,
                              unasked_s=self.limit, boot=self.boot)
        return self.now

    def give(self, ends=0, **more):
        return self.now.give(self.rows, _permit(**more), _row(why=None), eyelamp.Click(ends))


@pytest.fixture
def kept(tmp_path):
    return Kept(tmp_path)


def test_a_permission_is_on_the_disk_before_it_holds(kept, monkeypatch):
    real = Permission._put
    monkeypatch.setattr(Permission, "_put", lambda self, word: (
        real(self, word), [] if self.held is None else pytest.fail("held before it was written"))[0])
    assert kept.give() and kept.now.held == _permit()
    assert kept.again().left == _permit() and kept.now.held is None, "and holds for no program after it"


def test_a_word_that_ends_it_holds_at_once_and_waits_for_no_disk(kept, monkeypatch):
    assert kept.give()
    go = threading.Event()
    monkeypatch.setattr(eyelamp, "_write", lambda *a: go.wait(5))
    monkeypatch.setattr(Permission, "_put", lambda *a: go.wait(5))
    writing = threading.Thread(target=lambda: (kept.now.end(kept.rows, _row(why="released")),
                                               kept.now.write_owed()))
    writing.start()
    began = time.monotonic()
    while kept.now.held is not None:
        assert time.monotonic() - began < 1
    kept.now.end(kept.rows, _row(why="ended"))  # And another, while the first is still being written.
    assert time.monotonic() - began < 1 and kept.now.owed and kept.now.ends == 2
    go.set()
    writing.join(5)


def test_a_permission_that_cannot_be_written_or_was_ended_meanwhile_is_none(kept, tmp_path):
    (tmp_path / "file").write_text("")
    kept.rows = tmp_path / "file" / "rows.jsonl"
    assert not kept.give() and kept.now.held is None
    kept.rows = tmp_path / "rows.jsonl"
    ends = kept.now.ends
    kept.now.end(None, _row(why="released"))  # Pressed on another thread, after the head was asked for.
    assert not kept.give(ends) and kept.now.held is None and not kept.rows.exists()


@pytest.mark.parametrize("in_the_middle", ["_write", "_put"])
def test_a_word_that_comes_while_it_is_written_is_the_last(kept, monkeypatch, in_the_middle):
    where = eyelamp if in_the_middle == "_write" else Permission
    real, once = getattr(where, in_the_middle), []

    def ended_meanwhile(*args):
        if not once:
            once.append(kept.now.end(None, _row(why="released")))
        return real(*args)

    monkeypatch.setattr(where, in_the_middle, ended_meanwhile)
    assert not kept.give() and kept.now.held is None
    assert kept.now.write_owed() and kept.again().left is None


def test_nothing_lights_before_every_word_before_it_is_on_the_disk(kept, monkeypatch):
    kept.now.end(None, _row(why="released"))
    monkeypatch.setattr(Permission, "write_owed", lambda self: False)
    assert not kept.give(1) and kept.now.held is None and not kept.rows.exists()


def test_a_program_that_hangs_with_the_numbers_keeps_nothing_from_going_dark(tmp_path):
    import fcntl

    orders = eyelamp.Orders(tmp_path / "order", lambda: 100.0)
    first = orders.next()
    with open(tmp_path / "order") as held:
        fcntl.flock(held, fcntl.LOCK_EX)
        assert orders.next() is None
        began = time.monotonic()
        assert [orders.dark() for _ in range(3)] == [first + 1, first + 2, first + 3]
        assert time.monotonic() - began < eyelamp.LOCK_S / 2, "not waited for"
    assert orders.next() > first + 3


def test_what_darkens_has_a_number_for_as_long_as_it_is_sent(tmp_path):
    orders = eyelamp.Orders(tmp_path / "order", lambda: 100.0)
    assert orders.dark() is None, "none was stored"
    first = orders.next()
    given = [orders.dark() for _ in range(eyelamp.SPARE + 5)]
    assert given[-6:] == [first + eyelamp.SPARE] * 6 and given == sorted(given)


def test_a_session_that_is_over_is_given_none(kept, tmp_path):
    (tmp_path / "DONE").write_text("")
    assert not kept.give()
    assert kept.now.write_owed() and not kept.rows.exists() and kept.again().left is None


def test_an_end_that_cannot_be_written_holds_is_said_and_is_written_later(kept, tmp_path):
    kept.give()
    good, kept.now.path = kept.path, tmp_path / "rows.jsonl" / "word"
    kept.now.end(kept.rows, _row(why="released"))
    assert kept.now.held is None and not kept.now.write_owed() and kept.now.refused
    kept.now.path = good
    assert kept.now.write_owed() and not kept.now.refused and not kept.now.owed
    assert kept.again().left is None and kept.now.why == "released"
    assert [json.loads(line)["may_be_lit"] for line in kept.rows.read_text().splitlines()] == [True, False]


def test_a_word_that_darkens_is_confirmed_on_the_disk_and_never_over_a_newer_one(kept):
    kept.give()
    kept.now.end(kept.rows, _row(why="released"))
    kept.now.write_owed()
    assert kept.now.unproved
    asked = kept.now.asked_at
    kept.now.proved(asked - 0.001)
    assert kept.now.unproved, "by an answer to what was asked before it"
    assert kept.again().unproved, "across a restart too"
    kept.now.proved(asked)
    kept.now.write_owed()
    assert not kept.now.unproved and not kept.again().unproved and kept.now.why == "released"
    kept.give()
    kept.now.end(None, _row(why="released"))
    late = kept.now._ended
    kept.now.write_owed()
    kept.give(kept.now.ends)
    kept.now.proved(kept.at + 1)
    assert not kept.now.owed
    kept.now._owed.append([late[0], None, late[1]])  # One that was on its way as the head was said fixed.
    kept.now.write_owed()
    assert kept.again().left == _permit()


def test_an_older_word_never_replaces_a_newer_one(kept):
    kept.give()
    old = json.loads(kept.path.read_text())
    kept.now.end(None, _row(why="released"))
    assert kept.now.write_owed() and kept.now._put(old)
    assert json.loads(kept.path.read_text())["fixed"] is False


@pytest.mark.parametrize("last", ["{torn", '{"n": 1}', "[]", "7", '{"n": 1, "fixed": "yes", "session": "S1", '
                                  '"opening": 1, "by": "Kit", "at": 1}', '{"n": 1, "fixed": true}'])
def test_a_word_that_cannot_be_read_leaves_nothing(kept, last):
    kept.give()
    kept.path.write_text(last)
    assert kept.again().left is None and not kept.now.covers("S1") and kept.now.lost == eyelamp.UNREAD
    assert kept.give(kept.now.ends) and kept.again().left == _permit(), "and the next is written over it"


def test_ten_minutes_after_a_restart_and_not_ten_more_at_the_next(kept):
    kept.give()
    kept.at += 5000
    assert kept.again().covers("S1") and not kept.now.covers("S2") and not kept.now.overdue()
    kept.at += eyelamp.UNASKED_S - 1
    assert kept.now.covers("S1") and kept.again().covers("S1")
    kept.at += 1
    assert kept.now.overdue() and not kept.now.covers("S1") and kept.again().overdue()
    kept.now.end(None, _row(why="not said again"))
    kept.now.write_owed()
    assert kept.give(1) and kept.again().covers("S1"), "said anew, the time begins anew"


def test_a_clock_set_back_gives_no_more_time(kept):
    kept.give()
    kept.again()
    kept.back = 1e6
    assert kept.again().overdue()


@pytest.mark.parametrize("back, gone", [(0.0, 500), (495.0, 500), (499.0, 500), (-60.0, 560), (501.0, 600)])
def test_the_clock_that_says_longest_counts_across_restarts(kept, back, gone):
    """A clock set back, and then a restart of ours: the one that nobody sets has gone on."""
    kept.give()
    kept.again()
    kept.at += 500
    kept.back = back
    assert kept.again().time_left() == eyelamp.UNASKED_S - gone


def test_after_the_computer_was_started_again_no_time_is_left(kept):
    """Its steady clock began anew, so only a clock that can be set says how long that was."""
    kept.give()
    kept.again()
    kept.at += 10
    kept.booted = kept.at - 5
    assert kept.again().overdue()
    kept.limit = math.inf
    assert kept.again().time_left() == math.inf


def test_a_computer_started_again_with_its_clock_wrong_leaves_no_time(kept):
    """Starts at 40 s and 45 s after two starts of the computer, whose clock says each time what it said at
    the first: 5 s seemed to have gone, however many there were."""
    kept.give()
    kept.booted = kept.at - 40
    assert kept.again().time_left() == eyelamp.UNASKED_S, "nobody had begun to count"
    kept.at += 500
    kept.back, kept.booted, kept.boot = 495.0, kept.at - 45, "boot 1"
    assert kept.again().overdue()


@pytest.mark.parametrize("boot", [None, "boot 1"])
def test_where_the_computer_may_have_started_again_no_time_is_left(kept, boot):
    kept.boot = "boot 0" if boot else None
    kept.give()
    assert kept.again().time_left() == eyelamp.UNASKED_S
    kept.boot = boot
    kept.at += 1
    assert kept.again().overdue()


@pytest.mark.bound(600)
def test_the_count_once_begun_never_gets_longer(tmp_path):
    """Whatever starts again, how often, and whatever the clock that can be set says."""
    lasted = []
    for seed in range(400):
        draw, kept = random.Random(seed), Kept(tmp_path / str(seed))
        kept.path.parent.mkdir(parents=True)
        assert kept.give()
        end = math.inf
        for number in range(30):
            how = draw.choice(["program", "program", "clock", "computer"] if seed % 2 else ["program", "clock"])
            if how == "clock":
                kept.back += draw.choice([-400.0, -5.0, 5.0, 60.0, 1e6])
            elif how == "computer":
                kept.booted, kept.boot = kept.at - draw.uniform(5, 100), f"boot {number + 1}"
                kept.back += draw.choice([0.0, 60.0, 500.0])
            left = kept.again().time_left()
            assert left == 0 or kept.at + left <= end + 1e-3, (seed, number, how)
            end = min(end, kept.at + left)
            kept.at += draw.uniform(0, 60)
        lasted.append(end)
    assert len(set(lasted)) > 200


def test_this_start_of_the_computer_has_a_name():
    assert eyelamp.this_boot() and eyelamp.this_boot() == eyelamp.this_boot()


def test_one_program_for_each_eye_tracker(tmp_path):
    path = tmp_path / "sub" / "lock"
    first = eyelamp.only_one(path, "process 7, started 2026-12-25 10:00")
    with pytest.raises(eyelamp.TrackerTaken, match="process 7, started 2026-12-25 10:00"):
        eyelamp.only_one(path, "process 8")
    eyelamp.only_one(tmp_path / "other", "process 8").close()
    first.close()
    eyelamp.only_one(path, "9").close()
    assert path.read_text() == "9"


def test_the_lock_goes_with_a_program_that_is_killed(tmp_path):
    code = ("import sys, time; from pathlib import Path; from wl_xcon.eyelamp import only_one\n"
            "held = only_one(Path(sys.argv[1]), 'the other'); print('held', flush=True); time.sleep(60)")
    other = subprocess.Popen([sys.executable, "-c", code, str(tmp_path / "lock")], text=True,
                             stdout=subprocess.PIPE)
    try:
        assert other.stdout.readline() == "held\n"
        with pytest.raises(eyelamp.TrackerTaken, match="the other"):
            eyelamp.only_one(tmp_path / "lock", "us")
    finally:
        other.kill()
        other.communicate(timeout=10)
    eyelamp.only_one(tmp_path / "lock", "us").close()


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
    assert one == 1_000_000_000 and two == one + eyelamp.SPARE + 1
    wall[0] = 1.0
    again = eyelamp.Orders(path, lambda: wall[0])
    three = again.next()
    assert three == two + eyelamp.SPARE + 1
    path.unlink()
    assert again.next() == three + eyelamp.SPARE + 1, "this process still knows its last"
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
            "got = []\n"
            "while len(got) < 200:\n"
            "    n = o.next()\n"  # None where the others kept the lock for `LOCK_S`: nothing lights then.
            "    got += [] if n is None else [n]\n"
            "print(*got)")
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


def test_the_time_a_lamp_may_stay_after_a_restart_is_the_owners():
    """Proposed 2026-12-25; it changes here only with the PI's word."""
    assert eyelamp.UNASKED_S == 600.0


@pytest.mark.parametrize("limit", [None, math.inf])
def test_with_no_room_at_the_restart_nothing_is_left_nor_after_it(kept, monkeypatch, limit):
    """Else each restart began the ten minutes anew, and a release that was not written was lost."""
    kept.limit = limit
    assert kept.give()
    monkeypatch.setattr(eyelamp.os, "fsync", lambda _: (_ for _ in ()).throw(OSError("no room")))
    for _ in range(3):
        now = kept.again()
        assert now.left is None and now.lost == eyelamp.UNKEPT and not now.covers("S1")
        assert now.owed and not now.write_owed() and now.refused and not kept.give(now.ends)
    monkeypatch.undo()
    assert now.write_owed() and not now.owed and not now.refused
    assert kept.again().left is None and kept.now.lost == "", "the disk has it now, that none is left"


@pytest.mark.parametrize("mode", [0o000, 0o444])
def test_a_word_of_a_folder_that_may_not_be_written_leaves_nothing(kept, mode):
    assert kept.give()
    kept.path.chmod(mode)
    kept.path.parent.chmod(0o555)
    try:
        assert kept.again().left is None and kept.now.lost == (
            eyelamp.UNREAD if mode == 0 else eyelamp.UNKEPT)
    finally:
        kept.path.parent.chmod(0o755)


def test_a_computer_that_slept_has_no_time_left(kept):
    assert kept.give()
    kept.again()
    kept.at += 8
    assert kept.now.time_left() == eyelamp.UNASKED_S - 8 and kept.now.covers("S1")
    kept.back = -8 * 3600.0  # Which only the wall clock counts.
    assert kept.now.time_left() == 0 and kept.now.overdue() and not kept.now.covers("S1")


def test_a_clock_set_back_while_it_counts_gives_no_more_time(kept):
    assert kept.give()
    kept.again()
    kept.back = 1e6
    kept.at += eyelamp.UNASKED_S
    assert kept.now.time_left() == 0 and kept.now.overdue()


def test_with_no_limit_neither_a_sleep_nor_a_clock_ends_it(kept):
    kept.limit = math.inf
    assert kept.give()
    for back in (0.0, -1e6, 1e6):
        kept.back = back
        assert kept.again().time_left() == math.inf and kept.now.covers("S1") and not kept.now.overdue()


def test_no_word_lights_where_another_program_may_have_the_tracker(kept):
    assert kept.give()
    now = Permission(kept.path, lambda: kept.at, lambda: kept.at, alone=False)
    assert now.left is None and not now.give(kept.rows, _permit(), _row(why=None), eyelamp.Click(now.ends))


def test_the_lock_is_every_accounts(tmp_path, monkeypatch):
    """Another account's file: it may be read alone, and it locks all the same."""
    path = tmp_path / "lock"
    old = os.umask(0o077)
    try:
        eyelamp.only_one(path, "Kit's").close()
    finally:
        os.umask(old)
    assert path.stat().st_mode & 0o777 == 0o666
    path.chmod(0o444)
    first = eyelamp.only_one(path, "Lee's")
    with pytest.raises(eyelamp.TrackerTaken, match="Kit's"):
        eyelamp.only_one(path, "mine")
    first.close()
    path.unlink()
    path.symlink_to(tmp_path / "elsewhere")
    with pytest.raises(OSError):
        eyelamp.only_one(path, "mine")
    assert not (tmp_path / "elsewhere").exists()
