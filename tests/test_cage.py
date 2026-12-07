"""**The simulated cage** (`tests/_cage.py`; the kiosk plan's Task 5) every kiosk test runs on, and
**the kiosk's entry points refusing until it is built**.

What is held here: the cage writes each animal's bounds and approved assignment as its `Animal`
asks, and the fixture task those assignments name passes its load-time checks cage-side; the panel
touches for whichever animal is at the screen, at that animal's accuracy, through a real
`touch.World` on the cage's display-paced clock; a cage is the same for the same seed; an unsure
spell returns to the animal it interrupted; staff assertions, shared drinking and a camera or panel
stopping play as scripted; and `wlx taskd --kiosk` refuses, naming what it waits for, before
anything is loaded. (`wlx demo --kiosk` is built since the plan's Task 13: `tests/test_kiosk_demo.py`.)

Engine test material: every clock is the cage's; nothing sleeps; no timing claim rests on any
number here (CLAUDE.md).
"""

from __future__ import annotations

from pathlib import Path

import pytest

import _cage
from _cage import (
    Animal,
    Cage,
    arrive,
    assertion_ends,
    asserts,
    enrolling,
    leave,
    off,
    several,
    swap,
    unknown,
    unsure,
)
from wl_xcon import assignment, cli, identity, run, service
from wl_xcon.check import check_task
from wl_xcon.cli import _load_allocation, _load_bounds, _load_task
from wl_xcon.photometry import SRGB
from wl_xcon.task import Outcome, P, Touched
from wl_xcon.touch import Simulated as SimulatedPanel, World
from wl_xcon.welfare import OUT_OF_CAGE, Deployment, Welfare

from _rig import DIRECT

#: What `wlx taskd --kiosk` waits for since the kiosk plan's Task 7, which built the kiosk session:
#: its lanes, its camera and its bridge.
WAITS = ("the kiosk's lanes and trials, plan Tasks 8 to 12, its camera (wl-touchtrain's interface "
         "note, identity-sample format (its spec §14)) and its bridge, plan Task 21")


# --- what the cage writes ------------------------------------------------------------------------


def test_the_cage_writes_bounds_and_assignments_as_asked(tmp_path):
    """Each animal gets its folder; `bounds.py` where its `Animal` asks, for that animal, cage-side
    (no out-of-cage ceiling, so `Welfare` takes it at `CAGE_SIDE`); and `kiosk.json` where asked,
    approved, naming the fixture task and acknowledging `ACKNOWLEDGED`. An animal asked for neither
    has its folder alone."""
    cage = Cage(tmp_path, [Animal("ab01"), Animal("cd02", bounds=False),
                           Animal("ef03", assignment=False),
                           Animal("gh04", bounds=False, assignment=False)], [])
    for animal in ("ab01", "cd02", "ef03", "gh04"):
        assert (cage.subjects / animal).is_dir()
    for animal, bounded in (("ab01", True), ("cd02", False), ("ef03", True), ("gh04", False)):
        path = cage.subjects / animal / "bounds.py"
        assert path.is_file() == bounded
        if bounded:
            loaded = _load_bounds(path)
            assert loaded.subject == animal
            assert OUT_OF_CAGE not in loaded.ceilings
            Welfare(bounds=loaded, pump=cage.pump, already_today=None,
                    deployment=Deployment.CAGE_SIDE)
    for animal, assigned in (("ab01", True), ("cd02", True), ("ef03", False), ("gh04", False)):
        loaded = assignment.load(cage.subjects, animal)
        if not assigned:
            assert loaded is None
            continue
        assert loaded.approved and loaded.animal == animal
        assert loaded.task == _cage.TASK and (cage.tasks / loaded.task).is_file()
        assert loaded.acknowledged == _cage.ACKNOWLEDGED
        assert loaded.approved_by == _cage.STAFF
    assert cage.group.enrolled == frozenset({"ab01", "cd02", "ef03", "gh04"})


