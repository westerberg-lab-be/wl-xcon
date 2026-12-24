"""A real `taskd.Session` on the simulators, for the tests of the code that works around
one -- `marks`, `preflight`, `stranded` -- without running a trial. Never collected: its
name does not start with `test_`."""

from __future__ import annotations

import re
import time
from datetime import date, datetime
from pathlib import Path

from _rig import DIRECT
from wl_xcon import warnlist
from wl_xcon.bounds import Bounds, Ceiling, Floor
from wl_xcon.dio import Simulated as Card
from wl_xcon.photometry import SRGB
from wl_xcon.taskd import Session, SessionSpec
from wl_xcon.welfare import Deployment, Simulated as Pump


def undeclaring(text: str, *keys: str) -> str:
    """`text` with each of `keys` taken out of its `TASK = Task(...)` call, where the call gives it
    on a line of its own (`    <key>=<value>,`): a fixture made to declare nothing."""
    if not keys:
        return text
    start = text.index("TASK = Task(")
    end = text.index("\n)", start)
    given = "|".join(re.escape(key) for key in keys)
    call = re.sub(rf"\n    (?:{given})=[^\n]*,(?=\n)", "", text[start:end])
    return text[:start] + call + text[end:]


def fixture_text(stem: str) -> str:
    """wl-xcon's reference task `tasks/<stem>.py` as text, **its declared `name` taken out**: each
    fixture declares its file's stem (the paradigms plan, Task 10), and a variant written as another
    file beside a copy of it is another task, which may not declare the same name (the rig refuses
    a duplicate). Undeclared, a variant is recorded by its own file's stem, as every task was
    before the fixtures were named."""
    return undeclaring(Path(f"tasks/{stem}.py").read_text(), "name")

#: The wall these sessions read: this host's clock when the module loaded, so a time
#: typed from it (`typed`) names the same instant on this host's calendar.
WALL = time.time()

#: What an open accepts in these tests unless one says otherwise: every warning `wlx taskd`
#: lists at an open on the stand-in rig, which names no calibration -- the default's, and a
#: chaired session's free head -- each as its code and its sentence (the engine B plan, call
#: 25). Accepting the chaired one for a head-fixed session is harmless: only what is offered
#: is asked for.
OPEN_ACCEPTED = tuple(
    entry.key
    for entry in warnlist.of_calibration(SRGB, date(2027, 1, 14))
    + warnlist.of_deployment(Deployment.RIG_CHAIRED)
)


def bounds(subject: str = "A", out_of_cage: float = 28_800.0) -> Bounds:
    """A bounded config: a reward entry, the out-of-cage ceiling, the daily floor."""
    return Bounds(
        subject=subject,
        ceilings={
            "reward_correct": Ceiling(value=0.15, maximum=0.40, unit="mL"),
            "out_of_cage": Ceiling(value=out_of_cage, maximum=100_000.0, unit="s"),
        },
        minima={"daily_fluid": Floor(value=250.0, unit="mL")},
    )


def session(
    tmp_path, *, deployment: Deployment = Deployment.RIG_CHAIRED, out_of_cage: float = 28_800.0
) -> Session:
    """Built and not opened: nothing is on disk until a mark or `open()` writes it.
    Rig-chaired by default, so no head-fixation stands between a test and a return."""
    made = Session(
        SessionSpec(
            task="tasks/fixation_detection.py",
            allocation="tasks/allocation.py",
            root=tmp_path,
            session_id="2027-01-14_01",
            subject="A",
            trials=3,
            frame_period=1 / 240,
            seed=1,
            values={},
            bounds=bounds(out_of_cage=out_of_cage),
            already_delivered_today=0.0,
            deployment=deployment,
            geometry=DIRECT,
            session_kind="training",
            calibration=SRGB,
        ),
        card=Card(),
        pump=Pump(),
    )
    made.wall_clock = lambda: WALL
    return made


def typed(seconds_before: float) -> str:
    """A time as a person types it, with its date and zone: `seconds_before` `WALL`
    (negative is after it)."""
    return datetime.fromtimestamp(WALL - seconds_before).astimezone().isoformat(
        timespec="seconds"
    )


