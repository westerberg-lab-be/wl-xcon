"""The load-time checks from S1 §9.

A task that fails any of these is refused at load, not at run. The point is that a
generated task is caught before an animal sees it -- pitfalls P15.
"""

import math

import pytest

from wl_xcon.task import (
    RDS,
    Corrugation,
    Disc,
    REMEMBERED,
    After,
    Array,
    Entered,
    Bounded,
    Custom,
    Exited,
    Hold,
    Polar,
    ObjectWindows,
    On,
    Outcome,
    P,
    Param,
    Mark,
    Response,
    Reward,
    SaccadeTo,
    Show,
    State,
    Stimulus,
    Update,
    Window,
    Trial,
    placements,
    position_of,
)
from wl_xcon.check import _declared_window_names, check
from wl_xcon.findings import SESSION_KINDS
from dataclasses import replace

# `GEOMETRY` is the rig's stereoscope at the drawing's `E` = 1.6 cm: a 72.89 cm path, and
# the ±13.49° × ±15.15° viewport stopped by the PI's ±12° mask. `DIRECT` is the rig in
# direct view. Both are `tests/_rig.py`'s, with its stand-in housings.
from _rig import DIRECT, STEREOSCOPE as GEOMETRY
from wl_xcon.codes import PROVISIONAL, Allocation
from wl_xcon.components import Registry
from wl_xcon.geometry import Geometry
from wl_xcon.photometry import Gray

LIT = Disc(color=Gray(40.0))


def test_a_state_no_transition_can_reach_is_reported():
    """S1 §9 check 2. A state nothing reaches is dead code in a task, and in a
    generated task it is the shape a hallucinated state name takes."""
    trial = Trial(
        start="await_fix",
        states=[
            State("await_fix", go=[On(After(4.0), Outcome.NO_FIXATION)]),
            State("orphan", go=[On(After(1.0), Outcome.CORRECT)]),
        ],
    )

    findings = check(trial)

    assert [f.code for f in findings] == ["unreachable-state"]
    assert "orphan" in findings[0].detail
    # A review note, never a refusal (XC-352's A7; the PI, 2026-10-11): `wlx check` shows it,
    # and no session refuses or asks it.
    assert (findings[0].blocking, findings[0].accepted_in) == (False, ())
    assert findings[0].detail.endswith("which is probably a mistake")


def test_a_state_with_no_time_bound_is_reported_as_an_unbounded_wait():
    """S1 §9 check 4, and the defect the S1 bake-off actually produced: a
    fixation hold that can wait forever. Every wait needs a bound or an
    explicit declaration that it has none."""
    trial = Trial(
        start="hold_fix",
        windows=[Window("fix", at=(0.0, 0.0), radius=2.0, on=REMEMBERED)],
        states=[
            State(
                "hold_fix",
                go=[On(Exited("fix"), Outcome.FIXATION_BREAK)],
            ),
        ],
    )

    findings = check(trial)

    assert [f.code for f in findings] == ["unbounded-wait"]
    assert "hold_fix" in findings[0].detail


def test_a_state_declaring_itself_unbounded_is_accepted():
    """Free viewing of natural images is a first-class unbounded epoch (S1 §5.4).
    The check exists to make it deliberate and visible, not to forbid it."""
    trial = Trial(
        start="free_view",
        states=[
            State(
                "free_view",
                go=[On(Response("lever"), Outcome.CORRECT)],
                unbounded=True,
            ),
        ],
    )

    assert check(trial) == []


def test_a_reward_action_refuses_a_magnitude():
    """S1 §2.3 and S8 §4. A task may name a bounded-config entry; it may not say
    how much. The ceiling is enforced by what the task can express, not by review
    noticing -- which matters because the task was probably written by a model.

    A type checker catches this too. The runtime refusal is the one that catches
    a generated task at load, on a machine with no type checker running.
    """
    with pytest.raises(TypeError, match="bounded-config"):
        Reward(0.15)


def test_a_reward_action_names_a_bounded_config_entry():
    assert Reward(Bounded("reward_small")).ref.name == "reward_small"


def test_states_that_cannot_reach_an_outcome_are_reported():
    """S1 §9 check 3. A trial that can enter a loop with no exit to an outcome
    never scores, never ends, and never tells anyone why -- it just stops
    producing trials while looking like it is running."""
    trial = Trial(
        start="ping",
        states=[
            State("ping", go=[On(After(1.0), "pong")]),
            State("pong", go=[On(After(1.0), "ping")]),
        ],
    )

    findings = check(trial)

    assert {f.code for f in findings} == {"no-outcome-path"}
    assert {"ping", "pong"} == {f.detail.split("'")[1] for f in findings}


def test_a_transition_shadowed_by_an_earlier_identical_guard_is_reported():
    """S1 §9 check 10, in the form it takes once transitions fire in declared
    order (M0 §4): with order defined there is no ambiguity to detect, but a
    repeated guard means the later transition can never fire. That is dead code,
    and duplicating a guard is a shape a generated task produces readily."""
    trial = Trial(
        start="decide",
        states=[
            State(
                "decide",
                go=[
                    On(After(1.0), Outcome.NO_RESPONSE),
                    On(After(1.0), Outcome.CORRECT),
                ],
            ),
        ],
    )

    findings = check(trial)

    assert [f.code for f in findings] == ["shadowed-transition"]
    assert "decide" in findings[0].detail
    assert (findings[0].blocking, findings[0].accepted_in) == (False, ())
    assert findings[0].detail.endswith("which is probably a mistake")


def test_a_task_emitting_an_unallocated_code_is_refused():
    """S1 §9 check 1, and the cheapest guardrail in the design against a
    model-authored task (P15). A model will emit a plausible-looking number; the
    allocation is the only thing that knows 4097 means nothing."""
    allocation = replace(PROVISIONAL, task_events={4096: "STIMULUS_ON"})
    trial = Trial(
        start="show",
        states=[
            State(
                "show",
                enter=[Mark(4097)],
                go=[On(After(1.0), Outcome.CORRECT)],
            ),
        ],
    )

    findings = check(trial, allocation)

    assert [f.code for f in findings] == ["unallocated-code"]
    assert "4097" in findings[0].detail


def test_a_task_emitting_an_allocated_code_is_accepted():
    allocation = replace(PROVISIONAL, task_events={4096: "STIMULUS_ON"})
    trial = Trial(
        start="show",
        states=[
            State(
                "show",
                enter=[Mark(4096)],
                go=[On(After(1.0), Outcome.CORRECT)],
            ),
        ],
    )

    assert check(trial, allocation) == []


def _marking(code: int) -> Trial:
    """One state strobing `code` as it starts, and another strobing it on its way out."""
    return Trial(start="show", states=[State(
        "show", enter=[Mark(code)], go=[On(After(1.0), Outcome.CORRECT, do=[Mark(code)])])])


def _framework_warnings(trial: Trial) -> list:
    from tasks.allocation import ALLOCATION

    return [f for f in check(trial, ALLOCATION) if f.code == "framework-code"]


def test_a_task_strobing_a_framework_code_is_warned_never_refused():
    """XC-382: `_unallocated_codes` accepts any code the allocation holds, so a task's
    `Mark(4131)` loaded clean and strobed `PAUSE`, which the recording reads as the framework's
    and no controls or change row explains, and which leaves every pause row of the session
    untimed in wl-preproc (it times each row by the strobes of the code the row carries,
    `event_code`). A warning in every kind, never a refusal
    (the PI's warnings over refusals), once for each place the task strobes it."""
    from tasks.allocation import ALLOCATION
    from wl_xcon import warnlist

    pause = ALLOCATION.code_for("PAUSE")
    found = _framework_warnings(_marking(pause))

    assert len(found) == 2, found
    assert all(f.is_warning and f.accepted_in == SESSION_KINDS for f in found)
    assert found[0].detail == (
        f"state 'show' emits code {pause}, which the allocation gives 'PAUSE', an event the "
        f"framework strobes itself: the recording would read the task's strobe as the framework's "
        f"own PAUSE, which no controls or changes row explains, and wl-preproc times each of those "
        f"rows by the strobes of the code it carries (`event_code`), so one too many would leave "
        f"any row carrying {pause} untimed; give the task's event a code of its own")
    assert [entry.code for entry in warnlist.of_findings(check(_marking(pause), ALLOCATION))] == [
        "framework-code", "framework-code"]


def test_a_task_strobing_its_own_allocated_code_is_not_warned():
    from tasks.allocation import ALLOCATION

    assert check(_marking(ALLOCATION.code_for("FIX_ON")), ALLOCATION) == []


def test_every_code_the_framework_strobes_itself_is_warned():
    """XC-382: the framework's codes are read from one list, `codes.FRAMEWORK_EVENTS`, and every
    one the reference allocation gives is warned. **It gives all but those whose number is asked
    for** (`codes.UNNUMBERED`: `RESPONSE_TOUCH`, asked of wl-xtasks by the kiosk plan's Call 10),
    and it gives none of those."""
    from tasks.allocation import ALLOCATION
    from wl_xcon.codes import FRAMEWORK_EVENTS, UNNUMBERED

    given = set(ALLOCATION.task_events.values())
    assert FRAMEWORK_EVENTS and set(FRAMEWORK_EVENTS) - given == set(UNNUMBERED)
    for name in FRAMEWORK_EVENTS:
        if name in UNNUMBERED:
            continue
        code = ALLOCATION.code_for(name)
        found = _framework_warnings(_marking(code))
        assert len(found) == 2 and f"gives {name!r}" in found[0].detail, name
        # True of each one given (the review's m2): no row carries RUN_START, RUN_END,
        # HEAD_FIXED or SESSION_RESUMED today, so the sentence claims no row it leaves untimed.
        assert f"read the task's strobe as the framework's own {name}," in found[0].detail
        assert f"would leave any row carrying {code} untimed" in found[0].detail