def test_the_touch_task_passes_its_load_time_checks_cage_side():
    """The fixture the assignments name loads and nothing in its checks refuses a training session
    cage-side; it chooses by touch, between the two windows the cage's panel aims at. **Its trial
    is the PI's of 2026-12-07** (the kiosk plan's Task 13b): a new touch on the dot starts it, a
    held touch through `fix_hold` and, the target and the distractor shown, `target_hold`, a lift
    or a slide off before go a fixation break; the go dims the dot; then a touch answers."""
    path = _cage.FIXTURES / _cage.TASK
    task = _load_task(path)
    findings = check_task(task, _load_allocation(Path("tasks/allocation.py")), geometry=DIRECT,
                          calibration=SRGB, deployment=Deployment.CAGE_SIDE, source=path)
    assert [f.code for f in findings if f.refuses("training")] == []
    assert task.choice.by == "touch"
    assert set(task.choice.objects) == {"target", "distractor"}
    structure = task.structures["touch"]
    edges = {state.name: {(type(edge.guard).__name__, getattr(edge.guard, "window", None)):
                          (edge.to, [type(action).__name__ for action in edge.do])
                          for edge in state.go} for state in structure.states}
    assert structure.start == "await_touch"
    assert edges == {
        "await_touch": {("Touched", "fix"): ("hold_fix", []),
                        ("After", None): (Outcome.NO_FIXATION, [])},
        "hold_fix": {("HoldTouch", "fix"): ("targets", []),
                     ("Untouched", "fix"): (Outcome.FIXATION_BREAK, []),
                     ("After", None): (Outcome.NO_FIXATION, [])},
        "targets": {("HoldTouch", "fix"): ("go", ["Update"]),
                    ("Untouched", "fix"): (Outcome.FIXATION_BREAK, []),
                    ("After", None): (Outcome.NO_FIXATION, [])},
        "go": {("Touched", "target"): (Outcome.CORRECT, ["Reward"]),
               ("Touched", "distractor"): (Outcome.WRONG_TARGET, []),
               ("After", None): (Outcome.NO_RESPONSE, [])}}
    assert [state.go[0].guard.seconds for state in structure.states[1:3]] == [
        P("fix_hold"), P("target_hold")]
    starts = {param.name: param.start for param in structure.params}
    assert {name: starts[name] for name in ("fix_size", "fix_window", "fix_hold", "target_hold",
                                            "go_luminance", "response_deadline")} == {
        "fix_size": 3.0, "fix_window": 2.5, "fix_hold": 0.3, "target_hold": 0.3,
        "go_luminance": 0.0, "response_deadline": 3.0}


def test_a_cage_refuses_an_animal_it_does_not_hold(tmp_path):
    """A step, a drink or an assertion naming an animal not in the cage is a misspelling, refused
    rather than played as a stranger; so is an assertion while not enrolling."""
    animals = [Animal("ab01")]
    for case, (script, drinks, staff, said) in enumerate((
            ([arrive(0, "zz99")], {}, (), "the script names 'zz99'"),
            ([arrive(0, "ab01")], {1: "zz99"}, (), "dose 1 is drunk by 'zz99'"),
            ([], {}, (enrolling(0), asserts(1, "zz99")), "asserts 'zz99'"),
            ([], {}, (asserts(1, "ab01"),), "while not enrolling"))):
        root = tmp_path / str(case)
        with pytest.raises(ValueError, match=said):
            Cage(root, animals, script, drinks, staff=staff)
        assert not root.exists(), "a refused cage writes nothing"


# --- the panel -----------------------------------------------------------------------------------


def _contacts(cage: Cage, seconds: float) -> list[tuple[float, str]]:
    """Every contact a `touch.World` on the cage's panel decided, as `(time, window)`, frame by
    frame through the cage's display for `seconds`: the path a kiosk's trial takes."""
    decided: list[str] = []
    world = World(cage.panel, cage.contains, run.Quiet(), strobe=lambda: decided.append("x"))
    world.began("choose", 1)
    contacts = []
    frame = 1
    while cage.clock() < seconds:
        cage.display.wait()
        world.display({}, frame)
        for window in ("target", "distractor"):
            before = len(decided)
            if world.happened(Touched(window), "choose", frame) and len(decided) > before:
                contacts.append((cage.clock(), window))
        frame += 1
    return contacts