def whole_point_task(folder: Path) -> Path:
    """A task whose target window is placed by a whole-point setting, written into `folder` as
    `whole_point.py`: the reference task with its target window at a whole-point parameter (a legal
    form, its points 4° from the center, inside the 5° its windows reach at their starting 2° and 3°
    -- the layout at the values, since the reference task declares no window range) and a fixation break its target could overlap. Until XC-156 was fixed `check()` raised
    `TypeError` on it (the overlap test unpacked the window's place as a pair); now it loads, is
    checked to the end, and warns that the two windows can overlap."""
    text = fixture_text("fixation_detection")
    for old, new in (
        ('            "target",\n            at=(P("target_x"), P("target_y")),',
         '            "target",\n            at=P("target_point"),'),
        ('        Param("target_x", unit="deg", start=10.0),',
         '        Param("target_x", unit="deg", start=10.0),\n'
         '        Param("target_point", unit="deg", choices=((4.0, 0.0), (-4.0, 0.0))),'),
        ('                On(SaccadeTo("target"), "verify", do=[Mark(4098)]),',
         '                On(SaccadeTo("target"), "verify", do=[Mark(4098)]),\n'
         '                On(Exited("fix"), Outcome.FIXATION_BREAK),'),
        ('    needs_fixed_head=True,\n)',
         '    needs_fixed_head=True,\n'
         '    meanings={"target_point": Meaning(NOT_DIFFICULTY, STIMULUS, note="where the target is")},\n)'),
        ('from wl_xcon.task import (\n', 'from wl_xcon.task import (\n    Meaning, NOT_DIFFICULTY, STIMULUS,\n'),
    ):
        assert text.count(old) == 1, old
        text = text.replace(old, new)
    path = Path(folder) / "whole_point.py"
    path.write_text(text)
    return path


def grouped_task(folder: Path) -> Path:
    """**A task with a group and a percent setting** (the console interface rework's Task 7),
    written into `folder` as `grouped.py`: the reference detection task with its two holds in one
    group, `Holds`, read as a sentence, and a fraction `hit_bar` its box shows as a percent, with a
    plain name. Engine test material, run only in the simulator: the pop-out search's own groups
    and percents are declared with the PI in wl-xtasks."""
    text = fixture_text("fixation_detection")
    old = '        Param("fix_hold", unit="s", low=0.0, high=10.0, start=0.3, why=HOLD_WHY_10),'
    assert text.count(old) == 1, old
    text = text.replace(old, old + (
        '\n        Param("hit_bar", unit="fraction", low=0.0, high=1.0, start=0.8, percent=True,'
        ' label="Bar to pass"),'))
    text += ("\n\nimport dataclasses as _dataclasses\nfrom wl_xcon.task import Group\n"
             "TASK = _dataclasses.replace(TASK, groups=(Group(\"Holds\", (\"fix_hold\", "
             "\"target_hold\"), \"Hold {fix_hold} on the cross, then {target_hold} on the "
             "target\"),))\n")
    path = Path(folder) / "grouped.py"
    path.write_text(text)
    return path


def malformed_task(folder: Path) -> Path:
    """A task whose declaration `values` could not compare against, written into `folder`
    as `malformed.py`: the reference task with `fix_hold`'s lower bound typed as text.
    `Param` does not check its fields and `check()` never compares a bound, so it loads
    and passes its checks -- and a starting value held against that bound raised
    `TypeError` out of the pre-flight (the b3a-1 final review, Important 1)."""
    text = fixture_text("fixation_detection")
    old = 'Param("fix_hold", unit="s", low=0.0, high=10.0, start=0.3, why=HOLD_WHY_10),'
    assert text.count(old) == 1, old
    path = Path(folder) / "malformed.py"
    path.write_text(text.replace(old, 'Param("fix_hold", unit="s", low="0.0", high=10.0, start=0.3, why=HOLD_WHY_10),'))
    return path