def test_the_framework_events_are_the_names_the_package_strobes_by():
    """XC-382: `codes.FRAMEWORK_EVENTS` is the one list of them, so it must hold every name the
    package looks a code up by (`Allocation.code_for`, `Session._code`) and nothing else: read
    from the source by the parser, so a framework event added beside it without joining it
    fails here. A name looked up through a loop or a comprehension over names written out is read
    from them; **only `Session._code`'s own body passes a name on unread**, so a lookup of any other
    name that is no literal -- a helper's argument, a loop over a variable -- fails here too (the
    review's I3: any `name` in `taskd.py` was let through, and a `for` loop was never read).
    `service.FRAMEWORK_CODES`, the ones every `wlx taskd` session strobes, is among them."""
    import ast
    from pathlib import Path

    from wl_xcon import service
    from wl_xcon.codes import FRAMEWORK_EVENTS

    def lookup(node) -> bool:
        return (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and node.func.attr in ("code_for", "_code") and len(node.args) == 1)

    looked_up, unread, passed_on = set(), [], 0
    for path in sorted((Path(__file__).parents[1] / "wl_xcon").glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        # A name looked up through a loop or a comprehension over written names (`Session._pause`'s
        # `{name: self._code(name) for name in ("PAUSE", "RESUME")}`) is read from the names.
        over = {}
        for node in ast.walk(tree):
            comprehension = (ast.DictComp, ast.ListComp, ast.SetComp, ast.GeneratorExp)
            loops = (node.generators if isinstance(node, comprehension)
                     else [node] if isinstance(node, ast.For) else [])
            for loop in loops:
                if isinstance(loop.target, ast.Name) and isinstance(
                        loop.iter, (ast.Tuple, ast.List)):
                    for call in ast.walk(node):
                        over[id(call)] = (loop.target.id, loop.iter.elts)
        # `Session._code(self, name)` passes its argument on to `Allocation.code_for`, and is the
        # one place that may.
        exempt = {id(inner)
                  for cls in tree.body if path.name == "taskd.py" and isinstance(cls, ast.ClassDef)
                  and cls.name == "Session"
                  for method in cls.body
                  if isinstance(method, ast.FunctionDef) and method.name == "_code"
                  for inner in ast.walk(method)}
        for node in ast.walk(tree):
            if not lookup(node):
                continue
            (arg,) = node.args
            if isinstance(arg, ast.Constant):
                looked_up.add(arg.value)
            elif isinstance(arg, ast.Name) and over.get(id(node), ("",))[0] == arg.id:
                looked_up |= {e.value for e in over[id(node)][1]}
            elif id(node) in exempt:
                passed_on += 1
            else:
                unread.append(f"{path.name}:{node.lineno}")

    assert passed_on == 1, "Session._code is where a name is passed on, once"
    assert unread == []
    assert looked_up == set(FRAMEWORK_EVENTS)
    assert len(FRAMEWORK_EVENTS) == len(set(FRAMEWORK_EVENTS))
    assert set(service.FRAMEWORK_CODES) <= set(FRAMEWORK_EVENTS)


def test_a_task_referencing_an_undeclared_parameter_is_refused():
    """S1 §9 check 6. Parameters are declared with type, unit and range (S8 §3.1),
    and that one declaration drives validation, the console's widgets and the saved
    record. A reference to something undeclared has no widget, no range and no
    snapshot -- so it would be live-editable to any value, or not editable at all,
    and nobody would know which."""
    trial = Trial(
        start="hold",
        params=[Param("fix_hold", unit="s", low=0.1, high=2.0)],
        states=[
            State("hold", go=[On(After(P("response_deadline")), Outcome.NO_RESPONSE)]),
        ],
    )

    findings = check(trial)

    assert [f.code for f in findings] == ["undeclared-parameter"]
    assert "response_deadline" in findings[0].detail


def test_a_task_referencing_a_declared_parameter_is_accepted():
    trial = Trial(
        start="hold",
        params=[Param("fix_hold", unit="s", low=0.1, high=2.0)],
        states=[
            State("hold", go=[On(After(P("fix_hold")), Outcome.NO_RESPONSE)]),
        ],
    )

    assert check(trial) == []


def test_a_custom_component_that_does_not_resolve_is_refused():
    """S1 §9 check 9, and what makes S1 §8's typed seam real. A task may name
    behaviour the vocabulary lacks, but that behaviour lives in the framework's
    own reviewed source -- not in the task file. A name that resolves to nothing
    is the seam being used as a hole."""
    trial = Trial(
        start="stabilise",
        states=[
            State(
                "stabilise",
                enter=[Custom("retinal_stabilisation")],
                go=[On(After(1.0), Outcome.CORRECT)],
            ),
        ],
    )

    findings = check(trial, components=Registry({}))

    assert [f.code for f in findings] == ["unresolved-custom-component"]
    assert "retinal_stabilisation" in findings[0].detail


def test_a_resolving_custom_component_is_accepted_but_flagged_for_review():
    """S1 §8: a task using a Custom component goes on the human-review list beside
    the welfare-critical modules. Accepted is not the same as unremarkable."""
    registry = Registry({"retinal_stabilisation": "reviewed 2026-08-31"})
    trial = Trial(
        start="stabilise",
        states=[
            State(
                "stabilise",
                enter=[Custom("retinal_stabilisation")],
                go=[On(After(1.0), Outcome.CORRECT)],
            ),
        ],
    )

    findings = check(trial, components=registry)

    assert [f.code for f in findings] == ["custom-component-needs-review"]
    assert findings[0].blocking is False


def test_a_stimulus_outside_the_field_is_refused():
    """S1 §9 check 8. Asked for a peripheral target, a model will write 30 degrees
    as readily as 10. The stimulus would be drawn off the panel, the animal would
    never see it, and the trial would score as a miss indistinguishable from
    behaviour -- which is the worst kind of defect, because the data looks fine."""
    trial = Trial(
        start="show",
        states=[
            State(
                "show",
                enter=[Show(Stimulus("s", at=(30.0, 0.0), looks=LIT))],
                go=[On(After(1.0), Outcome.CORRECT)],
            ),
        ],
    )

    findings = check(trial, geometry=GEOMETRY)

    assert [f.code for f in findings] == ["stimulus-off-screen"]
    assert "30" in findings[0].detail


def test_disparity_can_push_one_eye_off_screen_from_a_legal_cyclopean_position():
    """The stereo defect a monocular check cannot see. Disparity is applied as
    equal and opposite horizontal offsets about the cyclopean position, so a
    stimulus comfortably inside the field can still put one eye's image outside
    it -- and only that eye's. On a split-screen stereoscope that is a stimulus
    the animal fuses on one side and loses on the other."""
    trial = Trial(
        start="show",
        view="stereoscope",
        states=[
            State(
                "show",
                enter=[Show(Stimulus("s", at=(10.0, 0.0), disparity=-2.0, looks=LIT))],
                go=[On(After(1.0), Outcome.CORRECT)],
            ),
        ],
    )

    assert GEOMETRY.can_show(10.0 + GEOMETRY.vergence_half_deg, 0.0), (
        "both eyes' images are legal without disparity"
    )

    findings = check(trial, geometry=GEOMETRY)

    assert [f.code for f in findings] == ["stimulus-off-screen"]
    assert "disparity" in findings[0].detail


def test_a_terminal_outcome_with_no_allocated_marker_is_refused():
    """S1 §9 check 5. An outcome that maps to no marker is a trial that ends
    without saying how it ended -- the recording carries the timing of a decision
    whose result is only in our files."""
    allocation = Allocation(outcomes={Outcome.CORRECT: 34})
    trial = Trial(
        start="decide",
        windows=[Window("fix", at=(0.0, 0.0), radius=2.0, on=REMEMBERED)],
        states=[
            State(
                "decide",
                go=[
                    On(After(1.0), Outcome.CORRECT),
                    On(Exited("fix"), Outcome.FIXATION_BREAK),
                ],
            ),
        ],
    )

    findings = check(trial, allocation)

    assert [f.code for f in findings] == ["unallocated-outcome"]
    assert "FIXATION_BREAK" in findings[0].detail


def test_actions_on_a_transition_are_checked_too():
    """Found by writing the first real task, which the checker passed while
    emitting an unallocated code.

    Actions live in two places -- on state entry and on a transition -- and every
    check that walks actions must walk both. Reward in particular can only ever be
    a transition action, because a terminal outcome has no state to enter, so a
    checker blind to transitions is blind to exactly the actions that score.
    """
    trial = Trial(
        start="decide",
        states=[
            State(
                "decide",
                go=[On(After(1.0), Outcome.CORRECT, do=[Mark(4097)])],
            ),
        ],
    )

    findings = check(trial, replace(PROVISIONAL, task_events={4096: "STIMULUS_ON"}))

    assert [f.code for f in findings] == ["unallocated-code"]
    assert "4097" in findings[0].detail


def test_a_task_referencing_an_undeclared_window_is_refused():
    """S1a §1. A task naming `"fix"` as a gaze window while nothing says where it
    is or how large has no fixation criterion at all -- and position and size are
    exactly what an experimenter tunes, so they cannot be implicit."""
    trial = Trial(
        start="await_fix",
        windows=[Window("fix", at=(0.0, 0.0), radius=2.0, on=REMEMBERED)],
        states=[
            State(
                "await_fix",
                go=[
                    On(Entered("target"), Outcome.CORRECT),
                    On(After(1.0), Outcome.NO_FIXATION),
                ],
            ),
        ],
    )

    findings = check(trial)

    assert [f.code for f in findings] == ["undeclared-window"]
    assert "target" in findings[0].detail


def test_a_position_parameter_whose_range_leaves_the_field_is_refused():
    """Stronger than checking one value. At load there is no value -- there is a
    declared range, and every value in it is one an experimenter can dial in live
    (S8 §3). So the check proves the task *cannot* place a stimulus off-screen for
    any legal setting, rather than that it happens not to today."""
    trial = Trial(
        start="show",
        params=[Param("ecc", unit="deg", low=-20.0, high=20.0)],
        states=[
            State(
                "show",
                enter=[Show(Stimulus("s", at=(P("ecc"), 0.0), looks=LIT))],
                go=[On(After(1.0), Outcome.CORRECT)],
            ),
        ],
    )

    findings = check(trial, geometry=GEOMETRY)

    assert [f.code for f in findings] == ["stimulus-off-screen"]
    assert "ecc" in findings[0].detail


def test_a_position_parameter_whose_range_stays_inside_the_field_is_accepted():
    trial = Trial(
        start="show",
        params=[Param("ecc", unit="deg", low=-10.5, high=10.5)],
        states=[
            State(
                "show",
                enter=[Show(Stimulus("s", at=(P("ecc"), 0.0), looks=LIT))],
                go=[On(After(1.0), Outcome.CORRECT)],
            ),
        ],
    )

    assert check(trial, geometry=GEOMETRY) == []


# ---------------------------------------------------------------------------
# Check 8 against each setup's own field (direct-view spec §2, §4)
# ---------------------------------------------------------------------------


def _showing(at, params=(), **fields) -> Trial:
    """One state showing stimulus `s` at `at`, with any other `Stimulus` fields."""
    return Trial(
        start="show",
        params=list(params),
        states=[
            State(
                "show",
                enter=[Show(Stimulus("s", at=at, **{"looks": LIT, **fields}))],
                go=[On(After(1.0), Outcome.CORRECT)],
            ),
        ],
    )


def test_a_stimulus_under_a_light_sensors_housing_is_refused_in_direct_view():
    """Direct-view spec §4: "check 8 refuses a stimulus that could overlap a housing,
    exactly as it refuses one off the panel." The position is on the panel; the
    housing covers it."""
    findings = check(_showing((-29.0, -17.0)), geometry=DIRECT)

    assert [f.code for f in findings] == ["stimulus-off-screen"]
    assert "direct field, less the light sensors' housings" in findings[0].detail


def test_a_range_that_can_reach_a_housing_is_refused():
    """Over the declared range, as check 8 always reasons: a target an experimenter
    can slide into the corner is refused before anyone does."""
    trial = _showing(
        (P("x"), -17.0), params=[Param("x", unit="deg", low=-29.0, high=0.0)]
    )

    assert [f.code for f in check(trial, geometry=DIRECT)] == ["stimulus-off-screen"]
    assert check(_showing((P("x"), 0.0), trial.params), geometry=DIRECT) == []


def test_direct_view_shows_what_the_stereoscopes_mask_stops():
    """The reference detection tasks' ±16°, which the interim narrowed to ±12° for the
    stereoscope. Direct view takes it; the mask refuses it, and says which field."""
    trial = _showing((P("ecc"), 0.0), params=[Param("ecc", unit="deg", low=-16.0, high=16.0)])

    assert check(trial, geometry=DIRECT) == []
    (finding,) = check(trial, geometry=GEOMETRY)
    assert finding.code == "stimulus-off-screen"
    assert "±12.0° × ±12.0° stereoscope field" in finding.detail


def test_the_mask_refuses_what_the_bare_viewport_would_show():
    """Held to the rig's field, not the optics': 11.5° puts the left eye's image at
    12.95°: inside the viewport's ±13.15° and behind the mask."""
    viewport = Geometry.stereoscope(
        panel_width_cm=58.997, panel_height_cm=33.293, screen_distance_cm=50.0, half_ipd_cm=1.6
    )

    assert check(_showing((11.5, 0.0)), geometry=viewport) == []
    assert [f.code for f in check(_showing((11.5, 0.0)), geometry=GEOMETRY)] == [
        "stimulus-off-screen"
    ]


# ---------------------------------------------------------------------------
# Check 8 fails closed: every value a parameter offers, and every Update
# (XC-036 to XC-038, carried from direct view part 1's final review)
# ---------------------------------------------------------------------------


def _off(trial, geometry=GEOMETRY) -> list:
    return [f for f in check(trial, geometry=geometry) if f.code == "stimulus-off-screen"]


def test_a_whole_position_parameter_is_checked_at_every_point_it_offers():
    """XC-036: `Stimulus(at=P("pos"))` crashed check 8 with a `TypeError`, indexing a
    parameter as if it were a pair, and would have crashed `taskd`'s load the day it
    passed a geometry. A position chosen among points is checked at each of them."""
    near = [Param("pos", unit="deg", choices=((0.0, 0.0), (5.0, -5.0)))]
    far = [Param("pos", unit="deg", choices=((0.0, 0.0), (30.0, 0.0)))]

    assert _off(_showing(P("pos"), near)) == []
    (finding,) = _off(_showing(P("pos"), far))
    assert "pos" in finding.detail
    assert f"{30.0 + GEOMETRY.vergence_half_deg:.1f}" in finding.detail


def test_a_whole_position_parameter_that_offers_no_points_is_refused():
    """A range, or choices that are not (x, y) points, names no place check 8 can
    test. It cannot be proved on screen, so it is refused rather than passed."""
    for param in (
        Param("pos", unit="deg", low=0.0, high=1.0),
        Param("pos", unit="deg", choices=(1.0, 2.0)),
    ):
        (finding,) = _off(_showing(P("pos"), [param]))
        assert "cannot be bounded" in finding.detail, param


def test_check_8_and_the_console_read_a_whole_position_settings_choices_alike():
    """XC-401's second fix round (N1): check 8 and the console read a setting's choices through
    one function, `task.is_point`. `[x, y]` lists are points to both, checked at each; a pair of
    words is a point to neither, which check 8 refuses as unbounded and the console shows as
    written (`review.declares_position`)."""
    from wl_xcon.review import declares_position

    listed = Param("pos", unit="deg", choices=([0.0, 0.0], [30.0, 0.0]))
    worded = Param("pos", unit="deg", choices=(("a", "b"), ("c", "d")))

    (finding,) = _off(_showing(P("pos"), [listed]))
    (refused,) = _off(_showing(P("pos"), [worded]))

    assert f"{30.0 + GEOMETRY.vergence_half_deg:.1f}" in finding.detail
    assert "cannot be bounded" in refused.detail
    assert declares_position(listed.choices) and not declares_position(worded.choices)


def test_a_coordinate_declared_by_choices_is_checked_at_every_choice():
    """XC-038: a coordinate chosen among values was read as 0, the one place every
    field contains, so a choice of 30 degrees passed."""
    assert _off(_showing((P("x"), 0.0), [Param("x", unit="deg", choices=(0.0, 5.0))])) == []
    (finding,) = _off(_showing((P("x"), 0.0), [Param("x", unit="deg", choices=(0.0, 30.0))]))
    assert f"{30.0 + GEOMETRY.vergence_half_deg:.1f}" in finding.detail


def test_a_coordinate_with_no_two_sided_range_is_refused_rather_than_read_as_zero():
    """XC-038: no range, half a range, or no declaration at all can each be dialled
    anywhere, and each was read as 0. Undeclared is also `undeclared-parameter`'s to
    report; check 8 refuses what it cannot bound either way."""
    for params in ([Param("x", unit="deg")], [Param("x", unit="deg", low=-5.0)], []):
        (finding,) = _off(_showing((P("x"), 0.0), params))
        assert "'x'" in finding.detail and "cannot be bounded" in finding.detail, params


def test_a_disparity_declared_by_choices_is_checked_at_every_choice():
    """XC-038's disparity half. 3 degrees of near disparity at 10 puts the left eye's
    image past the mask."""
    safe = [Param("d", unit="deg", choices=(0.0, 0.4))]
    wide = [Param("d", unit="deg", choices=(0.0, -3.0))]

    assert _off(_showing((10.0, 0.0), safe, disparity=P("d"))) == []
    assert len(_off(_showing((10.0, 0.0), wide, disparity=P("d")))) == 1


def test_an_array_radius_declared_by_choices_is_checked_at_every_choice():
    """An object ring whose radius is chosen among values reaches as far as the
    largest; read as 0, it was only ever its centre."""
    ring = [Param("r", unit="deg", choices=(4.0, 20.0))]

    assert len(_off(_showing((0.0, 0.0), ring, looks=Array(radius=P("r"))))) == 1


def _searching(params, n, target, *named) -> Trial:
    """An array of `n` objects on a ring 8° out, its target the one `target` indexes, and a state
    holding each object window in `named`."""
    return Trial(
        start="search",
        params=list(params),
        windows=[ObjectWindows(of="search", radius=1.0)],
        states=[State("search", enter=[Show(Stimulus("search", at=(0.0, 0.0), looks=Array(
            n=n, radius=8.0, target=target, looks=LIT, among=LIT)))], go=[
            *(On(Hold(name, 0.1), Outcome.CORRECT) for name in named),
            On(SaccadeTo("search.target"), Outcome.CORRECT),
            On(After(1.0), Outcome.NO_RESPONSE),
        ])],
    )


def _finding(trial, code):
    return [f for f in check(trial) if f.code == code]


def test_an_arrays_target_and_a_correlation_are_read_over_their_choices_and_one_bound_never_as_zero():
    """Task 10's review, fix round 2: `_widest` read a setting with no two-sided range -- one
    bound, or choices -- as 0 to 0. A target index chosen from 0 and 5 of four objects, one with
    no highest, and a correlation chosen from 0.5 and 2 each passed at load, and each breaks a
    trial; a set size chosen from 4 and 8 was refused, read as no objects. Each is read over
    its choices, or over what its undeclared side can reach (`_span`)."""
    (chosen,) = _finding(_searching([Param("t", unit="index", choices=(0, 5))], 4, P("t")),
                         "target-outside-array")
    (endless,) = _finding(_searching([Param("t", unit="index", low=0)], 4, P("t")),
                          "target-outside-array")
    stereogram = replace(_task(Show(Stimulus("rds", at=(0.0, 0.0), looks=RDS(correlation=P("c"))))),
                         params=[Param("c", unit="r", choices=(0.5, 2.0))])

    assert "with a target index reaching 5;" in chosen.detail
    assert "with a target index with no declared highest;" in endless.detail
    assert _finding(_searching([Param("n", unit="objects", choices=(4, 8))], P("n"), 0),
                    "target-outside-array") == []
    (correlation,) = _finding(stereogram, "impossible-correlation")
    assert "whose correlation reaches 2;" in correlation.detail


def test_an_object_the_task_names_is_declared_when_the_set_size_can_reach_it():
    """Task 10's review, fix round 2: a set size with no highest was read as 0 objects, so an
    object the task names was undeclared; it can be any number, so every object index is one.
    One past the highest declared stays undeclared. **Only the objects the task names are
    listed**: every index up to the highest set size was, so a value sent past its range cost as
    many names as it was large, inside the widened check between two trials."""
    endless = [Param("n", unit="objects", low=2)]
    six = [Param("n", unit="objects", low=2, high=6)]
    twelve = [Param("n", unit="objects", low=2, high=12)]

    assert _finding(_searching(endless, P("n"), 0, "search.7"), "undeclared-window") == []
    assert _finding(_searching(six, P("n"), 0, "search.5"), "undeclared-window") == []
    (past,) = _finding(_searching(six, P("n"), 0, "search.6"), "undeclared-window")
    assert "'search.6'" in past.detail
    # Named exactly as a trial names its windows, or none: `search.05` is not `search.5`.
    assert len(_finding(_searching(six, P("n"), 0, "search.05"), "undeclared-window")) == 1
    assert _declared_window_names(_searching(twelve, P("n"), 0, "search.5")) == {
        "search.target", "search.distractor", "search.5"}


def _scoring_both(fix: Window, target: Window, params: list) -> Trial:
    """One state scoring a fixation window and a target window at once."""
    return Trial(
        start="wait",
        params=params,
        windows=[fix, target],
        states=[State("wait", enter=[Show(Stimulus("fix", at=(0.0, 0.0), looks=LIT))], go=[
            On(Entered("target"), Outcome.CORRECT),
            On(Entered("fix"), Outcome.WRONG_TARGET),
            On(After(1.0), Outcome.NO_RESPONSE),
        ])],
    )


def _overlap(trial) -> list:
    return [f for f in check(trial) if f.code == "overlapping-windows"]


def test_windows_whose_position_ranges_overlap_on_one_axis_are_found_between_the_corners():
    """Task 10's review, I2: the least distance between two windows was taken over the corners
    of their position ranges. A target 2° in radius over x 4-16° and y ±8° comes within 4° of a
    fixation window 3° in radius, at (4, 0) -- inside their summed 5° -- while its nearest corners
    are 8.9° away. Per axis, the distance between the ranges, 0 where they overlap: a warning at
    load (XC-352's A8)."""
    params = [Param("target_x", unit="deg", low=4.0, high=16.0),
              Param("target_y", unit="deg", low=-8.0, high=8.0)]
    trial = _scoring_both(Window("fix", at=(0.0, 0.0), radius=3.0, on="fix"),
                          Window("target", at=(P("target_x"), P("target_y")), radius=2.0, on="fix"),
                          params)

    (warning,) = _overlap(trial)

    assert warning.is_warning
    assert "which can come within 4.00° while their radii sum to 5.00°" in warning.detail
    assert _overlap(replace(trial, windows=[
        Window("fix", at=(0.0, 0.0), radius=1.0, on="fix"), trial.windows[1]])) == []


def test_a_window_setting_with_one_bound_is_read_without_the_other_never_as_zero():
    """Task 10's review, I2: a setting with one bound was left out of the ranges and read as 0,
    so it could never reach another window. A position's missing bound leaves that side
    unbounded, and a radius' missing highest leaves it any size, so an overlap cannot be ruled
    out and is warned of; a radius' missing lowest is 0."""
    target = Window("target", at=(P("target_x"), 0.0), radius=P("target_window"), on="fix")
    fix = Window("fix", at=(10.0, 0.0), radius=1.0, on="fix")

    def declared(*params):
        return _overlap(_scoring_both(fix, target, list(params)))

    # `target_x` up to 16° alone reaches 10°, where the fixation window is.
    (reaching,) = declared(Param("target_x", unit="deg", high=16.0),
                           Param("target_window", unit="deg", low=0.5, high=2.0))
    assert "which can come within 0.00°" in reaching.detail
    # A radius from 0.5° up, with no highest: any size, so any two windows can overlap.
    (any_size,) = declared(Param("target_x", unit="deg", low=-16.0, high=-4.0),
                           Param("target_window", unit="deg", low=0.5))
    assert "while a radius has no declared highest" in any_size.detail
    # Up to 2° alone: from 0, and 14° away it overlaps nothing.
    assert declared(Param("target_x", unit="deg", low=-16.0, high=-4.0),
                    Param("target_window", unit="deg", high=2.0)) == []


def test_an_appearance_parameter_is_checked_at_each_appearance_it_offers():
    """An appearance is a parameter too (S1a §4), and one of its choices may be an
    object ring. Check 8 looked only at a literal `Array`, so a ring offered as a choice
    was never measured."""
    looks = [Param("looks", unit="appearance", choices=(LIT, Array(radius=20.0)))]
    small = [Param("looks", unit="appearance", choices=(LIT, Array(radius=4.0)))]

    assert _off(_showing((0.0, 0.0), small, looks=P("looks"))) == []
    assert len(_off(_showing((0.0, 0.0), looks, looks=P("looks")))) == 1


def test_a_corrugation_is_checked_at_both_ends_of_its_amplitude():
    """The form was evaluated at each parameter's upper bound only, so an amplitude
    ranging over [-8, 0.1] was measured as 0.1. Its depth reaches 8."""
    lopsided = [Param("amp", unit="deg", low=-8.0, high=0.1)]
    patch = RDS(form=Corrugation(sf=0.5, amplitude=P("amp")))

    assert len(_off(_showing((10.0, 0.0), lopsided, looks=patch))) == 1


def test_a_corrugation_whose_amplitude_cannot_be_bounded_is_refused():
    """A form over a parameter the check cannot bound fell back to no depth at all."""
    chosen = [Param("amp", unit="deg", choices=(0.1, 8.0))]
    unranged = [Param("amp", unit="deg")]
    patch = RDS(form=Corrugation(sf=0.5, amplitude=P("amp")))

    assert len(_off(_showing((10.0, 0.0), chosen, looks=patch))) == 1
    (finding,) = _off(_showing((10.0, 0.0), unranged, looks=patch))
    assert "cannot be bounded" in finding.detail


def _updating(*updates, params=(), at=(0.0, 0.0)) -> Trial:
    """`s` shown at `at`, then each update in a state of its own, in order."""
    names = ["show"] + [f"update{i}" for i in range(len(updates))]
    nexts = names[1:] + [Outcome.CORRECT]
    return Trial(
        start="show",
        params=list(params),
        states=[
            State(
                name,
                enter=[Show(Stimulus("s", at=at, looks=LIT))] if name == "show" else [updates[i - 1]],
                go=[On(After(1.0), after)],
            )
            for i, (name, after) in enumerate(zip(names, nexts))
        ],
    )


def test_an_update_that_moves_a_stimulus_off_screen_is_refused():
    """XC-037: `Update(at=...)` escaped check 8, so a stimulus shown legally could be
    moved off the panel one state later and nothing said so."""
    assert _off(_updating(Update("s", at=(5.0, 0.0)))) == []
    (finding,) = _off(_updating(Update("s", at=(30.0, 0.0))))
    assert "'update0'" in finding.detail


def test_an_update_over_a_parameter_is_checked_across_its_range():
    ranged = [Param("x", unit="deg", low=-30.0, high=0.0)]

    assert len(_off(_updating(Update("s", at=(P("x"), 0.0)), params=ranged))) == 1


def test_an_update_that_adds_disparity_is_refused_when_it_takes_one_eye_off_screen():
    """XC-037's disparity half: the same 2 degrees of near disparity at 10 that a `Show`
    is refused for, arriving by `Update`."""
    assert len(_off(_updating(Update("s", disparity=-2.0), at=(10.0, 0.0)))) == 1


def test_an_update_that_turns_a_stimulus_into_a_wide_ring_is_refused():
    assert len(_off(_updating(Update("s", looks=Array(radius=20.0))))) == 1


def test_two_updates_that_are_each_safe_are_checked_together():
    """Moving to 10 is legal and so is 2 degrees of near disparity at the centre; after
    both, the left eye's image is past the mask. An update leaves every property it does not
    set as an earlier `Show` or `Update` left it, so each is checked against those."""
    move = Update("s", at=(10.0, 0.0))
    deepen = Update("s", disparity=-2.0)

    assert _off(_updating(move)) == []
    assert _off(_updating(deepen)) == []
    assert len(_off(_updating(move, deepen))) >= 1


# ---------------------------------------------------------------------------
# Which setup a task is written for (direct-view spec §3)
# ---------------------------------------------------------------------------


def _task(*enter, view="either", params=()) -> Trial:
    """One state that shows a plain disc, then does `enter`, then ends."""
    return Trial(
        start="show",
        view=view,
        params=list(params),
        states=[
            State(
                "show",
                enter=[Show(Stimulus("s", at=(0.0, 0.0), looks=LIT)), *enter],
                go=[On(After(1.0), Outcome.CORRECT)],
            ),
        ],
    )


def test_a_task_is_either_until_it_says_otherwise():
    """The default is safe because check 8 runs against whichever setup the session
    chose -- once direct view part 2 passes the session's geometry; until then only
    the tests run it -- so an undeclared task in the stereoscope is held to the
    mask."""
    assert _task().view == "either"
    assert check(_task(), geometry=DIRECT) == []
    assert check(_task(), geometry=GEOMETRY) == []


def test_disparity_needs_a_task_that_declares_the_stereoscope():
    """"Two side-by-side images on an unmirrored screen are not a stimulus." Refused
    with or without a geometry: it is the task's content, not the session's."""
    shifted = Update("s", disparity=0.4)

    (finding,) = check(_task(shifted))
    assert finding.code == "needs-stereoscope"
    assert "gives 's' disparity" in finding.detail
    assert "view='either'" in finding.detail
    assert [f.code for f in check(_task(shifted, view="direct"))] == ["needs-stereoscope"]
    assert check(_task(shifted, view="stereoscope")) == []


def test_a_disparity_parameter_counts_when_its_range_can_leave_zero():
    """Over the declared range, as every range check here: a disparity an
    experimenter can dial in is disparity."""
    ranged = [Param("d", unit="deg", low=-0.5, high=0.5)]
    pinned = [Param("d", unit="deg", low=0.0, high=0.0)]

    assert [f.code for f in check(_task(Update("s", disparity=P("d")), params=ranged))] == [
        "needs-stereoscope"
    ]
    assert check(_task(Update("s", disparity=P("d")), params=pinned)) == []


def test_a_disparity_parameter_declared_by_choices_counts():
    """Review I1(a): a disparity parameter with no `low`/`high` -- declared by
    `choices` instead -- is not the `(0, 0)` `_widest` fell back to for an
    undeclared range (it is gone since Task 10's review, fix round 2). `taskd` would
    accept any listed choice, so the checker must
    count the non-zero ones as stereo content too."""
    choices = [Param("d", unit="deg", choices=(-0.4, 0.0, 0.4))]
    pinned = [Param("d", unit="deg", choices=(0.0,))]

    assert [f.code for f in check(_task(Update("s", disparity=P("d")), params=choices))] == [
        "needs-stereoscope"
    ]
    assert check(_task(Update("s", disparity=P("d")), params=pinned)) == []


def test_a_shown_stereogram_or_one_a_parameter_can_choose_needs_the_stereoscope():
    """A random-dot stereogram has no content but its disparity. One reachable only
    through a parameter's choices is as real as one written into a `Show`."""
    shown = _task(Show(Stimulus("rds", at=(0.0, 0.0), looks=RDS())))
    chosen = _task(params=[Param("looks", unit="appearance", choices=(RDS(),))])
    updated = _task(Update("s", looks=RDS()))

    for trial in (shown, chosen, updated):
        (finding,) = check(trial)
        assert finding.code == "needs-stereoscope"
        assert "random-dot stereogram" in finding.detail


def test_a_stereogram_inside_an_arrays_looks_or_among_needs_the_stereoscope():
    """Review I1(b): `_appearances` reports the `Array` itself, not the `RDS`
    nested in its `looks`/`among` -- so an array of stereograms in an "either" task
    must still be found, whichever slot carries the `RDS`."""
    as_looks = _task(Show(Stimulus("arr", at=(0.0, 0.0), looks=Array(looks=RDS(), among=LIT))))
    as_among = _task(Show(Stimulus("arr", at=(0.0, 0.0), looks=Array(looks=LIT, among=RDS()))))

    for trial in (as_looks, as_among):
        (finding,) = check(trial)
        assert finding.code == "needs-stereoscope"
        assert "random-dot stereogram" in finding.detail


def test_a_stimulus_shown_to_one_eye_needs_the_stereoscope():
    """Plan decision: an unmirrored screen shows both eyes one image, so a stimulus
    for one eye is the same impossibility as disparity -- by `Show` or by `Update`."""
    left = _task(Show(Stimulus("left", at=(2.0, 0.0), eye="left", looks=LIT)))
    right = _task(Update("s", eye="right"))

    assert [f.detail.split(",")[0] for f in check(left)] == [
        "state 'show' shows 'left' to the left eye only"
    ]
    assert [f.code for f in check(right)] == ["needs-stereoscope"]
    assert check(_task(Update("s", eye="both"))) == []


def test_a_task_written_for_one_setup_is_a_warning_in_the_other_naming_both():
    """Spec §3: "a stereoscope task in direct view, or a direct task in the stereoscope".
    **A warning, not a refusal, when it shows nothing that needs each eye its own image**
    (XC-352's A12; the PI, 2026-10-11): it runs, and the warning says what the other setup
    changes. The field check still holds it to the setup it runs in."""
    (in_direct,) = check(_task(view="stereoscope"), geometry=DIRECT)
    (in_stereoscope,) = check(_task(view="direct"), geometry=GEOMETRY)

    assert in_direct.code == in_stereoscope.code == "wrong-setup"
    for warning in (in_direct, in_stereoscope):
        assert (warning.blocking, warning.accepted_in) == (False, SESSION_KINDS)
    assert "written for 'stereoscope'" in in_direct.detail
    assert "checked against 'direct'" in in_direct.detail
    assert "both eyes see the whole panel" in in_direct.detail
    assert "written for 'direct'" in in_stereoscope.detail
    assert "checked against 'stereoscope'" in in_stereoscope.detail
    assert "each eye sees its own half of the panel, inside the ±12° mask" in in_stereoscope.detail
    assert check(_task(view="direct"), geometry=DIRECT) == []
    assert check(_task(view="stereoscope"), geometry=GEOMETRY) == []


@pytest.mark.parametrize("shown", [
    Show(Stimulus("d", at=(1.0, 0.0), looks=LIT, disparity=0.2)),
    Show(Stimulus("l", at=(1.0, 0.0), looks=LIT, eye="left")),
    Show(Stimulus("p", at=(0.0, 0.0), looks=LIT, at_left=(1.0, 0.0), at_right=(-1.0, 0.0))),
    Update("s", at_left=(1.0, 0.0), at_right=(-1.0, 0.0)),
], ids=["a disparity", "one eye", "a position per eye", "a position per eye by an update"])
def test_a_stereoscope_task_that_shows_each_eye_its_own_image_is_refused_in_direct_view(shown):
    """What an unmirrored screen cannot show stays refused (XC-352's A12: "`needs-stereoscope`
    and the field check still refuse"): both eyes would see both images, so the record would
    not describe what was shown. A position per eye given by an `Update` too (Task 3's review,
    minor: without its case, `_per_eye_content`'s `Update` branch could go and the suite pass,
    and such a task would run in direct view with a warning, failing mid-trial)."""
    (refusal,) = check(_task(shown, view="stereoscope"), geometry=DIRECT)

    assert refusal.code == "wrong-setup" and refusal.blocking
    assert "which an unmirrored screen cannot show" in refusal.detail


def test_a_stereoscope_task_with_a_background_per_eye_is_refused_in_direct_view():
    """Engine spec §4.4: each eye's own background is the stereoscope's; an unmirrored screen
    has one."""
    task = replace(_task(view="stereoscope"), background_left=Gray(10.0), background_right=Gray(20.0))

    (refusal,) = [f for f in check(task, geometry=DIRECT) if f.code == "wrong-setup"]

    assert refusal.blocking and "it gives each eye its own background" in refusal.detail


def test_without_a_geometry_the_setup_is_unchecked():
    """`geometry=None` still means unchecked (S1 §9 check 8): a task is not wrong for
    being checked without a rig."""
    assert check(_task(view="stereoscope")) == []
    assert check(_task(view="direct")) == []


def test_a_view_that_is_no_setup_is_refused():
    """`view="stereo"` is not a declaration. Read as either setup it would be checked
    against the wrong one; read as neither it would pass everything."""
    (finding,) = check(_task(Update("s", disparity=0.4), view="stereo"), geometry=DIRECT)

    assert finding.code == "unknown-view"
    assert "'stereo'" in finding.detail


# ---------------------------------------------------------------------------
# Check 8 on extent, not just centre, reaching a housing (Task 3 review)
# ---------------------------------------------------------------------------


def test_an_arrays_ring_reaching_a_housing_is_refused_even_though_its_centre_is_legal():
    """Task 3 review: check 8 already refuses a stimulus whose *extent* reaches a
    housing in direct view -- not only one whose centre sits under it. An `Array`'s
    object ring makes the point without disparity, which would also trip the new
    needs-stereoscope finding in direct view. On the PG32UCDM3 at 57 cm the housing's margin
    reaches 28.13° left and 15.90° down, so the centre sits at (-26.5°, -17°); (-25°, -16°),
    the centre on the PG27UCDM at 50 cm, leaves the ring 2° short of the housing."""
    centre = (-26.5, -17.0)
    assert DIRECT.can_show(*centre), "the centre alone is legal"
    assert check(_showing(centre), geometry=DIRECT) == []

    (finding,) = check(_showing(centre, looks=Array(radius=2.0, looks=LIT, among=LIT)), geometry=DIRECT)

    assert finding.code == "stimulus-off-screen"
    assert "direct field, less the light sensors' housings" in finding.detail


# --- XC-421 and XC-415: a position setting is refused at load when a choice is no position -------

def _unmeasurable(choice):
    return _off(_showing(P("pos"), [Param("pos", unit="deg", choices=(choice,))]))


_UNREAL = [
    Polar(float("inf"), 0.0), Polar(5.0, float("inf")), (float("inf"), 0.0),
    Polar(10**400, 0.0), (10**400, 0.0), Polar(5.0, 10**400),
    Polar(float("nan"), 0.0), (0.0, float("nan")),
]


@pytest.mark.parametrize("choice", _UNREAL)
def test_a_whole_position_choice_no_float_can_measure_is_refused_not_raised(choice):
    """XC-421: choices that are all points, one an infinity, a NaN or an integer past a float's
    range, raised a math error out of `check` (a NaN passed). It is refused as a choice that
    is not a point is, in a sentence naming the setting and the choice."""
    (finding,) = _unmeasurable(choice)
    assert "'pos'" in finding.detail and "cannot be bounded" in finding.detail
    assert "which no position can be" in finding.detail
    assert "Polar(" not in finding.detail and "10000000000" not in finding.detail


def _place_faults(trial) -> list:
    return [f for f in check(trial) if f.code == "bad-placement"]


def _windowed(at, params) -> Trial:
    trial = _showing((0.0, 0.0))
    return replace(trial, params=list(params), windows=[Window("w", at=at, radius=1.0, on="s")])


_WRONG_KINDS = [
    # (what a setting holds, the setting's choices, the words the sentence must hold)
    ("whole", (Polar(8.0, 0.0), 0.0), "That is not a position"),
    ("coordinate", (0.0, Polar(8.0, 0.0)), "That is a whole position, not a number of degrees"),
    ("eccentricity", (8.0, "far"), "That is not a number of degrees"),
    ("direction", (0.0, (1.0, 2.0)), "That is a whole position, not a number of degrees"),
]
_PART = {"whole": "position", "coordinate": "x coordinate", "eccentricity": "eccentricity",
         "direction": "direction"}


def _setting(kind, choices):
    param = Param("p", unit="deg", choices=choices)
    at = {"whole": P("p"), "coordinate": (P("p"), 0.0),
          "eccentricity": Polar(P("p"), 0.0), "direction": Polar(8.0, P("p"))}[kind]
    return at, [param]


@pytest.mark.parametrize("kind,choices,said", _WRONG_KINDS)
def test_a_window_whose_position_can_be_no_position_is_refused(kind, choices, said):
    """XC-415: such a window loaded clean and raised when first judged (`gaze._placed`). The
    sentence names the part the setting fills and the kind it must be (I1)."""
    at, params = _setting(kind, choices)
    (finding,) = _place_faults(_windowed(at, params))
    assert "window 'w'" in finding.detail and "'p'" in finding.detail
    assert f"its {_PART[kind]} is parameter" in finding.detail and said in finding.detail
    assert "Polar(" not in finding.detail


@pytest.mark.parametrize("kind,choices,said", _WRONG_KINDS)
def test_a_stimulus_shown_where_no_position_is_refused(kind, choices, said):
    """XC-415: raised in `screen.resolve` when the frame was drawn."""
    at, params = _setting(kind, choices)
    (finding,) = _place_faults(_showing(at, params))
    assert "state 'show' shows stimulus 's'" in finding.detail and "'p'" in finding.detail
    assert f"its {_PART[kind]} is parameter" in finding.detail and said in finding.detail


@pytest.mark.parametrize("kind,choices,said", _WRONG_KINDS)
def test_an_update_to_where_no_position_is_refused(kind, choices, said):
    at, params = _setting(kind, choices)
    (finding,) = _place_faults(_updating(Update("s", at=at), params=params))
    assert "state 'update0' updates stimulus 's'" in finding.detail and "'p'" in finding.detail
    assert f"its {_PART[kind]} is parameter" in finding.detail and said in finding.detail


def test_an_update_in_two_states_is_refused_once_for_each_naming_it():
    """M4: two identical sentences that named no state."""
    params = [Param("p", unit="deg", choices=((1.0, 0.0), 0.0))]
    found = _place_faults(_updating(Update("s", at=P("p")), Update("s", at=P("p")), params=params))
    assert sorted(f.detail.split(" updates")[0] for f in found) == [
        "state 'update0'", "state 'update1'"]


def test_an_arrays_position_setting_with_a_choice_no_position_is_refused():
    """XC-415: `Update("search", at=P("where"))` with a choice `0.0`, in a state no trial
    reaches, stopped the session when the world was built (XC-402)."""
    trial = _searching([Param("where", unit="deg", choices=((5.0, 0.0), 0.0))], 4, 0)
    trial = replace(trial, states=[*trial.states, State(
        "later", enter=[Update("search", at=P("where"))], go=[On(After(1.0), Outcome.CORRECT)])])
    (finding,) = _place_faults(trial)
    assert "state 'later' updates stimulus 'search'" in finding.detail and "'where'" in finding.detail


def test_a_per_eye_position_with_a_choice_no_position_is_refused():
    trial = _showing((0.0, 0.0), [Param("p", unit="deg", choices=((1.0, 0.0), 0.0))],
                     at_left=P("p"), at_right=(1.0, 0.0))
    (finding,) = _place_faults(replace(trial, view="stereoscope"))
    assert "left-eye" in finding.detail


@pytest.mark.parametrize("eye", ["left", "right"])
def test_an_updates_per_eye_position_with_a_choice_no_position_is_refused(eye):
    params = [Param("p", unit="deg", choices=((1.0, 0.0), 0.0))]
    sides = {"at_left": (1.0, 0.0), "at_right": (1.0, 0.0), f"at_{eye}": P("p")}
    (finding,) = _place_faults(replace(_updating(Update("s", **sides), params=params),
                                       view="stereoscope"))
    assert "updates stimulus 's'" in finding.detail and f"{eye}-eye" in finding.detail


def test_positions_that_are_all_positions_are_not_refused():
    """The rule refuses a kind of value no place takes, and nothing else."""
    ok = [Param("p", unit="deg", choices=(Polar(8.0, 0.0), (1.0, 2.0), [3.0, 4.0]))]
    assert _place_faults(_windowed(P("p"), ok)) == []
    assert _place_faults(_showing((P("p"), 0.0), [Param("p", unit="deg", choices=(1.0, 2))])) == []


# --- XC-415: a place whose setting can hold no value is refused at load -------------------------
# The PI, 2026-10-30, asked whether a run whose stimulus is placed by a setting nobody has given a
# value should refuse to start: "Refuse to start (Recommended)" ("A stimulus that cannot be drawn
# is a case where the run cannot proceed").

#: What each place is, and what a place with no value cannot be.
_NOUN = {"window": ("window", "judged"), "show": ("stimulus", "drawn"),
         "update": ("stimulus", "drawn")}
_SUBJECT = {"window": "window 'w'", "show": "state 'show' shows stimulus 's'",
            "update": "state 'update0' updates stimulus 's'"}
#: A choice each kind of place can take, beside `None`.
_SOME = {"whole": Polar(8.0, 0.0), "coordinate": 1.0, "eccentricity": 8.0, "direction": 0.0}


@pytest.mark.parametrize("kind", ["whole", "coordinate", "eccentricity", "direction"])
@pytest.mark.parametrize("place", ["window", "show", "update"])
def test_a_place_whose_setting_can_hold_no_value_is_refused_with_or_without_the_rigs_field(
        place, kind):
    """XC-415: a window, a stimulus or an update placed by a setting with `None` among its choices
    loaded clean -- a direction at every place, a window of every kind, and every place without the
    rig's field -- and raised where the place is read (`task.position_of`: `gaze._placed` as the
    window is judged, `screen.resolve` as the stimulus is drawn, `task.placements` as an array's
    world is built). It is refused at load, in one sentence naming the setting and the place, the
    same with the rig's field as without; check 8 leaves the choice to that sentence, so none says
    the place "cannot be bounded" (for a coordinate or an eccentricity it said the setting had no
    choices check 8 could measure)."""
    at, params = _setting(kind, (_SOME[kind], None))
    trial = {"window": lambda: _windowed(at, params), "show": lambda: _showing(at, params),
             "update": lambda: _updating(Update("s", at=at), params=params)}[place]()
    with pytest.raises(TypeError):
        position_of(at, {"p": None})  # how the place is read when it is judged or drawn
    noun, verb = _NOUN[place]
    for geometry in (None, GEOMETRY, DIRECT):
        found = [f for f in check(trial, geometry=geometry) if "'p'" in f.detail]
        assert [f.code for f in found] == ["bad-placement"], geometry
        (finding,) = found
        assert finding.detail.startswith(
            f"{_SUBJECT[place]}: its {_PART[kind]} is parameter 'p', which can be None, ")
        assert f"a {noun} placed by no value cannot be {verb}" in finding.detail
        assert finding.detail.endswith("remove None from 'p''s choices")
        assert "cannot be bounded" not in finding.detail


def test_an_arrays_position_whose_direction_can_hold_no_value_is_refused():
    """XC-415: `Update("search", at=Polar(5.0, P("where")))` with `None` among its choices loaded
    clean, and raised when the world was built (`task.placements`, XC-402)."""
    trial = _searching([Param("where", unit="deg", choices=(0.0, None))], 4, 0)
    trial = replace(trial, states=[*trial.states, State(
        "later", enter=[Update("search", at=Polar(5.0, P("where")))],
        go=[On(After(1.0), Outcome.CORRECT)])])
    with pytest.raises(TypeError):
        placements(trial, {"where": None})
    for geometry in (None, GEOMETRY, DIRECT):
        (finding,) = [f for f in check(trial, geometry=geometry) if "'where'" in f.detail]
        assert finding.code == "bad-placement"
        assert finding.detail.startswith(
            "state 'later' updates stimulus 'search': its direction is parameter 'where', which "
            "can be None, ")


def test_a_per_eye_position_whose_setting_can_hold_no_value_is_refused():
    trial = _showing((0.0, 0.0), [Param("p", unit="deg", choices=(0.0, None))],
                     at_left=Polar(8.0, P("p")), at_right=(1.0, 0.0))
    (finding,) = _place_faults(replace(trial, view="stereoscope"))
    assert "its left-eye direction is parameter 'p', which can be None" in finding.detail


@pytest.mark.parametrize("at", [P("p"), (P("p"), 0.0), Polar(P("p"), 0.0), Polar(8.0, P("p"))])
def test_a_setting_that_can_only_hold_no_value_is_refused_once_wherever_it_places(at):
    """`choices=(None,)`: nothing for check 8 to measure, a whole position, a coordinate, an
    eccentricity or a direction (`_points`, `_coordinates`, `_polar_sides`, since `_valued` leaves a
    setting whose every choice is `None` as it is), and one sentence for each place."""
    params = [Param("p", unit="deg", choices=(None,))]
    trial = replace(_showing(at, params),
                    windows=[Window("w", at=Polar(8.0, P("p")), radius=1.0, on="s")])
    for geometry in (None, GEOMETRY):
        found = [f for f in check(trial, geometry=geometry) if "'p'" in f.detail]
        assert sorted(f.detail.split(":")[0] for f in found) == [
            "state 'show' shows stimulus 's'", "window 'w'"], geometry
        assert {f.code for f in found} == {"bad-placement"}


def test_a_window_whose_coordinate_can_hold_no_value_is_not_also_warned_of_overlap():
    """The review of XC-415's fix, M1: two windows a state scores, `w` 5° from `v` but for its x
    coordinate's choice of `None`, were warned "can come within 0.00°" beside the refusal, the
    overlap check reading a coordinate with `None` among its choices as unbounded. It reads the
    choices that are values, as check 8 does; with (5.0, 6.0) it says nothing."""
    def scored(choices):
        return Trial(start="s", params=[Param("p", unit="deg", choices=choices)],
                     windows=[Window("w", at=(P("p"), 0.0), radius=1.0, on="t"),
                              Window("v", at=(0.0, 0.0), radius=1.0, on="t")],
                     states=[State("s", enter=[Show(Stimulus("t", at=(0.0, 0.0), looks=LIT))],
                                   go=[On(Hold("w", 0.1), Outcome.CORRECT),
                                       On(Hold("v", 0.1), Outcome.WRONG_TARGET),
                                       On(After(1.0), Outcome.NO_RESPONSE)])])

    assert check(scored((5.0, 6.0))) == []
    for geometry in (None, DIRECT):
        assert [f.code for f in check(scored((5.0, None)), geometry=geometry)] == ["bad-placement"]


def _array_by(field, choices) -> Trial:
    """`_searching`'s array of four on its 8° ring, its `field` the setting `q` with `choices`."""
    trial = _searching([Param("q", unit="x", choices=choices)], 4, 0)
    state = trial.states[0]
    stimulus = state.enter[0].stimulus
    looks = replace(stimulus.looks, **{field: P("q")})
    return replace(trial, states=[replace(state, enter=[
        replace(state.enter[0], stimulus=replace(stimulus, looks=looks))])])


_ARRAY_FIELDS = [("n", (4, None), "set size"), ("radius", (8.0, None), "ring radius"),
                 ("phase", (0.0, None), "phase"), ("target", (0, None), "target index")]


@pytest.mark.parametrize("field,choices,what", _ARRAY_FIELDS)
def test_an_arrays_field_whose_setting_can_hold_no_value_is_refused_once(field, choices, what):
    """The review of XC-415's fix, M2, within the PI's answer ("A stimulus that cannot be drawn is a
    case where the run cannot proceed"): an array's set size, ring radius, phase and target index
    place its objects, and one whose setting can hold no value cannot be drawn. It was refused at
    load only by sentences that misstated why -- a set size "as few as 0 objects" with "no declared
    highest", a target index "with no declared highest", a ring "cannot be bounded" with the rig's
    field and nothing without it, a phase as a bad block -- or not at all. It is refused in one
    sentence naming the setting and the array, the other checks reading the choices that are
    values."""
    trial = _array_by(field, choices)
    for geometry in (None, GEOMETRY, DIRECT):
        found = [f for f in check(trial, geometry=geometry) if f.blocking or "'q'" in f.detail]
        assert [f.code for f in found] == ["bad-placement"], geometry
        assert found[0].detail.startswith(
            f"state 'search' shows stimulus 'search': its {what} is parameter 'q', which can be "
            f"None, and an array whose objects are placed by no value cannot be drawn")
        assert found[0].detail.endswith("remove None from 'q''s choices")


@pytest.mark.parametrize("family", [False, True])
def test_a_windows_radius_whose_setting_can_hold_no_value_is_refused(family):
    """M2: a window sized by a setting with `None` among its choices loaded clean, and could not be
    judged; an array's object windows the same."""
    if family:
        trial = replace(_searching([Param("q", unit="deg", choices=(1.0, None))], 4, 0),
                        windows=[ObjectWindows(of="search", radius=P("q"))])
        subject = "the object windows of 'search': their radius"
    else:
        trial = replace(_windowed((0.0, 0.0), [Param("q", unit="deg", choices=(1.0, None))]),
                        windows=[Window("w", at=(0.0, 0.0), radius=P("q"), on="s")])
        subject = "window 'w': its radius"
    for geometry in (None, DIRECT):
        found = [f for f in check(trial, geometry=geometry) if f.blocking or "'q'" in f.detail]
        assert [f.code for f in found] == ["bad-placement"], geometry
        assert found[0].detail.startswith(
            f"{subject} is parameter 'q', which can be None, and a window sized by no value "
            f"cannot be judged")


_UNREAL_PARTS = [float("inf"), float("nan"), 10**400]


@pytest.mark.parametrize("bad", _UNREAL_PARTS)
@pytest.mark.parametrize("kind", ["whole", "coordinate", "eccentricity", "direction"])
@pytest.mark.parametrize("place", ["window", "show", "update"])
def test_a_choice_that_is_not_finite_is_refused_at_every_place_and_kind_without_raising(
        place, kind, bad):
    """M2: an infinity, a NaN or an integer past a float's range was refused only for a
    whole position at a stimulus under the rig's field; a window or a part of a position loaded
    clean and failed when drawn or judged (or was drawn at NaN)."""
    choice = {"whole": Polar(bad, 0.0), "coordinate": bad, "eccentricity": bad,
              "direction": bad}[kind]
    at, params = _setting(kind, ((1.0, 2.0) if kind == "whole" else 1.0, choice))
    trial = {"window": lambda: _windowed(at, params), "show": lambda: _showing(at, params),
             "update": lambda: _updating(Update("s", at=at), params=params)}[place]()
    found = [f for geometry in (None, GEOMETRY, DIRECT) for f in check(trial, geometry=geometry)
             if f.code == "bad-placement"]
    assert found and all(f.detail == found[0].detail for f in found)
    assert "'p'" in found[0].detail
    assert "finite" in found[0].detail or "no infinity" in found[0].detail
    assert "10000000000" not in found[0].detail


@pytest.mark.parametrize("at", [0.0, "center", Polar("far", 0.0), Polar(5.0, "up"), (None, 0.0),
                                (1.0, 2.0, 3.0)])
def test_a_literal_position_of_the_wrong_kind_is_refused_not_raised(at):
    """M3: raised out of check 8's sentence builder at a stimulus, loaded clean at a window."""
    for trial in (_showing(at), _windowed(at, ()), _updating(Update("s", at=at))):
        found = [f for geometry in (None, GEOMETRY) for f in check(trial, geometry=geometry)
                 if f.code == "bad-placement"]
        assert found, trial
        assert "which is not a" in found[0].detail


# --- Fix round 2 -------------------------------------------------------------------------------

_FREE = [Param("p", unit="deg", low=0.0, high=1.0), Param("p", unit="deg")]


@pytest.mark.parametrize("param", _FREE)
@pytest.mark.parametrize("place", ["window", "show", "update", "left", "update_right"])
def test_a_whole_position_placed_by_a_free_setting_is_refused_at_load(place, param):
    """XC-422: a free setting (no choices) can only hold a number, so a place that takes a whole
    position cannot run; no path outside code gives it a position."""
    trial = {"window": lambda: _windowed(P("p"), [param]),
             "show": lambda: _showing(P("p"), [param]),
             "update": lambda: _updating(Update("s", at=P("p")), params=[param]),
             "left": lambda: replace(_showing((0.0, 0.0), [param], at_left=P("p"),
                                              at_right=(1.0, 0.0)), view="stereoscope"),
             "update_right": lambda: replace(_updating(Update("s", at_right=P("p"),
                                                              at_left=(1.0, 0.0)), params=[param]),
                                             view="stereoscope")}[place]()
    for geometry in (None, GEOMETRY):
        found = [f for f in check(trial, geometry=geometry) if f.code == "bad-placement"]
        assert len(found) == 1, geometry
        assert "has no choices and can only hold a number" in found[0].detail
        assert "'p'" in found[0].detail


def test_a_free_setting_where_a_number_goes_is_not_refused():
    free = [Param("p", unit="deg", low=0.0, high=1.0)]
    for at in ((P("p"), 0.0), Polar(P("p"), 0.0), Polar(5.0, P("p"))):
        assert _place_faults(_windowed(at, free)) == []
        assert _place_faults(_showing(at, free)) == []


@pytest.mark.parametrize("at", [(1.0,), (1.0, 2.0, 3.0), "ab"])
def test_a_position_that_is_not_a_pair_is_refused_not_raised(at):
    """XC-272: `(1.0,)` raised `IndexError` in check 8, a triple passed, a string raised."""
    for trial in (_showing(at), _updating(Update("s", at=at)), _windowed(at, ())):
        for geometry in (None, GEOMETRY):
            assert [f for f in check(trial, geometry=geometry) if f.code == "bad-placement"], at


@pytest.mark.parametrize("at", [(float("inf"), 0.0), Polar(10**400, 0.0), (float("nan"), 0.0),
                                Polar(5.0, float("nan"))])
def test_a_literal_position_that_is_not_finite_is_refused_at_a_window_and_a_stimulus(at):
    for trial in (_windowed(at, ()), _showing(at)):
        for geometry in (None, GEOMETRY):
            found = [f for f in check(trial, geometry=geometry) if f.code == "bad-placement"]
            assert len(found) == 1 and "not a finite number of degrees" in found[0].detail, (
                trial, geometry)


def test_a_non_finite_choice_is_named_plainly_not_as_a_position_that_is_not_one():
    """R3: "which can be not a position: 1e+400° at 0°"."""
    params = [Param("p", unit="deg", choices=((1.0, 0.0), Polar(10**400, 0.0)))]
    found = [f.detail for f in check(_showing(P("p"), params), geometry=GEOMETRY)
             if f.code in ("bad-placement", "stimulus-off-screen")]
    assert len(found) == 2
    assert all("1e+400" in d and "can be not a position" not in d for d in found), found


def test_check_8_names_a_literal_wrong_kind_coordinate_as_a_value_not_a_setting():
    """R5: "'None' has neither a two-sided range nor choices"."""
    (found,) = _off(_showing((None, 0.0)))
    assert "its position holds None, which no position can" in found.detail
    assert "has neither" not in found.detail


def test_check_8_prints_a_literal_position_as_the_review_report_does():
    """R7: the sentence builder's tail, and a past-float integer as its magnitude."""
    assert "shows a stimulus at (1.00000e+400)" in _off(_showing(10**400))[0].detail
    assert "shows a stimulus at ('center')" in _off(_showing("center"))[0].detail


def test_two_scored_windows_with_a_coordinate_choice_past_a_float_are_refused_not_raised():
    """R6: `_intervals` raised `OverflowError` out of `check()`."""
    params = [Param("x", unit="deg", choices=(0.0, 10**400))]
    trial = _showing((0.0, 0.0))
    trial = replace(trial, params=params, windows=[
        Window("a", at=(P("x"), 0.0), radius=1.0, on="s"), Window("b", at=(5.0, 0.0), radius=1.0, on="s")],
        states=[replace(trial.states[0], go=[On(Hold("a", 0.1), Outcome.CORRECT),
                                             On(Hold("b", 0.1), Outcome.ABORT),
                                             On(After(1.0), Outcome.NO_RESPONSE)])])
    found = [f for f in check(trial) if f.code == "bad-placement"]
    assert found and "'x'" in found[0].detail


def test_a_per_eye_part_names_its_eye():
    """R8."""
    params = [Param("p", unit="deg", choices=(8.0, "far"))]
    for eye in ("left", "right"):
        sides = {"at_left": (1.0, 0.0), "at_right": (1.0, 0.0), f"at_{eye}": Polar(P("p"), 0.0)}
        trial = replace(_showing((0.0, 0.0), params, **sides), view="stereoscope")
        (found,) = _place_faults(trial)
        assert f"its {eye}-eye eccentricity is parameter" in found.detail


def test_an_after_time_past_a_float_is_not_raised_on_at_load():
    """`_finite` read an integer past a float's range with `math.isfinite`, which raises."""
    trial = Trial(start="a", params=[Param("t", unit="s", choices=(1.0, 10**400))],
                  states=[State("a", go=[On(After(P("t")), Outcome.CORRECT)])])
    assert isinstance(check(trial), list) and isinstance(check(trial, geometry=GEOMETRY), list)


# --- XC-423: a number no float holds finitely is refused where it is read, never raised on ------

#: An integer past a float's range, an infinity and a NaN, as a sentence names each (`_said`).
_NO_FLOAT = [(10**400, "1.00000e+400"), (float("inf"), "inf"), (float("nan"), "nan")]
_NO_FLOAT_IDS = ["past-float", "infinity", "nan"]


def _read_by_check_8(site: str, bad) -> Trial:
    """A stimulus whose disparity, or its array's ring radius, is setting `x`, offering `bad`; or
    placed by a coordinate setting whose highest is `bad`."""
    chosen = [Param("x", unit="deg", choices=(1.0, bad))]
    return {
        "disparity": lambda: _showing((0.0, 0.0), chosen, disparity=P("x")),
        "disparity written": lambda: _showing((0.0, 0.0), disparity=bad),
        "array radius": lambda: _showing((0.0, 0.0), chosen, looks=Array(
            radius=P("x"), looks=LIT, among=Disc(color=Gray(20.0)))),
        "coordinate highest": lambda: _showing(
            (P("x"), 0.0), [Param("x", unit="deg", low=0.0, high=bad)]),
    }[site]()


@pytest.mark.parametrize(("bad", "said"), _NO_FLOAT, ids=_NO_FLOAT_IDS)
@pytest.mark.parametrize("site", ["disparity", "disparity written", "array radius",
                                  "coordinate highest"])
def test_check_8_refuses_a_setting_that_can_be_no_finite_number_and_never_raises(site, bad, said):
    """XC-423: with the rig's field, check 8 raised `OverflowError` on a disparity or a ring radius
    choice of `10**400` (`_numbers`), and a math domain error on a ring of `inf`
    (`geometry.circle_extent_deg`); a NaN measured as nothing and passed. Each is refused,
    `stimulus-off-screen`, naming the setting and the value (`check._floats`); one written in,
    which raised out of `_disparity_is_zero` too (`_literal`), is said as the value it holds. A
    highest of `10**400` is refused as the setting is built (`Param`), so the coordinate's is an
    infinity or a NaN here."""
    if site == "coordinate highest" and isinstance(bad, int):
        with pytest.raises(ValueError, match="'x': its highest, 1.00000e[+]400, is past a float"):
            _read_by_check_8(site, bad)
        return
    trial = _read_by_check_8(site, bad)
    what = f"it holds {said}" if site == "disparity written" else f"'x' can be {said}"
    for geometry in (GEOMETRY, DIRECT):
        found = _off(trial, geometry)
        assert len(found) == 1, (geometry, found)
        assert (f"whose extent cannot be bounded: {what}, which is not a finite number, so it "
                f"cannot be proved inside") in found[0].detail, found[0]


@pytest.mark.parametrize(("bad", "said"), _NO_FLOAT, ids=_NO_FLOAT_IDS)
def test_an_opacity_that_can_be_no_finite_number_is_refused_and_never_raised(bad, said):
    """XC-423: an opacity choice of `10**400` raised `OverflowError` out of `check()`, with the
    rig's field or without (`_reach`, `_numbers`); an infinity was "outside [0, 1]" and a NaN too.
    Each is refused as no finite number, as written or among a setting's choices."""
    chosen = _showing((0.0, 0.0), [Param("x", unit="", choices=(1.0, bad))], opacity=P("x"))
    written = _showing((0.0, 0.0), opacity=bad)
    for trial, refusal in (
            (chosen, f"'s''s opacity can be {said} (parameter 'x'), which is not a finite number "
                     f"in [0, 1]"),
            (written, f"'s''s opacity is {said}, which is not a finite number in [0, 1]")):
        for geometry in (None, GEOMETRY):
            found = [f.detail for f in check(trial, geometry=geometry)
                     if f.code == "bad-placement"]
            assert found == [refusal], (geometry, found)


@pytest.mark.parametrize(("bad", "said"), _NO_FLOAT, ids=_NO_FLOAT_IDS)
def test_a_block_number_or_light_that_can_be_no_finite_number_is_refused_and_never_raised(
        bad, said):
    """XC-423, through the same reading (`_reach`): a size, a light and a background's light that
    can be `10**400` raised `OverflowError` out of `check()`, and one of an infinity or a NaN
    loaded clean. Refused `bad-block`, naming the field, the value and the setting."""
    chosen = [Param("x", unit="", choices=(1.0, bad))]
    # An infinite size names the whole screen's own shape (the review's m4; the PI's item 2, kept
    # a refusal): a NaN is no size at all.
    whole = "" if bad != bad else _WHOLE_SCREEN
    for trial, refusal in (
            (_showing((0.0, 0.0), chosen, looks=Disc(size=P("x"), color=Gray(40.0))),
             f"Disc.size can be {said} (parameter 'x'), which is not a finite number{whole}"),
            (_showing((0.0, 0.0), chosen, looks=Disc(color=Gray(P("x")))),
             f"Gray.cd_m2 can be {said} (parameter 'x'), which is not a finite number"),
            (replace(_showing((0.0, 0.0), chosen), background=Gray(P("x"))),
             f"Gray.cd_m2 can be {said} (parameter 'x'), which is not a finite number"),
            (_showing((0.0, 0.0), looks=Disc(size=bad, color=Gray(40.0))),
             f"Disc.size is {said}, which is not a finite number{whole}")):
        for geometry in (None, GEOMETRY):
            found = [f.detail for f in check(trial, geometry=geometry) if f.code == "bad-block"]
            assert found == [refusal], (refusal, geometry, found)
    # A Weber contrast on that background is refused as on black (`_black` fails closed), and the
    # fix it names says why, not that the setting has no range (`_background_fix`).
    from wl_xcon.photometry import Weber

    on = replace(_showing((0.0, 0.0), chosen, looks=Disc(contrast=Weber(0.5))),
                 background=Gray(P("x")))
    (black,) = [f.detail for f in check(on) if f.code == "weber-on-black"]
    assert f"give parameter 'x' finite numbers above 0: 'x' can be {said}" in black, black
    written = replace(_showing((0.0, 0.0), looks=Disc(contrast=Weber(0.5))), background=Gray(bad))
    (black,) = [f.detail for f in check(written) if f.code == "weber-on-black"]
    assert f"write the background's light as a finite number above 0: it holds {said}" in black


#: What a refusal of an infinite size adds: the shape that covers the whole screen.
_WHOLE_SCREEN = "; a light over the whole screen is the shape look.WholeScreen()"


@pytest.mark.parametrize("infinite", [math.inf, 10**400], ids=["infinity", "past-float"])
def test_an_infinite_size_or_envelope_is_refused_naming_the_whole_screen_shape(infinite):
    """The review's m4 and the PI's item 2 (the controller, 2026-11-07: keep the refusal): a disc
    of infinite size drew as a light over the whole screen, and a Gabor of infinite envelope as a
    grating with none; both are refused, and the sentence says how to write a light over the
    whole screen, `look.WholeScreen()`. A size below it, or a NaN, says nothing of it."""
    from wl_xcon import look
    from wl_xcon.photometry import Michelson
    from wl_xcon.task import Gabor

    said = "inf" if isinstance(infinite, float) else "1.00000e+400"
    for looks, field in ((Disc(size=infinite, color=Gray(40.0)), "Disc.size"),
                         (Gabor(sigma=infinite, contrast=Michelson(0.5)), "Gabor.sigma"),
                         (look.Look(shape=look.Circle(size=infinite),
                                    fill=look.Flat(color=Gray(40.0))), "Circle.size"),
                         (look.Look(shape=look.Ring(inner=0.5, outer=infinite),
                                    fill=look.Flat(color=Gray(40.0))), "Ring.outer")):
        trial = replace(_showing((0.0, 0.0), looks=looks), background=Gray(20.0))
        found = [f.detail for f in check(trial) if f.code == "bad-block"]
        assert found == [f"{field} is {said}, which is not a finite number{_WHOLE_SCREEN}"], found
    trial = _showing((0.0, 0.0), looks=Disc(size=-math.inf, color=Gray(40.0)))
    assert [f.detail for f in check(trial) if f.code == "bad-block"] == [
        "Disc.size is -inf, which is not a finite number"]


@pytest.mark.parametrize(("bad", "said"), _NO_FLOAT, ids=_NO_FLOAT_IDS)
def test_a_drift_direction_that_can_be_no_finite_number_is_refused_and_never_raised(bad, said):
    """XC-423: a grating's drift direction choice of `10**400` raised `OverflowError` out of
    `check()` (`_direction_faults`, which read the choices as floats itself); it is read through
    the one helper and refused, `bad-block`, saying so."""
    from wl_xcon import look
    from wl_xcon.photometry import Michelson

    trial = _showing((0.0, 0.0), [Param("x", unit="deg", choices=(90.0, bad))], looks=look.Look(
        shape=look.Circle(size=1.0),
        fill=look.SineGrating(sf=1.0, direction=P("x"), contrast=Michelson(0.5))))
    for geometry in (None, GEOMETRY):
        found = [f.detail for f in check(trial, geometry=geometry) if f.code == "bad-block"]
        assert found and found[0].startswith(
            f"SineGrating.direction is parameter 'x', which can be {said}, not a finite number; "
        ), (geometry, found)


# --- XC-273's fix round 1: a wait's seconds no trial can time (the review's I2) ---------------


def _waiting(guard) -> Trial:
    """One state whose second exit is `guard`, a window `w` at the center to hold."""
    return Trial(start="s", windows=[Window("w", at=(0.0, 0.0), radius=1.0, on="s")], states=[State(
        "s", enter=[Show(Stimulus("s", at=(0.0, 0.0), looks=LIT))],
        go=[On(After(2.0), Outcome.NO_RESPONSE), On(guard, Outcome.CORRECT)])])


@pytest.mark.parametrize(("guard", "said"), [
    (After("x"), "state 's' times out after 'x', which is not a number of seconds"),
    (After(None), "state 's' times out after None, which is not a number of seconds"),
    (After("1.0"), "state 's' times out after '1.0', which is not a number of seconds"),
    (Hold("w", "x"), "state 's' holds 'w' for 'x', which is not a number of seconds"),
    (After(True), "state 's' times out after True, which is not a number of seconds"),
    (After(math.nan), "state 's' times out after nan, which no trial can time"),
    (Hold("w", math.nan), "state 's' holds 'w' for nan, which no trial can time"),
], ids=["word", "none", "number-as-text", "hold-word", "bool", "nan", "hold-nan"])
def test_a_wait_whose_seconds_no_trial_can_time_is_refused_at_load(guard, said):
    """The review's I2: `After("x")` and `After(None)` made `check()` raise until `_span` read a
    literal that is no number as bounding nothing (XC-273), and then loaded clean, for the first
    trial to raise on (`run.run_trial` compares the elapsed time with it, a `TypeError`);
    `After("1.0")` and `Hold("w", "x")` loaded clean at the base too, and a NaN never fires. Each is
    refused, `bad-wait`, with the rig's field or without, and the check never raises."""
    for geometry in (None, GEOMETRY):
        found = [f for f in check(_waiting(guard), geometry=geometry) if f.code == "bad-wait"]
        assert len(found) == 1 and found[0].blocking, (geometry, found)
        assert found[0].detail.startswith(said), found[0]


@pytest.mark.parametrize("seconds", [math.inf, 10**400, 0.5, 2, P("t")],
                         ids=["infinity", "past-float", "float", "int", "setting"])
def test_a_wait_of_a_number_or_a_setting_is_not_refused_an_infinity_being_one_that_never_ends(
        seconds):
    """An infinity, written in, is a wait that never ends, read as one of any length (`_waits`;
    XC-423's fix round 1), never a `bad-wait`; nor is a number past a float's range, a number or a
    setting."""
    params = [Param("t", unit="s", choices=(0.5, 1.0))]
    for guard in (After(seconds), Hold("w", seconds)):
        trial = replace(_waiting(guard), params=params)
        assert "bad-wait" not in {f.code for f in check(trial)}, guard
        assert "bad-wait" not in {f.code for f in check(trial, geometry=GEOMETRY)}, guard


def test_the_preflight_fails_a_task_whose_wait_no_trial_can_time(tmp_path):
    """The review's I2, at a run's start: the reference detection task with its response timeout
    written as `After("3.0")` passed the pre-flight's task checks and raised in its first trial
    that reached the state; its task checks fail now, saying why."""
    from pathlib import Path

    from tasks.allocation import ALLOCATION
    from wl_xcon import preflight
    from wl_xcon.photometry import SRGB

    text = Path("tasks/fixation_detection.py").read_text()
    old = "                On(After(3.0), Outcome.NO_RESPONSE),"
    assert text.count(old) == 1
    path = tmp_path / "texted.py"
    path.write_text(text.replace(old, old.replace("3.0", '"3.0"')))

    item, loaded, _ = preflight.task(path, ALLOCATION, DIRECT, SRGB)

    assert loaded is not None and item.result == "fail", item
    assert "bad-wait: state 'verify' times out after '3.0', which is not a number of seconds" in (
        item.said), item