def test_the_panel_touches_for_the_confirmed_animal_at_its_accuracy(tmp_path):
    """**The panel touches for whoever is at the screen, at its accuracy**, read the way a kiosk's
    trial reads it: a `touch.World` on the panel and the cage's windows, the clock moved by the
    cage's display a refresh at a time. ab01 (0.9) is there 0-200 s, cd02 (0.25) 300-500 s, an
    unsure spell in it; between, an unknown face, several faces and nobody touch nothing, nor does
    anyone after 500 s. Each animal's share of contacts on the target is its accuracy (to 4
    standard errors at about 100 answers each: since the kiosk plan's Task 13b each press holds the
    dot through the fixture's two holds before it answers), and every contact is a press the cage
    drew."""
    cage = Cage(tmp_path, [Animal("ab01", accuracy=0.9), Animal("cd02", accuracy=0.25)],
                [arrive(0.0, "ab01"), unknown(200.0), several(230.0), leave(260.0),
                 arrive(300.0, "cd02"), unsure(400.0, 5.0), leave(500.0)], seed=3)
    assert isinstance(cage.panel, SimulatedPanel)
    contacts = _contacts(cage, 520.0)

    def share(start, end):
        windows = [window for at, window in contacts if start <= at < end]
        return len(windows), windows.count("target") / max(len(windows), 1)

    count_a, share_a = share(0.0, 200.0)
    count_b, share_b = share(300.0, 500.0)
    assert count_a > 80 and count_b > 80
    assert abs(share_a - 0.9) < 4 * (0.9 * 0.1 / count_a) ** 0.5
    assert abs(share_b - 0.25) < 4 * (0.25 * 0.75 / count_b) ** 0.5
    assert share(200.0, 300.0)[0] == 0 and share(500.0, 520.0)[0] == 0
    assert share(400.0, 405.0)[0] > 0, "an unsure spell is still the animal at the screen"
    assert len(contacts) == len(cage.presses)
    assert [press.animal for press in cage.presses] == (
        ["ab01"] * count_a + ["cd02"] * count_b)
    assert all(cage.contains("target" if press.hit else "distractor", press.down.x_px,
                             press.down.y_px) for press in cage.presses)
    first = cage.presses[0].start
    assert 0.5 * 0.6 <= first.at <= 1.5 * 0.6, "the first touch comes a reaction time after arrival"
    assert cage.contains("fix", first.x_px, first.y_px), "on the center dot"
    assert all(press.lift.at - press.start.at == pytest.approx(cage.held_s)
               and press.start.at < press.lift.at < press.down.at < press.up.at
               for press in cage.presses), "each holds the dot, lifts, then answers"


def test_the_display_paces_the_cage_clock(tmp_path):
    """Each refresh moves the clock one frame period on, a late one two, an idle one one; a test
    moves it by hand besides."""
    cage = Cage(tmp_path, [Animal("ab01")], [])
    for _ in range(240):
        cage.display.wait()
    assert cage.clock() == pytest.approx(240 * cage.frame_period)
    cage.display.idle()
    assert cage.clock() == pytest.approx(241 * cage.frame_period)
    cage.display.late_at(243)
    cage.display.wait()
    cage.display.wait()
    assert cage.clock() == pytest.approx(244 * cage.frame_period)
    cage.clock.advance(10.0)
    assert cage.clock() == pytest.approx(10.0 + 244 * cage.frame_period)
    assert cage.clock.wall() == pytest.approx(_cage.WALL + cage.clock())


# --- the script ----------------------------------------------------------------------------------


def _played(cage: Cage, times) -> list:
    readings = []
    for at in times:
        cage.clock.advance(at - cage.clock())
        reading = cage.identity.latest()
        readings.append((reading.seen, reading.animal, reading.confidence))
    return readings


def test_a_script_is_deterministic_by_seed(tmp_path):
    """Two cages with the same seed and script draw the same touches and play the same readings,
    whatever order the script's steps are given in; another seed draws other touches."""
    animals = [Animal("ab01", accuracy=0.7), Animal("cd02", accuracy=0.4, rt_s=0.3)]
    script = [arrive(0.0, "ab01"), swap(30.0, "cd02"), unsure(40.0, 2.0), leave(60.0)]

    def made(name, seed, steps):
        cage = Cage(tmp_path / name, animals, steps, seed=seed, until=80.0)
        drawn = [(p.animal, p.hit, p.down.at, p.up.at) for p in cage.presses]
        return drawn, _played(cage, [0.0, 10.0, 35.0, 41.0, 43.0, 70.0])

    first = made("a", 7, script)
    assert first[0], "touches are drawn"
    assert made("b", 7, script) == first
    assert made("c", 7, list(reversed(script))) == first
    other = made("d", 8, script)
    assert other[0] != first[0] and other[1] == first[1]


def test_an_unsure_spell_returns_to_the_animal_it_interrupted(tmp_path):
    """An unsure spell is the animal at the screen below the threshold, then confirmed again; a
    step inside it ends it there; one with nobody before it is refused."""
    cage = Cage(tmp_path, [Animal("ab01"), Animal("cd02")],
                [arrive(0.0, "ab01"), unsure(10.0, 5.0), arrive(30.0, "cd02"), unsure(40.0, 5.0),
                 swap(42.0, "ab01")])
    assert _played(cage, [5.0, 11.0, 16.0, 41.0, 43.0, 50.0]) == [
        ("confirmed", "ab01", 1.0), ("confirmed", "ab01", _cage.UNSURE_CONFIDENCE),
        ("confirmed", "ab01", 1.0), ("confirmed", "cd02", _cage.UNSURE_CONFIDENCE),
        ("confirmed", "ab01", 1.0), ("confirmed", "ab01", 1.0)]
    assert identity.confirmed(identity.Reading("confirmed", "ab01", _cage.UNSURE_CONFIDENCE, 0.0,
                                               "camera", None), _cage.THRESHOLD) is None
    for script in ([unsure(1.0, 1.0)], [arrive(0.0, "ab01"), leave(0.5), unsure(1.0, 1.0)]):
        with pytest.raises(ValueError, match="nobody is confirmed before it"):
            Cage(tmp_path / "x", [Animal("ab01")], script)


