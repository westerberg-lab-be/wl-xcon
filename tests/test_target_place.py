"""The engine's place settings (the drawings' try-out revision, Task 1; its spec's Goal 2, approved
by the PI 2026-11-27, and his answers of 2026-11-28 in the UI).

"Target position" is either "any", meaning each trial the target is placed among the ring's
positions with equal chance, or one chosen position. An array says where its target is placed with
`Array.place`: a place setting (`task.is_place`) whose choices are `task.ANY_PLACE` and
`task.CHOSEN_PLACE`, beside its `target`, a whole-number setting holding the chosen position,
numbered from 0 at the first disc as the record numbers `stimuli[].objects`. Two settings, since a
box shows at most `link.CHOICES_LIMIT` (30) segments and the PI allows every position up to the
largest ring (his answer 4): the place a two-word switch, the position a whole-number field.

Between trials the rig resolves the place among the trial's own `n` objects, after the staircase,
a condition, the full task and a person have given `n`: "any" drawn with equal chance and written
into the position setting, its line naming it `drawn: "place"`; a chosen position inside the ring
as itself; **a chosen position past the ring falls back to "any"** for that trial (his answer 2:
never wrapped, never refused), its line keeping the position chosen, and the layout warns once as
the values come to put it there (`target-place-past-ring`). A repeat keeps its place.

The tests run the reference search (`tasks/visual_search.py`) with its array placed so, on the
simulators, its trials played by a scripted eye that looks where the line says the target is, so
the rig's own window rules score where the target was placed. Engine test material: no number
here is a timing claim about the rig.
"""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

import _sessions
from _rig import DIRECT
from wl_xcon import check, link, task as task_module
from wl_xcon.actor import Box
from wl_xcon.check import check_task
from wl_xcon.cli import _load_task
from wl_xcon.dio import Simulated as Card
from wl_xcon.link import SetChoice, SetParameter, Simulated, Stop
from wl_xcon.photometry import SRGB
from wl_xcon.record import SessionRecord
from wl_xcon.run import Scripted
from wl_xcon.task import Array, Entered, Hold, ObjectWindows, P, SaccadeTo
from wl_xcon.taskd import Session, SessionSpec
from wl_xcon.welfare import Deployment, Simulated as Pump

ROOT = Path(__file__).resolve().parents[1]
SEARCH = ROOT / "tasks" / "visual_search.py"
WALL_NOW = 1_700_000_000.0
SEED = 7
JAKE = Box("jake")
FRAMES = 240
#: The place's code on the feed and in `warnings.jsonl` (the PI's answer 2 of 2026-11-28).
PAST_RING = "target-place-past-ring"
((RED, GREEN, _),) = [p.choices for p in _load_task(SEARCH).params
                      if p.name == "target_appearance"]
#: The reference search's values, its target red among green on a ring of 4, its place "any".
VALUES = {**{name: value for name, value in _sessions.SEARCH_VALUES.items()
             if name != "target_index"},
          "set_size": 4, "array_rotation": 30.0, "target_position": 0, "target_place": "any",
          "target_appearance": RED, "distractor_appearance": GREEN}


def _engine() -> None:
    """What these tests ask of the engine: its place settings."""
    missing = [name for name in ("ANY_PLACE", "CHOSEN_PLACE", "PLACES", "place_index", "is_place",
                                 "place_targets") if not hasattr(task_module, name)]
    assert not missing, f"the engine has no place settings: task.py lacks {missing}"
    assert "place" in Array.__dataclass_fields__, "an Array cannot say where its target is placed"