def head_free_task(folder: Path) -> Path:
    """The reference detection task without its need for a fixed head, written into `folder` as
    `head_free.py`. Every reference task needs the head fixed since 2026-10-11 (the PI: "kiosk will
    be head free, in the rig will be head fixed. we do not have head tracking in the rig"; the
    engine C1 plan's Appendix B, item 31), and warns in a chaired or cage-side session
    (`head-not-fixed`, a warning since the PI's ruling of 2026-10-11); a test whose subject is one
    of those deployments, or a run of a session that keeps no head fixed between its runs, runs
    this copy instead, meeting no such warning; it differs from the reference task in that alone."""
    text = fixture_text("fixation_detection")
    old = "    needs_fixed_head=True,\n"
    assert text.count(old) == 1, old
    path = Path(folder) / "head_free.py"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text.replace(old, ""))
    return path


def polar_task(folder: Path, *, name: str = "polar") -> Path:
    """The reference detection task with its target placed by one setting, `target_pos`, whose
    choices are polar positions -- 8° out to the right and 8° out at 45° (`task.Polar`; the PI,
    2026-10-19, "Polar first, x-y allowed") -- written into `folder` as `NAME.py`. Engine test
    material, run only in the simulator: no reference task has such a setting."""
    text = fixture_text("fixation_detection")
    for old, new in (
        ('"target", at=(P("target_x"), P("target_y")), looks=P("target_appearance")',
         '"target", at=P("target_pos"), looks=P("target_appearance")'),
        ('            at=(P("target_x"), P("target_y")),\n            radius=P("target_window"),',
         '            at=P("target_pos"),\n            radius=P("target_window"),'),
        ('        Param("target_x", unit="deg", start=10.0),',
         '        Param("target_pos", unit="deg", choices=(Polar(8.0, 0.0), Polar(8.0, 45.0))),\n'
         '        Param("target_x", unit="deg", start=10.0),'),
        ("from wl_xcon.task import (", "from wl_xcon.task import (\n    Polar,"),
    ):
        assert text.count(old) == 1, old
        text = text.replace(old, new)
    text += (
        "\n\nimport dataclasses as _polar_dataclasses\n"
        "from wl_xcon.task import NOT_DIFFICULTY, STIMULUS, Meaning\n"
        "TASK = _polar_dataclasses.replace(TASK, meanings={\n"
        "    **TASK.meanings,\n"
        "    'target_pos': Meaning(NOT_DIFFICULTY, STIMULUS, note='the target position'),\n"
        "})\n"
    )
    path = Path(folder) / f"{name}.py"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def planned_task(folder: Path, plans: str = "{}", *, name: str = "planned",
                 structures: str = "TASK.structures") -> Path:
    """The reference detection task with plans (engine build C2b), written into `folder` as
    `NAME.py`: `plans` is Python source for its plans dict, and `structures` for its structures
    dict, each free to name `detection`, its one trial structure, and every word of the plan
    vocabulary. Engine test material, run only in the simulator: no reference task declares a
    plan, since real plans are set with the PI in wl-xtasks."""
    text = fixture_text("fixation_detection") + (
        "\n\nimport dataclasses as _dataclasses\n"
        "from wl_xcon.task import (\n"
        "    NO_LIMIT, SPENT, Balanced, Block, ByCriterion, Condition, Constrained, Cyclic,\n"
        "    Fixed, Plan, Random, WithReplacement,\n"
        ")\n"
        f"TASK = _dataclasses.replace(TASK, structures={structures}, plans={plans})\n"
    )
    path = Path(folder) / f"{name}.py"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def varied_task(folder: Path, *, draws: str = "{}", plans: str = "{}", name: str = "varied",
                structures: str = "TASK.structures") -> Path:
    """The reference detection task with draws and plans (engine build C3), written into `folder`
    as `NAME.py`: `draws` is Python source for its draws dict, `plans` for its plans dict and
    `structures` for its structures dict, each free to name `detection`, its one trial structure,
    every word of the plan vocabulary, the five distributions, `SAME`, `FRESH`, `BY_CONDITIONS`,
    `Factorial`, `SequenceBalanced` and `Priming`, and `Polar`, `Disc`, `Square`, `Gray` and `P`
    for a value. Engine test material, run only in the simulator: no reference task draws, makes
    conditions from factors or plays a designed order, since real ones are set with the PI in
    wl-xtasks."""
    text = fixture_text("fixation_detection") + (
        "\n\nimport dataclasses as _dataclasses\n"
        "from wl_xcon.task import (\n"
        "    BY_CONDITIONS, FRESH, NO_LIMIT, SAME, SPENT, Balanced, Block, ByCriterion,\n"
        "    Condition, Constrained, Cyclic, Factorial, Fixed, Listed, NonAging, Plan, Polar,\n"
        "    Priming, Random, SequenceBalanced, TruncatedNormal, Uniform, Weighted,\n"
        "    WithReplacement,\n"
        ")\n"
        "TASK = _dataclasses.replace(\n"
        f"    TASK, structures={structures}, plans={plans}, draws={draws})\n"
    )
    path = Path(folder) / f"{name}.py"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def stimuli_task(folder: Path, *, name: str = "stimuli") -> Path:
    """The reference detection task showing three more stimuli beside its fixation point in
    `await_fix` -- `corner` at (20°, 20°), `oblique` at `Polar(10, 135)` and `ring`, an array of
    four 3° about (-8°, -6°) at phase 30°, its target larger than its distractors (one that looks
    like them is refused at load since engine build C3, XC-343) -- and moving `corner` to
    `Polar(12, -60)` as its target appears, written into `folder` as `NAME.py` (XC-399: where each
    shown stimulus was, on its trial's row). Engine test material, run only in the simulator;
    (20°, 20°) is past direct view's 19.1° up at 57 cm, so the tests that run it view the panel
    from nearer."""
    text = fixture_text("fixation_detection")
    shade = "color=Gray(P(\"fix_luminance\"))"
    for old, new in (
        ("from wl_xcon.task import (", "from wl_xcon.task import (\n    Array,\n    Polar,\n    Update,"),
        ("\ndetection = Trial(\n", (
            f'\nCORNER = Stimulus("corner", at=(20.0, 20.0), looks=Disc(size=0.3, {shade}))\n'
            f'OBLIQUE = Stimulus("oblique", at=Polar(10.0, 135.0), looks=Disc(size=0.3, {shade}))\n'
            f'RING = Stimulus("ring", at=(-8.0, -6.0), looks=Array(\n'
            f'    n=4, radius=3.0, phase=30.0, looks=Disc(size=0.5, {shade}),\n'
            f'    among=Disc(size=0.4, {shade})))\n'
            "\ndetection = Trial(\n")),
        ("            enter=[Show(FIX), Mark(4096)],",
         "            enter=[Show(FIX), Show(CORNER), Show(OBLIQUE), Show(RING), Mark(4096)],"),
        ("            enter=[Show(TARGET), Mark(4097)],",
         '            enter=[Show(TARGET), Update("corner", at=Polar(12.0, -60.0)), Mark(4097)],'),
    ):
        assert text.count(old) == 1, old
        text = text.replace(old, new)
    path = Path(folder) / f"{name}.py"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def cue_task(folder: Path, *, name: str = "cue") -> Path:
    """The reference detection task showing a cue beside its fixation point in `await_fix`, placed
    by a setting, `cue_pos`, whose choices are two polar positions and which declares no start, so
    a run that gives none would leave it without a value, and is refused before it starts (XC-415;
    the PI, 2026-10-30, "Refuse to start"); no window is on the cue (the review of XC-399, I1, its
    probe). Engine test material, run only in the simulator."""
    text = fixture_text("fixation_detection")
    for old, new in (
        ("from wl_xcon.task import (", "from wl_xcon.task import (\n    Polar,"),
        ("\ndetection = Trial(\n",
         '\nCUE = Stimulus("cue", at=P("cue_pos"), looks=Disc(size=0.5, color=Gray(P("fix_luminance"))))\n'
         "\ndetection = Trial(\n"),
        ("            enter=[Show(FIX), Mark(4096)],",
         "            enter=[Show(FIX), Show(CUE), Mark(4096)],"),
        ('        Param("target_x", unit="deg", start=10.0),',
         '        Param("cue_pos", unit="deg", choices=(Polar(8.0, 0.0), Polar(8.0, 180.0))),\n'
         '        Param("target_x", unit="deg", start=10.0),'),
    ):
        assert text.count(old) == 1, old
        text = text.replace(old, new)
    text += (
        "\n\nimport dataclasses as _cue_dataclasses\n"
        "from wl_xcon.task import NOT_DIFFICULTY, STIMULUS, Meaning\n"
        "TASK = _cue_dataclasses.replace(TASK, meanings={\n"
        "    **TASK.meanings, 'cue_pos': Meaning(NOT_DIFFICULTY, STIMULUS, note='a cue')})\n"
    )
    path = Path(folder) / f"{name}.py"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def cued_task(folder: Path, *, name: str = "cued") -> Path:
    """The reference detection task with a second trial structure, `cued`, which adds a cue in
    `await_fix` placed by `cue_pos`, a setting whose choices are two polar positions and which no
    starting value can give (a whole position never is one); the default stays `detection`, so a
    plain run never plays `cued`. Its plans: `cueing`, whose condition playing `cued` sets
    `cue_pos`, and `unset`, whose does not. Written into `folder` as `NAME.py` (the review of
    XC-415's fix, I1, its input). Engine test material, run only in the simulator."""
    text = fixture_text("fixation_detection") + '''
import dataclasses as _d
from wl_xcon.task import Polar, Show, Stimulus, Disc, Param, Block, Condition, Plan, Meaning, NOT_DIFFICULTY, STIMULUS
from wl_xcon.photometry import Gray
_CUE = Stimulus("cue", at=P("cue_pos"), looks=Disc(size=0.5, color=Gray(40.0)))
_base = TASK.structures[TASK.default]
_states = [_d.replace(s, enter=[*s.enter, Show(_CUE)]) if s.name == "await_fix" else s
           for s in _base.states]
_cued = _d.replace(_base, params=[*_base.params, Param("cue_pos", unit="deg",
                   choices=(Polar(8.0, 0.0), Polar(8.0, 180.0)))], states=_states)
TASK = _d.replace(TASK, structures={**TASK.structures, "cued": _cued},
                  meanings={**TASK.meanings, "cue_pos": Meaning(NOT_DIFFICULTY, STIMULUS, note="a cue")},
                  plans={"cueing": Plan([Block("b", [
                             Condition("left", {"cue_pos": Polar(8.0, 180.0)}, target=2, structure="cued"),
                             Condition("plain", {}, target=2)])]),
                         "unset": Plan([Block("b", [
                             Condition("left", {}, target=2, structure="cued"),
                             Condition("plain", {}, target=2)])])})
'''
    path = Path(folder) / f"{name}.py"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