def test_staff_assertions_play_on_the_cage_clock(tmp_path):
    """While a scripted assertion holds, `asserted` reads the asserted animal, staff-asserted by
    the staff member, the camera still read beneath it, a dose credited to it; the panel touches
    for it; after its end the camera's answer is back."""
    cage = Cage(tmp_path, [Animal("ab01"), Animal("cd02")], [arrive(0.0, "ab01")],
                staff=[enrolling(5.0), asserts(6.0, "cd02"), assertion_ends(9.0)], until=12.0)
    cage.clock.advance(7.0)
    reading = cage.asserted.latest()
    assert (reading.seen, reading.animal, reading.source, reading.by) == (
        "confirmed", "cd02", "staff_asserted", _cage.STAFF)
    assert cage.asserted.camera().animal == "ab01"
    assert cage.asserted.drank(1) == identity.Drank(1, "cd02", "staff_asserted", _cage.STAFF)
    cage.clock.advance(3.0)
    assert cage.asserted.latest().animal == "ab01"
    assert cage.asserted.latest().source == "camera"
    assert [change.what for change in cage.asserted.log] == [
        "enrolling", "asserted", "assertion_ended"]
    by_time = {press.animal for press in cage.presses if 6.0 <= press.down.at < 9.0}
    assert by_time == {"cd02"}
    assert {press.animal for press in cage.presses if press.down.at < 6.0} <= {"ab01"}


def test_shared_drinking_answers_who_drank_each_dose(tmp_path):
    """`drinks` says who was seen drinking each dose: an animal, possibly not its earner; `None`,
    nobody; a dose not in it is unanswered."""
    cage = Cage(tmp_path, [Animal("ab01"), Animal("cd02", bounds=False)], [arrive(0.0, "ab01")],
                {1: "ab01", 2: "cd02", 3: None})
    assert cage.identity.drank(1).animal == "ab01"
    assert cage.identity.drank(2).animal == "cd02"
    assert cage.identity.drank(3) == identity.Drank(3, None, "camera", None)
    assert cage.identity.drank(4) is None


def test_the_camera_and_the_panel_stop_and_start_as_scripted(tmp_path):
    """A stopped camera is not alive and holds the reading it stopped on; back, it is caught up to
    the script. A stopped panel is not alive and holds no finger."""
    cage = Cage(tmp_path, [Animal("ab01", rt_s=0.2), Animal("cd02")],
                [arrive(0.0, "ab01"), swap(12.0, "cd02")],
                camera_off=[off(10.0, 5.0)], panel_off=[off(20.0, 5.0)], until=30.0)
    seen = []
    for at in (5.0, 11.0, 13.0, 16.0):
        cage.clock.advance(at - cage.clock())
        seen.append((cage.identity.alive(), cage.identity.latest().animal))
    assert seen == [(True, "ab01"), (False, "ab01"), (False, "ab01"), (True, "cd02")]
    down_in_the_gap = next(p for p in cage.presses if 20.0 < p.down.at and p.up.at < 25.0)
    cage.clock.advance(down_in_the_gap.down.at - cage.clock())
    assert not cage.panel.alive() and cage.panel.latest() is None
    later = next(p for p in cage.presses if p.down.at > 25.0)
    cage.clock.advance(later.down.at - cage.clock())
    assert cage.panel.alive() and cage.panel.latest() is later.down


# --- the entry points ----------------------------------------------------------------------------


def test_wlx_taskd_kiosk_refuses_naming_what_it_waits_for(tmp_path):
    """`wlx taskd --kiosk` exists and refuses, naming the plan's task it waits for, before its rig
    is loaded (the rig given here fails if it is), its link bound or a folder made."""
    rig = tmp_path / "rig.py"
    rig.write_text("raise AssertionError('the rig was loaded')\n", encoding="utf-8")
    subjects, root = tmp_path / "subjects", tmp_path / "root"
    subjects.mkdir()
    root.mkdir()
    with pytest.raises(SystemExit) as refused:
        cli.main(["taskd", "--kiosk", "--rig", str(rig), "--subjects", str(subjects),
                  "--root", str(root), "--tasks", "tests/fixtures",
                  "--allocation", "tasks/allocation.py",
                  "--link", "tcp://127.0.0.1:1,tcp://127.0.0.1:2"])
    said = str(refused.value)
    assert said.startswith("refused: wlx taskd --kiosk is not built yet")
    assert WAITS in said and service.KIOSK_WAITS_FOR == WAITS
    assert list(subjects.iterdir()) == [] and list(root.iterdir()) == []