def _source(extra: str = "", *, placed: bool = True, place: str = "P(\"target_place\")",
            target: str = "P(\"target_position\")") -> str:
    """`visual_search` with its array's target at `target_position`, a whole number 0 to 11, placed
    by `target_place`, "any" or "chosen" (`placed`; without, an ordinary target index), and
    `extra`, more source after it. Engine test material."""
    text = SEARCH.read_text()
    shown = f'        target={target},\n' + (f'        place={place},\n' if placed else "")
    for old, new in (
        ('        target=P("target_index"),\n', shown),
        ('        Param("target_index", unit="index", low=0, start=0, whole=True),\n',
         '        Param("target_position", unit="position", low=0, high=11, start=0, whole=True,\n'
         '              why="the largest ring here is 12 discs, numbered 0 to 11"),\n'
         '        Param("target_place", unit="place", choices=(ANY_PLACE, CHOSEN_PLACE),\n'
         '              start=ANY_PLACE),\n'),
        ('    Window,\n)\n', '    Window,\n    NOT_DIFFICULTY,\n)\n'),
        ('    meanings={"set_size": SET_SIZE},\n',
         '    meanings={"set_size": SET_SIZE, "target_position": PLACED, "target_place": PLACED},\n'),
        ('#: The task object (engine spec', 'PLACED = Meaning(NOT_DIFFICULTY, STIMULUS, '
         'note="where on the ring the target is drawn")\n\n#: The task object (engine spec'),
    ):
        assert text.count(old) == 1, old
        text = text.replace(old, new)
    return ("ANY_PLACE, CHOSEN_PLACE = 'any', 'chosen'\n" + text
            + "\n\nimport dataclasses as _dataclasses\n"
            "from wl_xcon.scheduler import EVERY_TRIAL\n"
            "from wl_xcon.task import Block, Condition, Plan, Staircase\n" + extra)


def _written(folder: Path, source: str) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "placed.py"
    path.write_text(source)
    return path


def _right(values: dict) -> Scripted:
    """A trial the animal gets right if the windows are where the trial's values put the target:
    it holds the fixation point, then looks at object `target_position` of the trial's values and
    stays, so a target window anywhere else scores no hold."""
    held = round(values["fix_hold"] * FRAMES) + 20
    looked = f"search.{values['target_position']}"
    return Scripted({SaccadeTo("search.target"): held + 10},
                    inside={**{frame: "fix" for frame in range(1, held + 1)},
                            **{frame: looked for frame in range(held + 1, held + 400)}})


#: A trial broken before the array: the eye leaves the fixation point at its sixth frame.
BREAK = Scripted({}, inside={frame: "fix" for frame in range(1, 6)})


class _Drained(Simulated):
    """A link that queues `script[n]` as the `n`th drain begins."""

    def __init__(self, script):
        super().__init__()
        self.script, self.drains = dict(script), 0

    def drain(self) -> list:
        self.drains += 1
        assert self.drains <= 2000, "the session is not ending"
        for command in self.script.get(self.drains, ()):
            self.queue(command)
        return super().drain()


def _session(folder: Path, path: Path, trials: int, *, commands: dict | None = None,
             values: dict | None = None, plan: str | None = None, world=None) -> Session:
    """A run of `trials` on the simulators, `commands` queued by drain, the animal right on each
    trial unless `world` says otherwise."""
    spec = SessionSpec(
        task=str(path), allocation="tasks/allocation.py", root=folder,
        session_id="2027-01-14_01", subject="A", trials=trials, frame_period=1 / FRAMES,
        seed=SEED, values={**VALUES, **(values or {})}, bounds=_sessions.bounds(),
        already_delivered_today=0.0, deployment=Deployment.RIG_FIXED, geometry=DIRECT,
        session_kind="training", calibration=SRGB, plan=plan,
    )
    session = Session(spec, card=Card(), pump=Pump(), link=_Drained(commands or {}))
    session.wall_clock = lambda: WALL_NOW + session.now()
    session.left_cage(at=WALL_NOW)
    session.head_fixed(at=session.wall_now())
    session.world = world if world is not None else (lambda trial, values, index: _right(values))
    return session


def _lines(session: Session) -> list[dict]:
    path = session.directory / "trials.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines()]


def _array(line: dict) -> dict:
    (entry,) = [entry for entry in line["stimuli"] if entry["name"] == "search"]
    return entry


def _fed(session: Session, code: str) -> list[str]:
    return [said for kind, _, _, said in session.controls if kind == "warning"
            and said.startswith(f"{code}:")]