#: `visual_search`'s starting values for a run, `fix_luminance` among them (the review of XC-415's
#: fix, M2, its input).
SEARCH_VALUES = {"fix_acquisition": 4.0, "fix_hold": 0.3, "response_deadline": 0.6,
                 "target_hold": 0.2, "fix_window": 2.0, "object_window": 0.5,
                 "array_eccentricity": 8.0, "set_size": 6, "target_index": 0,
                 "array_rotation": 0.0, "fix_luminance": 40.0}


def search_by_choices(folder: Path, setting: str) -> Path:
    """`visual_search` with its array's `set_size` declared by the choices (4, 8), or its ring's
    radius, `array_eccentricity`, by (6.0, 8.0), in place of a range, written into `folder` as
    `search.py` (the review of XC-415's fix, M2, its input). Engine test material, run only in the
    simulator."""
    old, new = {
        "set_size": ('Param("set_size", unit="objects", low=1, high=12, start=4, why=SET_SIZE_WHY, whole=True)',
                     'Param("set_size", unit="objects", choices=(4, 8))'),
        "array_eccentricity": ('Param("array_eccentricity", unit="deg", low=0.0, start=8.0)',
                               'Param("array_eccentricity", unit="deg", choices=(6.0, 8.0))'),
    }[setting]
    text = fixture_text("visual_search")
    assert text.count(old) == 1, old
    path = Path(folder) / "search.py"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text.replace(old, new))
    return path