def _codes(findings) -> list[str]:
    return [finding.code for finding in findings]


# --- The load ---------------------------------------------------------------------------------


def test_a_place_setting_loads_clean(tmp_path):
    """A placed array loads with no `target-outside-array` and no `bad-…` finding, though its
    position reaches 11 and its ring can be 1 disc: a chosen position past the ring falls back to
    "any", so the target is always one of the objects. The same array unplaced is refused as
    before; a place that is no place, or a placed target that is no setting, is refused."""
    _engine()
    assert task_module.PLACES == ("any", "chosen")
    placed = _load_task(_written(tmp_path / "placed", _source()))
    found = check_task(placed)
    assert "target-outside-array" not in _codes(found)
    assert not [f for f in found if f.code.startswith("bad-")], [f.detail for f in found]
    (place,) = [p for p in placed.params if p.name == "target_place"]
    (position,) = [p for p in placed.params if p.name == "target_position"]
    assert task_module.is_place(place) and not task_module.is_place(position)

    unplaced = check_task(_load_task(_written(tmp_path / "unplaced", _source(placed=False))))
    assert "target-outside-array" in _codes(unplaced)

    nowhere = _source().replace("choices=(ANY_PLACE, CHOSEN_PLACE)",
                                "choices=(ANY_PLACE, 'anywhere')")
    refused = check_task(_load_task(_written(tmp_path / "nowhere", nowhere)))
    assert any(f.code == "bad-block" and "Array.place" in f.detail and "'anywhere'" in f.detail
               for f in refused), [f.detail for f in refused]
    literal = check_task(_load_task(_written(tmp_path / "literal", _source(target="2"))))
    assert any(f.code == "bad-block" and "Array.target" in f.detail and "place" in f.detail
               for f in literal), [f.detail for f in literal]


# --- A run: "any" ----------------------------------------------------------------------------


def test_any_place_is_drawn_among_the_trials_own_objects(tmp_path):
    """At "any" on a ring of 4, each of 400 trials draws its target's place among its own four
    objects, each as likely: its line's `target_position` is the place drawn, named
    `drawn: "place"`, the search entry's target is it, and that object sits at the ring's turn plus
    90° a place. The scripted eye looks at the place the line names, and every trial is right, so
    the windows were where the line says the target was."""
    _engine()
    path = _written(tmp_path / "task", _source())
    session = _session(tmp_path, path, 400)
    session.run()
    lines = _lines(session)
    assert len(lines) == 400
    places = Counter(line["params"]["target_position"] for line in lines)
    assert set(places) == {0, 1, 2, 3}
    assert all(70 <= count <= 130 for count in places.values()), places
    for line in lines:
        assert line["drawn"]["target_position"] == "place"
        assert line["outcome"] == "correct"
        entry = _array(line)
        target = line["params"]["target_position"]
        assert entry["target"] == target and entry["odd_place"] is None
        direction = entry["objects"][target]["direction"]
        assert abs(direction - (30.0 + 90.0 * target) % 360.0) < 1e-9
    (end,) = [row for row in map(json.loads, (session.directory / "runs.jsonl")
                                 .read_text().splitlines()) if row.get("event") == "end"]
    assert [block["varied"].get("target_position") for block in end["block_ends"]] == (
        [[{"by": "place"}]])


def test_a_chosen_place_inside_the_ring_holds_the_target_there(tmp_path):
    """At "chosen" with position 2 on a ring of 4, every trial's target is object 2, its line's
    position 2 and not drawn."""
    _engine()
    path = _written(tmp_path / "task", _source())
    session = _session(tmp_path, path, 30, values={"target_place": "chosen",
                                                   "target_position": 2})
    session.run()
    for line in _lines(session):
        assert _array(line)["target"] == 2 and line["params"]["target_position"] == 2
        assert "target_position" not in line["drawn"] and line["outcome"] == "correct"


def test_a_chosen_place_past_the_ring_falls_back_to_any_and_warns(tmp_path):
    """The PI's answer 2 (2026-11-28): position 6 chosen on a ring of 4 falls back to "any" for
    each such trial, its place drawn among its own four objects with equal chance, never wrapped
    and never refused; its line keeps `target_position` at 6, not drawn, and the search entry
    names the object the target was drawn at. The rig warns once, on the feed and accepted, naming
    the position and the ring's size; at 1 disc the target is the one object."""
    _engine()
    path = _written(tmp_path / "task", _source())
    commands = {1: [SetParameter("target_position", 6, by=JAKE),
                    SetChoice("target_place", "chosen", by=JAKE)]}
    session = _session(tmp_path, path, 202, commands=commands)
    session.run()
    lines = [line for line in _lines(session) if line["params"]["target_place"] == "chosen"]
    assert len(lines) >= 200
    targets = Counter(_array(line)["target"] for line in lines)
    assert set(targets) == {0, 1, 2, 3} and all(25 <= n <= 75 for n in targets.values()), targets
    for line in lines:
        assert line["params"]["target_position"] == 6
        assert "target_position" not in line["drawn"]
        assert line["outcome"] == "correct"
    (warned,) = _fed(session, PAST_RING)
    assert "6" in warned and "4" in warned and "any" in warned
    assert PAST_RING in {code for code, *_ in session.warnings}

    alone = _session(tmp_path / "alone", path, 20,
                     values={"set_size": 1, "target_place": "chosen", "target_position": 6})
    alone.run()
    assert {_array(line)["target"] for line in _lines(alone)} == {0}


STAIRCASE = ("TASK = _dataclasses.replace(TASK, plans={'p': Plan([Block('Crowd', "
             "[Condition('c', {}, target=60)], counting=EVERY_TRIAL, "
             "staircase=Staircase('set_size', (12, 8, 4), down=3, up=1, start=0))])})\n")


def test_a_place_follows_a_staircases_set_size(tmp_path):
    """The plan's Review Focus 1: a block's staircase steps `set_size` 12 down to 4 (every trial
    right), and the place follows each trial's own ring: at "any" each target is one of the
    trial's objects. **With position 11 chosen the staircase steps nothing** (the PI, 2026-11-29,
    "Don't step it"; TRN-15), the ring staying at 12, the target object 11 and each line's
    `stepped` false, the warning given once as the position is set, against the staircase's whole
    span; **the set size then set by hand to 8 and 4**, past each ring the target is drawn among
    the trial's own objects. No fault, no refusal."""
    _engine()
    path = _written(tmp_path / "task", _source(STAIRCASE))
    drawn = _session(tmp_path / "any", path, 30, plan="p")
    drawn.run()
    lines = _lines(drawn)
    assert {line["params"]["set_size"] for line in lines} == {12, 8, 4}
    for line in lines:
        assert line["drawn"]["set_size"] == "staircase"
        assert _array(line)["target"] == line["params"]["target_position"]
        assert 0 <= line["params"]["target_position"] < line["params"]["set_size"]
        assert line["outcome"] == "correct"

    commands = {1: [SetChoice("target_place", "chosen", by=JAKE),
                    SetParameter("target_position", 11, by=JAKE)],
                15: [SetParameter("set_size", 8, by=JAKE)],
                25: [SetParameter("set_size", 4, by=JAKE)]}
    chosen = _session(tmp_path / "chosen", path, 40, plan="p", commands=commands)
    chosen.run()
    lines = [line for line in _lines(chosen) if line["params"]["target_place"] == "chosen"]
    assert {line["params"]["set_size"] for line in lines} == {12, 8, 4}
    assert all(line["stepped"] is False for line in lines)
    by_staircase = [line for line in lines if line["drawn"].get("set_size") == "staircase"]
    assert by_staircase and {line["params"]["set_size"] for line in by_staircase} == {12}
    for line in lines:
        target, size = _array(line)["target"], line["params"]["set_size"]
        assert line["params"]["target_position"] == 11 and line["outcome"] == "correct"
        assert target == 11 if size == 12 else 0 <= target < size
    assert len({_array(line)["target"] for line in lines if line["params"]["set_size"] == 4}) > 1
    assert len(_fed(chosen, PAST_RING)) == 1


DRUMMED = ("TASK = _dataclasses.replace(TASK, plans={'p': Plan([Block('drummed', "
           "[Condition('d', {}, target=30)], drum=True)])})\n")


def test_a_repeat_keeps_its_place(tmp_path):
    """The plan's Review Focus 2: a drum's try of a trial whose place was drawn keeps that place,
    as its pairing and its layout are kept; and where the set size was lowered under the kept
    place meanwhile, the try's place is drawn afresh among its own objects."""
    _engine()
    path = _written(tmp_path / "task", _source(DRUMMED))
    seen: list[tuple[int, int]] = []

    def world(trial, values, index):
        draw = session._scheduler.drawn
        seen.append((index, values["target_position"]))
        if draw.repeat_of is None and index % 3 == 0:
            return BREAK
        return _right(values)

    session = _session(tmp_path / "kept", path, 60, plan="p", values={"set_size": 12},
                       world=world)
    session.run()
    lines = {line["index"]: line for line in _lines(session)}
    tries = [line for line in lines.values() if line["drummed"]]
    assert tries, "no trial was drummed"
    for line in tries:
        shown = lines[line["repeat_of"]]
        assert line["params"]["target_position"] == shown["params"]["target_position"]
        assert _array(line)["target"] == line["params"]["target_position"]

    # A broken trial whose place is past 4, its tries broken until the set size of 4 lands.
    state = {"broke": None, "lowered": False}

    def lowering(trial, values, index):
        if state["broke"] is None and values["target_position"] >= 4:
            state["broke"] = (index, values["target_position"])
            lowered.link.queue(SetParameter("set_size", 4, by=JAKE))
            return BREAK
        if state["broke"] is not None and not state["lowered"]:
            if values["set_size"] == 12:
                return BREAK
            state["lowered"] = True
        return _right(values)

    lowered = _session(tmp_path / "lowered", path, 30, plan="p", values={"set_size": 12},
                       world=lowering)
    lowered.run()
    assert state["broke"] is not None and state["lowered"]
    lines = {line["index"]: line for line in _lines(lowered)}
    broke, kept = state["broke"]
    chain = [line for line in lines.values() if line["drummed"]]
    at_12 = [line for line in chain if line["params"]["set_size"] == 12]
    assert at_12 and all(line["params"]["target_position"] == kept for line in at_12)
    (first_at_4,) = [line for line in chain if line["params"]["set_size"] == 4][:1]
    assert first_at_4["params"]["target_position"] < 4
    assert first_at_4["drawn"]["target_position"] == "place"
    assert first_at_4["outcome"] == "correct"


#: Two conditions drawn in turn at random and the ring's turn drawn each trial, so a run has draws
#: beside its place: Engine test material.
MIXED = ("from wl_xcon.task import SAME, Uniform\n"
         "TASK = _dataclasses.replace(TASK, draws={'array_rotation': Uniform(0.0, 360.0, "
         "repeat=SAME)}, plans={'p': Plan([Block('mixed', [Condition('four', {'set_size': 4}, "
         "target=20), Condition('eight', {'set_size': 8}, target=20)])])})\n")


def test_a_place_draw_is_reproducible_and_moves_no_other_draw(tmp_path):
    """The whole-build review's M9: **a place drawn at "any" is the run's seed's**
    (`variation.unit(seed, trial, setting, 0)`, off the scheduler's generators): two runs at one
    seed place every target alike, trial by trial; and **adding a place moves no other draw** --
    the same run with its array unplaced draws the same conditions, in the same order, and the
    same ring turns."""
    _engine()
    placed = _written(tmp_path / "placed", _source(MIXED))
    unplaced = _written(tmp_path / "unplaced", _source(MIXED, placed=False, target="0"))

    def run(folder: str, path: Path) -> list[dict]:
        session = _session(tmp_path / folder, path, 40, plan="p")
        session.run()
        return _lines(session)

    first, again, plain = run("first", placed), run("again", placed), run("plain", unplaced)
    assert len(first) == len(again) == len(plain) == 40

    targets = [_array(line)["target"] for line in first]
    assert targets == [_array(line)["target"] for line in again]
    assert len(set(targets)) >= 4, targets
    assert all(line["drawn"]["target_position"] == "place" for line in first)
    assert all("target_position" not in line["drawn"] for line in plain)

    def others(lines: list[dict]) -> list[tuple]:
        return [(line["condition"], line["params"]["set_size"],
                 line["params"]["array_rotation"]) for line in lines]

    assert others(first) == others(again) == others(plain)
    assert len({line["condition"] for line in first}) == 2
    assert len({line["params"]["array_rotation"] for line in first}) == 40


def test_one_predicate_says_what_a_place_setting_is(tmp_path):
    """The whole-build review's M8: **one definition of a place setting** (`task.is_place`, its
    choices exactly "any" and "chosen") answers for the load's check of an array's place, the
    console's place group (`web._place_of`) and what a run counts (`task.chosen_places`), so they
    cannot drift: a setting offering "any", "chosen" and a third word, or "any" alone, is none of
    them anywhere."""
    _engine()
    from wl_xcon import web

    for choices, place in ((("any", "chosen"), True), (("chosen", "any"), True),
                           (("any", "chosen", "none"), False), (("any",), False),
                           (("chosen", "other"), False), ((), False)):
        row = link.ParamRow("target_place", "place", None, None, "chosen", False,
                            choices=choices)
        assert task_module.is_place(row) is place, choices
        assert (web._place_of([row]) is not None) is place, choices
        assert bool(task_module.chosen_places((row,), {"target_place": "chosen"})) is place
        if not choices:
            continue
        written = "(" + ", ".join(repr(choice) for choice in choices) + ",)"
        source = _source().replace("choices=(ANY_PLACE, CHOSEN_PLACE)", f"choices={written}")
        source = source.replace("start=ANY_PLACE", f"start={choices[0]!r}")
        found = check_task(_load_task(_written(tmp_path / "-".join(choices), source)))
        refused = [f for f in found if f.code == "bad-block" and "Array.place" in f.detail]
        assert (not refused) is place, (choices, [f.detail for f in refused])


# --- The windows and the record ----------------------------------------------------------------


def test_the_windows_and_the_record_name_the_placed_target(tmp_path):
    """Every reader of the target reads `Array.target_index`: the target window and its alias at
    the placed object, the distractors every other, the looks, and the record's search entry. A
    place the run has not resolved, and a position past the ring, read as 0 between trials; an
    ordinary target reads as written. In a run, a gaze held on the object the line names scores
    `correct`, and one held on its neighbor does not."""
    _engine()
    array = Array(n=P("set_size"), radius=8.0, target=P("target_position"),
                  place=P("target_place"), looks="odd", among="other")
    windows = ObjectWindows(of="search", radius=1.0)
    at = array.positions({"set_size": 4})
    for values, index in (({"target_position": 2, "target_place": "chosen"}, 2),
                          ({"target_position": 3, "target_place": "any"}, 3),
                          ({"target_position": 6, "target_place": "chosen"}, 0)):
        values = {**values, "set_size": 4}
        assert array.target_index(values) == index
        (target,) = [w for w in windows.expand(array, values) if w.name == "search.target"]
        assert target.at == at[index]
        assert windows.members(array, values)["search.target"] == (f"search.{index}",)
        assert len(windows.members(array, values)["search.distractor"]) == 3
        assert [array.object_looks(i, values) for i in range(4)].index("odd") == index
    assert Array(n=4, target=3).target_index({}) == 3
    assert task_module.place_index("any", 4) == 0 and task_module.place_index(5, 4) == 0
    assert task_module.place_index(3, 4) == 3 and task_module.place_index(-1, 4) == 0

    path = _written(tmp_path / "task", _source())
    session = _session(tmp_path / "right", path, 40)
    session.run()
    assert {line["outcome"] for line in _lines(session)} == {"correct"}

    def neighbor(trial, values, index):
        return _right({**values, "target_position": (values["target_position"] + 1) % 4})

    wrong = _session(tmp_path / "wrong", path, 40, world=neighbor)
    wrong.run()
    assert "correct" not in {line["outcome"] for line in _lines(wrong)}


def test_a_place_is_picked_by_its_words(tmp_path):
    """The console's shape for "Target position": the place a two-segment switch picked by its
    words (`link.choice_words`), the position a whole-number field; a `SetChoice` of "chosen"
    stages "chosen" as any choice is."""
    _engine()
    assert link.choice_words(task_module.PLACES) == {"any": "any", "chosen": "chosen"}
    assert link.choice_words((task_module.ANY_PLACE, 0, 1)) is None
    path = _written(tmp_path / "task", _source())
    session = _session(tmp_path, path, 6,
                       commands={1: [SetChoice("target_place", "chosen", by=JAKE)]})
    session.run()
    lines = _lines(session)
    assert lines[0]["params"]["target_place"] == "any"
    assert lines[-1]["params"]["target_place"] == "chosen"
    assert lines[-1]["params"]["target_position"] == 0 and _array(lines[-1])["target"] == 0


def test_the_census_places_any(tmp_path):
    """The simulator's census resolves a place as a run does (`variation.unit(0, index, name,
    0)`): at "any" its lines' targets vary among the ring's objects; a chosen position past the
    ring falls back, its lines keeping the position chosen."""
    _engine()
    from wl_xcon.run import Recorded
    from wl_xcon.simulate import Subject, run_session

    structure = _load_task(_written(tmp_path / "task", _source())).structures["search"]
    for folder, values in (("any", {}), ("past", {"target_place": "chosen",
                                                  "target_position": 6})):
        record = SessionRecord.open(tmp_path / folder, session_id="2027-01-14_01", subject="A")
        run_session(structure, Subject(seed=5, hazards={Entered: 20.0, Hold: 20.0}), trials=60,
                    frame_period=1 / FRAMES,
                    values={**VALUES, **values}, record=record, effects=Recorded())
        record.close()
        rows = [json.loads(line) for line in (tmp_path / folder / "2027-01-14_01" / "xcon"
                                              / "trials.jsonl").read_text().splitlines()]
        # The lines whose trial reached the array.
        rows = [row for row in rows if any(e["name"] == "search" for e in row["stimuli"])]
        assert len(rows) >= 30, len(rows)
        targets = [_array(row)["target"] for row in rows]
        assert set(targets) == {0, 1, 2, 3}, targets
        if folder == "any":
            assert [row["params"]["target_position"] for row in rows] == targets
        else:
            assert {row["params"]["target_position"] for row in rows} == {6}


def test_a_place_keeps_every_layout_check(tmp_path):
    """Every layout check reads a place as it reads the array: a ring of 12 on a radius of 1°
    crowds at "any" as at position 0. A chosen position past the ring is the layout's warning,
    `target-place-past-ring`, never `target-outside-array` and never a refusal; inside the ring,
    neither."""
    _engine()
    task = _load_task(_written(tmp_path / "task", _source()))
    crowded = {**VALUES, "set_size": 12, "array_eccentricity": 1.0}
    anywhere = _codes(check.laid_out(task, {**crowded, "target_place": "any"}))
    assert "crowded-array" in anywhere
    assert sorted(anywhere) == sorted(_codes(check.laid_out(
        task, {**crowded, "target_place": "chosen", "target_position": 0})))
    assert PAST_RING not in anywhere
    past = check.laid_out(task, {**VALUES, "target_place": "chosen", "target_position": 6})
    (warned,) = [f for f in past if f.code == PAST_RING]
    assert not warned.blocking and "6" in warned.detail and "4" in warned.detail
    assert "target-outside-array" not in _codes(past)
    assert PAST_RING in check.LAYOUT
    inside = check.laid_out(task, {**VALUES, "target_place": "chosen", "target_position": 3})
    assert PAST_RING not in _codes(inside)
    staircase = check.laid_out(task, {**VALUES, "set_size": (4, 12), "target_place": "chosen",
                                      "target_position": 11})
    assert PAST_RING in _codes(staircase)
