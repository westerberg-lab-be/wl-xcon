"""Load-time checks (S1 §9). A task failing one that blocks is refused at load.

**Three severities** (`findings.Finding`): a refusal (`blocking`); a warning, acceptable in the
session kinds it names and asked once a session (engine spec §19.2); and a review note
(`blocking=False`, no kinds), which `wlx check` shows and no session refuses or asks. Since the
PI's rulings on XC-352 (2026-10-11: "warnings are more appropriate most of the time with an
explanation of why it may not be a good idea to use a value or follow a path you may think to
refuse. the experimenter needs free control most of the time"), dead code is a review note and a
task the rig can run but should perhaps not is a warning saying why; a refusal is kept for what
is unrunnable, undeclared or would make the record uninterpretable."""

from __future__ import annotations

import ast
import dataclasses
import heapq
import itertools
import math
import sys
from decimal import Decimal
from pathlib import Path
from statistics import NormalDist
from typing import NamedTuple

from wl_xcon.actor import TEXT_LIMIT
from wl_xcon.codes import FRAMEWORK_EVENTS, PROVISIONAL, TOKEN_EVENTS, Allocation
from wl_xcon.components import Registry
from wl_xcon.declarations import (
    BOUNDED, bounded_names, canonical, is_reward_setting, resolved,
)
from wl_xcon.findings import SESSION_KINDS, Finding
from wl_xcon.geometry import (
    VIEWS, Geometry, circle_extent_deg, least_separation_deg, polar_box_deg, polar_deg,
    ring_spacing_deg, separation_deg, shown_direction,
)
from wl_xcon.photometry import (
    CONE_COLORS,
    D65,
    DKL,
    HELD_STANDARD,
    MACAQUE_WITHOUT_SPECTRA,
    Calibration,
    Color,
    ColorSetLight,
    ConeContrast,
    Gray,
    background_cones,
    luminance_contrast,
    realize,
    realized,
    unrealizable,
    xyY,
)
from wl_xcon.run import LONGEST_TRIAL_S
from wl_xcon.saccade import HALF_WINDOW as SACCADE_HALF_WINDOW
from wl_xcon.saccade import Params as SaccadeParams
from wl_xcon.task import (
    kind_words,
    ANIMAL,
    ANSWERS,
    BETWEEN_GRAY,
    BETWEEN_TRIALS,
    BETWEEN_TRIALS_GRAY,
    EVERY_TASKS,
    FIXATION_SETTLE,
    TOKENS_DEBT_WARN_TRIALS,
    TOKENS_LOOK,
    TOKENS_MAX_BALANCE,
    BY_CONDITIONS,
    CHOSEN_BY,
    CHOSEN_PLACE,
    CLEAR_CUT,
    COUNTED,
    FOUND_BY,
    RDS,
    REPEATS,
    REWARD_KINDS,
    RIGHT,
    SAME,
    SPENT,
    After,
    Array,
    Balanced,
    Blank,
    Block,
    ByChance,
    ByCondition,
    ByCriterion,
    ByHand,
    BySchedule,
    ByStreak,
    CashOut,
    Condition,
    Constrained,
    Counting,
    Custom,
    Cyclic,
    Distribution,
    EndOfBlock,
    Entered,
    Exchange,
    Exited,
    EveryN,
    Factorial,
    FullRow,
    FullTask,
    Hide,
    Hold,
    HoldTouch,
    Listed,
    Mark,
    NoChoice,
    NonAging,
    ObjectWindows,
    Outcome,
    NOT_DIFFICULTY,
    P,
    PLACES,
    Param,
    Polar,
    Pool,
    Pour,
    Priming,
    Pulses,
    Random,
    Remembered,
    SaccadeOnset,
    SaccadeTo,
    Scaled,
    SequenceBalanced,
    Size,
    SIZED_LOOKS,
    SPECIAL_UNIT,
    Show,
    Special,
    Shuffled,
    Staircase,
    Steps,
    Stimulus,
    TASK_SIZES,
    TOKEN_SHAPES,
    Task,
    Token,
    TokenExchange,
    TokenLook,
    Tokens,
    Touched,
    Touching,
    Trial,
    TruncatedNormal,
    Untouched,
    Unchanged,
    Uniform,
    Update,
    Weighted,
    Window,
    WithReplacement,
    actions_of,
    array_actions,
    is_place,
    is_point,
    limit_reason,
    rewards_of,
    rule_at,
    section_of,
    set_light,
    shared_color_choices,
    size_at,
    sized_places,
    token_setting,
)
from wl_xcon.variation import (
    bounds_of, directions, expanded, generated, in_force, level_name, own_ranges, values_of,
)
from wl_xcon.welfare import Deployment


def check(
    trial: Trial,
    allocation: Allocation = PROVISIONAL,
    components: Registry | None = None,
    geometry: Geometry | None = None,
    calibration: Calibration | None = None,
    unstarted: frozenset[str] = frozenset(),
) -> list[Finding]:
    """One structure's load-time checks. `unstarted` names the settings with an open side and no
    start (`_at_start`), whose place is left to the run's start: check 8 says nothing of a place
    one of them leaves unbounded (the console settings design's §4), and the run's pre-flight
    judges it at the run's values (`preflight.laid_out`)."""
    # Every check but the placement refusal reads a placing setting's choices less `None`, which
    # that refusal says in its own sentence (`_valued`; XC-415).
    valued = _valued(trial)
    return (
        _unreachable_states(valued)
        + _unbounded_waits(valued)
        + _wait_kind_faults(valued)
        + _touch_membership(valued)
        + _by_hand_without_a_dot(valued)
        + _states_with_no_outcome_path(valued)
        + _shadowed_transitions(valued)
        + _unallocated_codes(valued, allocation)
        + _framework_codes(valued, allocation)
        + _undeclared_parameters(valued)
        + _custom_components(valued, components or Registry())
        + _offscreen_stimuli(valued, geometry, unstarted)
        + _unallocated_outcomes(valued, allocation)
        + _undeclared_windows(valued)
        + _uncoupled_windows(valued)
        + _display_faults(valued)
        + _windows_left_behind(valued)
        + _cyclopean_windows(valued)
        + _color_faults(valued, calibration)
        + _light_faults(valued)
        + _block_faults(valued)
        + _array_faults(valued)
        + _unbounded_set_sizes(valued)
        + _stereogram_faults(valued)
        + _eye_faults(valued)
        + _overlapping_windows(valued)
        + _unreachable_timeouts(valued)
        + _crowded_arrays(valued)
        + _unsized_windows(valued)
        + _sizeless_windows(valued)
        + _windows_inside_objects(valued)
        + _objects_touch(valued)
        + _answer_windows_reach(valued)
        + _view_faults(valued, geometry)
        + _placement_faults(valued)
        + _position_kind_faults(trial)
        + _two_spellings(valued)
        + _trial_display_faults(valued)
        + _holds_cut_short(valued)
    )


def check_task(
    task: Task,
    allocation: Allocation = PROVISIONAL,
    components: Registry | None = None,
    geometry: Geometry | None = None,
    calibration: Calibration | None = None,
    deployment: Deployment | None = None,
    source: Path | str | None = None,
    frame_period: float | None = None,
    *,
    engine: bool = False,
) -> list[Finding]:
    """The load-time checks of a task object (engine spec §3.5; engine build C1): each trial
    structure's own (`check`), named by its structure where the task has several (the engine C1
    plan's call 13), then what the task declares across them -- one set of settings and one setup,
    every setting's meaning (XC-288 §4.1), its reaction time and its choice (§4.3), a content its
    runs can record (§4.4), each structure's counting table (engine spec §16.1; engine build
    C2a), and its plans (§13; engine build C2b). **What a caller holds a task to is this**;
    `check` is one structure's part of it, and stays what a bare `Trial` is checked by.

    **Given the session's deployment**, a task that needs a fixed head is a warning in any but a
    head-fixed one, never a refusal (engine spec §20.1; XC-277; the PI, 2026-10-11); without one --
    `wlx check`, the review report -- nothing is said of it. **Given the file it was loaded
    from**, a position the file computes from `cos` and `sin` is a warning (`computed-position`;
    the PI, 2026-10-19).

    **What it draws** (engine build C3) is checked with its plans (`_draw_faults`), and a
    direction setting the rig alone writes, drawn in every block, is not warned
    `direction-outside-0-360` for the range it is declared in (`_drawn_directions`). **A trial no
    animal can get right** (engine build C3's spec §9; the PI, 2026-10-30, Q10) is refused at the
    task's starting values, in each condition of the plain run and of every plan, every draw's
    full range included (`_impossible_faults`, `impossible`). **An answer the settings let come
    inside the saccade detector's warm-up** is warned, at the task's starts and draws, counted in
    frames of `frame_period` (`FRAME_PERIOD` where none is named; XC-505, `answers_inside_warmup`).

    **Its reward declaration** (`task.Rewards`; XC-451, the reward structure plan's Task 2) is
    checked by `_reward_faults`. **`engine` says the task loads on the Rust trial engine**
    (ADR-0015), whose pacer pays pulses and a delay; false, as on every load until that engine
    runs tasks, a size in pulses or with a delay is refused naming it (the controller's ruling
    F5)."""
    several = len(task.structures) > 1
    # A structure's check reads a direction setting's declaration alone and knows nothing of
    # draws (the C3 plan's call 39).
    drawn = {(f"setting {name!r}",) for name in _drawn_directions(task)}
    findings: list[Finding] = []
    # **An open side is judged at the setting's start** (the console settings design's §4: every
    # limit that stays is hard, so a task leaves a side open where nothing cannot be), one with no
    # start left to the run's (`_at_start`); the task's own checks read its declarations as written.
    pinned, unstarted = _at_start(task)
    # **A light's saturation setting is judged at its start too** (the whole-build review of the
    # pop-out revision; the controller's ruling): the default gray point raises nothing at load,
    # and a saturation set live is judged where it is set (`laid_out`). **And a luminance setting
    # whose start the panel cannot show** is judged at its reachable top, warned of, and refused
    # only as a value (`_reachable_starts`; XC-494's rule).
    pinned = at_values(pinned, _saturation_starts(task))
    pinned, unreached = _reachable_starts(task, pinned, calibration)
    each: list[tuple[str, Finding]] = []
    for name, structure in pinned.structures.items():
        found = check(structure, allocation, components, geometry, calibration, unstarted)
        # **But a set size reads its declared highest**, which it must declare (the PI,
        # 2026-10-14, "Refuse at load"; the console settings design's §4: "a set size past the
        # array's places" is a limit that stands): held at its start, one with none would pass
        # and a console could send a set size the run stalls building (the builder's call).
        found += [finding for finding in _unbounded_set_sizes(_valued(task.structures[name]))
                  if not _among(finding, found)]
        for finding in found:
            if finding.code == "direction-outside-0-360" and finding.subjects in drawn:
                continue
            each.append((name, finding))
    findings = in_structures(each) if several else [finding for _, finding in each]
    return (
        findings
        + unreached
        + _structure_faults(task)
        + _unexplained_limits(task)
        + _whole_faults(task)
        + _group_faults(task)
        + _label_faults(task)
        + _ambiguous_color_choices(task)
        + _hidden_at_go(task)
        + _meaning_faults(task)
        + _reward_faults(task, engine)
        + _token_faults(task, engine)
        + _token_code_faults(task, allocation)
        + _every_tasks_faults(task)
        + _reaction_time_faults(task)
        + _choice_faults(task)
        + _hash_faults(task)
        + _color_set_names(task)
        + _head_faults(task, deployment)
        + _counting_faults(task)
        + _plan_faults(task)
        + _draw_faults(task)
        + _staircase_faults(task)
        + _unmade_steps(task)
        + _pool_faults(task)
        + _full_task_faults(task)
        + _special_faults(task)
        + _past_ring(task, {})
        + _impossible_faults(task)
        + _found_by_faults(task)
        + _condition_spellings(task)
        + answers_inside_warmup(task, None, frame_period)
        + ([] if source is None else _computed_positions(Path(source)))
    )


#: The findings a value outside its declared range is refused for when it newly causes them,
#: beside every finding that blocks: what the PI named as breaking the run (2026-10-11, XC-352's
#: D2: "refuse only what would break the run (off screen, windows colliding, colors unmakeable),
#: saying what"). Each is a warning at load, within the declared ranges, since his rulings on
#: A8, A9 and A20 the same day, and so is one that is about nothing new (`Finding.subjects`: the
#: same state and pair of windows, the same array, or the same thing asking for the same color
#: as the task wrote it, only larger -- never merely another appearance of the same type, Task
#: 10's review, I1); off screen (`stimulus-off-screen`) already blocks.
BREAKS_A_RUN = ("overlapping-windows", "crowded-array", "unrealizable-color")

#: The trial cap, as a `longer-than-declared` warning says it: the longest trial, five minutes at
#: the session's rate (`run.LONGEST_TRIAL_S`, `run_trial`'s `max_frames` since engine build C2a;
#: engine spec §6.8), where it was 100,000 frames, about 417 s at 240 Hz.
TRIAL_CAP = f"the longest trial ({LONGEST_TRIAL_S / 60:g} minutes)"

#: **The longest condition name a person can clear from the console** (the controller's ruling 5
#: and the C3 plan's call 36, 2026-10-30): a clear names its condition in at most the wire's
#: `link.TEXT_LIMIT` characters (`ClearOwed.condition`), which `actor.TEXT_LIMIT` restates and
#: `tests/test_actor.py` pins. A longer name, a generated one most likely, is warned at load,
#: `long-condition-name`.
CONDITION_NAME_LIMIT = TEXT_LIMIT
#: The longest condition name wl-preproc's main-sequence table groups trials under: a longer one's
#: trials are dropped from its group there (`wl_xsavefile/schema/main_sequence.py`'s
#: `_VARCHAR_LEN`, read 2026-10-30). Named in the same warning.
_GROUP_NAME_LIMIT = 255


def _among(finding: Finding, findings: list[Finding]) -> bool:
    """Whether `findings` holds one equal to `finding` and about the same things: `Finding`'s
    equality leaves `subjects` out, so two parts of a clip warning that name one light asked for
    by two written colors are equal, and are not the same part (Task 10's review, I1)."""
    return any(f == finding and f.subjects == finding.subjects for f in findings)


def in_structures(each: list[tuple[str, Finding]]) -> list[Finding]:
    """**One finding for each kind the structures of a task of several make alike** (XC-545):
    `each` is `(structure, finding)` in the order found; findings equal but for their structure
    -- the same code, detail, kinds and subjects -- are said once, in the place the first was,
    naming every structure it occurs in, `in structures 'search', 'target_absent': ...` (`in
    structure 'search': ...` where one alone makes it), and about each structure's subjects, each
    prefixed by its structure as before (`Finding.subjects`), so a later finding about one of them
    is still known (`taskd.Session._laid_out`). The default calibration's warnings, said five
    times by the pop-out's five structures until 2026-11-19, are said once each."""
    merged: list[tuple[Finding, list[str]]] = []
    for name, finding in each:
        for found, names in merged:
            if found == finding and found.subjects == finding.subjects:
                if name not in names:
                    names.append(name)
                break
        else:
            merged.append((finding, [name]))
    said = []
    for finding, names in merged:
        where = (f"in structure {names[0]!r}" if len(names) == 1 else
                 f"in structures {', '.join(repr(name) for name in names)}")
        said.append(dataclasses.replace(
            finding, detail=f"{where}: {finding.detail}",
            subjects=tuple(f"{name}: {subject}" for name in names
                           for subject in finding.subjects)))
    return said


def _saturation_starts(task: Task) -> dict:
    """**Each setting a color-set light's saturation is, at its start** (`check_task`): a number
    setting with a finite start, by name; none with choices, no start, or no such light."""
    from wl_xcon.declarations import color_set_lights

    params = {param.name: param for param in task.params}
    starts: dict = {}
    for light in color_set_lights(task):
        if not isinstance(light.saturation, P):
            continue
        param = params.get(light.saturation.name)
        if param is not None and not param.choices and _finite(param.start):
            starts[param.name] = param.start
    return starts


def _reachable_starts(task: Task, pinned: Task,
                      calibration: Calibration | None) -> tuple[Task, list[Finding]]:
    """**A luminance setting whose start `calibration` cannot show its color set at, not even the
    apex, but some lower value it allows can** (XC-494's rule, the PI's "warnings over refusals";
    the whole-build review of the pop-out revision, the controller's ruling on Task 7's concern 3:
    a panel too dim for the fixation point's 40 cd/m²): the load judges it at the panel's
    reachable top for the set (`reachable_top`, from the least it allows, its declared lowest or
    `DESATURATED_STEP`) and warns, `color-set-unreachable`, naming the top; a run starting at the
    start starts at the top instead, with a warning a person accepts (`in_reach`; the PI,
    2026-11-20, "Start at the brightest it can, warn"), and a value set live above the top is
    refused (`taskd.Session._impossible`). One no value the setting allows shows is left as
    it is, refused as a light (`_one_color`, `unrealizable-color`). Only a setting the load holds
    at its start (`_at_start`: an open side); one read over its declared range keeps the range's
    rule (`_within_reach`, `_desaturated_range`). At load, never in a frame."""
    from wl_xcon.declarations import color_set_lights

    if calibration is None:
        return pinned, []
    declared = {param.name: param for param in task.params}
    tops: dict = {}
    sets: dict = {}
    for light in color_set_lights(task):
        if not isinstance(light.luminance, P):
            continue
        param = declared.get(light.luminance.name)
        if (param is None or param.choices or not _finite(param.start) or param.start <= 0.0
                or (param.low is not None and param.high is not None)):
            continue
        start = float(param.start)
        least = float(param.low) if _finite(param.low) and param.low > 0.0 else DESATURATED_STEP
        if least >= start or reachable_top(light.colorset, calibration, start, start) is not None:
            continue
        top = reachable_top(light.colorset, calibration, least, start)
        if top is None:
            continue
        if param.name not in tops or top < tops[param.name]:
            tops[param.name] = top
        names = sets.setdefault(param.name, [])
        if light.colorset.name not in names:
            names.append(light.colorset.name)
    if not tops:
        return pinned, []
    name = calibration.id or calibration.measured_on
    findings = [Finding("color-set-unreachable", (
        f"calibration {name} cannot show color set{'s' if len(sets[setting]) > 1 else ''} "
        f"{', '.join(repr(one) for one in sets[setting])} at the start of setting {setting!r}, "
        f"{declared[setting].start:g} cd/m² of macaque luminance, not even the apex: this panel's "
        f"reachable top for it is about {top:.3g} cd/m², a run starting above that starts at it, "
        f"with a warning to accept, and a value set live above it is refused; the task is checked "
        f"at that top and runs at any value up to it"), blocking=False, accepted_in=SESSION_KINDS,
        subjects=tuple(f"color set {one!r}" for one in sets[setting]))
        for setting, top in tops.items()]
    return at_values(pinned, tops), findings


def _outside(param: Param, value: object) -> bool:
    """Whether `value` is a finite number outside the range `param` declares (a setting with
    choices has none)."""
    if param.choices or isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    if not _real(value):  # `math.isfinite(10**400)` raises (XC-423)
        return False
    return ((param.low is not None and value < param.low)
            or (param.high is not None and value > param.high))


def _waits(task: Task) -> tuple[set[str], float]:
    """The settings a trial waits on -- an `After`'s or a `Hold`'s seconds -- and the longest wait
    the task declares: the highest bound any of them declares, the largest number a choice
    setting among them offers, or its longest literal wait. **A wait setting with no highest
    that is a number can be any length** (Task 10's review, M1), so the longest is unbounded
    (`math.inf`) and no value of any wait is longer than one the task declares. **So is a wait it
    reads that is no finite number** -- an infinity, a NaN, an integer past a float's range, a
    choice, a highest or a wait written in (XC-423): `float(10**400)` raised out of
    `beyond_range`, and refusing because the longest "cannot be judged" turned every value
    outside its range, of any setting, from a warning into a refusal (its fix round 1, the
    review's I1), where the PI's rulings make one a warning (XC-352's D2; 2026-10-12)."""
    declared = {param.name: param for param in task.params}
    names: set[str] = set()
    longest = 0.0
    for structure in task.structures.values():
        for state in structure.states:
            for edge in state.go:
                if not isinstance(edge.guard, (After, Hold, HoldTouch)):
                    continue
                seconds = edge.guard.seconds
                if isinstance(seconds, P):
                    names.add(seconds.name)
                    param = declared.get(seconds.name)
                    if param is None:
                        continue  # refused at load (`_undeclared_parameters`)
                    if param.choices:
                        offered = [_seconds(c) for c in param.choices if _is_number(c)]
                        longest = max([longest, *offered])
                    elif _is_number(param.start) and param.high is None:
                        # **A wait with no highest counts by its start** (the console settings
                        # plan's Task 4; the planner's call): every limit that stays is hard
                        # since the PI's 2026-11-16 ruling, so a wait sets its highest only where
                        # a longer one cannot be, and the PI's 2026-10-12 warning compares a wait
                        # with the longest the task's own starting values give.
                        longest = max(longest, _seconds(param.start))
                    elif _is_number(param.high):
                        longest = max(longest, _seconds(param.high))
                    else:
                        longest = math.inf
                elif _is_number(seconds):
                    longest = max(longest, _seconds(seconds))
    return names, longest


def _seconds(number: object) -> float:
    """A wait's number as `_waits` reads it: itself, or without end (`math.inf`) for one that is no
    finite number, as a wait with no highest is (XC-423's fix round 1)."""
    return float(number) if _real(number) else math.inf


def widened(task: Task, values) -> Task:
    """`task` with each numeric setting's declared range stretched to take its number in
    `values`, every structure alike: what the load-time checks are run again against for a value
    outside its range (the PI, 2026-10-11, XC-352's D2). A setting with choices, a value that is
    no finite number, a name the task does not declare and a value inside its range leave its
    declaration as it is. A starting value stays: widening only extends a range, so the start
    `Param` held inside it is inside it still. **A side left open is closed at the start** (or at
    the value, with none), so the load's reading of an open range at its start (`_at_start`; the
    console settings plan's Task 4) does not hold it there: the value is what is judged."""
    def wide(param: Param) -> Param:
        value = values.get(param.name)
        if not _outside(param, value):
            return param
        low = value if param.low is not None and value < param.low else param.low
        high = value if param.high is not None and value > param.high else param.high
        other = param.start if _finite(param.start) else value
        return dataclasses.replace(param, low=min(value, other) if low is None else low,
                                   high=max(value, other) if high is None else high)

    return dataclasses.replace(task, structures={
        name: dataclasses.replace(structure, params=[wide(p) for p in structure.params])
        for name, structure in task.structures.items()
    })


def beyond_range(
    task: Task,
    values,
    allocation: Allocation = PROVISIONAL,
    components: Registry | None = None,
    geometry: Geometry | None = None,
    calibration: Calibration | None = None,
    deployment: Deployment | None = None,
) -> list[Finding]:
    """**A value outside its declared range** (the PI, 2026-10-11, XC-352's D2: "re-run the
    load-time checks with the range widened to the new value; accept with a warning that the task
    was not designed for it if nothing breaks; refuse only what would break the run (off screen,
    windows colliding, colors unmakeable), saying what"): for each, a warning, `outside-range`,
    and for a wait longer than any the task declares a second, `longer-than-declared` (`_waits`;
    the PI, 2026-10-12: "Allow, with a warning"), each accepted in every kind. Then each finding
    the task widened to them gives that the task as declared does not, saying which values
    caused it: **refused** when it blocks, or when it is one `BREAKS_A_RUN` names about something
    the declared task's findings are not (`Finding.subjects`); otherwise a warning, among them a
    value that only enlarges an overlap or a clip the task was accepted with at load. **And a
    set size above its highest whose objects would be drawn on one another is refused**,
    whatever the task was accepted with (`_overlapping_objects`; the final review's I1). Nothing
    when every value is inside its range. The declared ranges are what every load-time proof is
    made over (the checks "Reasoning over the whole parameter space" below), which proves a value
    inside them cannot break the task from the console and says nothing of one outside them, so
    the checks run again, widened to it, twice: at a run's start (`preflight.beyond`) and on a
    live edit (`Session.set`). **Since the console settings plan's Task 4 every declared bound is
    a hard limit** (the PI, 2026-11-16, "Hard limits only where impossible"): each value past one
    is refused first, `past-limit`, blocking, saying the limit's reason; the widened checks follow
    it, unchanged, and say nothing a person can act on (XC-516)."""
    declared = {param.name: param for param in task.params}
    outside = {name: value for name, value in values.items()
               if name in declared and _outside(declared[name], value)}
    if not outside:
        return []
    # **A wait longer than any the task declares is a warning**, one per wait (the PI, 2026-10-12,
    # on the plan's call 4: "Allow, with a warning"): stop, pause and the out-of-cage limit are
    # heard between trials, never inside one, until they are checked about once a second inside
    # a trial (WEL-11; engine spec §6.8; XC-373), when this sentence changes; the trial cap it
    # names is the longest trial, five minutes since engine build C2a (`TRIAL_CAP`).
    waits, longest = _waits(task)
    # **Every declared bound is a hard limit** (the console settings design's §4; the PI,
    # 2026-11-16, "Hard limits only where impossible"): a value past one is refused first, saying
    # the limit's reason (`task.limit_reason`), at a run's start (`preflight.beyond`) and live
    # (`Session.set`, through `_beyond_range`), each by its existing path.
    findings: list[Finding] = [_past_limit(declared[name], value)
                               for name, value in outside.items()]
    said = ", ".join(f"{name!r} at {value:g}" for name, value in outside.items())
    for name, value in outside.items():
        param = declared[name]
        # The bounds it declares, and only those (Task 10's review, M2): a setting with one bound
        # is outside it on that side.
        where = (f"outside the [{param.low}, {param.high}] the task declares"
                 if param.low is not None and param.high is not None
                 else f"above its declared {param.high}" if param.high is not None
                 else f"below its declared {param.low}")
        findings.append(Finding("outside-range", (
            f"{name!r} is {value:g} {param.unit}, {where}, so the task was not designed for it: "
            f"its load-time checks were proved only over its declared range, and were run again "
            f"with the range widened to {value:g}"), blocking=False, accepted_in=SESSION_KINDS))
        if name in waits and value > longest:
            findings.append(_longer(name, value, longest))
    before = check_task(task, allocation, components, geometry, calibration, deployment)
    # What the declared task's findings are about (the warnings-over-refusals review's I5): a
    # finding of `BREAKS_A_RUN` about the same thing, only larger, was accepted with the task.
    known = {(finding.code, subject) for finding in before for subject in finding.subjects}
    wide = widened(task, outside)
    for finding in check_task(wide, allocation, components, geometry, calibration, deployment):
        # One the declared task gives, about the same things: equality leaves `subjects` out, and
        # a light a value newly asks for can be one the task's clip warning already says, word
        # for word (Task 10's review, I1).
        if (_among(finding, before) or not (finding.blocking or finding.is_warning)
                or finding.code in (UNEXPLAINED_LIMIT, BAD_WHOLE)):
            # A limit with no reason is the declaration's, said at load, never the value's: the
            # widened range only moves the bound it names. So is a whole setting's bound that is
            # not whole: widened to a value, it would name a bound the task never declared, and
            # whether a value is whole is the live path's to judge (the console interface plan's
            # Task 3), never `Session.set`'s.
            continue
        detail = f"with {said}, outside its declared range: {finding.detail}"
        new = [subject for subject in finding.subjects if (finding.code, subject) not in known]
        if finding.blocking or (finding.code in BREAKS_A_RUN and (new or not finding.subjects)):
            if len(finding.subjects) > 1:
                detail += f" (new with this value: {'; '.join(new)})"
            findings.append(Finding(finding.code, detail))
        else:
            findings.append(dataclasses.replace(finding, detail=detail))
    # **A set size past its highest whose objects would be drawn on one another is refused**,
    # whatever the declared task was accepted with (the final review's I1): no "same array, only
    # larger" waives it, since what breaks is the size itself (`_overlapping_objects`).
    raised = {name: value for name, value in outside.items()
              if _finite(declared[name].high) and value > declared[name].high}
    for name, structure in wide.structures.items():
        where = f"in structure {name!r}: " if len(wide.structures) > 1 else ""
        findings += [
            Finding(finding.code,
                    f"with {said}, outside its declared range: {where}{finding.detail}")
            for finding in _overlapping_objects(structure, raised)
        ]
    return findings


#: **A value past a declared bound** (the console settings design's §4; the PI, 2026-11-16, "Hard
#: limits only where impossible"): refused wherever it is offered, saying the limit's reason.
PAST_LIMIT = "past-limit"

#: **A bound declared with no reason** (§4: "each card says why for any limit that stays, in one
#: line"): a warning at load, accepted in every kind, naming the setting and the bound, until the
#: task gives the line (`Param.why`) or takes the limit away.
UNEXPLAINED_LIMIT = "unexplained-limit"


def _past_limit(param: Param, value: float) -> Finding:
    """`PAST_LIMIT` for `value` past `param`'s bound, blocking: "'fix_hold' at -0.1 s is below its
    0: below 0 cannot be", the reason `task.limit_reason`'s, or that the task gives none."""
    low = param.low is not None and value < param.low
    side, bound = ("low", param.low) if low else ("high", param.high)
    why = limit_reason(param, side) or (
        f"the task gives no reason for this limit ({UNEXPLAINED_LIMIT})")
    unit = f" {param.unit}" if param.unit else ""
    return Finding(PAST_LIMIT, (
        f"{param.name!r} at {value:g}{unit} is {'below' if low else 'above'} its {bound:g}: {why}"))


def _longer(name: str, value: float, longest: float) -> Finding:
    """`longer-than-declared` for a wait setting at `value`, longer than the task's `longest`
    (`_waits`; the PI, 2026-10-12: "Allow, with a warning"): stop, pause and the out-of-cage limit
    are heard between trials, never inside one, until they are checked about once a second
    inside a trial (WEL-11; engine spec §6.8; XC-373), when this sentence changes; the trial cap
    it names is the longest trial, five minutes since engine build C2a (`TRIAL_CAP`)."""
    return Finding("longer-than-declared", (
        f"{name!r} at {value:g} s is a wait longer than any the task declares (its "
        f"longest, {longest:g} s), and a stop, a pause and the out-of-cage limit are heard "
        f"only between trials: while a trial waits on {name!r} they go unheard until that "
        f"trial ends, and {TRIAL_CAP} ends any trial still running then, with no outcome "
        f"(a hang)"), blocking=False, accepted_in=SESSION_KINDS)


def _unexplained_limits(task: Task) -> list[Finding]:
    """`UNEXPLAINED_LIMIT` for each setting declaring a bound that neither a standard reason nor
    its own line explains (`task.limit_reason`): since every bound is hard (the console settings
    design's §4), each says why or goes."""
    findings: list[Finding] = []
    for param in task.params:
        if param.choices:
            continue
        sides = [(side, bound) for side, bound in (("low", param.low), ("high", param.high))
                 if _finite(bound) and limit_reason(param, side) is None]
        if not sides:
            continue
        said = " and ".join(f"its {'lowest' if side == 'low' else 'highest'}, {bound:g}"
                            for side, bound in sides)
        unit = f" {param.unit}" if param.unit else ""
        findings.append(Finding(UNEXPLAINED_LIMIT, (
            f"{param.name!r} declares {said}{unit}, with no reason: every limit is hard, a value "
            f"past it refused (the PI, 2026-11-16, \"Hard limits only where impossible\"); give "
            f"its reason in one line (`why`), or take it away"),
            blocking=False, accepted_in=SESSION_KINDS, subjects=(f"setting {param.name!r}",)))
    return findings


#: **A whole setting declaring a number that is not whole** (the console interface design's goal
#: 6; the PI, 2026-11-19): its start, lowest, highest or step, refused at load, naming each.
BAD_WHOLE = "bad-whole"


def _whole_faults(task: Task) -> list[Finding]:
    """`BAD_WHOLE` for each setting declared whole (`Param.whole`) whose start, lowest, highest or
    step, where given, is not a whole number (`4.0` is): its box steps by whole numbers from its
    start, within its bounds, and could not show a start of 4.5 without a decimal. A bound that is
    no finite number is left to the checks that read it (`_unexplained_limits`, the pre-flight)."""
    findings: list[Finding] = []
    for param in task.params:
        if not param.whole:
            continue
        given = (("start", param.start), ("lowest", param.low), ("highest", param.high),
                 ("step", param.step))
        said = [f"its {which}, {value!r}" for which, value in given
                if _finite(value) and not float(value).is_integer()]
        if not said:
            continue
        listed = said[0] if len(said) == 1 else f"{', '.join(said[:-1])} and {said[-1]}"
        findings.append(Finding(BAD_WHOLE, (
            f"{param.name!r} is declared whole, and {listed}, "
            f"{'is not a whole number' if len(said) == 1 else 'are not whole numbers'}")))
    return findings


#: **Why a group may not hold a reward size** (`bad-group`; the console interface design's "Decided
#: by us": a reward size keeps its own Apply, never in an Apply all or a withdraw; the controller's
#: ruling on its plan's Task 7), in the words the page's drafts bar says it in.
REWARD_ALONE = "a reward size is sent alone, by its own Apply"


def _held(task: Task):
    """**Whether a name is one only a person and the subject's bounds give a number** (the C3
    refusals; widened by the reward structure plan's Task 2): a bounded setting, a size the task
    declares or rewards through (`declarations.bounded_names`), or a reward setting
    (`declarations.is_reward_setting`). A condition, a factor, a draw, a staircase, a pool and a
    task's version giving one a number is refused by its name, whether or not the task declares a
    setting of it (welfare)."""
    names = bounded_names(task)
    return lambda name: isinstance(name, str) and (name in names or is_reward_setting(name))


def _held_what(name: str) -> str:
    """What a name `_held` holds is, as a refusal says it, before "and no ... (welfare)"."""
    if name in BOUNDED:
        return "a bounded setting, which the subject's bounded config sets"
    if is_reward_setting(name):
        return "a reward setting, which a person sets between trials"
    return ("a reward size, which the task's reward declaration and the subject's bounded config "
            "set")


def _group_faults(task: Task) -> list[Finding]:
    """`bad-group` for what a task's groups (`Task.groups`; the console interface design's goal 8)
    name that the task cannot box: a setting it does not declare; one in two groups, since a
    setting sits in one box; two groups of one title; and **a ceiling** -- a welfare-bounded
    setting (`declarations.BOUNDED`, `reward_correct` today), any size the task declares or
    bounded-config entry it rewards through, or a reward setting (`_held`), whatever its
    declarations -- since a reward size is never applied with others (the design's call; the
    plan's Global Constraints; XC-527): it keeps its own Apply. Each blocking. A group's own shape
    is refused as it is built (`task.Group`)."""
    declared = {param.name for param in task.params}
    by_name = {param.name: param for param in task.params}
    held = _held(task)
    findings: list[Finding] = []
    titles: set[str] = set()
    boxed: dict[str, str] = {}
    for group in task.groups:
        if group.name in titles:
            findings.append(Finding("bad-group", (
                f"two groups are named {group.name!r}; a box's title names one")))
        titles.add(group.name)
        for name in group.settings:
            if held(name):
                findings.append(Finding("bad-group", (
                    f"group {group.name!r} holds {name!r}, a welfare-bounded setting: "
                    f"{REWARD_ALONE}")))
            elif name not in declared:
                findings.append(Finding("bad-group", (
                    f"group {group.name!r} names {name!r}, which the task does not declare")))
            elif name in boxed:
                findings.append(Finding("bad-group", (
                    f"setting {name!r} is in group {boxed[name]!r} and in group "
                    f"{group.name!r}; a setting sits in one box")))
            else:
                boxed[name] = group.name
        # **One section** (the controller's ruling on the console interface plan's Task 3): a
        # group's box sits in the section its settings share, so they share one.
        sections = list(dict.fromkeys(section_of(by_name[name]) for name in group.settings
                                      if name in by_name and not held(name)))
        if len(sections) > 1:
            findings.append(Finding("bad-group", (
                f"group {group.name!r} holds settings of the sections "
                f"{', '.join(repr(section) for section in sections)}; its box sits in one "
                f"section, so its settings share one")))
    return findings


#: **Two settings sharing one plain name** (`Param.label`; the console interface design's goal 5;
#: the controller's ruling on its plan's Task 3): their boxes would read alike, so the load refuses
#: it, an authoring rule.
BAD_LABEL = "bad-label"


def _label_faults(task: Task) -> list[Finding]:
    """`BAD_LABEL`, blocking, for each plain name two or more settings declare, compared as a
    person reads it -- case and runs of spaces aside -- naming the settings."""
    named: dict[str, list[Param]] = {}
    for param in task.params:
        if param.label.strip():
            named.setdefault(" ".join(param.label.split()).casefold(), []).append(param)
    return [Finding(BAD_LABEL, (
                f"settings {', '.join(repr(param.name) for param in params)} share the plain name "
                f"{params[0].label!r}; their boxes would read alike, so each takes a name of its "
                f"own"))
            for params in named.values() if len(params) > 1]


#: **Two of a setting's choices showing one set's one hue** (the console settings design's §6): a
#: console's pick names a set and a hue (`link.SetColor`), so it could not say which of the two it
#: is. A warning at load, accepted in every kind: the setting's other choices are still picked
#: by set and hue, these two only by code (`task.color_choices` leaves their key out).
AMBIGUOUS_COLOR_CHOICE = "ambiguous-color-choice"


def _ambiguous_color_choices(task: Task) -> list[Finding]:
    """`AMBIGUOUS_COLOR_CHOICE` for each setting whose choices share a set and hue
    (`task.shared_color_choices`), naming each key."""
    findings: list[Finding] = []
    for param in task.params:
        shared = shared_color_choices(param)
        if not shared:
            continue
        said = "; ".join(f"{colorset}'s {hue}" for colorset, hue in shared)
        findings.append(Finding(AMBIGUOUS_COLOR_CHOICE, (
            f"{param.name!r} offers two or more choices in {said}, and a console picks a color by "
            f"its set and hue, so it cannot say which of them it means: those are left off its "
            f"card, the rest picked as ever; give each choice its own hue, or keep one"),
            blocking=False, accepted_in=SESSION_KINDS, subjects=(f"setting {param.name!r}",)))
    return findings


#: **A task that hides its fixation point at its go** (the pop-out revision's design §2, which
#: leaves the warning to the builder; TSK-79, the PI's rule of 2026-11-16 for every task: "I dont
#: think that fixation should disappear when array appears"): the fixation point stays on, and its
#: look changes at the go. A warning at load, accepted in every kind, never a refusal (the PI,
#: 2026-10-11: warnings over refusals): a task may have its reasons, and the person starting it
#: is told the rule.
FIXATION_HIDDEN_AT_GO = "fixation-hidden-at-go"


def _hidden_at_go(task: Task) -> list[Finding]:
    """`FIXATION_HIDDEN_AT_GO` for each `Hide`, on an edge into the task's reaction-time state
    (`Task.reaction_time`, its go) or in that state's own entry, of a stimulus a window held the
    eye on in the edge's source state names (`Window.on`): held by a `Hold` or an `Exited` of that
    state, each of which keeps the eye there. One finding per structure, source state and
    stimulus, naming the state and the stimulus. A task with no reaction time, or a structure
    with no state of its name, says nothing. Read from the declarations, between trials."""
    timed = task.reaction_time
    if timed is None or not isinstance(getattr(timed, "state", None), str):
        return []
    several = len(task.structures) > 1
    findings: list[Finding] = []
    for name, structure in task.structures.items():
        states = {state.name: state for state in structure.states}
        go = states.get(timed.state)
        if go is None:
            continue
        windows = {window.name: window for window in structure.windows
                   if isinstance(window, Window) and isinstance(window.on, str)}
        entered = [action.stimulus for action in go.enter if isinstance(action, Hide)]
        for state in structure.states:
            held = {}
            for edge in state.go:
                if (isinstance(edge.guard, (Hold, Exited)) and edge.guard.window in windows):
                    window = windows[edge.guard.window]
                    held.setdefault(window.on, window.name)
            if not held:
                continue
            said: list[str] = []
            for edge in state.go:
                if edge.to != timed.state:
                    continue
                for stimulus in [action.stimulus for action in edge.do
                                 if isinstance(action, Hide)] + entered:
                    if stimulus in held and stimulus not in said:
                        said.append(stimulus)
            for stimulus in said:
                where = f"in structure {name!r}, " if several else ""
                findings.append(Finding(FIXATION_HIDDEN_AT_GO, (
                    f"{where}the edge from state {state.name!r} into {timed.state!r}, the task's "
                    f"reaction-time state, hides stimulus {stimulus!r}, which window "
                    f"{held[stimulus]!r} held the eye on in {state.name!r}: the lab's rule since "
                    f"2026-11-16 (TSK-79) is that the fixation point stays on, and its look "
                    f"changes at the go (an Update of its looks, to its act look), so the go is "
                    f"the point's change, never its going off"),
                    blocking=False, accepted_in=SESSION_KINDS,
                    subjects=(f"state {state.name!r}", f"stimulus {stimulus!r}")))
    return findings


def _at_start(task: Task) -> tuple[Task, frozenset[str]]:
    """**`task` with each numeric setting whose range is open judged at its start** (the console
    settings design's §4; the planner's call): a setting that leaves a side open declares no span
    of values it was designed for -- the bound it keeps marks only where a value cannot be -- so
    the load-time checks, which reason over the declared ranges, hold it at the value the run
    begins with (`low = high = start`), and a change from there is judged again where it is made
    (`laid_out`, `taskd.Session._laid_out`). Read over `[0, start]`, a ring's least would be 0 and
    every array crowded at load, at a value no one set (the builder's call). A setting declaring
    both bounds is read over them still. **A setting with an open side and no start is left to the
    run's start**, named in the set returned: its place is judged at the run's values
    (`preflight.laid_out`), and check 8 says nothing of it at load. Every structure alike."""
    unstarted: set[str] = set()

    def pinned(param: Param) -> Param:
        if param.choices or (param.low is not None and param.high is not None):
            return param
        if not _finite(param.start):
            unstarted.add(param.name)
            return param
        return dataclasses.replace(param, low=param.start, high=param.start)

    held = dataclasses.replace(task, structures={
        name: dataclasses.replace(structure, params=[pinned(p) for p in structure.params])
        for name, structure in task.structures.items()
    })
    return held, frozenset(unstarted)


def at_values(task: Task, values) -> Task:
    """**`task` with each numeric setting `values` names pinned there** (the console settings
    design's §4: "warnings come from the layout actually set"): a number pins the setting's range
    and start to it, `low = high = start = value`; a `(least, most)` pair, a draw's or a
    staircase's two ends, to that span, its start the least. A setting with choices, a name the
    task does not declare and a value that is no finite number are left as declared. Every
    structure alike; what the layout checks read at the values set (`laid_out`)."""
    def pinned(param: Param) -> Param:
        if param.choices or param.name not in values:
            return param
        value = values[param.name]
        if isinstance(value, tuple) and len(value) == 2 and all(_finite(v) for v in value):
            least, most = sorted(float(v) for v in value)
            return dataclasses.replace(param, low=least, high=most, start=least)
        if not _finite(value):
            return param
        return dataclasses.replace(param, low=value, high=value, start=value)

    return dataclasses.replace(task, structures={
        name: dataclasses.replace(structure, params=[pinned(p) for p in structure.params])
        for name, structure in task.structures.items()
    })


#: **The layout checks** (the console settings design's §4: "warnings come from the layout actually
#: set, recomputed whenever a value changes"): judged at the values set (`laid_out`) at a run's
#: start (`preflight.laid_out`) and on every change (`taskd.Session._laid_out`), each finding
#: compared with those at the values in force. Off the field refuses; the rest are warnings.
#: **A color set shown less saturated than asked at the luminance set** (`color-set-desaturated`)
#: and **a drawn luminance whose upper part the panel cannot show** (`color-set-unreachable`, always
#: a warning; a single value set live past the reachable top is refused as impossible,
#: `unshowable`, and a run starting past it starts at it, `in_reach`) are
#: among them (the whole-build review's I2; XC-518): the load judges an open luminance at its start,
#: so without them a trainer brightening the colors live was told nothing (the design's third
#: anti-goal, "a color picked on the page that differs from what the rig draws, with nothing saying
#: so"). Each names its set (`Finding.subjects`), so a set already warned of at the values in force
#: is not warned of again for another luminance (`taskd.Session._laid_out`). **The special trials'
#: percentages adding past 100** (`specials-over-100`) are a sum and no layout, judged here because
#: these are the checks run at the values set (the pop-out revision's plan, Task 4), so shares set
#: past 100 live are warned when a change makes them so (`_over_100`). **An answer the values let
#: come inside the saccade detector's warm-up** (`answer-inside-saccade-warmup`; XC-505) is a timing
#: and no layout, judged here for the same reason (`answers_inside_warmup`).
LAYOUT = ("stimulus-off-screen", "overlapping-windows", "crowded-array",
          "answer-window-reaches-objects", "window-inside-object", "objects-touch",
          "scaled-small", "color-set-desaturated", "color-set-unreachable", "specials-over-100",
          "target-place-past-ring",  # `PLACE_PAST_RING`, below
          "pairing-one-color",  # `PAIRING_ONE_COLOR`, below
          "answer-inside-saccade-warmup",
          "settle-swallows-hold")  # `SETTLE_SWALLOWS_HOLD`, below

#: **A settle as long as the fixation hold** (the eye-codes review's Minor 1; EYE-31): the console
#: setting `task.FIXATION_SETTLE` at or above a fixation hold's seconds at the values set, so that
#: hold is never marked `FIXATION_ACQUIRED` and the run gives wl-xpreproc no window to calibrate the
#: eye from, with nothing else saying so. One of `LAYOUT`, a warning in every kind and never a
#: refusal (the PI's warnings over refusals, 2026-10-11): judged at a run's start and at each live
#: change (`laid_out`, `settle_swallows_hold`), its subject the settle's setting.
SETTLE_SWALLOWS_HOLD = "settle-swallows-hold"

#: **A held color making a ticked pairing one color** (`task.Pool`; the PI, 2026-11-28, on the
#: drawings' try-out revision's review: "Warn"): a look a person holds on the pool's target or
#: distractor color plays on every trial instead of the pairing's own (`taskd.Session.run`'s
#: pairing step), so a ticked pairing whose other color is the held one plays "red among red", the
#: target then differing from the distractors in brightness only. One of `LAYOUT`, a warning in
#: every kind and never a refusal, naming each such pairing (`_held_one_color`); judged at the
#: values set with what a person holds (`laid_out`'s `held`), so it is said as a hold or a pool's
#: change makes a pairing so, once while it stays so, its subjects the pairings
#: (`taskd.Session._laid_out`). The drawings say it in its words (`web.DRAWING_WORDS`' pairings
#: `one_color`).
PAIRING_ONE_COLOR = "pairing-one-color"

#: **A chosen target position past its ring** (`task.Array.place`; the PI's answer of 2026-11-28 in
#: the UI: "a chosen position past the ring falls back to 'any', with a warning"), one of `LAYOUT`,
#: a warning in every kind and never a refusal: each trial whose ring the position is past places
#: the target as "any" does (`taskd.Session._place`). Judged at the values set (`laid_out`), so it
#: is said as a change puts the position past the ring -- a position chosen, a set size lowered, a
#: staircase or a block reaching a smaller ring -- once while it stays so, its subject the
#: position's setting (`taskd.Session._laid_out`); and at load at the task's starts.
PLACE_PAST_RING = "target-place-past-ring"


def _hue_of(look: object):
    """**What a look's color is, its brightness aside**: a color-set light's set and hue
    (`task.set_light`), or the look's `color` as written; `None` for a look with neither."""
    light = set_light(look)
    if light is not None:
        return ("set", getattr(light.colorset, "name", None), light.color)
    color = getattr(look, "color", None)
    return None if color is None else ("color", color)


def _held_one_color(task: Task, values: dict, held: "frozenset[str]") -> "Finding | None":
    """`PAIRING_ONE_COLOR` where a look a person holds (`held`, at its value in `values`) on the
    pool's target or distractor color leaves a ticked pairing -- the pool's value in `values`, or
    its start -- with one color, its target's and its distractors' the same hue (`_hue_of`), each
    such pairing named; else `None`, as for a task with no pool, nothing held on it, or a pool's
    value naming no pool (`Pool.unpooled`, refused elsewhere). Between trials, never in a frame."""
    pool = getattr(task, "pool", None)
    if not isinstance(pool, Pool) or not held:
        return None
    holding = {at: name for at, name in enumerate((pool.odd, pool.distractor)) if name in held}
    if not holding:
        return None
    declared = {param.name: param for param in task.params}
    value = values.get(pool.setting, getattr(declared.get(pool.setting), "start", None))
    if pool.unpooled(value) is not None:
        return None
    named, hue = [], None
    for at, pairing in enumerate(pool.choices):
        if not int(value) >> at & 1:
            continue
        plays = [values.get(holding[role]) if role in holding else pairing[role]
                 for role in (0, 1)]
        hues = [_hue_of(look) for look in plays]
        if hues[0] is not None and hues[0] == hues[1]:
            named.append(pool.named(at))
            hue = hues[0][-1]
    if not named:
        return None
    said = (", ".join(named[:-1]) + " and " + named[-1]) if len(named) > 1 else named[0]
    holds = " and ".join(f"{holding[role]!r}" for role in sorted(holding))
    return Finding(PAIRING_ONE_COLOR, (
        f"with {holds} held at {hue}, the ticked pairing{'s' if len(named) > 1 else ''} {said} "
        f"play{'' if len(named) > 1 else 's'} {hue} among {hue}: one color, so the target "
        f"differs from the distractors in brightness only; tick other pairings or hand the "
        f"color back to play them as ticked"),
        blocking=False, accepted_in=SESSION_KINDS,
        subjects=tuple(f"pairing {name!r}" for name in named))


def _past_ring(task: Task, values: dict) -> list[Finding]:
    """`PLACE_PAST_RING` for each placed array whose place is `CHOSEN_PLACE` at `values`, over the
    task's starts, and whose position can be past its ring there -- its most at or past the
    fewest objects the ring can hold, or its least below 0 -- each position setting once, the
    first array shown naming it. A value is a number or a draw's or a staircase's `(least, most)`,
    as `laid_out` reads one; one that is neither names nothing. Between trials, never in a
    frame."""
    declared = {param.name: param for param in task.params}

    def read(field):
        if isinstance(field, P):
            return values.get(field.name, getattr(declared.get(field.name), "start", None))
        return field

    def span(value):
        if isinstance(value, tuple) and len(value) == 2 and all(_finite(v) for v in value):
            return min(value), max(value)
        return (value, value) if _finite(value) else None

    findings: list[Finding] = []
    named: set[str] = set()
    for structure in task.structures.values():
        for _, name, _, array in array_actions(structure):
            target = array.target
            if array.place is None or not isinstance(target, P) or target.name in named:
                continue
            place = read(array.place)
            position, size = span(read(target)), span(read(array.n))
            if not isinstance(place, str) or place != CHOSEN_PLACE or None in (position, size):
                continue
            fewest = int(size[0])
            past = (position[1] if position[1] >= fewest else position[0] if position[0] < 0
                    else None)
            if past is None or fewest < 1:
                continue
            named.add(target.name)
            ring = (f"a ring of {'as few as ' if size[0] != size[1] else ''}{fewest} "
                    f"disc{'s' if fewest != 1 else ''}, positions 0 to {fewest - 1}")
            findings.append(Finding(PLACE_PAST_RING, (
                f"array {name!r}: its target position {past:g} ({target.name!r}) is past {ring}; "
                f"each trial whose ring it is past places its target as at 'any', among its own "
                f"discs with equal chance, its line keeping {target.name!r} at the position "
                f"chosen; choose a position on the ring, or 'any'"),
                blocking=False, accepted_in=SESSION_KINDS,
                subjects=(f"setting {target.name!r}",)))
    return findings


#: **A size scaled by eccentricity that the center leaves small** (the console settings design's
#: §5: "eccentricity 0 gives size 0, so the load check warns for a scaled stimulus at or near the
#: center"; the plan's Review Focus 4), a warning in every kind: a stimulus drawn straight ahead is
#: not drawn at all, and one drawn nearer than its fixed size there says both sizes (the planner's
#: call: "near the center" made checkable against the task's own size). One of `LAYOUT`.
SCALED_SMALL = "scaled-small"

#: **An object window by `scale` on an array whose looks have no single size** (`ObjectWindows.
#: scale`; the console settings design's §5), refused at load: a multiple of an object's radius
#: needs the object's radius.
UNSIZED_WINDOW = "unsized-window"


def _scaled_sizes(task: Task, values: dict, fixed: dict) -> tuple[dict, list[Finding]]:
    """**`values` with each size scaled by eccentricity read as the sizes it gives**, and what those
    sizes say (`laid_out`; the console settings design's §5): each `Scaled` value of a size setting
    is drawn at each place the task draws a look of that size (`task.sized_places`, at the values
    set, a span read at each of its ends and an open side at its start), each object at its own
    eccentricity (`task.size_at`, true visual angle, never an average), and the layout checks read
    the setting over the least and the most of those sizes above 0 (`at_values`' span). For each
    stimulus: drawn straight ahead it is not drawn (`scaled-small`); drawn smaller somewhere than
    its fixed value (`fixed`, the value it held before it was scaled) says both (`scaled-small`);
    drawn past a bound its setting declares is refused there (`past-limit`), every bound being hard
    (the console settings design's §4). Between trials, never in a frame."""
    scaled = {name: value for name, value in values.items() if isinstance(value, Scaled)}
    if not scaled:
        return values, []
    declared = {param.name: param for param in task.params}
    starts = {param.name: param.start for param in task.params if param.start is not None}

    def end(value, which: int):
        if isinstance(value, tuple) and len(value) == 2 and all(_finite(v) for v in value):
            return sorted(value)[which]
        return value

    ends = [{**starts, **{name: end(value, which) for name, value in values.items()
                          if name not in scaled}} for which in (0, 1)]
    read = dict(values)
    findings: list[Finding] = []
    for name, form in scaled.items():
        sizes: dict[str, list[tuple[float, float]]] = {}
        for these in ends:
            for structure in task.structures.values():
                for label, place in sized_places(structure, these, name):
                    eccentricity = size_at(Scaled(1.0), place)
                    sizes.setdefault(label, []).append((eccentricity, size_at(form, place)))
        drawn = [size for each in sizes.values() for _, size in each if size > 0.0]
        held = fixed.get(name)
        if drawn:
            read[name] = (min(drawn), max(drawn))
        elif _finite(held):
            read[name] = held
        else:
            read.pop(name)
        param = declared.get(name)
        for label, each in sizes.items():
            nearest, least = min(each)
            subjects = (f"{label} sized by {name!r}",)
            if nearest <= 1e-9:
                findings.append(Finding(SCALED_SMALL, (
                    f"{name!r} scaled by {form.factor:g} gives {label} no size straight ahead, at "
                    f"0° out, so it is not drawn: a size scaled by eccentricity is 0 at the center; "
                    f"keep {name!r} fixed while it draws something at the center"),
                    blocking=False, accepted_in=SESSION_KINDS, subjects=subjects))
            elif _finite(held) and least < held:
                findings.append(Finding(SCALED_SMALL, (
                    f"{name!r} scaled by {form.factor:g} gives {label} {least:.3g}° at "
                    f"{nearest:.3g}° out, below its fixed {held:g}°: scaled, it is drawn smaller "
                    f"there than it was"),
                    blocking=False, accepted_in=SESSION_KINDS, subjects=subjects))
            if param is not None:
                past = [size for _, size in each if _outside(param, size)]
                if past:
                    findings.append(dataclasses.replace(
                        _past_limit(param, max(past, key=lambda size: abs(size))),
                        subjects=subjects))
    return read, findings


#: **One structure's checks at the values set, by what they were asked of** (`_checked`,
#: `laid_out`): the structure as the task declares it, held, and its settings as `at_values` and
#: `_at_start` pinned them, with the allocation, geometry and calibration held and the unstarted
#: names; at most `_CHECKED_KEPT`, the oldest forgotten first. `check` is pure and every one of
#: these is frozen, so a structure whose settings a change leaves as they were is judged as it was
#: (XC-595: a draft's judge, `taskd.Session._judge`, asked the same structures again for every
#: block, condition and draft). What it holds is handed out as a new list.
_CHECKED: dict = {}
#: An engineering default, not a measurement: room for every structure of a task at several
#: blocks' and drafts' values.
_CHECKED_KEPT = 256


def _checked(declared: Trial, structure: Trial, allocation: Allocation,
             geometry: Geometry | None, calibration: Calibration | None,
             unstarted: frozenset[str]) -> list[Finding]:
    """**`check` of `structure`, `declared` with its settings pinned** (`at_values`, `_at_start`:
    the same structure, only its settings' `low`, `high` and `start` set), once for each way they
    are pinned (`_CHECKED`). A structure that is not `declared` with its settings replaced in
    order (every other field the same object) is checked afresh and kept nowhere."""
    held = declared.params
    if (type(structure) is not type(declared) or len(held) != len(structure.params)
            or any(getattr(structure, field.name) is not getattr(declared, field.name)
                   for field in dataclasses.fields(declared) if field.name != "params")
            or any(param.name != own.name for param, own in zip(structure.params, held))):
        return check(structure, allocation, None, geometry, calibration, unstarted)
    pins = tuple(None if param is own else repr((param.low, param.high, param.start))
                 for param, own in zip(structure.params, held))
    key = (id(declared), pins, id(allocation), id(geometry), id(calibration), unstarted)
    kept = _CHECKED.get(key)
    if kept is not None and all(one is other for one, other in zip(
            kept[0], (declared, allocation, geometry, calibration))):
        return list(kept[1])
    found = check(structure, allocation, None, geometry, calibration, unstarted)
    if len(_CHECKED) >= _CHECKED_KEPT:
        _CHECKED.pop(next(iter(_CHECKED)))
    _CHECKED[key] = ((declared, allocation, geometry, calibration), tuple(found))
    return found


def laid_out(task: Task, values, *, allocation: Allocation = PROVISIONAL,
             geometry: Geometry | None = None, calibration: Calibration | None = None,
             deployment: Deployment | None = None, fixed: dict | None = None,
             held: "frozenset[str]" = frozenset(),
             frame_period: float | None = None, fixation_codes: bool = True) -> list[Finding]:
    """**The layout checks at the values set** (`LAYOUT`; the console settings design's §4): each
    structure's, on `task` with each setting `values` names pinned there (`at_values`: a number,
    or a draw's or a staircase's `(least, most)`) and every other open side at its start
    (`_at_start`), each named by its structure in a task of several, as `check_task` names them;
    and `longer-than-declared` for a wait set longer than any the task's own starting values give
    (`_waits`, `_longer`; the planner's call: the PI's 2026-10-12 warning keeps its sense).

    **And every refusal a structure's checks newly give at the values** (`check`, against what
    they give at the task's own starts): an open range is judged at its start at load, so a value
    a console sends past what a structure can hold -- a target index past its array, a
    correlation past 1, a size of 0 -- is what cannot be (§4), refused where it is set, as the load
    refused a range reaching it before the open ranges (the builder's call; the PI, 2026-10-14,
    I4, refused such a range at load because a console could send it unchecked).

    **A size scaled by eccentricity** (a `task.Scaled` value; the console settings design's §5) is
    read as the sizes it gives at each place it is drawn, its center and nearness warned and a size
    past its bound refused (`_scaled_sizes`), `fixed` giving each such setting's fixed value. **And
    the special trials' percentages past 100** at the values (`_over_100`; `specials-over-100`), a
    warning, **and an answer the values let come inside the saccade detector's warm-up**, counted
    in frames of `frame_period` (`answer-inside-saccade-warmup`, `answers_inside_warmup`; XC-505).
    **And a ticked pairing a held color makes one color** (`_held_one_color`;
    `pairing-one-color`), `held` naming the settings a person holds, a warning. **And a settle as
    long as a fixation hold** (`settle_swallows_hold`), unless the run strobes no fixation
    (`fixation_codes`; a kiosk's lane), which has no settle. Run between trials, never in a
    frame."""
    values, scaled = _scaled_sizes(task, dict(values), fixed or {})
    pinned, unstarted = _at_start(at_values(task, values))
    own, _ = _at_start(task)
    several = len(pinned.structures) > 1
    each: list[tuple[str, Finding]] = []
    for name, structure in pinned.structures.items():
        found = _checked(task.structures[name], structure, allocation, geometry, calibration,
                         unstarted)
        found = [finding for finding in found if finding.code in LAYOUT or finding.blocking]
        if any(finding.blocking and finding.code not in LAYOUT for finding in found):
            given = _checked(task.structures[name], own.structures[name], allocation, geometry,
                             calibration, unstarted)
            found = [finding for finding in found if finding.code in LAYOUT
                     or not _among(finding, given)]
        each += [(name, finding) for finding in found]
    # One finding for each kind the structures make alike, naming them (XC-545).
    findings: list[Finding] = in_structures(each) if several else [f for _, f in each]
    waits, longest = _waits(task)
    for name in sorted(waits):
        value = values.get(name)
        most = (max(value) if isinstance(value, tuple) and value and all(_finite(v) for v in value)
                else value)
        if _finite(most) and most > longest:
            findings.append(_longer(name, most, longest))
    findings += [finding for finding in scaled if not _among(finding, findings)]
    over = _over_100(task, values)
    if over is not None:
        findings.append(over)
    # **A chosen target position past its ring** (`_past_ring`; the PI, 2026-11-28), a warning.
    findings += _past_ring(task, values)
    # **A ticked pairing a held color makes one color** (`_held_one_color`; the PI, 2026-11-28),
    # a warning.
    one = _held_one_color(task, values, held)
    if one is not None:
        findings.append(one)
    findings += [finding for finding in between_screen(task, values, calibration)
                 if not _among(finding, findings)]
    # An answer the settings let come inside the saccade detector's warm-up (XC-505), at the
    # values set, at `frame_period` (`FRAME_PERIOD` where none is named).
    findings += answers_inside_warmup(task, values, frame_period)
    # A settle as long as a fixation hold, which leaves the eye's calibration nothing (EYE-31):
    # never where the run strobes no fixation, a kiosk's lane (`fixation_codes`).
    if fixation_codes:
        findings += settle_swallows_hold(task, values)
    del deployment  # read by no structure's check: a head's is the task's (`_head_faults`)
    return findings


#: **A task declaring one of every task's own settings** (`task.EVERY_TASKS`, the screen between
#: trials, DISP-35; the settle before `FIXATION_ACQUIRED`, EYE-31): refused at load, as its code
#: says.
RESERVED_SETTING = "reserved-setting"

#: What each of every task's own settings is, and how a task chooses its start, for the finding.
_EVERY_TASKS_WHAT = {
    FIXATION_SETTLE: ("the settle before FIXATION_ACQUIRED, a console setting on every task that "
                      "fixates", "it starts at the framework's default"),
    TOKENS_MAX_BALANCE: ("the most tokens held, a console setting on every task declaring tokens",
                         "it starts at the task's Tokens.max_balance"),
    TOKENS_DEBT_WARN_TRIALS: ("the debt warning's trials, a console setting on every task "
                              "declaring tokens", "it starts at the task's Tokens.debt_warn_trials"),
    **{name: ("the row of tokens' look, a console setting on every task declaring tokens",
              "it starts at the task's Tokens.look") for name in TOKENS_LOOK},
}
_BETWEEN_WHAT = ("the screen between trials, a console setting on every task",
                 "a task chooses what the screen shows between trials by Trial.between")


def _every_tasks_faults(task: Task) -> list[Finding]:
    """**Every task's own settings are no task's to declare** (`task.EVERY_TASKS`: what the screen
    shows between trials and its gray, a console setting on every task; DISP-35, the PI,
    2026-11-21): a structure declaring a setting of one of their names, a group of the task's
    naming one, and a meaning the task gives one are each refused, `RESERVED_SETTING`, saying
    `Trial.between` is how a task chooses their start. Otherwise `Task.params` would hold the
    task's declaration in their place, and the console's boxes for the screen between trials
    would be the task's."""
    findings: list[Finding] = []
    for name in EVERY_TASKS:
        where = [structure for structure, trial in task.structures.items()
                 if any(param.name == name for param in trial.params)]
        if where:
            what, chosen = _EVERY_TASKS_WHAT.get(name, _BETWEEN_WHAT)
            findings.append(Finding(RESERVED_SETTING, (
                f"setting {name!r} is every task's own ({what}), and structure {where[0]!r} "
                f"declares it; {chosen}, and a task declares no setting of that name")))
        for group in task.groups:
            if name in group.settings:
                findings.append(Finding(RESERVED_SETTING, (
                    f"group {group.name!r} names {name!r}, every task's own setting, which has "
                    f"its own box on every task's console")))
        if name in task.meanings:
            findings.append(Finding(RESERVED_SETTING, (
                f"the task gives {name!r} a meaning, and {name!r} is every task's own setting, "
                f"whose meaning is every task's (declarations.EVERY_TASKS_MEANINGS)")))
    return findings


def settle_swallows_hold(task: Task, values: dict) -> list[Finding]:
    """**`SETTLE_SWALLOWS_HOLD` where the settle before `FIXATION_ACQUIRED` is not shorter than a
    fixation hold** (`eyecodes.fixation_holds`) at `values`, each over its setting's start: the
    settle's most against each hold's least (a draw's or a staircase's `(least, most)`, as
    `laid_out` reads one), so a value that can swallow a hold on some trial is said. One finding,
    naming each such hold once, in plain words. Nothing for a task with no fixation. Between
    trials, never in a frame."""
    from wl_xcon import eyecodes

    declared = {param.name: param for param in task.params}
    if FIXATION_SETTLE not in declared:
        return []
    starts = {name: param.start for name, param in declared.items()}
    settle = eyecodes.seconds_at(values.get(FIXATION_SETTLE, starts[FIXATION_SETTLE]), {}, {})
    if settle is None:
        return []
    swallowed: list[str] = []
    for structure in task.structures.values():
        for hold in eyecodes.fixation_holds(structure, eyecodes.fixation(structure)).values():
            if hold is None:
                continue
            seconds = eyecodes.seconds_at(hold.seconds, values, starts)
            if seconds is None or settle[1] < seconds[0]:
                continue
            said = (f"{seconds[0]:g} s ({hold.seconds.name!r})" if isinstance(hold.seconds, P)
                    else f"{seconds[0]:g} s")
            if said not in swallowed:
                swallowed.append(said)
    if not swallowed:
        return []
    return [Finding(SETTLE_SWALLOWS_HOLD, (
        f"the settle before the fixation code ({FIXATION_SETTLE!r}, {settle[1]:g} s) is not shorter "
        f"than the fixation hold ({', '.join(swallowed)}), so no fixation is marked for the eye's "
        f"calibration and this run gives it nothing to fit; set the settle shorter than the hold"),
        blocking=False, accepted_in=SESSION_KINDS, subjects=(f"setting {FIXATION_SETTLE!r}",))]


def between_screen(task: Task, values: dict, calibration: Calibration | None) -> list[Finding]:
    """**The gray the screen shows between trials, against the panel** (DISP-35; the PI,
    2026-11-21): where every task's console setting `BETWEEN_TRIALS` is `BETWEEN_GRAY` at `values`
    (else at its start), its gray (`BETWEEN_TRIALS_GRAY`, at `values` else its start; a drawn
    span's two ends) held to the panel's reach as a trial's backgrounds and `Trial.between` are
    (`_one_color`): **a light the panel cannot show is the task's `unrealizable-color` warning**,
    accepted in every kind (COL-34; the PI's "warnings over refusals"). The other words show the
    trial's own lights, which the load check holds already (`_SCREEN_LIGHTS`). Nothing with no
    calibration, as an absolute luminance is not checked without one. Read by `laid_out`, so a
    run's start offers it for acceptance (`preflight.laid_out`) and a value set live is warned of
    where it is set (`taskd.Session._laid_out`). Between trials or before a run, never in a
    frame."""
    if calibration is None:
        return []
    declared = {param.name: param for param in task.params}
    chosen = values.get(BETWEEN_TRIALS, declared[BETWEEN_TRIALS].start)
    if chosen != BETWEEN_GRAY:
        return []
    value = values.get(BETWEEN_TRIALS_GRAY, declared[BETWEEN_TRIALS_GRAY].start)
    findings: list[Finding] = []
    for end in (value if isinstance(value, tuple) else (value,)):
        if not (_finite(end) and end >= 0.0):
            continue  # no luminance: refused as a value of the wrong kind where it is set
        what = "the trial's screen between trials"
        # A `Gray` is D65 white at its luminance, as `_lights` reads one for the panel.
        for finding in _one_color(what, xyY(D65[0], D65[1], float(end)), calibration, [],
                                  about=f"{what} asking for {Gray(float(end))}"):
            if not _among(finding, findings):
                findings.append(finding)
    return _clips(findings)


def _structure_faults(task: Task) -> list[Finding]:
    """One set of settings and one setup across a task's structures (engine spec §3.5, §13.3): a name
    two structures declare differently would be validated by `Session.set` against whichever came
    first, and a task's runs are checked against one field."""
    findings: list[Finding] = []
    first: dict[str, tuple[str, Param]] = {}
    for name, structure in task.structures.items():
        for param in structure.params:
            where, declared = first.setdefault(param.name, (name, param))
            if declared == param:
                continue
            said = (
                f"structure {name!r} declares setting {param.name!r} twice, differently"
                if where == name
                else f"setting {param.name!r} is declared one way by structure {where!r} and "
                f"another by {name!r}"
            )
            findings.append(Finding("parameter-mismatch", (
                f"{said}; a task's settings are one set, which a live edit is checked against "
                f"(engine spec §3.5)")))
    views = sorted({str(structure.view) for structure in task.structures.values()})
    if len(views) > 1:
        findings.append(Finding("view-mismatch", (
            f"the task's structures are written for different setups ({', '.join(views)}); a "
            f"task runs in one")))
    return findings


def _meaning_faults(task: Task) -> list[Finding]:
    """Every setting a person can change declares what it means (XC-288 §4.1; TRN-03): the shared
    list's (`declarations.COMMON`), or the task's own -- which, for a setting on the shared list, is
    an override and says why (the PI, 2026-10-11). **Required**: "a missing declaration cannot be
    told from a forgotten one". The bounded settings a task rewards through take theirs from
    `declarations.BOUNDED`. A meaning for no setting, an override of nothing, a direction read
    relative to anything on a list of choices, and one read relative to no other setting the task
    declares are refused too. **A size the task rewards through** takes its meaning from
    `declarations.bounded_meanings` (the reward structure plan's Task 2): one it does not declare
    is refused once, as undeclared (`_reward_faults`, `UNDECLARED_SIZE`)."""
    from wl_xcon.declarations import COMMON, EVERY_TASKS_MEANINGS

    findings: list[Finding] = []
    declared = {param.name: param for param in task.params}
    for name, param in declared.items():
        own = task.meanings.get(name)
        meaning = own if own is not None else COMMON.get(name, EVERY_TASKS_MEANINGS.get(name))
        if meaning is None:
            findings.append(Finding("undeclared-meaning", (
                f"setting {name!r} declares no meaning: clear-cut with a direction, expected with "
                f"a direction and a note, or not a difficulty setting (XC-288 §4.1); a missing "
                f"declaration cannot be told from a forgotten one")))
            continue
        if own is not None and name in COMMON and not own.overrides.strip():
            findings.append(Finding("override-without-why", (
                f"the task gives {name!r} a meaning of its own, and {name!r} is on the shared "
                f"list; a task overrides a shared meaning only with a note saying why "
                f"(Meaning.overrides)")))
        if own is not None and name not in COMMON and own.overrides:
            findings.append(Finding("bad-meaning", (
                f"{name!r}'s meaning says it overrides the shared list, which has no "
                f"{name!r}")))
        relative = meaning.relative_to
        if relative is not None and param.choices:
            findings.append(Finding("bad-meaning", (
                f"{name!r}'s direction reads relative to {relative!r}, and its values are "
                f"choices, which are no distance from anything")))
        elif isinstance(relative, str) and (relative == name or relative not in declared):
            findings.append(Finding("bad-meaning", (
                f"{name!r}'s direction reads relative to setting {relative!r}, which is not "
                f"another setting the task declares")))
    for name in task.meanings:
        if name not in declared:
            # A review note, never a refusal (XC-352's A7; the PI, 2026-10-11): it can never
            # take effect.
            findings.append(Finding("meaning-for-nothing", (
                f"the task declares a meaning for {name!r}, which none of its structures "
                f"declares as a setting: it can never take effect, which is probably a mistake"),
                blocking=False))
    return findings


#: **A reward declaration's faults** (`task.Rewards`; XC-451, the reward structure plan's Task 2),
#: each refused in a sentence saying what to write; a task's setting named in the reward settings'
#: namespace too (the plan's call 1).
BAD_REWARDS = "bad-rewards"
#: **A `Reward` naming a size its task does not declare**, refused: what would pay is unknown.
UNDECLARED_SIZE = "undeclared-size"
#: **Pulses or a delay on the Python loop** (the design's §10; the controller's ruling F5),
#: refused: the loop pays a reward on the frame its edge is taken, with nothing that waits, so it
#: would pay one pour at once while the record said pulses or a delay.
NEEDS_PACER = "needs-pacer"
#: **A delay past `DELAY_WARNED_PAST_S`**, warned in every kind, never refused for its length (the
#: PI, 2026-12-19, "No top, warn past 10 s").
LONG_REWARD_DELAY = "long-reward-delay"
DELAY_WARNED_PAST_S = 10.0

#: The pacer refusal's sentence (the reward structure plan's Task 2, verbatim).
PACER_SAID = ("{size} sets {what}, which needs the Rust trial engine's pacer (ADR-0015); on "
              "today's loop it would pay one pour at once while the record said otherwise, so "
              "the task is refused")

#: The rules a declaration may list, as a refusal names them.
_RULES = (ByCondition, ByChance, ByStreak, BySchedule)


def _from_zero(value: object) -> bool:
    """Whether `value` is a finite number, never a `bool`, of 0 or more."""
    return _is_number(value) and _real(value) and value >= 0


def _said_together(names: list[str]) -> str:
    """`a`, `a and b`, `a, b and c`."""
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


def _planned(task: Task) -> "tuple[set[str], set[str]]":
    """The names of the conditions and of the blocks `task`'s plans have: what a reward rule and a
    token rule may name. A name that is no text is `_plan_faults`' to refuse, and names nothing
    here."""
    conditions: set[str] = set()
    blocks: set[str] = set()
    for plan in task.plans.values():
        for block in plan.blocks:
            if isinstance(block.name, str):
                blocks.add(block.name)
            for condition in getattr(expanded(block), "conditions", ()) or ():
                if isinstance(condition, Condition) and isinstance(condition.name, str):
                    conditions.add(condition.name)
    return conditions, blocks


def _reward_faults(task: Task, engine: bool) -> list[Finding]:
    """**The load-time checks of a task's reward declaration** (`task.Rewards`, or
    `task.ANIMAL_DEFAULT` where it declares none; XC-451, the reward structure design's §5 to
    §10). **Refused**, `BAD_REWARDS`, each in a sentence: a kind that is not the word "animal" or
    "task"; sizes that are no tuple of `Size`s, a size named twice, or by no text, empty or with a
    ':'; a default or a rule's size not declared; a size both linked and the task's own, a linked
    size setting only one of base and multiple, its base undeclared or itself linked, or its
    multiple not a finite number above 0; an amount (`ml`) in a declaration of the animal's sizes,
    or a size without one in a declaration of the task's; an `ml`, a gap or a delay not a finite
    number of 0 or more; a form neither `Pour` nor `Pulses`, pulses in no whole number of groups
    from 1; a rule that is none of the four, named twice, or by no text, empty or with a ':'; a
    chance's, a streak's or a schedule's count not a whole number from 1, a timed schedule's
    seconds not a finite number of 0 or more, and a schedule setting other than exactly one of
    its three; a schedule's list naming a block no plan has, or a place not a whole number from
    1; and a pay by condition naming a condition no plan has, or a size undeclared. A task's own
    setting named in the reward settings' namespace (`declarations.is_reward_setting`) is
    refused too, as no reward setting could be told from it. **`UNDECLARED_SIZE`**, refused: a
    `Reward` naming a size the declaration lacks -- a task declaring none may pay only
    `reward_correct`, as before.

    **On the Python loop** (`engine` false, every load until the Rust engine's), a size in pulses
    or with a delay above 0 is refused, `NEEDS_PACER`, naming the engine's pacer; on the engine it
    loads. **A delay past 10 s** is warned in every kind on either, `LONG_REWARD_DELAY`, never
    refused for its length."""
    from wl_xcon.declarations import rewarded_through

    rewards = rewards_of(task)
    findings: list[Finding] = []

    def refuse(said: str) -> None:
        findings.append(Finding(BAD_REWARDS, said))

    for param in task.params:
        if is_reward_setting(param.name):
            refuse(f"setting {param.name!r} is named in the reward settings' namespace "
                   f"(reward:...), which only the reward declaration's settings use; give it "
                   f"another name")
    kind = rewards.kind
    if kind not in REWARD_KINDS:
        refuse(f"the reward declaration's kind is {kind!r}, and it is the word 'animal' (the "
               f"animal's sizes) or 'task' (the task's own), written out")
    sizes = rewards.sizes
    if not isinstance(sizes, tuple):
        refuse(f"the reward declaration's sizes are {sizes!r}, and they are a tuple of Sizes")
    sizes = tuple(sizes) if isinstance(sizes, (list, tuple)) else ()
    by_name: dict[str, Size] = {}
    for size in sizes:
        if not isinstance(size, Size):
            refuse(f"the reward declaration's sizes hold {size!r}, which is no Size")
            continue
        if not isinstance(size.name, str) or not size.name or ":" in size.name:
            refuse(f"a size is named {size.name!r}, and a size's name is text, not empty, without "
                   f"':' (its settings are named reward:<size>:<field>)")
            continue
        if size.name in by_name:
            refuse(f"size {size.name!r} is declared twice; each size is declared once")
            continue
        by_name[size.name] = size
    named = ", ".join(repr(name) for name in by_name) or "none"
    if not isinstance(rewards.default, str) or rewards.default not in by_name:
        refuse(f"the default size {rewards.default!r} is no size the declaration declares; "
               f"declare it, or name one of: {named}")
    for name, size in by_name.items():
        linked = size.base is not None or size.multiple is not None
        if (size.base is None) != (size.multiple is None):
            given, absent = (("base", "multiple") if size.base is not None
                             else ("multiple", "base"))
            refuse(f"size {name!r} sets {given}={getattr(size, given)!r} and no {absent}; a "
                   f"linked size sets both, an independent one neither")
        elif linked:
            base = by_name.get(size.base) if isinstance(size.base, str) else None
            if base is None:
                refuse(f"size {name!r} is linked to {size.base!r}, which is no size the "
                       f"declaration declares; a linked size's base is an independent size "
                       f"declared beside it")
            elif base.base is not None or base.multiple is not None:
                refuse(f"size {name!r} is linked to {size.base!r}, which is itself linked; a "
                       f"linked size's base is an independent size, so no chain is followed")
            if not (_is_number(size.multiple) and _real(size.multiple) and size.multiple > 0):
                refuse(f"size {name!r}'s multiple is {size.multiple!r}, and a linked size's "
                       f"multiple is a finite number above 0")
        if linked and size.ml is not None:
            refuse(f"size {name!r} is linked and sets ml={size.ml!r}; a size is independent, "
                   f"linked (base and multiple) or the task's own (ml), one of the three")
        elif kind == ANIMAL and size.ml is not None:
            refuse(f"size {name!r} sets ml={size.ml!r} in a declaration of the animal's sizes, "
                   f"whose amounts come from the animal's limits; declare kind='task' to give "
                   f"every size its amount, or take the ml out")
        elif kind == TASK_SIZES and size.ml is None:
            refuse(f"size {name!r} sets no ml in a declaration of the task's sizes, where every "
                   f"size states its amount in mL; give it ml=, or declare kind='animal'")
        if size.ml is not None and not _from_zero(size.ml):
            refuse(f"size {name!r}'s ml is {size.ml!r}, and it is a finite number of 0 or more")
        form = size.form
        if isinstance(form, Pulses):
            if not _whole_from(form.groups, 1):
                refuse(f"size {name!r}'s pulses come in {form.groups!r} groups, and that is a "
                       f"whole number, 1 or more")
            if not _from_zero(form.gap_s):
                refuse(f"size {name!r}'s gap_s is {form.gap_s!r}, and it is a finite number of 0 "
                       f"or more")
            if not engine:
                findings.append(Finding(NEEDS_PACER, PACER_SAID.format(size=name, what="pulses")))
        elif not isinstance(form, Pour):
            refuse(f"size {name!r}'s form is {form!r}, and it is Pour() or Pulses(groups, gap_s)")
        if not _from_zero(size.delay_s):
            refuse(f"size {name!r}'s delay_s is {size.delay_s!r}, and it is a finite number of 0 "
                   f"or more")
        elif size.delay_s > 0:
            if not engine:
                findings.append(Finding(NEEDS_PACER, PACER_SAID.format(size=name, what="a delay")))
            if size.delay_s > DELAY_WARNED_PAST_S:
                findings.append(Finding(LONG_REWARD_DELAY, (
                    f"{name}'s delay is {size.delay_s:g} s, past {DELAY_WARNED_PAST_S:g} s"),
                    blocking=False, accepted_in=SESSION_KINDS))
    # **The rules**, against the conditions and blocks the task's plans have.
    conditions, blocks = _planned(task)
    rules = rewards.rules
    if not isinstance(rules, tuple):
        refuse(f"the reward declaration's rules are {rules!r}, and they are a tuple of rules")
    rules = tuple(rules) if isinstance(rules, (list, tuple)) else ()
    seen: set[str] = set()
    for rule in rules:
        if not isinstance(rule, _RULES):
            refuse(f"the reward declaration's rules hold {rule!r}, which is no rule: "
                   f"ByCondition, ByChance, ByStreak or BySchedule")
            continue
        name = rule.name
        if not isinstance(name, str) or not name or ":" in name:
            refuse(f"a rule is named {name!r}, and a rule's name is text, not empty, without ':' "
                   f"(its settings are named reward:rule:<rule>:<field>)")
            continue
        if name in seen:
            refuse(f"two rules are named {name!r}; each rule's settings are named by it "
                   f"(reward:rule:<rule>:<field>), so each has its own")
            continue
        seen.add(name)
        if isinstance(rule, ByCondition):
            pays = rule.pays
            if not isinstance(pays, dict) or not pays:
                refuse(f"rule {name!r} pays {pays!r}, and it is a dict of condition names to size "
                       f"names, one or more")
                continue
            for condition, size in pays.items():
                if condition not in conditions:
                    refuse(f"rule {name!r} pays by condition {condition!r}, which no plan of the "
                           f"task has")
                if not isinstance(size, str) or size not in by_name:
                    refuse(f"rule {name!r} pays condition {condition!r} {size!r}, which is no "
                           f"size the declaration declares")
            continue
        if not isinstance(rule.size, str) or rule.size not in by_name:
            refuse(f"rule {name!r} picks {rule.size!r}, which is no size the declaration "
                   f"declares")
        if isinstance(rule, (ByChance, ByStreak)):
            field = "one_in" if isinstance(rule, ByChance) else "after"
            if not _whole_from(getattr(rule, field), 1):
                refuse(f"rule {name!r}'s {field} is {getattr(rule, field)!r}, and it is a whole "
                       f"number, 1 or more")
            continue
        given = [field for field in ("every", "every_s", "trials")
                 if getattr(rule, field) is not None]
        if not given:
            refuse(f"rule {name!r} sets none of every, every_s and trials; a schedule sets "
                   f"exactly one")
        elif len(given) > 1:
            refuse(f"rule {name!r} sets {_said_together(given)}; a schedule sets exactly one of "
                   f"every, every_s and trials")
        if rule.every is not None and not _whole_from(rule.every, 1):
            refuse(f"rule {name!r}'s every is {rule.every!r}, and it is a whole number, 1 or more")
        if rule.every_s is not None and not _from_zero(rule.every_s):
            refuse(f"rule {name!r}'s every_s is {rule.every_s!r}, and it is a finite number of "
                   f"seconds, 0 or more")
        if rule.trials is not None:
            if not isinstance(rule.trials, dict):
                refuse(f"rule {name!r} lists trials {rule.trials!r}, and they are a dict of block "
                       f"names to tuples of places")
                continue
            for block, places in rule.trials.items():
                if block not in blocks:
                    refuse(f"rule {name!r} lists trials of block {block!r}, which no plan of the "
                           f"task has")
                if not (isinstance(places, tuple) and places
                        and all(_whole_from(place, 1) for place in places)):
                    refuse(f"rule {name!r} lists trials {places!r} of block {block!r}, and each "
                           f"is a trial's place in its block, a whole number from 1")
    # **What the structures pay**: a size the declaration declares, by name.
    for ref in sorted(rewarded_through(task)):
        if ref in by_name:
            continue
        if task.rewards is None:
            said = (f"the task pays {ref!r}, which is no size it declares; a task with no reward "
                    f"declaration pays the animal's reward_correct alone, so declare its sizes "
                    f"(Task(rewards=Rewards(...))) or pay 'reward_correct'")
        else:
            said = (f"the task pays {ref!r}, which is no size its reward declaration declares; "
                    f"declare it, or pay one of: {named}")
        findings.append(Finding(UNDECLARED_SIZE, said))
    return findings


#: **A token declaration's faults** (`task.Tokens`; XC-289, the reward structure plan's Task 14), and
#: a `Token` or an `Exchange` written where it cannot mean what it says, each refused in a sentence
#: saying what to write.
BAD_TOKENS = "bad-tokens"
#: **A trigger paid inside a trial, on the Python loop** (the plan's call 5): a full row and the
#: animal's cash-out are paid on the edge that brings them about, which only the Rust trial engine
#: can do (token §17), so on this loop a task declaring either is refused, naming the engine.
NEEDS_ENGINE = "needs-engine"

#: The engine refusal's sentence, for a trigger as a task writes it.
ENGINE_SAID = ("the token trigger {trigger} exchanges tokens inside a trial, which needs the Rust "
               "trial engine (ADR-0015); on today's loop nothing in a trial could pay it, so the "
               "task is refused")

#: The triggers, as a refusal names them.
_TRIGGERS = (FullRow, CashOut, EveryN, EndOfBlock)
_TRIGGERS_SAID = "FullRow(), CashOut(), EveryN(n) and EndOfBlock()"

#: What a gain or a loss names a condition by (the controller's ruling F16).
_CONDITION_KEY = "condition:"
#: An explicit outcome-in-condition key's joint, and the outcomes it may not name (`tokens.AT`,
#: `tokens.NO_CONDITION_TOKENS`; the PI's ruling R-C, 2026-12-21).
_AT = "@"
_NO_CONDITION_TOKENS = frozenset({"animal_changed", "left"})


def _token_faults(task: Task, engine: bool) -> list[Finding]:
    """**The load-time checks of a task's tokens** (`task.Tokens`; the token economy design's §5 to
    §8; the reward structure plan's Task 14). **Refused**, `BAD_TOKENS`, each in a sentence: a gain
    or a loss that is no dict, names neither an outcome's value nor `condition:<name>` of a
    condition some plan has, or gives a count not a whole number from 1, and an outcome or
    condition both gaining and losing; a maximum balance or a debt warning's trials not a whole
    number from 1; a debt neither True nor False; triggers that are no non-empty tuple of the four,
    a trigger declared twice, every N trials with N not a whole number from 1; an exchange that is
    no `TokenExchange`, pays a size the reward declaration does not declare, or whose `per_token`
    is neither True nor False; a look that is no `TokenLook`, a shape neither "disc" nor "square",
    a color that is no `Color`, a place that is no position, a size or spacing not a finite number
    of degrees above 0. **And the actions**: a `Token` counting a number not whole, or 0, named
    by no text, empty or with a ':', or one name counting two numbers (one setting, one default);
    a `Token` or an `Exchange` in a task declaring no tokens; an `Exchange` where the tokens
    declare no `CashOut()`. **On the Python loop** (`engine` false), `FullRow()` and `CashOut()`
    are refused, `NEEDS_ENGINE`, naming the Rust engine (the plan's call 5)."""
    findings: list[Finding] = []

    def refuse(said: str) -> None:
        findings.append(Finding(BAD_TOKENS, said))

    actions = [action for structure in task.structures.values()
               for _, action in actions_of(structure) if isinstance(action, (Token, Exchange))]
    counted: dict[str, object] = {}
    for action in dict.fromkeys(actions):
        if not isinstance(action, Token):
            continue
        name, count = action.name, action.count
        if not isinstance(name, str) or not name or ":" in name:
            refuse(f"a Token is named {name!r}, and a Token's name is text, not empty, without ':' "
                   f"(its count is the default of the setting reward:tokens:action:<name>)")
            continue
        if not (isinstance(count, int) and not isinstance(count, bool) and count != 0):
            refuse(f"Token {name!r} counts {count!r}, and it is a whole number other than 0: +n "
                   f"gains n tokens, -n loses n")
            continue
        if name in counted and counted[name] != count:
            refuse(f"two Tokens named {name!r} count {counted[name]!r} and {count!r}; one name is "
                   f"one setting ({token_setting(name)}), so one default")
            continue
        counted.setdefault(name, count)
    tokens = task.tokens
    if tokens is None:
        for action in dict.fromkeys(actions):
            written = (f"Token({action.count!r}, {action.name!r})" if isinstance(action, Token)
                       else "Exchange()")
            kind = type(action).__name__
            refuse(f"the task's structures hold {written}, and the task declares no tokens; "
                   f"declare them (Task(tokens=Tokens(...))) or take the {kind} out")
        return findings
    conditions, _ = _planned(task)
    sides: dict[str, set] = {}
    for side in ("gain", "loss"):
        rules = getattr(tokens, side)
        if not isinstance(rules, dict):
            refuse(f"the tokens' {side} is {rules!r}, and it is a dict of an outcome's value (such "
                   f"as 'correct') or 'condition:<name>' to a whole number of tokens")
            continue
        sides[side] = set(rules)
        for key, count in rules.items():
            named, _, within = (key.partition(_AT + _CONDITION_KEY) if isinstance(key, str)
                                else (key, "", ""))
            if isinstance(key, str) and key.startswith(_CONDITION_KEY):
                condition = key[len(_CONDITION_KEY):]
                if condition not in conditions:
                    refuse(f"the tokens' {side} names condition {condition!r}, which no plan of "
                           f"the task has")
            elif within:
                # **An outcome named in a condition** (the PI's ruling R-C, 2026-12-21: "a task may
                # name other outcomes explicitly"): an outcome's value, never the kiosk's two ends,
                # on which no condition's tokens move; and a condition some plan has.
                if named not in _OUTCOME_VALUES or named in _NO_CONDITION_TOKENS:
                    refuse(f"the tokens' {side} names {key!r}, and before '@condition:' is an "
                           f"outcome's value (such as 'fixation_break'), never animal_changed or "
                           f"left, on which no condition's tokens move")
                if within not in conditions:
                    refuse(f"the tokens' {side} names condition {within!r}, which no plan of the "
                           f"task has")
            elif not (isinstance(key, str) and key in _OUTCOME_VALUES):
                refuse(f"the tokens' {side} names {key!r}, which is neither an outcome's value "
                       f"(such as 'correct'), 'condition:<name>' nor "
                       f"'<outcome>@condition:<name>'")
            if not _whole_from(count, 1):
                refuse(f"the tokens' {side} for {key!r} is {count!r}, and it is a whole number, 1 "
                       f"or more")
    for key in sorted(sides.get("gain", set()) & sides.get("loss", set()), key=repr):
        refuse(f"the tokens' gain and loss both name {key!r}; an outcome or a condition gains or "
               f"loses, not both")
    for field in ("max_balance", "debt_warn_trials"):
        if not _whole_from(getattr(tokens, field), 1):
            refuse(f"the tokens' {field} is {getattr(tokens, field)!r}, and it is a whole number, "
                   f"1 or more")
    if not isinstance(tokens.debt, bool):
        refuse(f"the tokens' debt is {tokens.debt!r}, and it is True (the balance may go below "
               f"zero) or False")
    triggers = tokens.triggers
    if not isinstance(triggers, tuple) or not triggers:
        refuse(f"the tokens' triggers are {triggers!r}, and they are a tuple of {_TRIGGERS_SAID}, "
               f"one or more")
    triggers = tuple(triggers) if isinstance(triggers, (list, tuple)) else ()
    declared: list[str] = []
    for trigger in triggers:
        if not isinstance(trigger, _TRIGGERS):
            refuse(f"the tokens' triggers hold {trigger!r}, which is no trigger: FullRow(), "
                   f"CashOut(), EveryN(n) or EndOfBlock()")
            continue
        kind = type(trigger).__name__
        if kind in declared:
            refuse(f"the tokens' triggers name {kind} twice; each trigger is declared once")
            continue
        declared.append(kind)
        if isinstance(trigger, EveryN) and not _whole_from(trigger.n, 1):
            refuse(f"the token trigger EveryN's n is {trigger.n!r}, and it is a whole number, 1 or "
                   f"more")
        if isinstance(trigger, (FullRow, CashOut)) and not engine:
            findings.append(Finding(NEEDS_ENGINE, ENGINE_SAID.format(trigger=f"{kind}()")))
    if any(isinstance(action, Exchange) for action in actions) and "CashOut" not in declared:
        refuse("the task's structures hold Exchange(), the animal's cash-out, and its tokens "
               "declare no CashOut() trigger; declare it among the triggers, or take the Exchange "
               "out")
    exchange = tokens.exchange
    if not isinstance(exchange, TokenExchange):
        refuse(f"the tokens' exchange is {exchange!r}, and it is a TokenExchange(size, per_token)")
    else:
        sizes = [size.name for size in rewards_of(task).sizes
                 if isinstance(size, Size) and isinstance(size.name, str)] if isinstance(
                     rewards_of(task).sizes, (list, tuple)) else []
        if exchange.size not in sizes:
            named = ", ".join(repr(name) for name in dict.fromkeys(sizes)) or "none"
            refuse(f"the tokens' exchange pays {exchange.size!r}, which is no size the reward "
                   f"declaration declares; declare it, or pay one of: {named}")
        if not isinstance(exchange.per_token, bool):
            refuse(f"the tokens' exchange's per_token is {exchange.per_token!r}, and it is True (a "
                   f"size per token exchanged) or False (one size for the whole balance)")
    look = tokens.look
    if not isinstance(look, TokenLook):
        refuse(f"the tokens' look is {look!r}, and it is a TokenLook(shape, color, at, size_deg, "
               f"spacing_deg)")
        return findings
    if look.shape not in TOKEN_SHAPES:
        refuse(f"the tokens' look's shape is {look.shape!r}, and it is 'disc' or 'square'")
    if not isinstance(look.color, Color):
        refuse(f"the tokens' look's color is {look.color!r}, and it is a color (Gray, xyY, ...)")
    if not is_point(look.at):
        refuse(f"the tokens' look's at is {look.at!r}, and it is a position: Polar(eccentricity, "
               f"direction) or (x, y), in degrees")
    for field in ("size_deg", "spacing_deg"):
        value = getattr(look, field)
        if not (_is_number(value) and _real(value) and math.isfinite(value) and value > 0):
            refuse(f"the tokens' look's {field} is {value!r}, and it is a finite number of degrees "
                   f"above 0")
    # **The row's own name** (`tokens.TOKEN_ROW`; the plan's Task 18): the loop shows the row of
    # tokens under it, so a stimulus of the task's under it would be two on the display as one.
    from wl_xcon.tokens import TOKEN_ROW

    for structure in task.structures.values():
        for _, action in actions_of(structure):
            if isinstance(action, Show) and action.stimulus.name == TOKEN_ROW:
                refuse(f"a stimulus is named {TOKEN_ROW!r}, the name the row of tokens is shown "
                       f"under; name it otherwise")
                return findings
    return findings


#: **A token task's code the allocation does not give** (the reward structure plan's Task 18;
#: ADR-0007: wl-xcon allocates nothing, and a task naming an unallocated code is refused at load).
UNALLOCATED_TOKEN_CODE = "unallocated-token-code"


def _token_code_faults(task: Task, allocation: Allocation) -> list[Finding]:
    """**A task declaring tokens, refused while the allocation lacks any of the four token codes**
    (`codes.TOKEN_EVENTS`; the token economy design's §10): the framework strobes them for its
    gains, losses, exchanges and hand tokens, and a token change the recording cannot time would be
    data no analysis can align. wl-xtasks numbers them (XC-873: 4146 to 4149, in `tasks/allocation.py`
    until it publishes its own), so a token task loads against that allocation; one that lacks any of
    them refuses it, naming wl-xtasks -- never numbered here. A task with no tokens needs none of
    them."""
    if task.tokens is None:
        return []
    given = set(allocation.task_events.values())
    missing = [name for name in TOKEN_EVENTS if name not in given]
    if not missing:
        return []
    return [Finding(UNALLOCATED_TOKEN_CODE, (
        f"the task declares tokens, and the allocation gives no code for {', '.join(missing)}; "
        f"the framework strobes them for its token changes, and wl-xcon numbers no code "
        f"(ADR-0007): wl-xtasks numbers them, in its allocation (wl-xcon's tasks/allocation.py "
        f"until it publishes its own, which gives the four token codes 4146 to 4149); run the "
        f"task against an allocation that gives them"))]


#: Every outcome's value, as a gain or a loss names one.
_OUTCOME_VALUES = frozenset(outcome.value for outcome in Outcome)


def _reaction_time_faults(task: Task) -> list[Finding]:
    """How the task's reaction time is defined (XC-288 §4.3): declared, from a state some structure
    has, ending where that state's transitions go (the engine C1 plan's call 8)."""
    timed = task.reaction_time
    if timed is None:
        return [Finding("no-reaction-time", (
            "the task does not say how its reaction time is defined, from which event to which "
            "(XC-288 §4.3), so its trials' reaction times would mean nothing; declare "
            "reaction_time=ReactionTime(state, to, note)"))]
    states = [
        state
        for structure in task.structures.values()
        for state in structure.states
        if state.name == timed.state
    ]
    if not states:
        return [Finding("bad-reaction-time", (
            f"the reaction time is timed from state {timed.state!r}, which no structure has"))]
    leaves = {edge.to for state in states for edge in state.go}
    return [
        Finding("bad-reaction-time", (
            f"the reaction time ends when {timed.state!r} is left for {_destination(end)}, and "
            f"no structure's {timed.state!r} goes there"))
        for end in timed.to
        if end not in leaves
    ]


def _destination(end: object) -> str:
    """Where a transition goes, as a finding names it: an outcome by its name, a state quoted."""
    return end.name if isinstance(end, Outcome) else repr(end)


def _choice_faults(task: Task) -> list[Finding]:
    """What the task offers to choose between (XC-288 §4.3): declared -- a `Choice`, or `NO_CHOICE`
    for a task that offers none, since an unset choice cannot be told from a forgotten one (the
    engine C1 plan's call 10) -- and each object a window some structure's transition fires on by
    the act the choice names (`CHOSEN_BY`)."""
    choice = task.choice
    if choice is None:
        return [Finding("undeclared-choice", (
            "the task does not say what it offers to choose between (XC-288 §4.3), and an unset "
            "choice cannot be told from a forgotten one; declare choice=Choice(objects, by), or "
            "choice=NO_CHOICE for a task that offers none"))]
    if isinstance(choice, NoChoice):
        return []
    acts = CHOSEN_BY[choice.by]
    chosen = {
        _chosen(edge.guard)
        for structure in task.structures.values()
        for state in structure.states
        for edge in state.go
        if isinstance(edge.guard, acts)
    }
    return [
        Finding("bad-choice", (
            f"{offered!r} is declared a choice made by {choice.by}, and no structure's transition "
            f"fires on a {choice.by} to it"))
        for offered in choice.objects
        if offered not in chosen
    ]


def _chosen(guard: object) -> "str | None":
    """The window -- or, for a lever, the device -- a choosing guard names."""
    return getattr(guard, "window", None) or getattr(guard, "device", None)


#: The constructors that take a position, with where it sits among their positional arguments,
#: and the keywords that name one.
_PLACED = {"Stimulus": (1, "a stimulus's"), "Window": (1, "a window's"),
           "Update": (1, "an update's")}
_POSITION_KEYWORDS = ("at", "at_left", "at_right")
_TRIGONOMETRY = ("cos", "sin")


def _computed_positions(source: Path) -> list[Finding]:
    """**A position a task file computes from `cos` and `sin` itself, a warning** (the PI,
    2026-10-19: "the load check warns where a task computes a position as e·cosθ itself"): per
    axis, `(e·cos θ, e·sin θ)` is less than `e` out off the axes, 7.975° for 8° at 45°, and
    `Polar(e, θ)` is converted exactly. By load the task object holds only the numbers, so the
    file is read with the parser, never a pattern over its text (CLAUDE.md).

    **What it finds**: a call of `math`'s or numpy's `cos` or `sin`, by any name the file imports
    it as, inside a position -- `Stimulus`'s, `Window`'s and `Update`'s, by keyword or in its
    place, and the `at`, `at_left` and `at_right` of each -- written there, through a name the
    file assigns at its top level, or among the choices of a setting a position names by `P`.
    **What it passes**: anything inside a `Polar(...)`, whose fields are an eccentricity and a
    direction however they are computed. **What it misses**: a position a function returns, one
    assigned inside a function or in another module, a name assigned twice (it reads the last),
    anything reached through `getattr`, `eval` or a loop that builds the trial, and trigonometry
    by another route (`cmath`, `scipy`, `numpy.exp(1j·θ)`). A warning in every session kind,
    never a refusal."""
    try:
        tree = ast.parse(source.read_text(encoding="utf-8"), filename=str(source))
    except (OSError, SyntaxError, UnicodeDecodeError):
        return []
    modules: set[str] = set()
    functions: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules |= {a.asname or a.name for a in node.names if a.name in ("math", "numpy")}
        elif isinstance(node, ast.ImportFrom) and node.module in ("math", "numpy"):
            functions |= {a.asname or a.name for a in node.names if a.name in _TRIGONOMETRY}

    def called(node: ast.Call) -> str | None:
        func = node.func
        return func.id if isinstance(func, ast.Name) else (
            func.attr if isinstance(func, ast.Attribute) else None)

    def outside_polar(node: ast.AST):
        """Every node of `node` but those inside a `Polar(...)`."""
        if isinstance(node, ast.Call) and called(node) == "Polar":
            return
        yield node
        for child in ast.iter_child_nodes(node):
            yield from outside_polar(child)

    def trigonometry(expression: ast.AST) -> bool:
        return any(
            isinstance(call, ast.Call) and (
                (isinstance(call.func, ast.Name) and call.func.id in functions)
                or (isinstance(call.func, ast.Attribute) and call.func.attr in _TRIGONOMETRY
                    and isinstance(call.func.value, ast.Name) and call.func.value.id in modules))
            for call in outside_polar(expression))

    assigned = {target.id: (statement.value, statement.lineno) for statement in tree.body
                if isinstance(statement, ast.Assign)
                for target in statement.targets if isinstance(target, ast.Name)}
    chosen: dict[str, tuple[ast.AST, int]] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and called(node) == "Param":
            name = next((a.value for a in node.args[:1] if isinstance(a, ast.Constant)), None)
            name = next((k.value.value for k in node.keywords if k.arg == "name"
                         and isinstance(k.value, ast.Constant)), name)
            choices = next((k.value for k in node.keywords if k.arg == "choices"), None)
            if isinstance(name, str) and choices is not None:
                chosen[name] = (choices, node.lineno)

    found: dict[tuple[int, str], Finding] = {}
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Call) and called(node) in _PLACED):
            continue
        place, whose = _PLACED[called(node)]
        given = [k.value for k in node.keywords if k.arg in _POSITION_KEYWORDS]
        if place is not None and len(node.args) > place:
            given.append(node.args[place])
        for position in given:
            how = None
            if trigonometry(position):
                how = ""
            for name in (n.id for n in outside_polar(position) if isinstance(n, ast.Name)):
                if how is None and name in assigned and trigonometry(assigned[name][0]):
                    how = f" through `{name}` (line {assigned[name][1]})"
            for call in outside_polar(position):
                if (how is None and isinstance(call, ast.Call) and called(call) == "P"
                        and call.args and isinstance(call.args[0], ast.Constant)
                        and call.args[0].value in chosen
                        and trigonometry(chosen[call.args[0].value][0])):
                    how = (f" through the choices of setting {call.args[0].value!r} "
                           f"(line {chosen[call.args[0].value][1]})")
            if how is not None:
                found[(position.lineno, how)] = Finding("computed-position", (
                    f"line {position.lineno}: {whose} position{how} is computed from cos or sin "
                    f"per axis, as (e·cos θ, e·sin θ), which is less than e out off the axes "
                    f"(7.975° for 8° at 45°); write it as Polar(eccentricity, direction), which "
                    f"the rig converts exactly (the PI, 2026-10-19)"),
                    blocking=False, accepted_in=SESSION_KINDS)
    return [found[key] for key in sorted(found)]


def _color_set_names(task: Task) -> list[Finding]:
    """**One color set to a name** (the pop-out search build's final fixes, 2026-11-07): the record
    names a color-set light's set by its name alone, each run's start row defining each set once
    (`declarations.color_sets`), so a task declaring two different sets of one name is refused
    before any run: its lines could not say which set a look was drawn from, and only one could be
    defined."""
    from wl_xcon.declarations import color_sets

    try:
        color_sets(task)
    except ValueError as twice:
        return [Finding("color-set-named-twice", f"{twice} (its record could not be read)")]
    return []


def _hash_faults(task: Task) -> list[Finding]:
    """A run records which version of its task it ran by the task's content hash (XC-288 §4.4), so
    a task whose content cannot be hashed is refused before any run."""
    from wl_xcon.declarations import content_hash

    try:
        content_hash(task)
    except (TypeError, ValueError) as unread:
        return [Finding("unhashable-task", (
            f"the task's content could not be hashed ({unread}), so a run could not record which "
            f"version of it ran (XC-288 §4.4)"))]
    return []


def _counting_faults(task: Task) -> list[Finding]:
    """Each structure's counting table (engine spec §16.1-16.2; engine build C2a). **Refused when a
    structure declares none**, an authoring rule (the PI, 2026-10-11: a break after the stimulus
    has "no default; each task declares", and "the load-time check refuses a task that does not
    say"): a missing table cannot be told from a forgotten one, and the scheduler would have no
    answer for the first such break. **And when its table names no state its stimulus appears
    in, or one the structure does not have** (the PI, 2026-10-13, "Task names it, required"):
    whether a break came before anything was presented is read from that state."""
    findings: list[Finding] = []
    for name, structure in task.structures.items():
        table = structure.counting
        states = sorted(state.name for state in structure.states)
        if table is None:
            findings.append(Finding("undeclared-counting", (
                f"structure {name!r} has no counting table, so nothing says whether a break after "
                f"its stimulus is spent (used up) or owed (shown again); give it "
                f"counting=Counting(after_stimulus=SPENT or OWED) (engine spec §16.2)")))
        elif table.appears is None:
            findings.append(Finding("undeclared-counting", (
                f"structure {name!r}'s counting table does not name the state its stimulus "
                f"appears in, so nothing says whether a break came before anything was presented; "
                f"give it appears=, one of {', '.join(map(repr, states))} -- a cued task's cue")))
        elif table.appears not in states:
            findings.append(Finding("bad-counting", (
                f"structure {name!r}'s counting table says its stimulus appears in "
                f"{table.appears!r}, which is not one of its states "
                f"({', '.join(map(repr, states))})")))
    return findings


def _plan_faults(task: Task) -> list[Finding]:
    """**The load-time checks of a task's plans** (engine spec §13; engine build C2b), under the
    PI's rule of warnings over refusals (2026-10-11: "warnings are more appropriate most of the
    time with an explanation of why ... the experimenter needs free control most of the time").
    **Refused**, `bad-plan`, each sentence saying which plan and block and what to write, only
    what cannot run or would leave the record unreadable: a plan of no blocks; two block types of
    one plan, or two conditions of one block, with one name (each is what a trial's row names it
    by; XC-388); a condition playing a structure the task lacks, or setting a value the task
    cannot take, **or giving a bounded setting, a reward size** (the subject's bounded config and
    the console set it, never a condition; as a draw and a factor of it are refused); a block that
    can never end -- a criterion or a number of trials over no
    conditions (XC-381); a criterion, a fall-back rule, a number of trials, a count or a time
    limit that is no rule at all; weights that are no weights; and, each of which would fault the
    run or the check (the final review of engine build C2b, I1-I3), a block's order that is not
    one the scheduler draws by, its own counting table that is no table, a condition's values
    that are not settings named by text, and a block type or condition named by anything but
    text. **Warned**, accepted in every kind of session, what runs but may not do what was meant,
    each saying why: a criterion block mixing a target-0 condition with others (XC-386); a plan
    with no end of its own and no run time limit -- a training progression's own end only where
    every stage has a time limit and no fall-back rule moves it back (the plan's science review,
    C3); a balanced count that is not whole rounds (the PI, 2026-10-19); a block over before it
    starts; a block's own table saying where its stimulus appears or whether withholding is an
    answer, which only a structure says; a run limit of none; a condition of weight 0 owed
    trials, which is never drawn (the engineering review, I2); weights naming no condition of
    their block, which weigh nothing (Task 6's review); a fall-back rule never judged -- on a plan
    of one stage, or at a stage that always ends before its window is in (Minor 3); and a
    progression prone to move up and back between two stages (the science review, M2). A
    condition's value outside its range is the pre-flight's to re-check widened
    (`preflight.beyond`).

    **Since engine build C3** (its spec §4, §5, §11): a block's conditions are its hand-listed
    ones and those its factorial makes (`variation.expanded`), each checked as a hand-listed one
    is, its name among them; a condition's own range is `_draw_faults`'. **Refused**, `bad-plan`,
    a factorial that cannot make conditions (`refused_factorial`) and a designed order that cannot
    be played as declared (`refused_design`). **Warned**, a sequence a number of trials or a time
    limit can cut short (`cut-sequence`), and a condition's name over `CONDITION_NAME_LIMIT`
    characters (`long-condition-name`). A designed block owes what its order says, so it meets
    neither `empty-block` nor `late-condition`."""
    findings: list[Finding] = []
    declared = {param.name: param for param in task.params}
    held = _held(task)

    def most_answers(block) -> int | None:
        """The most first answers a stage with no criterion can be judged on before its rule ends
        it, however the animal does: where every answer pays its condition -- each table it counts
        by classing every answer counted or spent, so a wrong one is never shown again -- it ends
        once its targets are used up, or its number of trials run if that is more. `None` where a
        criterion, or an answer that does not pay, can keep it going. **A break on a catch trial is
        judged as an answer is** (`Scheduler._scored`; the PI, 2026-12-24), so where a structure
        can end in one it must pay too."""
        if block.criterion is not None or not isinstance(block.conditions, list) or not all(
                isinstance(c, Condition) for c in block.conditions) or not isinstance(
                block.counting, (Counting, type(None))):
            return None
        for condition in block.conditions:
            if not isinstance(condition.structure, (str, type(None))):
                return None
            structure = task.structures.get(condition.structure or task.default)
            table = block.counting if block.counting is not None else (
                None if structure is None else structure.counting)
            if table is None:
                return None
            answers = set(ANSWERS)
            if block.counting is None and structure.counting.withholding:
                answers.add(Outcome.NO_RESPONSE)
            if structure is not None and any(edge.to is Outcome.CATCH_BREAK
                                             for state in structure.states for edge in state.go):
                answers.add(Outcome.CATCH_BREAK)
            if any(table.of(answer, True) not in (COUNTED, SPENT) for answer in answers):
                return None
        targets = sum(c.target for c in block.conditions if isinstance(c.target, int))
        return max(targets, block.trials if isinstance(block.trials, int) else 0)

    def quoted(plan: str) -> str:
        """A plan's name as a finding quotes it: one longer than a start can carry cut to its
        first characters (the final review's T8: the sentence lands in the page's pre-flight
        line, and the rest of it says what is wrong)."""
        return repr(plan if len(plan) <= TEXT_LIMIT else plan[:40] + "…")

    def refuse(plan: str, said: str) -> None:
        findings.append(Finding("bad-plan", f"plan {quoted(plan)}: {said}"))

    def warn(code: str, plan: str, said: str) -> None:
        findings.append(Finding(code, f"plan {quoted(plan)}: {said}", blocking=False,
                                accepted_in=SESSION_KINDS))

    def ranged(part: object) -> "Param | None":
        """The setting a rule's part names (`P`), where the task declares it with a range of
        finite numbers; else `None`."""
        param = declared.get(part.name) if isinstance(part, P) else None
        if param is None or param.choices or not (_finite(param.low) and _finite(param.high)):
            return None
        return param

    def rule(value: object) -> bool:
        """Whether `value` is `(proportion, window)`, a proportion in (0, 1] and a whole window
        from 1 -- **each as written, or a setting the task declares** (`P`; the pop-out search
        build's fix round: read at each judgment, `task.rule_at`) **whose whole range is such a
        proportion, or windows from 1** (the brief's "a proportion must lie in (0, 1] and a
        window must be at least 1")."""
        if not (isinstance(value, tuple) and len(value) == 2):
            return False
        proportion, window = value
        if isinstance(proportion, P):
            param = ranged(proportion)
            if param is None or not 0 < min(param.low, param.high) <= max(
                    param.low, param.high) <= 1:
                return False
        elif not (_finite(proportion) and 0 < proportion <= 1):
            return False
        if isinstance(window, P):
            param = ranged(window)
            return param is not None and min(param.low, param.high) >= 1
        return _is_number(window) and isinstance(window, int) and window >= 1

    #: The task's starting values, which a rule naming a setting is warned about at
    #: (`started`): what a run starts with; a person who changes one live sees the bars as set.
    starts = {param.name: param.start for param in task.params if param.start is not None}

    def started(value: object) -> "tuple[float, int] | None":
        """A rule `rule` accepts, at the task's starting values (`task.rule_at`), or `None` where
        a setting it names starts nowhere."""
        try:
            return rule_at(value, starts)
        except ValueError:
            return None

    def count(value: object) -> bool:
        return value is None or (isinstance(value, int) and not isinstance(value, bool)
                                 and value >= 1)

    def seconds(value: object) -> bool:
        return value is None or (_finite(value) and value > 0)

    def refused_factorial(plan: str, where: str, block: Block) -> bool:
        """Whether `block`'s factorial is refused (engine build C3's call 14; TSK-22), each fault
        refused saying what to write: one that is no `Factorial`; factors that are no dict, or
        none; a factor naming no setting the task declares, or a bounded one; levels that are no
        tuple, or none; a level its setting cannot hold -- one of its choices, a finite number, or
        its own range, a `Distribution`, held to the draw rules by `_draw_faults` -- or one
        `variation.level_name` would write by its place in memory; an exclusion that is no dict,
        is empty, or names a factor or a level the factorial has not; `targets` that are no
        dict; then exclusions leaving no condition, and `targets` naming a condition it does not
        make. A refused factorial's conditions are not made, so its faults are said once."""
        factorial = block.factorial
        if factorial is None:
            return False
        before = len(findings)
        of = f"{where}'s factorial"
        if not isinstance(factorial, Factorial):
            refuse(plan, f"{of} is {factorial!r}, and a block's factorial is a "
                         f"Factorial(factors={{setting: (level, ...)}}), or None")
            return True
        factors = factorial.factors
        if not isinstance(factors, dict) or not factors:
            refuse(plan, f"{of}'s factors are {factors!r}, and they are a dict of one or more of "
                         f"the task's settings to their levels: {{'target_x': (-8.0, 8.0)}}")
            return True
        for factor, levels in factors.items():
            param = declared.get(factor) if isinstance(factor, str) else None
            if held(factor):
                refuse(plan, f"{of} varies {factor!r}, {_held_what(factor)} and no condition "
                             f"varies (welfare); take it out of the factors")
                continue
            if param is None:
                refuse(plan, f"{of} varies {factor!r}, which is no setting the task declares; a "
                             f"factor is one of the task's own settings")
                continue
            if not isinstance(levels, tuple) or not levels:
                refuse(plan, f"{of}'s levels of {factor!r} are {levels!r}, and a factor's levels "
                             f"are a tuple of one or more: (-8.0, 8.0)")
                continue
            for level in levels:
                if isinstance(level, Distribution):
                    continue  # its own range (Q1b), held to the draw rules by `_draw_faults`
                if param.choices and level not in param.choices:
                    refuse(plan, f"{of} gives {factor!r} the level "
                                 f"{_position_said(level, param.choices)}, and it is one of "
                                 f"{_one_of(param.choices)}")
                elif not param.choices and not _finite(level):
                    said = _said(level) if _is_number(level) else repr(level)
                    refuse(plan, f"{of} gives {factor!r} the level {said}, and it takes a finite "
                                 f"number ({param.unit})")
                elif " at 0x" in level_name(level):
                    refuse(plan, f"{of} gives {factor!r} a level written {level_name(level)}, by "
                                 f"its place in memory, which names its conditions differently in "
                                 f"every process; give {factor!r} choices written as text or "
                                 f"numbers")
        exclude = factorial.exclude
        if not isinstance(exclude, tuple):
            refuse(plan, f"{of}'s exclusions are {exclude!r}, and they are a tuple of dicts, each "
                         f"of factors to a level: ({{'target_x': 8.0}},)")
            exclude = ()
        for exclusion in exclude:
            if not isinstance(exclusion, dict) or not exclusion:
                refuse(plan, f"{of} excludes {exclusion!r}, and an exclusion is a dict of one or "
                             f"more factors to a level of each, excluding every combination "
                             f"holding them all: {{'target_x': 8.0}}")
                continue
            for factor, level in exclusion.items():
                if factor not in factors:
                    refuse(plan, f"{of} excludes {exclusion!r}, and {factor!r} is not one of its "
                                 f"factors ({', '.join(map(repr, factors))})")
                elif isinstance(factors[factor], tuple) and level not in factors[factor]:
                    refuse(plan, f"{of} excludes {exclusion!r}, and {level!r} is not one of "
                                 f"{factor!r}'s levels {factors[factor]!r}")
        if not isinstance(factorial.targets, dict):
            refuse(plan, f"{of}'s targets are {factorial.targets!r}, and they are a dict of a "
                         f"condition's name to its target: {{'target_x=8.0': 2}}")
        if len(findings) > before:
            return True
        made = generated(block)
        if not made:
            refuse(plan, f"{of}'s exclusions leave no condition: they exclude every combination "
                         f"of its levels; exclude fewer")
            return True
        names = [condition.name for condition in made]
        stray = [key for key in factorial.targets if key not in names]
        if stray:
            refuse(plan, f"{of}'s targets name {', '.join(map(repr, stray))}, and it makes no "
                         f"condition of that name; its conditions are named from their levels, "
                         f"such as {names[0]!r}")
        return len(findings) > before

    def refused_design(plan_name: str, plan, block: Block, where: str,
                       conditions: list) -> None:
        """A designed order that cannot be played as declared (engine build C3's calls 15 and 16;
        the spec's §5, §11), refused saying what to write, and a sequence that can be cut short,
        warned. **Either**: a criterion, since a designed block ends on its own plan, its number of
        trials or its time limit. **Sequence-balanced**: a depth under 2 or cycles under 1, each a
        whole number; fewer than 2 conditions; a target other than the `cycles * n**(depth - 1)`
        times its sequence plays each past its lead-ins; a number of trials past its sequence,
        which ends it first, each cycle the linear de Bruijn sequence of `n**depth + depth - 1`
        trials, its first `depth - 1` a lead-in (the PI, 2026-10-31, on the engine C3 plan's
        Appendix B, item 1); and the top stage of a training progression, which keeps working past
        its rule while a sequence played out has nothing to draw (review M-8). Warned,
        `cut-sequence`: a number of trials under its sequence, or a time limit, its own or its
        plan's; and `sequence-stage-moves-up`: a stage below a training progression's top, which
        moves up when its sequence is played out, eased trials or not (the PI, 2026-10-31, on
        Appendix B, item 10, "Only warn at load"). **Priming**: a feature
        naming no setting, or one a condition does not set to a value, or set to fewer than two;
        not exactly one of a chance from 0 to 1 and runs, `(low, high)`, whole, `1 <= low <=
        high`; neither a number of trials nor a time limit, which is how it ends; a target other
        than 0, since its order picks each trial. Runs may instead be any of the five
        distributions, each length its draw rounded down, refused where one cannot be drawn or can
        give a length under 1 (`_unrunnable`; the C3 plan's science review, I-8). **Either,
        too**: an `again_at_once` neither True nor False (the C3 plan's engineering review, M-4:
        any other value would be read as one of them)."""
        order = block.order
        if block.criterion is not None:
            refuse(plan_name, f"{where} plays a designed order, {type(order).__name__}, and ends "
                              f"on a criterion; a designed block ends on its own plan, its number "
                              f"of trials or its time limit, so take the criterion out")
        if not isinstance(order.again_at_once, bool):
            refuse(plan_name, f"{where}'s again_at_once is {order.again_at_once!r}, and it is "
                              f"True, a broken trial brought straight back, or False; write one "
                              f"of them")
        if isinstance(order, SequenceBalanced):
            depth, cycles, count_ = order.depth, order.cycles, len(conditions)
            if not _whole_from(depth, 2):
                refuse(plan_name, f"{where}'s sequence has depth {depth!r}, and a depth is a "
                                  f"whole number from 2: 2 balances each pair of conditions, 3 "
                                  f"each triple")
            if not _whole_from(cycles, 1):
                refuse(plan_name, f"{where}'s sequence has {cycles!r} cycles, and its cycles are "
                                  f"a whole number from 1")
            if count_ < 2:
                refuse(plan_name, f"{where} is sequence-balanced over {count_} condition(s), and "
                                  f"a sequence balances how 2 or more follow one another; give it "
                                  f"another condition, or an ordinary order")
            if isinstance(plan.order, ByCriterion) and plan.blocks[-1] is block:
                refuse(plan_name, f"{where} is the top stage of a training progression, which "
                                  f"keeps working past its rule, and a sequence played out has "
                                  f"nothing left to draw; give the top stage an ordinary order")
            elif isinstance(plan.order, ByCriterion):
                # Below the top it ends when its sequence is played out, eased trials included,
                # and the animal moves up (the PI, 2026-10-31, "Only warn at load").
                warn("sequence-stage-moves-up", plan_name, (
                    f"{where} is a training progression's stage below its top, and it is "
                    f"sequence-balanced: it moves up when its sequence is played out, eased "
                    f"trials or not, since a sequence plays each of its places once and is not "
                    f"extended, so trials a live change made easier can move the animal up; each "
                    f"such trial's line names what eased it (eased); a stage the animal must pass "
                    f"on its own is better with an ordinary order and a criterion"))
            if not (_whole_from(depth, 2) and _whole_from(cycles, 1) and count_ >= 2):
                return
            # Each cycle the linear sequence, its first `depth - 1` trials a lead-in (the PI,
            # 2026-10-31): each condition `n**(depth - 1)` times a cycle past them.
            each = cycles * count_ ** (depth - 1)
            cycle = count_ ** depth + depth - 1
            planned = cycles * cycle
            plays = (f"{planned} trials, {cycles} cycle(s) of {cycle}, each opening on a lead-in "
                     f"of {depth - 1}")
            wrong = [condition.name for condition in conditions if condition.target != each]
            if wrong:
                refuse(plan_name, f"{where}'s sequence plays each condition {each} times past its "
                                  f"lead-ins ({plays}), and {', '.join(map(repr, wrong))} "
                                  f"{'is' if len(wrong) == 1 else 'are'} owed otherwise; write "
                                  f"target={each} for each")
            trials = block.trials if count(block.trials) else None
            if trials is not None and trials > planned:
                refuse(plan_name, f"{where} runs {trials} trials, past its sequence ({plays}), "
                                  f"which ends it first; write trials={planned} or fewer, or none")
            cut = [said for said, cuts in (
                (f"its {trials} trials end it before its {planned}",
                 trials is not None and trials < planned),
                ("its time limit can end it first", block.time_limit_s is not None),
                ("the plan's time limit can end it first", plan.time_limit_s is not None),
            ) if cuts]
            if cut:
                warn("cut-sequence", plan_name, (
                    f"{where}'s sequence ({plays}) can be cut short -- {'; '.join(cut)} -- and "
                    f"a sequence cut short is not balanced: the transitions it did not play are "
                    f"missing, recorded on its block's planned sequence, and nothing makes up the "
                    f"trials it did not play; to play it whole, write trials={planned} or none, "
                    f"and no time limit"))
            return
        feature = order.feature
        if not isinstance(feature, str) or feature not in declared:
            refuse(plan_name, f"{where} primes {feature!r}, which is no setting the task "
                              f"declares; a priming block's feature is the setting its conditions "
                              f"set apart, such as the target's appearance")
        else:
            unset = [condition.name for condition in conditions
                     if not isinstance(condition.values, dict) or feature not in condition.values
                     or isinstance(condition.values[feature], Distribution)]
            values = {_grouped(condition.values[feature]) for condition in conditions
                      if condition.name not in unset}
            if unset:
                refuse(plan_name, f"{where} primes {feature!r}, and its condition(s) "
                                  f"{', '.join(map(repr, unset))} set it to no value; each of its "
                                  f"conditions sets the feature to a value, which a run repeats "
                                  f"or switches")
            elif len(values) < 2:
                refuse(plan_name, f"{where} primes {feature!r}, which its conditions set to "
                                  f"{len(values)} value(s), and priming repeats or switches "
                                  f"between 2 or more; give its conditions two values or more")
        chance, runs = order.chance, order.runs
        if (chance is None) == (runs is None):
            said = ("neither a chance nor runs" if chance is None
                    else "both a chance and runs")
            refuse(plan_name, f"{where}'s priming gives {said}; give exactly one: chance=, the "
                              f"chance the next trial repeats the last one's feature, or "
                              f"runs=(low, high), how many trials of one feature come before a "
                              f"switch")
        elif chance is not None and not (_finite(chance) and 0 <= chance <= 1):
            refuse(plan_name, f"{where}'s chance of a repeat is {chance!r}, and a chance is a "
                              f"number from 0 to 1")
        elif isinstance(runs, Distribution):
            why = _unrunnable(runs)
            if why is not None:
                refuse(plan_name, f"{where}'s runs cannot be drawn: {why}")
        elif runs is not None and not (
                isinstance(runs, tuple) and len(runs) == 2
                and all(_whole_from(length, 1) for length in runs) and runs[0] <= runs[1]):
            refuse(plan_name, f"{where}'s runs are {runs!r}, and runs are (low, high), whole "
                              f"numbers with 1 <= low <= high, such as (3, 7), or a distribution "
                              f"of lengths, such as NonAging(3, 5, 12)")
        if block.trials is None and block.time_limit_s is None:
            refuse(plan_name, f"{where} primes with no number of trials and no time limit, which "
                              f"is how a priming block ends; give it trials= or time_limit_s=")
        owed = [condition.name for condition in conditions if condition.target != 0]
        if owed:
            refuse(plan_name, f"{where} primes, and {', '.join(map(repr, owed))} "
                              f"{'is' if len(owed) == 1 else 'are'} owed trials; a priming "
                              f"block owes none, its order picking each trial, so write target=0 "
                              f"for each")

    for name, plan in task.plans.items():
        order = plan.order
        if not isinstance(name, str) or not 0 < len(name) <= TEXT_LIMIT:
            # The wire carries a plan's name as text of 1 to `TEXT_LIMIT` characters, so a longer
            # one could be offered on the page and never started (the review of Task 8, Minor 3).
            refuse(name if isinstance(name, str) and name else "?",
                   f"its name is {len(name) if isinstance(name, str) else 0} characters, and a "
                   f"plan's name is 1 to {TEXT_LIMIT}, the most a start can carry over the link; "
                   f"give it a shorter name")
        if not plan.blocks:
            refuse(name, "it has no blocks, so a run of it would have nothing to play; give it "
                         "blocks=[Block(...), ...]")
            continue
        # Only text names are compared: one of anything else is refused below, and numbers and
        # text cannot be sorted together (the final review's I3).
        names = [block.name for block in plan.blocks if isinstance(block.name, str)]
        for twice in sorted({n for n in names if names.count(n) > 1}):
            refuse(name, f"two of its block types are named {twice!r}, and each trial's row names "
                         f"its block's type by its name (wl-preproc reads it so); name each once")
        if not seconds(plan.time_limit_s):
            refuse(name, f"its time limit is {plan.time_limit_s!r}, and a run's time limit is a "
                         f"number of seconds above zero, or None")
        counted = getattr(order, "cycles", None) if isinstance(order, Cyclic) else getattr(
            order, "blocks", None)
        if not count(counted):
            refuse(name, f"its order's count is {counted!r}, and a count of blocks or cycles is a "
                         f"whole number from 1, or None for no count")
        fall_back = order.fall_back if isinstance(order, ByCriterion) else None
        margin = order.margin if isinstance(order, ByCriterion) else 0
        # **A suggestion's margin** (the PI, 2026-11-08, "Stay up until 3 below"): a whole number of
        # answers from 0, or a setting the task declares whose range starts at 0 or more.
        if isinstance(margin, P):
            param = ranged(margin)
            if param is None or min(param.low, param.high) < 0:
                refuse(name, f"its suggestions' margin is setting {margin.name!r}, and a margin is "
                             f"a setting of numbers the task declares with a range from 0 or "
                             f"more answers")
        elif isinstance(margin, bool) or not isinstance(margin, int) or margin < 0:
            refuse(name, f"its suggestions' margin is {margin!r}, and a margin is a whole number "
                         f"of answers from 0, or a setting")
        if isinstance(order, ByCriterion) and order.confirm:
            for said in margin_reaches(plan, declared):
                warn("margin-reaches-bar", name, said)
        if fall_back is not None and not rule(fall_back):
            refuse(name, f"its fall-back rule is {fall_back!r}, and a rule is (proportion, "
                         f"window): a proportion above 0 and at most 1, over a window of 1 or "
                         f"more answers, each a number or a setting the task declares whose "
                         f"range holds only such values")
        untimed = [block.name for block in plan.blocks if block.time_limit_s is None]
        if isinstance(order, ByCriterion):
            # **A training progression ends of itself only where every stage has a time limit and
            # no fall-back rule moves it back** (the plan's science review, C3): an animal that
            # never meets an untimed stage's rule works on there, and a fall-back can move a run of
            # timed stages up and back forever.
            top = plan.blocks[-1].name
            why = ((f"stage {top!r} is the top stage and has no time limit, so an animal that "
                    f"meets its rule works on there" if untimed == [top] else
                    f"an animal that never meets the rule of stage {untimed[0]!r}, which has no "
                    f"time limit, works on there") if untimed
                   else "its fall-back rule can move a run up and back between its timed stages "
                        "forever")
            endless = bool(untimed) or fall_back is not None
        else:
            # Each order's own count (the final review's T6, N4): `Cyclic` counts cycles,
            # `Balanced` and `Random` blocks.
            why = (f"a count of none repeats its blocks without end; give the order a count -- "
                   f"{'cycles=' if isinstance(order, Cyclic) else 'blocks='} -- and it ends "
                   f"after that many")
            endless = isinstance(order, (Cyclic, Balanced, Random)) and counted is None
        if endless and plan.time_limit_s is None:
            warn("endless-plan", name, (
                "it has no end of its own and no time limit, so a run of it goes on until a "
                f"person stops it, a scheduled stop or the out-of-cage limit ends it ({why}); give "
                "the plan time_limit_s= to end it sooner"))
        if fall_back is not None and rule(fall_back) and started(fall_back) is not None:
            proportion, window = started(fall_back)
            if len(plan.blocks) == 1:
                warn("fall-back-unjudged", name, (
                    "it has one stage and a fall-back rule, and the first stage has no stage below "
                    "it to fall back to, so the rule is never applied; give the plan another "
                    "stage, or no fall_back"))
            for block in plan.blocks[1:-1]:
                most = most_answers(expanded(block))
                if most is not None and most < window:
                    warn("fall-back-unjudged", name, (
                        f"stage {block.name!r} has no criterion and every answer pays its "
                        f"condition, so it ends on its rule after {most} first answers at most, "
                        f"and the fall-back rule, judged once {window} first answers are in, is "
                        f"never judged there"))
            for at, block in enumerate(plan.blocks[:-1]):
                if (block.criterion is None or not rule(block.criterion)
                        or started(block.criterion) is None):
                    continue
                bar, judged = started(block.criterion)
                if proportion >= bar:
                    warn("fall-back-bounce", name, (
                        f"its fall-back rule, under {proportion:.0%} of the last {window} first "
                        f"answers right, is at or above stage {block.name!r}'s bar of "
                        f"{bar:.0%}, so an animal that just passes {block.name!r} can be moved "
                        f"back from the stage above at the rate that passed it, up and back "
                        f"again"))
                if at >= 1 and judged < window:
                    warn("fall-back-bounce", name, (
                        f"stage {block.name!r} judges its last {judged} answers and the fall-back "
                        f"rule the last {window} first answers, so it can be passed while the "
                        f"fall-back's are under its bar -- a move up counts first -- and the stage "
                        f"above can then move the animal back down"))
        if isinstance(order, Balanced) and counted is not None and counted % len(plan.blocks):
            warn("unbalanced-plan", name, (
                f"{counted} blocks of {len(plan.blocks)} block types are not whole rounds, so its "
                f"last round shows only {counted % len(plan.blocks)} of them, chosen by the run's "
                f"seed, and they run once more than the rest"))
        for block in plan.blocks:
            where = f"block {block.name!r}"
            if not isinstance(block.name, str):
                # Each trial's row names its block's type by its name (wl-preproc reads it so):
                # a number there is written as a number (the final review's I3).
                refuse(name, f"a block type is named {block.name!r}, which is not text, and each "
                             f"trial's row names its block's type by its name; name it by text, "
                             f"such as 'easy'")
            if not isinstance(block.conditions, list) or not all(
                    isinstance(c, Condition) for c in block.conditions):
                refuse(name, f"{where}'s conditions are {block.conditions!r}, and a block's "
                             f"conditions are a list of Conditions")
                continue
            # **A factorial's conditions are ordinary ones** (engine build C3's call 14), made
            # after the hand-listed ones and checked as they are; a refused factorial makes none.
            unmade = refused_factorial(name, where, block)
            conditions = list(block.conditions if unmade else expanded(block).conditions)
            untexted = [c.name for c in conditions if not isinstance(c.name, str)]
            if untexted:
                # A trial's condition is recorded by its name (TSK-61): one named by a number is
                # written as a number in `trials.jsonl`'s `condition`, and one named by a list
                # cannot be counted by name (the final review's I3).
                for odd in untexted:
                    refuse(name, f"{where} has a condition named {odd!r}, which is not text, and "
                                 f"each trial's row names its condition by its name; name it by "
                                 f"text, such as 'near'")
                continue
            named = [c.name for c in conditions]
            for twice in sorted({n for n in named if named.count(n) > 1}):
                refuse(name, f"{where} has two conditions named {twice!r}: they would share one "
                             f"count, and each trial's row names its condition by its name "
                             f"(XC-388); name each once")
            if not conditions and not unmade and (
                    block.criterion is not None or block.trials is not None):
                rule_ = "a criterion" if block.criterion is not None else "a number of trials"
                refuse(name, f"{where} has no conditions and ends on {rule_}, which a block that "
                             f"draws no trial can never meet (XC-381); give it conditions")
            if block.criterion is not None and not rule(block.criterion):
                refuse(name, f"{where}'s criterion is {block.criterion!r}, and a criterion is "
                             f"(proportion, window): a proportion above 0 and at most 1, over a "
                             f"window of 1 or more answers, each a number or a setting the task "
                             f"declares whose range holds only such values")
            if not count(block.trials):
                refuse(name, f"{where}'s number of trials is {block.trials!r}; a number of "
                             f"trials is a whole number from 1, or None")
            if not seconds(block.time_limit_s):
                refuse(name, f"{where}'s time limit is {block.time_limit_s!r}; a time limit is a "
                             f"number of seconds above zero, or None")
            designed = isinstance(block.order, (SequenceBalanced, Priming))
            if not isinstance(block.order, (
                    Shuffled, WithReplacement, Constrained, SequenceBalanced, Priming)):
                # The five the scheduler draws by: anything else, a bare `Order()` among them,
                # faulted the block's first draw (the final review's I1).
                refuse(name, f"{where}'s order is {block.order!r}, and a block's order is how its "
                             f"conditions follow one another: Shuffled(), WithReplacement(), "
                             f"Constrained(), SequenceBalanced() or Priming(feature=...); the "
                             f"order of the blocks is the plan's, order=")
            elif isinstance(block.order, Constrained) and (
                    isinstance(block.order.max_run, bool)
                    or not isinstance(block.order.max_run, int)):
                refuse(name, f"{where}'s longest run is {block.order.max_run!r}, and it is a whole "
                             f"number of trials, 1 or more")
            elif designed:
                refused_design(name, plan, block, where, conditions)
            weights = getattr(block.order, "weights", {})
            if not isinstance(weights, dict):
                refuse(name, f"{where}'s weights are {weights!r}, and weights are a dict of "
                             f"condition name to a number: {{'near': 2.0}}")
                weights = {}
            if any(not _finite(w) or w < 0 for w in weights.values()) or (
                    weights and conditions
                    and not any(weights.get(c.name, 1.0) > 0 for c in conditions)):
                refuse(name, f"{where}'s weights are {weights!r}: each a number of 0 or more, at "
                             f"least one condition's above 0")
            else:
                never = [c.name for c in conditions if weights.get(c.name, 1.0) == 0
                         and isinstance(c.target, int) and c.target > 0]
                if never:
                    # The engine C2b plan's engineering review, I2: a weight of 0 is never drawn.
                    warn("weightless-condition", name, (
                        f"{where}'s condition(s) {', '.join(map(repr, never))} weigh 0, so its "
                        f"order never draws them, and they are owed trials: a block of it cannot "
                        f"use up its targets and end on its rule, and once the others are paid a "
                        f"run of it ends, saying it can draw no further trial; give each a weight "
                        f"above 0, or a target of 0"))
            stray = [key for key in weights if key not in named]
            if stray:
                warn("unknown-weight", name, (
                    f"{where}'s weights name {', '.join(map(repr, stray))}, which no condition of "
                    f"the block is called, so they weigh nothing; "
                    + (f"check the spelling against {', '.join(map(repr, named))}" if named
                       else "the block has no conditions")))
            if isinstance(block.order, Constrained) and isinstance(
                    block.order.max_run, int) and not isinstance(
                    block.order.max_run, bool) and block.order.max_run < 1:
                warn("no-run-limit", name, (
                    f"{where}'s longest run is {block.order.max_run!r}, which limits no run of one "
                    f"condition; give it 1 or more"))
            for condition in conditions:
                of = f"{where}'s condition {condition.name!r}"
                if len(condition.name) > CONDITION_NAME_LIMIT:
                    # The controller's ruling 5 and the outline review's M-14 (2026-10-30).
                    longest = len(condition.name)
                    warn("long-condition-name", name, (
                        f"{where}'s condition {condition.name[:40] + '…'!r} is named in "
                        f"{longest} characters, over {CONDITION_NAME_LIMIT}: a person clears what "
                        f"a condition owes by naming it in at most {CONDITION_NAME_LIMIT}, so "
                        f"cannot clear this one from the console, and wl-preproc's main-sequence "
                        f"table groups trials by condition names of up to {_GROUP_NAME_LIMIT} "
                        f"characters, so "
                        + ("this one's trials are left out of their condition's group"
                           if longest > _GROUP_NAME_LIMIT
                           else f"this one's trials still group, though a name past "
                                f"{_GROUP_NAME_LIMIT} would not")
                        + "; give it, or its factors and levels, shorter names"))
                if (isinstance(condition.target, bool) or not isinstance(condition.target, int)
                        or condition.target < 0):
                    refuse(name, f"{of} has target {condition.target!r}; a target is a whole "
                                 f"number of 0 or more")
                if condition.structure is not None and (
                        not isinstance(condition.structure, str)
                        or condition.structure not in task.structures):
                    refuse(name, f"{of} plays structure {condition.structure!r}, which the task "
                                 f"does not have ({', '.join(map(repr, task.structures))})")
                values = condition.values
                if not isinstance(values, dict):
                    # Its values are read as a dict at its first trial (the final review's I3).
                    refuse(name, f"{of} sets {values!r}, and a condition's values are a dict of "
                                 f"setting name to value: {{'target_x': 5.0}}")
                    values = {}
                for setting, value in values.items():
                    param = declared.get(setting)
                    if isinstance(value, Distribution):
                        continue  # its own range (Q1b), held to the draw rules by `_draw_faults`
                    if not isinstance(setting, str):
                        refuse(name, f"{of} sets a value keyed {setting!r}, and a condition names "
                                     f"each setting it sets by text, as the task declares it")
                    elif held(setting):
                        # A reward size is delivered from the session's bounds, whatever a condition
                        # says, so its trial line would record a dose no trial was given (the
                        # re-review of the C3 plan's Task 19, out-of-scope 1): refused as a draw and
                        # a factor of it are, by its name whether or not the task declares a
                        # setting of it -- a size it declares and a reward setting too (the reward
                        # structure plan's Task 2).
                        refuse(name, f"{of} sets {setting!r}, {_held_what(setting)} and no "
                                     f"condition gives (welfare); reward sizes come from the "
                                     f"session's bounds and the console; take it out of the "
                                     f"condition")
                    elif param is None:
                        refuse(name, f"{of} sets {setting!r}, which is no setting the task "
                                     f"declares; a condition sets the task's own settings")
                    elif param.choices and value not in param.choices:
                        # A position in the review report's words, eccentricity and direction
                        # first (STE-29; review 1's I2), never as Python writes a `Polar`; any
                        # other value in full, as before (re-review 1's R3).
                        offered = ([_position_said(c, param.choices) for c in param.choices]
                                   if any(_position_said(c, param.choices) != repr(c)
                                          for c in param.choices) else None)
                        refuse(name, f"{of} sets {setting!r} to "
                                     f"{_position_said(value, param.choices)}, and it is one of "
                                     + (f"{param.choices}" if offered is None
                                        else ", ".join(offered)))
                    elif not param.choices and not _finite(value):
                        said = _said(value) if _is_number(value) else repr(value)
                        refuse(name, f"{of} sets {setting!r} to {said}, and it takes a finite "
                                     f"number ({param.unit})")
            # A designed block owes what its order says (review M-8): a priming block none, a
            # sequence each condition alike, each refused otherwise above.
            targets = [c.target for c in conditions if isinstance(c.target, int)]
            if not designed and (block.criterion is not None or block.trials is not None) and (
                    0 in targets and any(targets)):
                zero = ", ".join(repr(c.name) for c in conditions if c.target == 0)
                warn("late-condition", name, (
                    f"{where} ends on a criterion or a number of trials and its "
                    f"condition(s) {zero} have target 0 beside others owed trials: a "
                    f"condition is drawn only while it is owed, or once every target is used "
                    f"up, so {zero} come only after the others' targets "
                    f"(XC-386)"))
            if (not designed and block.criterion is None and block.trials is None
                    and all(c.target == 0 for c in conditions)):
                none = "no conditions" if not conditions else "every target 0"
                warn("empty-block", name, (
                    f"{where} owes no trial -- {none} -- and has no criterion or number of trials, "
                    f"so a block of it ends before it draws a trial"))
            own = block.counting
            if own is not None and not isinstance(own, Counting):
                # Read as a table at the block's first trial, and by the checks above (the final
                # review's I2).
                refuse(name, f"{where}'s own counting table is {own!r}, and a block counts by a "
                             f"Counting -- CORRECT_ONLY, PRESENTED, EVERY_TRIAL or one of its own "
                             f"-- or None for each condition's structure's")
            elif own is not None and (own.appears is not None or own.withholding):
                warn("block-table-unread", name, (
                    f"{where}'s own counting table says "
                    + " and ".join(said for said, on in (
                        (f"its stimulus appears in {own.appears!r}", own.appears is not None),
                        ("withholding is an answer", own.withholding)) if on)
                    + ", which only a structure says: where its stimulus appears and what is an "
                      "answer are each condition's structure's, and the block's are not read"))
    return findings


def _whole_from(value: object, least: int) -> bool:
    """Whether `value` is a whole number, never a `bool`, of `least` or more."""
    return isinstance(value, int) and not isinstance(value, bool) and value >= least


def _one_of(choices: tuple) -> str:
    """A setting's choices as a refusal names them: positions in the review report's words, as a
    condition's are (STE-29), anything else as written."""
    offered = [_position_said(choice, choices) for choice in choices]
    if any(said != repr(choice) for said, choice in zip(offered, choices)):
        return ", ".join(offered)
    return f"{choices}"


def _grouped(value: object) -> str:
    """A priming feature's value as its group is told apart (the C3 plan's call 16, by
    `declarations.canonical`); one canonical cannot read, by its `repr`."""
    try:
        return repr(canonical(value))
    except TypeError:
        return repr(value)


#: **The five distributions a setting is drawn from** (TSK-24, the PI, 2026-10-07), each by its
#: own class: a bare `Distribution`, or an author's subclass of one, draws nothing
#: (`variation.draw`), so it is refused wherever a distribution can appear (the controller,
#: 2026-10-30).
_DRAWN_KINDS = (Uniform, Weighted, TruncatedNormal, Listed, NonAging)

#: The numbers each kind of range is drawn from, each a finite number: a normal's cut ends may be
#: `None`, cut to its setting's declared range.
_DRAWN_NUMBERS = {
    Uniform: ("low", "high"),
    TruncatedNormal: ("mean", "sd", "low", "high"),
    NonAging: ("minimum", "mean", "maximum"),
}

#: **The least share of its normal a truncated normal's cut may hold** (the C3 plan's outline
#: review, I-2): below it floating point holds almost none of the normal there, and every draw
#: gives the cut's nearer end.
_LEAST_CUT = 1e-12


def undrawable(distribution: object, declared: Param | None, *,
               direction: bool = False) -> str | None:
    """**Why `distribution` cannot be drawn for a setting declared `declared`, or `None`** (engine
    build C3's spec §11: "a distribution that cannot be drawn ... breaks a run"), saying what to
    write: what `variation.draw`, which judges nothing, would raise on or draw wrongly. At load
    (`_draw_faults`), and before a live range is accepted (`taskd.Session._range`).

    - **None of the five** (`_DRAWN_KINDS`).
    - **A number that is no finite number**: a uniform's, a normal's (its cut's ends `None` or
      finite), a wait's.
    - **A weighted set or a list**: values or weights that are no tuple (a list hashes as a tuple
      does and compares unequal; the controller, 2026-10-30); no values; weights not one a value,
      not each a finite number of 0 or more, or all 0; weights adding up past what a float holds,
      or one above 0 too small to add to the rest (the C3 plan's engineering review, M-2: each
      made the draw run past its values); a list's `in_order` neither True nor False (M-4).
    - **A spread of zero or less**: a normal's `sd`.
    - **A normal with nothing to cut to**: an end neither it nor its setting declares
      (`variation.bounds_of`).
    - **Lowest above highest**: a uniform's ends, a normal's cut, a wait's shortest and longest;
      and a span past what a float holds.
    - **A direction drawn from one value** (`direction`; the controller's ruling on the review of
      Task 4): both ends of a direction are written from 0 to 360, where equal ends mean the whole
      turn, so a uniform or a cut normal of one value is no draw; write the value instead.
    - **A direction spanning more than 360°** (`direction`; the controller's ruling 1): a
      direction is drawn in the task's own terms over at most a whole turn, Uniform(-45, 45) say.
    - **A wait's mean outside its shortest and longest**, `(minimum, maximum]` (the C3 plan's
      call 6): at its shortest, a spread of zero.
    - **A normal whose cut holds almost none of it** in floating point (`_LEAST_CUT`; review
      I-2)."""
    kind = type(distribution).__name__
    if type(distribution) not in _DRAWN_KINDS:
        return (f"it is a {kind}, and a setting is drawn from one of five: Uniform, Weighted, "
                f"TruncatedNormal, Listed or NonAging")
    if isinstance(distribution, (Weighted, Listed)):
        values = distribution.values
        if not isinstance(values, tuple):
            return f"its values are {values!r}, and a {kind}'s values are a tuple: (2, 4, 6)"
        if not values:
            return "it has no values, so nothing can be drawn; give it one or more"
        if isinstance(distribution, Listed):
            if not isinstance(distribution.in_order, bool):
                return (f"its in_order is {distribution.in_order!r}, and a Listed's in_order is "
                        f"True, played as listed, or False, in shuffled passes")
            return None
        weights = distribution.weights
        if not isinstance(weights, tuple):
            return f"its weights are {weights!r}, and a Weighted's weights are a tuple: (3, 1)"
        if len(weights) != len(values):
            return (f"it has {len(values)} value(s) and {len(weights)} weight(s); give each value "
                    f"one weight")
        if not all(_finite(weight) and weight >= 0 for weight in weights):
            return f"its weights are {weights!r}, and each is a finite number of 0 or more"
        if not any(weight > 0 for weight in weights):
            return "its weights are all 0, so nothing can be drawn; give one or more above 0"
        if not math.isfinite(sum(weights)):
            return (f"its weights, {weights!r}, add up past what a float holds; give smaller "
                    f"weights in the same proportions")
        if any(0 < weight < sys.float_info.min for weight in weights):
            return (f"its weights are {weights!r}, one of them above 0 and too small to add to "
                    f"the rest in floating point; give each weight 0 or at least "
                    f"{sys.float_info.min!r}")
        return None
    optional = ("low", "high") if isinstance(distribution, TruncatedNormal) else ()
    for field in _DRAWN_NUMBERS[type(distribution)]:
        value = getattr(distribution, field)
        if not _finite(value) and not (value is None and field in optional):
            said = _said(value) if _is_number(value) else repr(value)
            return f"its {field} is {said}, and each of a {kind}'s numbers is a finite one"
    if isinstance(distribution, TruncatedNormal) and distribution.sd <= 0:
        return (f"its spread, sd {distribution.sd!r}, is not above 0, so it is no normal; give it "
                f"an sd above 0")
    low, high = bounds_of(distribution, declared)
    if not (math.isfinite(low) and math.isfinite(high)):
        missing = " or ".join(end for end, at in (("lowest", low), ("highest", high))
                              if not math.isfinite(at))
        return (f"it has no {missing} to be cut to: neither it nor its setting declares one; give "
                f"it low= and high=, or declare the setting's range")
    lowest, highest = ("shortest", "longest") if isinstance(distribution, NonAging) else (
        "lowest", "highest")
    if low > high:
        return (f"its {lowest}, {low!r}, is above its {highest}, {high!r}; write the {lowest} "
                f"first")
    if not math.isfinite(high - low):
        return (f"it spans from {low!r} to {high!r}, past what a float holds; give it a narrower "
                f"range")
    if direction and high == low:
        return (f"it draws a direction from one value, {low!r}, which is not a draw (in a "
                f"direction draw, equal ends mean the whole turn); write the value instead")
    if direction and high - low > 360:
        return (f"it spans {high - low!r}°, from {low!r} to {high!r}, and a direction is drawn "
                f"over at most a whole turn, in the task's own terms -- Uniform(-45, 45), say -- "
                f"and written from 0 to 360; give it a span of 360 or less")
    if isinstance(distribution, NonAging):
        mean = distribution.mean
        if mean <= low:
            return (f"its mean, {mean!r}, is not above its shortest, {low!r}: a wait of no "
                    f"spread; give it a mean above its shortest and at most its longest")
        if mean > high:
            return (f"its mean, {mean!r}, is above its longest, {high!r}; give it a mean above "
                    f"its shortest and at most its longest")
    if isinstance(distribution, TruncatedNormal):
        normal = NormalDist(distribution.mean, distribution.sd)
        try:
            held = normal.cdf(high) - normal.cdf(low)
        except (ArithmeticError, ValueError):
            held = 0.0
        if held <= _LEAST_CUT:
            return (f"its cut, from {low!r} to {high!r}, holds almost none of a normal of mean "
                    f"{distribution.mean!r} and sd {distribution.sd!r} (no more than "
                    f"{_LEAST_CUT:g} of it, in floating point), so every draw would give the "
                    f"cut's nearer end; move the mean or the cut, or widen the spread")
    return None


def _whole_numbers(task: Task) -> frozenset[str]:
    """The settings an `Array` reads as a whole number -- its set size, `n`, or its target's
    place, `target` -- each read through `int()` by the trial (`task.Array`), in any structure,
    as written or among a setting's choices (`task.array_actions`)."""
    return frozenset(
        part.name
        for structure in task.structures.values()
        for _, _, _, array in array_actions(structure)
        for part in (array.n, array.target) if isinstance(part, P)
    )


def _draw_faults(task: Task) -> list[Finding]:
    """**The load-time checks of what a task draws** (engine build C3; its spec §2, §11), each
    refused, `bad-draw`, saying which draw and what to write. A draw is the task's (`Task.draws`),
    a block type's (`Block.draws`), or a condition's own range (the PI, 2026-10-30, Q1b), a
    factorial's conditions included (`variation.expanded`):

    - **a bounded setting** (`_held`: `declarations.BOUNDED`, a size the task declares, or a
      reward setting), refused by name whether or not the task declares a setting of that name
      (welfare; the outline review's M-24); and a setting the task does not declare;
    - **a distribution that cannot be drawn** (`undrawable`);
    - **no `repeat`, or one neither `SAME` nor `FRESH`** (the PI, 2026-10-30, Q3, "Per drawn
      setting, required": "a task that draws and does not say is refused at load");
    - **a draw its setting cannot hold**, which would leave the record unreadable: numbers -- a
      `Uniform`, a `TruncatedNormal` or a `NonAging` -- for a setting of choices; a set's value
      that is none of its choices, or for a setting of numbers no finite number; and real numbers
      for a setting an `Array` reads as a whole number (`_whole_numbers`; the C3 plan's call 8),
      which would record 4.7 while 4 objects show, or a set's value there that is no whole
      number;
    - **"never both", block by block** (Q1b; the C3 plan's call 3): a block drawing a setting its
      conditions give, a value or their own range; a block whose conditions give a setting the
      task draws without saying so, `BY_CONDITIONS`; `BY_CONDITIONS` for a setting the task does
      not draw; and a block's draws that are no dict, or an entry that is neither a
      `Distribution` nor `BY_CONDITIONS`."""
    declared = {param.name: param for param in task.params}
    held = _held(task)
    turned = directions(task)
    whole = _whole_numbers(task)
    findings: list[Finding] = []

    def refuse(said: str) -> None:
        findings.append(Finding("bad-draw", said))

    def judge(where: str, setting: object, drawn: object) -> None:
        """One draw, named `where`, of `setting`."""
        if held(setting):
            refuse(f"{where} draws {setting!r}, {_held_what(setting)} and nothing draws "
                   f"(welfare); take it out")
            return
        param = declared.get(setting) if isinstance(setting, str) else None
        if param is None:
            refuse(f"{where} draws {setting!r}, which is no setting the task declares; a draw "
                   f"names one of the task's own settings")
            return
        why = undrawable(drawn, param, direction=setting in turned)
        if why is not None:
            refuse(f"{where} cannot be drawn: {why}")
        if type(drawn) not in _DRAWN_KINDS:
            return
        if drawn.repeat not in REPEATS:
            refuse(f"{where} says neither same nor fresh (its repeat is {drawn.repeat!r}), and "
                   f"each drawn setting says what a repeat of its trial takes (the PI, "
                   f"2026-10-30, Q3); give it repeat=SAME, the value the trial it repeats drew, "
                   f"or repeat=FRESH, a new draw")
        kind = type(drawn).__name__
        numbers = isinstance(drawn, (Uniform, TruncatedNormal, NonAging))
        if numbers and param.choices:
            refuse(f"{where} draws numbers, a {kind}, and {setting!r} is a setting of choices; "
                   f"draw among its choices with a Weighted or a Listed")
        elif numbers and setting in whole:
            refuse(f"{where} draws real numbers, a {kind}, and an array reads {setting!r} as a "
                   f"whole number, its set size or its target's place, so the record would write "
                   f"4.7 while 4 objects show; draw it from a set of whole numbers, a Weighted "
                   f"or a Listed")
        elif not numbers and isinstance(drawn.values, tuple):
            if param.choices:
                stray = [value for value in drawn.values if value not in param.choices]
                if stray:
                    refuse(f"{where} can draw "
                           f"{', '.join(_position_said(v, param.choices) for v in stray)}, and "
                           f"{setting!r} is one of {_one_of(param.choices)}")
                return
            stray = [value for value in drawn.values if not _finite(value)]
            if stray:
                said = ", ".join(_said(v) if _is_number(v) else repr(v) for v in stray)
                refuse(f"{where} can draw {said}, and {setting!r} takes a finite number "
                       f"({param.unit})")
            elif setting in whole and not all(float(v).is_integer() for v in drawn.values):
                said = ", ".join(repr(v) for v in drawn.values if not float(v).is_integer())
                refuse(f"{where} can draw {said}, and an array reads {setting!r} as a whole "
                       f"number, its set size or its target's place; give it whole numbers")

    for setting, drawn in task.draws.items():
        judge(f"the task's draw of {setting!r}", setting, drawn)
    for plan_name, plan in task.plans.items():
        for block in plan.blocks:
            where = f"plan {plan_name!r}: block {block.name!r}"
            own = block.draws
            if not isinstance(own, dict):
                refuse(f"{where}'s draws are {own!r}, and a block's draws are a dict of setting "
                       f"name to a Distribution, or BY_CONDITIONS")
                own = {}
            for setting, drawn in own.items():
                if isinstance(drawn, Distribution):
                    judge(f"{where}'s draw of {setting!r}", setting, drawn)
                elif not (isinstance(drawn, str) and drawn == BY_CONDITIONS):
                    refuse(f"{where}'s draw of {setting!r} is {drawn!r}, and a block's draw is a "
                           f"Distribution, or BY_CONDITIONS for a setting the task draws and its "
                           f"conditions give")
                elif setting not in task.draws:
                    refuse(f"{where} says its conditions give {setting!r} (BY_CONDITIONS), and "
                           f"the task draws no {setting!r}, so no draw is set aside; take it out "
                           f"of the block's draws")
            conditions = expanded(block).conditions
            giving: dict[object, list[str]] = {}
            for condition in conditions if isinstance(conditions, list) else ():
                if not isinstance(condition, Condition) or not isinstance(condition.values, dict):
                    continue  # refused by `_plan_faults`
                for setting, (value, _) in own_ranges(condition).items():
                    judge(f"{where}'s condition {condition.name!r}'s own range for {setting!r}",
                          setting, value)
                for setting in condition.values:
                    giving.setdefault(setting, []).append(condition.name)
            force = in_force(task, block)
            for setting, names in giving.items():
                if setting not in force:
                    continue
                said = ", ".join(map(repr, names))
                if force[setting][1][0] == "block":
                    refuse(f"{where} draws {setting!r}, and its condition(s) {said} give it too: "
                           f"a setting is drawn by its block or given by its conditions, never "
                           f"both (the PI, 2026-10-30, Q1b); take {setting!r} out of the block's "
                           f"draws or out of those conditions")
                else:
                    refuse(f"{where}'s condition(s) {said} give {setting!r}, which the task "
                           f"draws, and the block does not say so; a block whose conditions give "
                           f"a setting the task draws says draws={{{setting!r}: BY_CONDITIONS}} "
                           f"(the PI, 2026-10-30, Q1b)")
    return findings + _repeat_warnings(task)


def _staircase_faults(task: Task) -> list[Finding]:
    """**The load-time checks of a block's staircase** (`task.Staircase`, `Block.staircase`; engine
    spec §15; the pop-out search build, 2026-11-07), each refused, `bad-staircase`, saying which
    plan, block and setting and what to write, under the PI's rule of warnings over refusals
    (2026-10-11): only what a staircase cannot step, or would leave the record unreadable. Its own
    shape is refused as it is built (`Staircase.__post_init__`); here, what it steps, in each block
    of each plan:

    - **a bounded setting** (`_held`: `declarations.BOUNDED`, a size the task declares, or a
      reward setting), by name whether or not the task declares a setting of that name (welfare:
      a task names how reward is configured, never how much, as a draw of one is refused); and a
      setting the task does not declare;
    - **a setting of choices**: a staircase steps among numbers;
    - **a level outside the setting's declared range**, which no trial could be given (a person's
      typed value outside it is staged with its warnings, the pre-flight's to judge widened; a
      staircase's levels are the task's own, written inside it);
    - **a level that is no whole number for a setting an array reads as one** (`_whole_numbers`),
      which would record 4.5 while 4 objects show, as a draw's is refused;
    - **"never both", as for draws** (Q1b): a setting the block draws, by its own draw or the
      task's in force there (`variation.in_force`), or its conditions give, a value or their own
      range, a factorial's made conditions among them;
    - **and a block's staircase that is no `Staircase`**."""
    declared = {param.name: param for param in task.params}
    whole = _whole_numbers(task)
    findings: list[Finding] = []
    for plan_name, plan in task.plans.items():
        for block in plan.blocks:
            if not isinstance(block, Block) or block.staircase is None:
                continue
            where = f"plan {plan_name!r}: block {block.name!r}"
            staircase = block.staircase
            said = _staircase_said(task, block, staircase, declared, whole)
            findings += [Finding("bad-staircase", f"{where}{sentence}") for sentence in said]
    return findings


def _staircase_levels(staircase: Staircase, declared: dict[str, Param],
                      whole: bool = False) -> tuple:
    """**Every level a staircase can give its setting** (`task.Staircase`; the pop-out search
    build's fix round): its levels as written, or for `Steps` those at each step its setting can
    be -- its least, its start and its highest -- with the steps' start and end, each once, in
    order. A step that makes no levels gives only the start and the end."""
    levels = staircase.levels
    if not isinstance(levels, Steps):
        return tuple(levels)

    def values(part: object, positive: bool) -> list:
        if not isinstance(part, P):
            return [part]
        param = declared.get(part.name)
        return [v for v in (getattr(param, "low", None), getattr(param, "start", None),
                            getattr(param, "high", None))
                if _finite(v) and (v > 0 or not positive)]

    found: list = []
    for first in values(levels.start, False):
        for step in values(levels.by, True):
            try:
                made = levels.levels(step, whole=whole, start=first)
            except ValueError:
                continue
            found += [level for level in made if level not in found]
        if first not in found:
            found.append(first)
    if levels.end not in found:
        found.append(levels.end)
    return tuple(found)


def _unmade_steps(task: Task) -> list[Finding]:
    """**A staircase step a setting can be set to that makes no levels**, warned (the re-review,
    M-4; the controller's ruling of 2026-11-08): a step so small, across its range, that it would
    make more than `task.STEPS_LIMIT` levels -- as a value a person sets far below the step's
    declared range does, which `beyond_range` judges with the range widened to it. Such a value is
    recorded on every line from then on, while the staircase keeps the levels it had
    (`taskd._Climb.restep`), so the warning says so. A warning, never a refusal: the run goes on
    as it was. Nothing for a step inside a declared range that makes its levels."""
    declared = {param.name: param for param in task.params}
    found: list[Finding] = []
    for plan_name, plan in task.plans.items():
        for block in plan.blocks:
            staircase = getattr(block, "staircase", None)
            steps = getattr(staircase, "levels", None)
            if not isinstance(steps, Steps) or not isinstance(steps.by, P):
                continue
            param = declared.get(steps.by.name)
            least = None if param is None else min(
                (v for v in (param.low, param.high) if _finite(v) and v > 0), default=None)
            first = steps.start
            if isinstance(first, P):
                named = declared.get(first.name)
                first = None if named is None else named.start
            if least is None or not _finite(first):
                continue
            try:
                steps.levels(least, start=first)
            except ValueError as unmade:
                found.append(Finding("staircase-steps-unmade", (
                    f"plan {plan_name!r}: block {block.name!r}'s staircase on "
                    f"{staircase.setting!r} makes no levels at a step of {least:g} "
                    f"({steps.by.name!r}): {unmade}; at such a step the staircase keeps the "
                    f"levels it had, while each trial's line records the step set"),
                    blocking=False, accepted_in=SESSION_KINDS))
    return found


def _staircase_said(task: Task, block: Block, staircase: object, declared: dict[str, Param],
                    whole: frozenset[str]) -> list[str]:
    """What `_staircase_faults` refuses of one block's `staircase`, each sentence following the
    block's name."""
    if not isinstance(staircase, Staircase):
        return [f"'s staircase is {staircase!r}, and a block's staircase is a Staircase, or None"]
    setting = staircase.setting
    held = _held(task)
    if held(setting):
        return [f" has a staircase on {setting!r}, {_held_what(setting)} and no staircase steps "
                f"(welfare); take it out"]
    param = declared.get(setting) if isinstance(setting, str) else None
    if param is None:
        return [f" has a staircase on {setting!r}, which is no setting the task declares; a "
                f"staircase steps one of the task's own settings"]
    if param.choices:
        return [f" has a staircase on {setting!r}, a setting of choices, and a staircase steps "
                f"among numbers; declare it with a range, or vary it by conditions"]
    said = []
    # **The settings it reads a number from** (the pop-out search build's fix round): each the
    # task's own, of numbers, its declared range a count from 1 for `down` and `up`, and a step
    # above 0 for `Steps`' `by`; never a bounded one, nor the setting it steps.
    for part, what in ((staircase.down, "down"), (staircase.up, "up"),
                       (getattr(staircase.levels, "by", None), "step"),
                       (getattr(staircase.levels, "start", None), "start")):
        if not isinstance(part, P):
            continue
        named = declared.get(part.name)
        if held(part.name) or part.name == setting:
            said.append(f"'s staircase takes its {what} from {part.name!r}, which is "
                        f"{_held_what(part.name) if held(part.name) else 'the setting it steps'}"
                        f"; name a setting of the task's own for it")
        elif named is None or named.choices or not (_finite(named.low) and _finite(named.high)):
            said.append(f"'s staircase takes its {what} from {part.name!r}, which is no setting of "
                        f"numbers with a range the task declares; declare it with low= and high=")
        elif what == "start":
            continue  # its levels are held to the setting's range below
        elif what == "step" and min(named.low, named.high) <= 0:
            said.append(f"'s staircase takes its step from {part.name!r}, whose range reaches "
                        f"{_said(min(named.low, named.high))}, and a step is above 0; give it a "
                        f"low above 0")
        elif what != "step" and min(named.low, named.high) < 1:
            said.append(f"'s staircase takes its {what} from {part.name!r}, whose range reaches "
                        f"{_said(min(named.low, named.high))}, and a count is a whole number from "
                        f"1; give it a low of 1 or more")
    levels = _staircase_levels(staircase, declared, setting in whole)
    outside = [level for level in levels if _outside(param, level)]
    if outside:
        said.append(
            f"'s staircase on {setting!r} has the level{'s' if len(outside) > 1 else ''} "
            f"{', '.join(_said(level) for level in outside)} outside the range the setting "
            f"declares, {_said(param.low)} to {_said(param.high)} {param.unit}; give it levels "
            f"inside it")
    halves = [level for level in levels
              if setting in whole and not float(level).is_integer()]
    if halves:
        shown = ", ".join(_said(level) for level in halves)
        said.append(
            f"'s staircase on {setting!r} has the level{'s' if len(halves) > 1 else ''} {shown}, "
            f"and an array reads {setting!r} as a whole number, its set size or its target's "
            f"place, so the record would write {_said(halves[0])} while {math.floor(halves[0])} "
            f"objects show; give it whole numbers")
    if setting in in_force(task, block):
        said.append(
            f" draws {setting!r} and its staircase steps it: a setting is drawn or stepped by a "
            f"staircase, never both; take it out of the block's draws, or the staircase off it")
    conditions = expanded(block).conditions
    giving = [condition.name for condition in conditions
              if isinstance(condition, Condition) and isinstance(condition.values, dict)
              and setting in condition.values] if isinstance(conditions, list) else []
    if giving:
        said.append(
            f"'s condition(s) {', '.join(map(repr, giving))} give {setting!r} and its staircase "
            f"steps it: a setting is given by conditions or stepped by a staircase, never both; "
            f"take it out of those conditions, or the staircase off it")
    return said


def _pool_faults(task: Task) -> list[Finding]:
    """**The load-time checks of a task's pool of pairings** (`task.Pool`, `Task.pool`; the pop-out
    search build, 2026-11-07), each refused, `bad-pool`, saying what to write, under the PI's rule
    of warnings over refusals (2026-10-11): only what the rig cannot draw, or a record its readers
    could not read. Its own shape is refused as it is built (`Pool.__post_init__`); here:

    - **its setting**: a bounded setting (`_held`: `declarations.BOUNDED`, a declared size or a
      reward setting; welfare: a task names how reward is configured, never how much), one the
      task does not declare, or one of
      choices, since its value is a whole number; **with no start, or one naming no pool**
      (`unpooled`), since a run starts with a pool; and **declared a difficulty setting**: a
      pool's number has no order a change could be judged easier or harder by, so a person's
      change would keep every trial after it out of moving up (`Session._eased`), where a change
      to the pool starts the bars afresh instead;
    - **its two looks' settings**: each a setting of choices the task declares, and each
      pairing's look one of them;
    - **"never both"**, as for a staircase's setting (Q1b): either look's setting, or the pool's
      own, drawn by the task's or a block's draw, or given by a block's conditions, a value or
      their own range, a factorial's made conditions among them; and the pool's setting stepped
      by a block's staircase. A pool is held by its own value, which carries through the run's
      stages."""
    pool = task.pool
    if not isinstance(pool, Pool):
        return []
    declared = {param.name: param for param in task.params}
    said: list[str] = []
    setting = pool.setting
    full = (1 << len(pool.choices)) - 1
    param = declared.get(setting)
    if _held(task)(setting):
        said.append(f"the pool's setting {setting!r} is {_held_what(setting)} and no pool holds "
                    f"(welfare); put the pool on a setting of its own")
    elif param is None:
        said.append(f"the pool's setting {setting!r} is no setting the task declares; declare it, "
                    f"a whole number from 1 to {full}, with a start")
    elif param.choices:
        said.append(f"the pool's setting {setting!r} is a setting of choices, and a pool's value "
                    f"is a whole number, the sum of its pairings' numbers; declare it with a "
                    f"range, 1 to {full}")
    else:
        if param.start is None:
            said.append(f"the pool's setting {setting!r} declares no start, and every run starts "
                        f"with a pool; give it one, the sum of the numbers of the pairings it "
                        f"starts with")
        else:
            said += [sentence for _, sentence in unpooled(task, {setting: param.start})]
        meaning = resolved(task).get(setting)
        if meaning is not None and meaning[0].kind != NOT_DIFFICULTY:
            said.append(
                f"the pool's setting {setting!r} is declared a difficulty setting, and a pool's "
                f"number has no order a change could be judged easier or harder by, so every "
                f"trial after a person's change would be kept out of moving up; declare it not a "
                f"difficulty setting (NOT_DIFFICULTY): a change to the pool starts the bars "
                f"afresh instead")
    for role, name, at in (("odd", pool.odd, 0), ("distractor", pool.distractor, 1)):
        looks = declared.get(name)
        if looks is None:
            said.append(f"the pool's {role} setting {name!r} is no setting the task declares; "
                        f"declare it with its looks as its choices")
        elif not looks.choices:
            said.append(f"the pool's {role} setting {name!r} is no setting of choices, and a pool "
                        f"gives it one of its looks; declare its looks as its choices")
        else:
            said += [f"the pool {setting!r}: pairing {place}'s {role} look is no choice of "
                     f"{name!r}, so no trial could show it; give it one of the setting's choices"
                     for place, pairing in enumerate(pool.choices, 1)
                     if pairing[at] not in looks.choices]
    def both(name: str, by: str) -> str:
        """The sentence's start for `name`, given by the pool and also `by` something else."""
        if name == setting:
            return f"the pool's setting {name!r} is {by}"
        return f"{name!r} is given by the pool and {by.removeprefix('given ')}"

    held = (pool.odd, pool.distractor, setting)
    for name, drawn in task.draws.items():
        if name in held and isinstance(drawn, Distribution):
            said.append(f"{both(name, 'drawn by the task')}: a setting is drawn or given by a "
                        f"pool, never both; take it out of the task's draws")
    for plan_name, plan in task.plans.items():
        for block in plan.blocks if isinstance(plan.blocks, list) else ():
            if not isinstance(block, Block):
                continue
            where = f"plan {plan_name!r}: block {block.name!r}"
            for name, drawn in block.draws.items() if isinstance(block.draws, dict) else ():
                if name in held and isinstance(drawn, Distribution):
                    said.append(f"{where}: {both(name, 'drawn by the block')}: a setting is drawn "
                                f"or given by a pool, never both; take it out of the block's "
                                f"draws")
            conditions = expanded(block).conditions
            for name in held:
                if isinstance(conditions, list) and any(
                        isinstance(condition, Condition) and isinstance(condition.values, dict)
                        and name in condition.values for condition in conditions):
                    by = f"given by the conditions of block {block.name!r}"
                    said.append(f"{where}: {both(name, by)}: a setting is given by conditions or "
                                f"by a pool, never both; take it out of those conditions")
            if isinstance(block.staircase, Staircase) and block.staircase.setting == setting:
                said.append(f"{where}: the pool's setting {setting!r} is stepped by its "
                            f"staircase, and a pool's number has no order to step; take the "
                            f"staircase off it")
    return [Finding("bad-pool", sentence) for sentence in said]


def _full_task_faults(task: Task) -> list[Finding]:
    """**A plan's full task naming what the plan or the task lacks** (`task.FullTask`,
    `Plan.full`; the console settings design's §8), **refused**, `bad-full-task`, each sentence
    saying which plan and what to write: a block the plan has not, by name; a value for a setting
    the task does not declare, or for a welfare-bounded one (a reward size is the subject's
    bounded config's, never a task's version); a value outside the setting's declared limits, or
    not among its choices; and a pool's value naming no pool (`unpooled`). Between trials and at
    load, never in a frame."""
    declared = {param.name: param for param in task.params}
    held = _held(task)
    pool = task.pool if isinstance(task.pool, Pool) else None
    said: list[str] = []
    for plan_name, plan in task.plans.items():
        full = getattr(plan, "full", None)
        if not isinstance(full, FullTask):
            continue
        where = f"plan {plan_name!r}'s full task"
        names = [block.name for block in plan.blocks if isinstance(block, Block)]
        if full.block not in names:
            said.append(f"{where} plays block {full.block!r}, which the plan does not have; name "
                        f"one of its blocks: {', '.join(map(repr, names)) or 'none'}")
        for name, value in full.values.items():
            param = declared.get(name)
            if held(name):
                said.append(f"{where} gives {name!r}, {_held_what(name)} and no task's version "
                            f"does (welfare); take it out")
            elif param is None:
                said.append(f"{where} gives {name!r}, which is no setting the task declares; "
                            f"declare it or take it out")
            elif param.choices and value not in param.choices:
                said.append(f"{where} gives {name!r} {value!r}, which is none of its choices")
            elif _outside(param, value):
                low = "no lowest" if param.low is None else f"{param.low:g}"
                high = "no highest" if param.high is None else f"{param.high:g}"
                said.append(f"{where} gives {name!r} {value:g}, outside its limits ({low} to "
                            f"{high}); give a value inside them")
            elif pool is not None and name == pool.setting:
                said += [f"{where}: {sentence}" for _, sentence in unpooled(task, {name: value})]
    return [Finding("bad-full-task", sentence) for sentence in said]


#: **A special kind the task cannot play** (`task.Special`; the pop-out revision design's §4),
#: refused at load: its structure is not one of the task's, or is its default; its share names no
#: setting the task declares, or one that is not a percentage of trials (`SPECIAL_UNIT`, 0 to 100).
BAD_SPECIAL = "bad-special"

#: **The special kinds' percentages adding past 100 at the task's starts** (the design's §4: "More
#: is a load warning naming the sum"), accepted in every kind: each kind is then drawn in
#: proportion to its percentage and no trial is normal (`taskd.Session._special`; the controller's
#: call). Judged at the values set by the run's pre-flight (`LAYOUT`, the plan's Task 4).
SPECIALS_OVER_100 = "specials-over-100"


def _range_said(param: Param) -> str:
    """A setting's unit and limits, as a `bad-special` sentence says them: "in s from 0 to 10"."""
    low, high = _real_bound(param.low), _real_bound(param.high)
    if low is not None and high is not None:
        limits = f"from {low:g} to {high:g}"
    elif low is not None:
        limits = f"from {low:g}, with no highest"
    elif high is not None:
        limits = f"up to {high:g}, with no lowest"
    else:
        limits = "with no limits"
    return f"in {param.unit} {limits}"


def _real_bound(bound: object) -> float | None:
    """A declared bound as a number, or `None` for none or one that is no real number."""
    if isinstance(bound, bool) or not isinstance(bound, (int, float)) or not math.isfinite(bound):
        return None
    return bound


def special_share(value: object) -> float:
    """**A special kind's percentage as its draw reads it** (`taskd.Session._special`; the
    `specials-over-100` warning): a finite number above 0 as it is, anything else -- no number, a
    `bool`, below 0 -- 0."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return 0.0
    return max(float(value), 0.0)


def _special_faults(task: Task) -> list[Finding]:
    """`BAD_SPECIAL` for each special kind the task cannot play (blocking), and
    `SPECIALS_OVER_100` where their shares at the task's starts add past 100 (a warning in every
    kind), naming the sum and each share. A special's own shape is refused as it is built
    (`task.Special`, `Task.specials`)."""
    declared = {param.name: param for param in task.params}
    findings: list[Finding] = []
    for special in task.specials:
        named = f"special kind {special.kind!r}"
        if special.structure not in task.structures:
            findings.append(Finding(BAD_SPECIAL, (
                f"{named} plays structure {special.structure!r}, which the task does not have")))
        elif special.structure == task.default:
            findings.append(Finding(BAD_SPECIAL, (
                f"{named} plays structure {special.structure!r}, the task's default: a special "
                f"trial plays a structure of its own, in place of the default")))
        name = special.share.name
        param = declared.get(name)
        if param is None:
            findings.append(Finding(BAD_SPECIAL, (
                f"{named} takes its percentage from {name!r}, which the task does not declare")))
        elif not (param.unit == SPECIAL_UNIT and _real_bound(param.low) == 0
                  and _real_bound(param.high) == 100):
            findings.append(Finding(BAD_SPECIAL, (
                f"{named} takes its percentage from {name!r}, which is {_range_said(param)}: a "
                f"percentage of trials is a setting in {SPECIAL_UNIT} from 0 to 100")))
    over = _over_100(task, {})
    return findings + ([over] if over is not None else [])


#: **What shares past 100 do**, as `SPECIALS_OVER_100` says it and a special trials group's box
#: says it after its remainder (`web._rest_said`; the pop-out revision's Amendments, item 4).
IN_PROPORTION = "each kind is then drawn in proportion to its percentage, and no trial is normal"


def _over_100(task: Task, values: dict) -> "Finding | None":
    """**`SPECIALS_OVER_100` where the special kinds' percentages add past 100**, each read from
    `values` over the task's starts as the draw reads it (`special_share`), or `None`: at load
    (`_special_faults`, `values` empty) and at the values set (`laid_out`; the plan's Task 4). Said
    "at the task's starts" where every percentage is its start, so the run's pre-flight at the
    task's own starts says the load's sentence, once, and "at the values set" otherwise. Its
    subjects are each share's setting, so a change that keeps them past 100 is no new warning
    (`taskd.Session._laid_out`)."""
    declared = {param.name: param for param in task.params}
    shares, started = [], True
    for special in task.specials:
        name = special.share.name
        start = getattr(declared.get(name), "start", None)
        value = values.get(name, start)
        started = started and value == start
        shares.append((special, special_share(value)))
    total = sum(share for _, share in shares)
    if not total > 100:
        return None
    each = ", ".join(f"{special.kind} {share:g} from {special.share.name!r}"
                     for special, share in shares)
    where = "at the task's starts" if started else "at the values set"
    return Finding(SPECIALS_OVER_100, (
        f"the special trials' percentages add to {total:g} {where} ({each}), past 100: "
        f"{IN_PROPORTION}"),
        blocking=False, accepted_in=SESSION_KINDS,
        subjects=tuple(f"setting {special.share.name!r}" for special, _ in shares))


def unpooled(task: Task, values: dict) -> "list[tuple[str, str]]":
    """**A pool that names no pairing at `values`** (`task.Pool`; the pop-out search build,
    2026-11-07; the plan's Review Focus 5: "an empty pool is refused with a sentence before the
    next trial"): `(setting, sentence)` where the value `values` give the task's pool's setting
    names no pool -- none, no whole number, no pairing, a pairing beyond those it declares
    (`Pool.unpooled`) -- else empty, as for a task with no pool. One function for the load (the
    setting's start, `_pool_faults`), a run's start -- `Session.run`'s backstop, `wlx taskd`'s
    pre-flight (`preflight.values`) and `wlx run` before its session opens -- as a live change
    is refused for the same reason (`Session._impossible`, by `Pool.unpooled`), so each says
    alike. A number is shown as written, 0 and 0.0 alike."""
    pool = getattr(task, "pool", None)
    if not isinstance(pool, Pool):
        return []
    value = values.get(pool.setting)
    why = pool.unpooled(value)
    if why is None:
        return []
    shown = (f"{value:g}" if isinstance(value, (int, float)) and not isinstance(value, bool)
             and _real(value) and math.isfinite(value) else _said(value))
    at = "" if value is None else f" at {shown}"
    return [(pool.setting, f"the pool {pool.setting!r}{at}: {why}")]


def start_at(blocks, order, name: str) -> "int | str":
    """**The place in its sequence of blocks a run starts at, at its block named `name`** (the
    pop-out search build's Task 6; its design §3.6, "the trainer picks" the stage), or why none
    is, a sentence's end for its plan: an order that plays its blocks by their places -- in order,
    over and over, stage by stage -- starts at the first block of that name, the blocks before it
    still there to move or fall back to; one that draws them at random (`Balanced`, `Random`) has
    no place a name gives."""
    if isinstance(order, (Balanced, Random)):
        return "plays its blocks in a random order, so no run starts at one of them by its name"
    names = [block.name for block in blocks]
    if name not in names:
        return f"has no block {name!r}; its blocks are " + ", ".join(map(repr, names))
    return names.index(name)


def unstarted(task: Task, plan: "str | None", start_block: "str | None") -> "str | None":
    """**Why a run of `task`'s `plan` cannot start at its block `start_block`**, a sentence, or
    `None` where it can or none is named (the pop-out search build's Task 6): no plan -- the plain
    run is one block -- no block of that name, or an order with no place a name gives
    (`start_at`). A plan the task lacks is its own refusal, said where the plan is checked. One
    function for `wlx run` before its session opens, `wlx taskd`'s pre-flight (`preflight.task`)
    and `Session.run`'s backstop, so each says alike."""
    if start_block is None:
        return None
    if plan is None:
        return (f"block {start_block!r} names a block of a plan to start at, and this run plays "
                f"no plan")
    if plan not in task.plans:
        return None
    found = start_at(task.plans[plan].blocks, task.plans[plan].order, start_block)
    return f"plan {plan!r} {found}" if isinstance(found, str) else None


def _repeat_warnings(task: Task) -> list[Finding]:
    """**Two `same` draws a repeat turns against its block's design**, warned and accepted in every
    kind (the C3 plan's science review, I-5; warnings over refusals, TSK-51):

    - **`same-in-drum`**: a block that drums (`Block.drum`) drawing a clear-cut difficulty setting
      `same` (its meaning, `declarations.resolved`). A drum brings a trial back until it is right,
      with no cap but the console's warning at ten tries, so a hard value drawn once is held try
      after try -- the loop §9 refuses for certain, here by chance.
    - **`same-wait-at-once`**: a designed block bringing a broken trial straight back
      (`again_at_once`) and drawing a non-aging wait `same`: the repeat's wait is then known to
      last past the moment its trial broke, a cue in the very time the wait keeps unforeseeable
      [@han2022revisiting].

    Each block type of each plan, under the draws in force there (`variation.in_force`) and its
    conditions' own ranges, its factorial expanded; each setting once a block. A block whose
    shape is refused elsewhere (`_plan_faults`, the draws' checks above) is passed over."""
    meanings = resolved(task)
    found: list[Finding] = []
    for plan_name, plan in task.plans.items():
        for block in plan.blocks:
            if not isinstance(block, Block) or not isinstance(block.draws, dict):
                continue
            order = block.order
            again = (isinstance(order, (SequenceBalanced, Priming))
                     and order.again_at_once is True)
            if block.drum is not True and not again:
                continue
            drawn = list(in_force(task, block).items())
            conditions = expanded(block).conditions
            for condition in conditions if isinstance(conditions, list) else ():
                if isinstance(condition, Condition) and isinstance(condition.values, dict):
                    drawn += own_ranges(condition).items()
            # A name that is no text is refused by `_draw_faults`, and cannot be sorted with text.
            same = {name: any(isinstance(distribution, NonAging)
                              for other, (distribution, _) in drawn if other == name
                              and getattr(distribution, "repeat", None) == SAME)
                    for name, (distribution, _) in drawn
                    if isinstance(name, str) and getattr(distribution, "repeat", None) == SAME}
            where = f"plan {plan_name!r}: block {block.name!r}"
            for name, wait in sorted(same.items()):
                meaning = meanings.get(name)
                if block.drum is True and meaning is not None and meaning[0].kind == CLEAR_CUT:
                    found.append(Finding("same-in-drum", (
                        f"{where} drums and draws {name!r} same, a clear-cut setting: a drum "
                        f"brings a trial back until it is right, so a hard value drawn once is "
                        f"held try after try; draw it fresh, or drum another block (the C3 plan's "
                        f"science review, I-5)"), blocking=False, accepted_in=SESSION_KINDS))
                if again and wait:
                    found.append(Finding("same-wait-at-once", (
                        f"{where} brings a broken trial straight back and draws the wait "
                        f"{name!r} same, so the repeat's wait is known to last past the moment "
                        f"its trial broke, a cue in the very time the wait keeps unforeseeable; "
                        f"draw it fresh (the C3 plan's science review, I-5)"),
                        blocking=False, accepted_in=SESSION_KINDS))
    return found


def _unrunnable(runs: Distribution) -> str | None:
    """**Why a distribution cannot give a priming block's run lengths, or `None`** (the C3 plan's
    science review, I-8; `variation.run_length`): one `undrawable` refuses, a normal with no cut
    of its own among them (no setting declares one for it), and one that can give a length under
    1, each length its draw rounded down, or anything but numbers."""
    why = undrawable(runs, None)
    if why is not None:
        # Runs belong to no setting, so there is no declared range to fall back on.
        return why.replace(": neither it nor its setting declares one; give it low= and high=, "
                           "or declare the setting's range", "; give it low= and high=")
    bounds = bounds_of(runs)
    if bounds is None:
        weights = runs.weights if isinstance(runs, Weighted) else (1,) * len(runs.values)
        lengths = [value for value, weight in zip(runs.values, weights) if weight > 0]
        if not all(_is_number(value) and _finite(value) for value in lengths):
            return (f"its lengths are {runs.values!r}, and a run's length is a number of trials, "
                    f"from 1")
        bounds = (min(lengths), max(lengths))
    if bounds[0] < 1:
        return (f"it can give {bounds[0]!r}, and a run is at least 1 trial long, each length its "
                f"draw rounded down; draw from 1 up")
    return None


def _drawn_directions(task: Task) -> frozenset[str]:
    """**The direction settings whose every recorded number the rig writes** (the C3 plan's call
    39): each setting a `Polar` reads as its direction (`variation.directions`) that offers no
    choices, starts at none or inside [0, 360), and is drawn in every block every run of the task
    can play -- the plain run's one block, under the task's draws, and each plan's, its factorial
    expanded -- by its block's draw, the task's, or each condition's own range, with no condition
    giving it a value (`_drawn_in`). Each number the record writes for it is then drawn and
    written from 0 to 360, so the warning `direction-outside-0-360`, which reads its declared
    range alone, is about nothing; a person's live value is written as given, as anywhere."""
    declared = {param.name: param for param in task.params}
    plain = Block("session", [Condition("session", {}, target=1)])
    blocks = [plain, *(expanded(block) for plan in task.plans.values() for block in plan.blocks)]
    return frozenset(
        name for name in directions(task)
        if name in declared and not declared[name].choices
        and (declared[name].start is None or 0 <= declared[name].start < 360)
        and all(_drawn_in(task, block, name) for block in blocks)
    )


def _drawn_in(task: Task, block: Block, name: str) -> bool:
    """Whether every trial of `block` draws `name`: no condition gives it a value, and the block's
    draw or the task's is in force there (`variation.in_force`), or each condition draws it from
    its own range (`variation.own_ranges`)."""
    conditions = [condition for condition in block.conditions if isinstance(condition, Condition)
                  ] if isinstance(block.conditions, list) else []
    if any(isinstance(condition.values, dict) and name in condition.values
           and name not in own_ranges(condition) for condition in conditions):
        return False
    return name in in_force(task, block) or all(
        name in own_ranges(condition) for condition in conditions)


def _found_by_faults(task: Task) -> list[Finding]:
    """**An array says what names its target by one of `task.FOUND_BY`** (the PI, 2026-10-31, on
    the engine C3 plan's Appendix B, item 17, "Refuse only odd-one-out tasks"), refused at load
    otherwise, `bad-array`: its word decides whether a target that can look like its distractors,
    or looks that swap, are refused or only warned (`impossible`), so a misspelling would quietly
    soften a pop-out search's refusal. Every array a `Show` or an `Update` gives, as written or
    among a setting's choices (`task.array_actions`), each stimulus and word said once.

    **And an array with no target scored by its target** (`"none"`, a catch; the pop-out revision
    design's §8; its plan's Task 4): a structure that shows one and scores a `SaccadeTo` or a
    `Hold` on its family's target (`<name>.target`), as a guard or what a timer runs from, is
    refused, once for each state, structure and guard: a catch's right answer is no look at an
    object, and its target's place is where an odd one would be, which nothing is."""
    found: list[Finding] = []
    said: set[tuple] = set()
    for label, structure in task.structures.items():
        if not isinstance(structure, Trial):
            continue
        targetless: list[str] = []
        for _, name, _, array in array_actions(structure):
            word = array.found_by
            if word == "none" and name not in targetless:
                targetless.append(name)
            if word in FOUND_BY or (name, repr(word)) in said:
                continue
            said.add((name, repr(word)))
            found.append(Finding("bad-array", (
                f"array {name!r} is found by {word!r}, and an array's found_by is one of "
                f"{', '.join(map(repr, FOUND_BY))}: 'look', its target the odd one out by its "
                f"look, 'cue', something else the trial shows naming it, or 'none', no target, "
                f"a catch")))
        for name in targetless:
            for state in structure.states:
                for edge in state.go:
                    for guard in (edge.guard, getattr(edge.guard, "since", None)):
                        if not (isinstance(guard, (SaccadeTo, Hold))
                                and guard.window == f"{name}.target"):
                            continue
                        key = (label, state.name, repr(guard))
                        if key in said:
                            continue
                        said.add(key)
                        found.append(Finding("bad-array", (
                            f"array {name!r} has no target (found_by 'none'), and state "
                            f"{state.name!r} of structure {label!r} scores "
                            f"{type(guard).__name__}({guard.window!r}): a catch's right answer "
                            f"is no look at an object, and its target's place holds no odd one; "
                            f"score the catch by its fixation hold, or say the array's target is "
                            f"found by its look or a cue")))
    return found


# --- The task among its library (the paradigms design §5.7; its plan's Task 6) ---------------

#: **Two task files under `--tasks` declaring one code** (`library.rig_findings`), warned, never
#: refused (the design's call: only a duplicate name was ruled a refusal, 2026-11-20; the run
#: record's declared name tells the runs apart). Accepted in every kind.
TASK_CODE_SHARED = "task-code-shared"
#: **A home or also-in paradigm whose file the rig cannot read** (`library.rig_findings`), warned,
#: never refused: what the run plays does not depend on it. Accepted in every kind.
PARADIGM_UNREAD = "paradigm-unread"


# --- Settings no animal can get right (engine build C3's spec §9; XC-343) -------------------

#: **A trial no animal can get right, refused** (engine build C3's spec §9; the PI, 2026-10-30,
#: Q10, "Refuse in file and live": "refused in the task file and when set live; the check judges
#: each concrete combination (per condition, per live change)"). Under his rule of warnings over
#: refusals (TSK-51) it breaks a run: no answer can be paid, and with drumming on such a trial
#: comes back forever, holding the time limits open (XC-343).
IMPOSSIBLE = "impossible-trial"


#: **What the two look checks find in an array a cue names the target of, warned** (the PI,
#: 2026-10-31, on the engine C3 plan's Appendix B, item 17, "Refuse only odd-one-out tasks
#: (Recommended)"; `task.Array.found_by`): a cue, a remembered sample or a place names its target,
#: so a target that looks like its distractors, or looks that swap, still leave an answer if the cue
#: is shown. Accepted in every kind, at load and at a run's start (`impossible`'s `cued`); a live
#: change, which the look checks do not refuse in such an array, is never warned for it.
CUED = "cued-target"


#: An array's fields the second and third combinations read: its set size, its two looks and what
#: names its target. Its ring, its target's place and its rotation decide neither, so conditions
#: differing in them alone are judged once (`_impossible_in`; the outline review's M-11).
_LOOKED = ("n", "looks", "among", "found_by")


class _Of(NamedTuple):
    """A setting a value reads, as one trial of a condition can hold it (`_form`): its name, the
    form of each value it can hold there (`held`), and the values themselves (`raw`), for the
    sentence; `held` is `None` where nothing gives it, and it is not judged."""

    name: str
    held: "tuple | None"
    raw: tuple = ()


class _Spread(NamedTuple):
    """A number a continuous draw gives -- a uniform, a normal, a wait: any from `low` to `high`,
    and any one of them with no chance, so it is never judged equal to another value (`_alike`)."""

    low: float
    high: float


class _Made(NamedTuple):
    """A declaration -- an appearance, a color, an array -- as `_form` reads it: its class, and
    each field's form by name, in the order the class declares them."""

    kind: type
    parts: tuple


class _Seq(NamedTuple):
    """A tuple or a list as `_form` reads it: each item's form."""

    items: tuple


def impossible(
    task: Task,
    blocks: list[Block],
    values: dict,
    *,
    held: frozenset = frozenset(),
    ranges: dict | None = None,
    cued: bool = False,
    forms: dict | None = None,
    specials: str = "set",
) -> list[Finding]:
    """**The trials no animal can get right among `blocks`**, refused, `IMPOSSIBLE` (engine build
    C3's spec §9; the PI, 2026-10-30, Q10: "the check judges each concrete combination (per
    condition, per live change)"). One function for the load (`_impossible_faults`), a run's
    start and a live change (the C3 plan's call 25), so each judges alike:

    - **`values`** are the run's merged values -- the task's starts, the run's, a person's --
      which a condition's value or a draw replaces on its trials, and **`held`** names the
      settings a person holds, whose `values` beat both (the C3 plan's call 10).
    - **`ranges`** changes the draws in force, keyed as the C3 plan's call 7 keys a draw
      (`("task", name)`, `("block", block, name)`, `("condition", condition, name)`): a
      `Distribution` there replaces the declared draw, `None` restores it.
    - **`forms`** are the draws a person gives settings (`taskd.Session._forms`; the console
      settings design's §3), by name: each beats a condition's value, any draw and a staircase,
      as a held value does, and is judged by what it can give, at its extremes (`_drawable`).
    - **Each condition of each block**, its factorial expanded (`variation.expanded`), is judged
      on what its trials can hold (`_sources`): **a draw that can give an impossible trial is
      refused**, since some trials would take that value (the spec's §9).
    - **The three** (XC-343): no time to answer, judged by bounds (`_cut_off`); a target that looks
      like its distractors (`_same_looks`); and two objects whose looks swap, target and
      distractors one trial and the other way round another, in a block (`_swapped`), both judged
      by the values each setting can hold, never a cross product of every setting's (the outline
      review's M-10).
    - **The two look checks refuse only an array found by its look** (`Array.found_by`, the
      default: the odd one out; the PI, 2026-10-31, on the engine C3 plan's Appendix B, item 17,
      "Refuse only odd-one-out tasks (Recommended)"), and a swap where any array in it is. Where a
      cue names the target (`"cue"`), what they find is a warning, `CUED`, returned only with
      **`cued`**: the load and a run's start ask for it; a live change and the run's backstop ask
      for refusals alone, so a cued array refuses none of them. No time to answer is refused
      whatever names the target.
    - **Once per distinct combination** (the outline review's M-11): conditions whose arrays
      resolve alike are judged once, a block's pairs of looks once per distinct pair, and one
      sentence said of several conditions is one finding naming each (`subjects`, each
      `"block: condition"`).

    - **Each special kind's structure too** (`task.Special`; TSK-69 revised by the pop-out
      revision's Task 4), on every condition playing the default structure -- the trials a kind
      can take the place of (`taskd.Session._special`) -- with that condition's sources, each
      sentence naming the kind and its structure. **`specials`** says which: `"set"`, at a run's
      start and live, the kinds whose percentage in `values` is above 0 (`special_share`), so a
      kind at 0, drawn on no trial, blocks nothing and raising it is judged when it is set;
      `"every"`, at load, each kind whatever its percentage. A kind the task cannot play
      (`bad-special`) is not judged here. An array with no target (`Array.found_by` `"none"`, a
      catch) is judged by neither look check: its objects may all look alike, which is the catch.

    A setting nothing gives is not judged (a run's pre-flight refuses it), nor a draw that cannot
    be drawn (`_draw_faults` refuses it), nor a block or condition that is not the shape its
    class declares (`_plan_faults` refuses it); nothing in a task's declarations raises here."""
    if specials not in ("set", "every"):
        raise ValueError(f"specials is 'set' or 'every', not {specials!r}")
    declared = {param.name: param for param in task.params}
    changed = ranges if isinstance(ranges, dict) else {}
    formed = forms if isinstance(forms, dict) else {}
    played = _specials_judged(task, values, specials)
    findings: list[Finding] = []
    for block in blocks:
        if isinstance(block, Block):
            findings += _impossible_in(task, expanded(block), values, held, changed, declared,
                                       cued, formed, played)
    return findings


def _specials_judged(task: Task, values: dict, specials: str) -> "list[Special]":
    """**The special kinds `impossible` judges** (its `specials`): each the task can play -- a
    structure the task has, a `Trial`, never its default (`bad-special` refuses the rest) -- and,
    for `"set"`, whose percentage in `values` is above 0 (`special_share`, as the draw reads it)."""
    return [special for special in getattr(task, "specials", ()) or ()
            if isinstance(special, Special) and special.structure != task.default
            and isinstance(task.structures.get(special.structure), Trial)
            and (specials == "every"
                 or special_share(values.get(special.share.name)) > 0)]


def _played_by(task: Task, condition: Condition,
               specials: "list[Special]") -> "list[tuple[str, Trial]]":
    """**The structures a trial of `condition` can play**, each with how a sentence names it: the
    one it names, or the task's default; and where that is the default, each special kind's
    (`specials`), named by its kind and structure (`_specials_judged`)."""
    name = condition.structure or task.default
    structure = task.structures.get(name)
    played = [("", structure)] if isinstance(structure, Trial) else []
    if name == task.default:
        played += [(f"special kind {special.kind!r} (structure {special.structure!r}): ",
                    task.structures[special.structure]) for special in specials]
    return played


def _impossible_in(task: Task, block: Block, values: dict, held: frozenset, ranges: dict,
                   declared: dict[str, Param], cued: bool = False,
                   forms: dict | None = None,
                   specials: "list[Special] | None" = None) -> list[Finding]:
    """`impossible` for one block, its factorial expanded: a look check's finding in an array a
    cue names the target of (`_cued`) a `CUED` warning, said only with `cued`; each special kind
    in `specials` judged on each condition playing the default structure (`_played_by`)."""
    conditions = [
        condition for condition in block.conditions
        if isinstance(condition, Condition) and isinstance(condition.values, dict)
        and isinstance(condition.structure, (str, type(None)))
    ] if isinstance(block.conditions, list) else []
    said: dict[str, list[str]] = {}  # each sentence, and the conditions it is said of
    warned: dict[str, list[str]] = {}  # likewise, a cued array's, warned (the PI, 2026-10-31)
    looked: dict[str, tuple] = {}  # `_same_looks` once per distinct set of arrays
    pairs: dict[str, tuple] = {}  # each distinct pair of looks at two objects, and its conditions
    for condition in conditions:
        played = _played_by(task, condition, specials or [])
        if not played:
            continue
        sources = _sources(task, block, condition, values, held, ranges, declared, forms)
        for named, structure in played:
            arrays = _arrays(structure, sources)
            key = repr([(name, [part for part in form.parts if part[0] in _LOOKED])
                        for name, _, form in arrays])
            if key not in looked:
                looked[key] = _same_looks(arrays, sources)
            for sentence in _cut_off(structure, sources) + looked[key][0]:
                said.setdefault(named + sentence, []).append(condition.name)
            for sentence in looked[key][1]:
                warned.setdefault(named + sentence, []).append(condition.name)
            _pairs_of(arrays, sources, condition, pairs)
    findings = [
        Finding(IMPOSSIBLE, f"block {block.name!r}, {_conditions_said(names)}: {sentence}",
                subjects=tuple(f"{block.name}: {name}" for name in names))
        for sentence, names in said.items()
    ]
    if cued:
        findings += [
            Finding(CUED, f"block {block.name!r}, {_conditions_said(names)}: {sentence}",
                    blocking=False, accepted_in=SESSION_KINDS,
                    subjects=tuple(f"{block.name}: {name}" for name in names))
            for sentence, names in warned.items()
        ]
    crossed = _swapped(list(pairs.values()))
    # A swap is refused where any array in it is found by its look; warned where a cue names
    # every one's target (the PI, 2026-10-31, "Refuse only odd-one-out tasks").
    named = [(one, other) for one, other in crossed if one[4] and other[4]]
    crossed = [(one, other) for one, other in crossed if not (one[4] and other[4])]
    for code, swaps in ((IMPOSSIBLE, crossed), (CUED, named if cued else [])):
        if not swaps:
            continue
        names = list(dict.fromkeys(name for one, other in swaps
                                   for name in (*one[2], *other[2])))
        shown = [_pair_said(one, other) for one, other in swaps[:3]]
        if len(swaps) > 3:
            shown.append(f"and {len(swaps) - 3} more")
        swapped = (f"block {block.name!r}: an array can show two objects, and two looks are the "
                   f"target and the distractors on one trial and the other way round on another "
                   f"({'; '.join(shown)})")
        subjects = tuple(f"{block.name}: {name}" for name in names)
        if code == IMPOSSIBLE:
            findings.append(Finding(IMPOSSIBLE, (
                f"{swapped}: two objects have no odd one out, so one display can call for either "
                f"answer (XC-343); show three objects or more, or give each look one role in the "
                f"block"), subjects=subjects))
        else:
            findings.append(Finding(CUED, (
                f"{swapped}, and a cue names the target (found_by 'cue'): the target must be "
                f"named by a cue; check that one is shown"),
                blocking=False, accepted_in=SESSION_KINDS, subjects=subjects))
    return findings


def _pairs_of(arrays: list[tuple[str, Array, _Made]], sources: dict[str, tuple],
              condition: Condition, pairs: dict[str, tuple]) -> None:
    """**Each distinct pair of looks a two-object array of `arrays` can show**, added to `pairs`
    with `condition` among its conditions, for `_swapped`; an array with no target (`_targetless`)
    has none to swap, and is left out."""
    for name, array, form in arrays:
        parts = dict(form.parts)
        if _targetless(array) or _counts(parts["n"], 2, 2) is not True:
            continue
        key = repr((parts["looks"], parts["among"], _cued(array)))
        if key not in pairs:
            pairs[key] = (parts["looks"], parts["among"], [],
                          _settings_said((array.looks, array.among), sources), _cued(array))
        if condition.name not in pairs[key][2]:
            pairs[key][2].append(condition.name)


#: **Two objects whose looks the pool swaps, at the run's values** (XC-475; the PI, 2026-12-03,
#: asked in the UI: "Check the actual settings, warn"): a warning in every kind, never a refusal
#: (`pool_swaps`). Judged at a run's start (`preflight.laid_out`) and on every change
#: (`taskd.Session._layouts`), as the layout checks are, and not at load: XC-343's refusal judges a
#: staircase over its settings' declared ranges (`_staircase_levels`), which would refuse the
#: pop-out, whose Crowd floor is declared down to 1, at load.
POOL_SWAPS_AT_TWO = "pool-swaps-at-two-objects"


def pool_swaps(task: Task, blocks: list[Block], values: dict, *,
               held: frozenset = frozenset(), ranges: dict | None = None,
               forms: dict | None = None, specials: str = "set") -> list[Finding]:
    """**`POOL_SWAPS_AT_TWO` where, at the run's values, an array can show exactly two objects and
    the pool in force holds two pairings that swap** (`task.Pool`; XC-475; the PI, 2026-12-03,
    "Check the actual settings, warn"): one pairing's odd look the other's distractors' and the
    other way round, as blue among red beside red among blue. A trial then shows one blue disc and
    one red one, and neither is the odd one out, so no answer is right -- XC-343's third
    combination, which `impossible` refuses where a block's conditions swap two looks; **the
    pool's swap is a warning**, which the trainer accepts and goes on.

    Judged as `impossible` judges, with its arguments (`values` the run's merged values, `held`,
    `ranges`, `forms`, `specials`), over each condition of each block, its factorial expanded,
    and each special kind it can play, with two differences:

    - **each pairing of the pool is judged as one trial's two looks together** (`_pairings_of`),
      as the trial loop draws one into the odd look and the distractors' (`taskd.Session.
      _pairing`), but a look a person holds or draws, whose value plays instead;
    - **a block's staircase is read at the run's values** (`_levels_set`): its `Steps` from the
      floor and by the step in force, never over their declared ranges, so a floor of 4 by 1 to
      12 never shows two objects, and a floor of 2 does.

    Only a pair the pool gives, in an array found by its look (`Array.found_by` `"look"`; a cued
    array's swap is `CUED`'s, an array with no target has none), is warned; one finding for each
    block, naming its conditions (`subjects`, `"block: condition"`), the settings that give two
    objects and the pairings that swap. Nothing where the task has no pool. Between trials or
    before a run, never in a frame; nothing in a task's declarations raises here."""
    pool = getattr(task, "pool", None)
    if not isinstance(pool, Pool):
        return []
    if specials not in ("set", "every"):
        raise ValueError(f"specials is 'set' or 'every', not {specials!r}")
    declared = {param.name: param for param in task.params}
    changed = ranges if isinstance(ranges, dict) else {}
    formed = forms if isinstance(forms, dict) else {}
    played = _specials_judged(task, values, specials)
    whole = _whole_numbers(task)
    findings: list[Finding] = []
    for block in blocks:
        if isinstance(block, Block):
            findings += _pool_swaps_in(task, pool, expanded(block), values, held, changed,
                                       declared, formed, played, whole)
    return findings


def _pool_swaps_in(task: Task, pool: Pool, block: Block, values: dict, held: frozenset,
                   ranges: dict, declared: dict[str, Param], forms: dict,
                   specials: "list[Special]", whole: frozenset[str]) -> list[Finding]:
    """`pool_swaps` for one block, its factorial expanded."""
    conditions = [
        condition for condition in block.conditions
        if isinstance(condition, Condition) and isinstance(condition.values, dict)
        and isinstance(condition.structure, (str, type(None)))
    ] if isinstance(block.conditions, list) else []
    staircase = block.staircase if isinstance(block.staircase, Staircase) else None
    stepping = (staircase is not None and isinstance(staircase.setting, str)
                and staircase.setting not in held and staircase.setting not in forms)
    # Each distinct pair of looks the pool gives a two-object array: (looks, among, conditions,
    # the pairing's name, cued, what gives two objects), `_swapped`'s first two fields.
    pairs: dict[str, tuple] = {}
    for condition in conditions:
        played = _played_by(task, condition, specials)
        if not played:
            continue
        sources = _sources(task, block, condition, values, held, ranges, declared, forms)
        stepped = ""
        if stepping:
            levels, stepped = _levels_set(staircase, sources, staircase.setting in whole)
            if levels:
                sources[staircase.setting] = levels
            else:
                sources.pop(staircase.setting, None)  # nothing to judge it by: not judged
        for _, structure in played:
            for pooled, pairing in _pairings_of(pool, sources, held, forms):
                for _, array, form in _arrays(structure, pooled):
                    parts = dict(form.parts)
                    if _targetless(array) or _counts(parts["n"], 2, 2) is not True:
                        continue
                    if not any(ref.name in (pool.odd, pool.distractor)
                               for value in (array.looks, array.among)
                               for ref in _iter_param_refs(value)):
                        continue  # looks the pool gives neither of: `impossible`'s alone
                    counted = [stepped if stepping and name == staircase.setting and stepped
                               else f"{name!r} at {_value_said(pooled[name])}"
                               for name in dict.fromkeys(ref.name
                                                         for ref in _iter_param_refs(array.n))
                               if name in pooled]
                    key = repr((parts["looks"], parts["among"], _cued(array)))
                    entry = pairs.setdefault(key, (parts["looks"], parts["among"], [], pairing,
                                                   _cued(array), []))
                    if condition.name not in entry[2]:
                        entry[2].append(condition.name)
                    entry[5].extend(said for said in counted if said not in entry[5])
    swaps = [(one, other) for one, other in _swapped(list(pairs.values()))
             if other is not one and not (one[4] and other[4])]
    if not swaps:
        return []
    names = list(dict.fromkeys(name for one, other in swaps for name in (*one[2], *other[2])))
    counted = list(dict.fromkeys(said for one, other in swaps for pair in (one, other)
                                 for said in pair[5]))
    shown = [f"{one[3]} and {other[3]}" for one, other in swaps[:3]]
    if len(swaps) > 3:
        shown.append(f"and {len(swaps) - 3} more")
    return [Finding(POOL_SWAPS_AT_TWO, (
        f"block {block.name!r}, {_conditions_said(names)}: at the values set, an array can show "
        f"exactly two objects ({'; '.join(counted)}), and the pool {pool.setting!r} holds "
        f"pairings that swap, each one's odd look the other's distractors' ({'; '.join(shown)}): "
        f"a trial showing two objects, one in each look (two discs, one of each color), has no "
        f"right answer, since neither is the odd one out; show three objects or more, or keep "
        f"only one of each two pairings that swap in {pool.setting!r}"),
        blocking=False, accepted_in=SESSION_KINDS,
        subjects=tuple(f"{block.name}: {name}" for name in names))]


def _pairings_of(pool: Pool, sources: dict[str, tuple], held: frozenset,
                 forms: dict) -> list[tuple[dict[str, tuple], str]]:
    """**A condition's sources as each pairing of the pool in force gives them** (`pool_swaps`):
    the pool draws one of the pairings its setting holds into the odd look and the distractors'
    on every trial (`taskd.Session._pairing`), **the two together**, so each pairing is judged as
    its own trial's looks -- but a look a person holds (`held`) or draws (`forms`), whose value
    plays instead, as the trial loop has it. Each with the pairing's name (`Pool.named`). None
    where the pool gives neither look, or its setting holds no pool (`Pool.unpooled`: a run's
    start, a live change and the loop's backstop refuse that)."""
    given = [name for name in (pool.odd, pool.distractor)
             if name not in held and name not in forms]
    if not given:
        return []
    pairings = list(dict.fromkeys(
        pairing for value in sources.get(pool.setting, ())
        if pool.unpooled(value) is None for pairing in pool.pairings(value)))
    return [({**sources, **{name: (look,) for name, look in zip((pool.odd, pool.distractor),
                                                                pairing) if name in given}},
             pool.named(pool.choices.index(pairing)))
            for pairing in pairings]


def _value_said(options: tuple) -> str:
    """What a setting holds, for `pool_swaps`' sentence: one number as a person reads it (a
    whole number sent over the wire as 2.0 is 2), else as `_held_said` says it."""
    if len(options) == 1 and _is_number(options[0]):
        return f"{options[0]:g}"
    return _held_said(options)


def _levels_set(staircase: Staircase, sources: dict[str, tuple], whole: bool) -> tuple[tuple, str]:
    """**The levels a staircase gives its setting at the run's values** (`pool_swaps`), and how a
    sentence says it reaches two: levels as written, or for `Steps` those from each floor its
    start's setting holds in `sources` by each step its step's setting holds there (a draw's span
    at its two ends), each once -- never over the settings' declared ranges, as
    `_staircase_levels` reads them for the load. Empty where a setting it reads holds no number."""
    levels = staircase.levels
    if not isinstance(levels, Steps):
        return tuple(levels), f"{staircase.setting!r} is 2 at a level of its staircase"

    def options(part: object) -> list:
        if not isinstance(part, P):
            return [part]
        found: list = []
        for option in sources.get(part.name, ()):
            if isinstance(option, _Spread):
                found += [option.low, option.high]
            elif _is_number(option):
                found.append(option)
        return found

    def said(part: object) -> str:
        if isinstance(part, P):
            return f"{part.name!r} at {_value_said(sources[part.name])}"
        return f"{part:g}"

    made: list = []
    for first in options(levels.start):
        for step in options(levels.by):
            try:
                made += [level for level in levels.levels(step, whole=whole, start=first)
                         if level not in made]
            except ValueError:
                continue
    if not made:
        return (), ""
    return tuple(made), (f"{staircase.setting!r} steps to 2 on its staircase, from "
                         f"{said(levels.start)} by {said(levels.by)}")


def _targetless(array: object) -> bool:
    """Whether `array` has no target (`Array.found_by` `"none"`, a catch; the pop-out revision
    design's §8): its objects may all look alike, which is the catch, so neither look check judges
    it."""
    return getattr(array, "found_by", "look") == "none"


def _cued(array: object) -> bool:
    """Whether a cue names `array`'s target (`Array.found_by` `"cue"`; the PI, 2026-10-31), so the
    two look checks warn for it; anything else, its look the default, is held to them."""
    return getattr(array, "found_by", "look") == "cue"


def _sources(task: Task, block: Block, condition: Condition, values: dict, held: frozenset,
             ranges: dict, declared: dict[str, Param],
             forms: dict | None = None) -> dict[str, tuple]:
    """**What each setting can hold on a trial of `condition` in `block`**, in the order the C3
    plan's call 10 builds a trial's values: the run's value (`values`), under the condition's value
    or a draw -- its own range, else the block's or the task's draw in force (`variation.in_force`,
    `own_ranges`), each as `ranges` changes it -- or the block's staircase, each of its levels
    (`Block.staircase`), then a person's draw (`forms`; the console settings build), what it can
    give, and a value a person holds (`held`) over all of them.
    Each is a tuple: one value, or what its draw can give (`_drawable`). A setting nothing gives,
    or a draw that cannot be drawn, is absent, and so not judged."""
    found: dict[str, tuple | None] = {name: (value,) for name, value in values.items()}
    for name, (drawn, key) in in_force(task, block).items():
        found[name] = _drawable(ranges.get(key) or drawn, declared.get(name))
    for name, (own, key) in own_ranges(condition).items():
        found[name] = _drawable(ranges.get(key) or own, declared.get(name))
    for name, value in condition.values.items():
        if not isinstance(value, Distribution):
            found[name] = (value,)
    staircase = block.staircase
    if isinstance(staircase, Staircase) and isinstance(staircase.setting, str):
        # **Each level of the block's staircase** (the pop-out search build, 2026-11-07), which
        # gives its setting each trial over the rest, a person's value aside.
        found[staircase.setting] = _staircase_levels(staircase, declared)
    for name, form in (forms or {}).items():
        # A size scaled by eccentricity (`task.Scaled`) is one value, the scaling, as a held
        # value is: two looks scaled alike are alike wherever they are drawn.
        found[name] = (form,) if isinstance(form, Scaled) else _drawable(form, declared.get(name))
    for name in held:
        if name in values:
            found[name] = (values[name],)
    return {name: options for name, options in found.items() if options is not None}


def _drawable(distribution: Distribution, declared: Param | None) -> tuple | None:
    """**What a draw can give a trial** (`_sources`): a weighted set's values of weight above 0 (a
    weight of 0 is never drawn), a list's items (`variation.values_of`), and a uniform's, a
    normal's or a wait's span as one `_Spread` (`variation.bounds_of`), or its one number where
    its lowest is its highest. `None` for a draw that cannot be drawn (`undrawable`): the load
    refuses it (`_draw_faults`), and a live range never is (`taskd.Session._range`)."""
    if undrawable(distribution, declared) is not None:
        return None
    if isinstance(distribution, Weighted):
        return tuple(value for value, weight in zip(distribution.values, distribution.weights)
                     if weight > 0)
    if isinstance(distribution, Listed):
        return values_of(distribution)
    low, high = bounds_of(distribution, declared)
    return (low,) if low == high else (_Spread(low, high),)


def _form(value: object, sources: dict[str, tuple], inside: frozenset[str] = frozenset()):
    """**`value` as a trial of one condition can resolve it**: each setting it reads, at any depth
    -- an array's looks, an appearance's color -- an `_Of` holding the form of each value
    `sources` gives it (not judged where nothing gives it, or where it is met again inside its own
    values); a declaration a `_Made` of its fields; a tuple or a list a `_Seq`; anything else
    itself. One setting's values at a time, never a cross product of every setting's (the
    outline review's M-10)."""
    if isinstance(value, P):
        options = sources.get(value.name)
        if options is None or value.name in inside:
            return _Of(value.name, None)
        within = inside | {value.name}
        return _Of(value.name, tuple(_form(option, sources, within) for option in options),
                   options)
    if isinstance(value, _Spread):
        return value
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return _Made(type(value), tuple((field.name, _form(getattr(value, field.name), sources,
                                                           inside))
                                        for field in dataclasses.fields(value)))
    if isinstance(value, (tuple, list)):
        return _Seq(tuple(_form(item, sources, inside) for item in value))
    return value


def _some(answers) -> bool | None:
    """`True` if any answer is; else `None` if any is unknown; else `False`."""
    unknown = False
    for answer in answers:
        if answer is True:
            return True
        unknown = unknown or answer is None
    return None if unknown else False


def _every(answers) -> bool | None:
    """`False` if any answer is; else `None` if any is unknown; else `True`."""
    unknown = False
    for answer in answers:
        if answer is False:
            return False
        unknown = unknown or answer is None
    return None if unknown else True


def _alike(left: object, right: object, one: bool) -> bool | None:
    """**Whether two forms can be one value**: `True` where a trial can give them equal -- or, not
    `one`, where two trials can, one each -- `False` where none can, `None` where a setting
    nothing gives decides it. On one trial a setting read on both sides holds one value, so it
    is equal to itself; a continuous draw gives any one number with no chance, so it equals
    nothing else (`_Spread`); a declaration is equal to one of its own class whose every field
    can be equal to its own. Equality only, never similarity (the spec's §9)."""
    if one and isinstance(left, _Of) and isinstance(right, _Of) and left.name == right.name:
        return None if left.held is None else True
    if isinstance(left, _Of) or isinstance(right, _Of):
        reads, other = (left, right) if isinstance(left, _Of) else (right, left)
        if reads.held is None:
            return None
        return _some(_alike(option, other, one) for option in reads.held)
    if isinstance(left, _Spread) or isinstance(right, _Spread):
        return False
    if isinstance(left, _Made) or isinstance(right, _Made):
        if not (isinstance(left, _Made) and isinstance(right, _Made)) or (
                left.kind is not right.kind):
            return False
        if left.kind is ColorSetLight:
            return _lights_alike(dict(left.parts), dict(right.parts), one)
        return _every(_alike(mine, yours, one)
                      for (_, mine), (_, yours) in zip(left.parts, right.parts))
    if isinstance(left, _Seq) or isinstance(right, _Seq):
        if not (isinstance(left, _Seq) and isinstance(right, _Seq)) or (
                len(left.items) != len(right.items)):
            return False
        return _every(_alike(mine, yours, one) for mine, yours in zip(left.items, right.items))
    try:
        return bool(left == right)
    except Exception:  # noqa: BLE001 -- a value's own equality is the task's code
        return None


def _lights_alike(left: dict, right: dict, one: bool) -> bool | None:
    """**Whether two color-set lights can be one light** (`_alike`), each read at its own
    saturation (the console settings design's §6; the plan's Review Focus 5): **a light at
    saturation 0 is its set's apex, whatever its hue**, so two lights of one set, fraction and
    luminance whose saturations can both be 0 are alike though their hues differ -- the odd one
    is odd no longer -- and otherwise alike only where their hues and saturations can be. Every
    other field as `_alike` reads a declaration's."""
    rest = _every(_alike(left[field], right[field], one)
                  for field in left if field not in ("color", "saturation"))
    gray = _every((_alike(left["saturation"], 0.0, one), _alike(right["saturation"], 0.0, one)))
    hued = _every((_alike(left["color"], right["color"], one),
                   _alike(left["saturation"], right["saturation"], one)))
    return _every((rest, _some((hued, gray))))


def _spans(form: object) -> list[tuple[float, float]] | None:
    """**The numbers a form can be**, each a `(least, most)` span: a finite number itself, a
    continuous draw its span, a setting each of its values'; anything else no number this reads.
    `None` where a setting nothing gives decides it."""
    if isinstance(form, _Of):
        if form.held is None:
            return None
        found: list[tuple[float, float]] = []
        for option in form.held:
            more = _spans(option)
            if more is None:
                return None
            found += more
        return found
    if isinstance(form, _Spread):
        return [(form.low, form.high)]
    if _finite(form):
        return [(float(form), float(form))]
    return []


def _counts(form: object, least: int, most: float) -> bool | None:
    """Whether a set size, read as a trial reads it, `int()` (`task.Array.positions`), can be from
    `least` to `most`; `None` where a setting nothing gives decides it."""
    spans = _spans(form)
    if spans is None:
        return None
    return any(high >= least and low < most + 1 for low, high in spans)


def _seconds_said(value: object, spans: list[tuple[float, float]], word: str, at: float) -> str:
    """A time a sentence names: a number as written, or a setting by name with the value `at`
    that decides it, `word` ("up to", "as soon as") before it where it can be other values."""
    if not isinstance(value, P):
        return f"{at:g} s"
    one = all(span == spans[0] for span in spans) and spans[0][0] == spans[0][1]
    return f"`{value.name}`, {at:g} s" if one else f"`{value.name}`, {word} {at:g} s"


def _hold_bounds(structure: Trial, sources: dict[str, tuple]):
    """**Every hold a plain timeout on its state can end the trial before**, for `_cut_off` and
    `_little_time` alike (one reading of which pairs those are; fix round 1 of the C3 plan's
    Task 9). Yields `(state, hold, bound, first, takes, waits, longest_of, soonest_of)`: the
    state, the exit holding, the exit timing out, whether the timeout is listed first, the two
    times as written, and the numbers each can be (`_spans`), the hold's longest and the
    timeout's soonest read off them. A pair is a `Hold` whose own exit does not end the trial in
    a wrong answer (its trial's right answer is payable, so a cut-off wrong-answer hold costs a
    scoring, which `hold-cut-short` warns, not a run), and a plain `After` (timed from the
    state's start) to an `Outcome` no right answer is (`task.RIGHT`). One setting read by both
    gives `longest_of` and `soonest_of` as `None` (if it is in `sources`); a pair with no number
    to read, a setting nothing gives or a word, is not yielded."""
    for state in structure.states:
        exits = list(enumerate(state.go))
        for at, hold in exits:
            if not isinstance(hold.guard, (Hold, HoldTouch)):
                continue
            if isinstance(hold.to, Outcome) and hold.to not in RIGHT:
                continue
            for place, bound in exits:
                guard = bound.guard
                if not (isinstance(guard, After) and guard.since is None
                        and isinstance(bound.to, Outcome) and bound.to not in RIGHT):
                    continue
                first = place < at
                takes, waits = hold.guard.seconds, guard.seconds
                if isinstance(takes, P) and takes == waits:
                    if takes.name in sources:
                        yield state, hold, bound, first, takes, waits, None, None
                    continue
                longest_of, soonest_of = _spans(_form(takes, sources)), _spans(
                    _form(waits, sources))
                if not longest_of or not soonest_of:
                    continue
                yield state, hold, bound, first, takes, waits, longest_of, soonest_of


def _cut_off(structure: Trial, sources: dict[str, tuple]) -> list[str]:
    """**XC-343's first combination, no time to answer** (engine build C3's spec §9, item 1): a
    `Hold` always beaten by a plain `After` on its state that ends the trial in an outcome no
    right answer is (`task.RIGHT`; the outline review's M-10: a no-go design's timeout to a
    correct rejection is its right answer). The hold starts only when the gaze arrives, so it
    never finishes. **Judged by bounds** (M-10): the soonest the timeout can end the state against
    the longest the hold can take, over what `sources` gives each. Ties go by the order the state
    lists its exits, as `hold-cut-short` reads them (`_holds_cut_short`): a timeout listed first
    fires on the frame both end, so it beats a hold as long as itself (`t <= h`), and one listed
    after must fall short of it (`t < h`). One setting read by both is one number on every trial.
    Each sentence names the state, the values and the fix."""
    found: list[str] = []
    for state, hold, bound, first, takes, waits, longest_of, soonest_of in _hold_bounds(
            structure, sources):
        if longest_of is None:  # one setting read by both
            if first:
                found.append(
                    f"state {state.name!r} ends the trial {_target_name(bound.to)} after "
                    f"`{takes.name}`, which its {hold.guard.window!r} hold takes too, and "
                    f"the timeout is listed first, so it wins the frame both end on: the "
                    f"hold starts only when the gaze arrives, so it never finishes and no "
                    f"answer can be paid (XC-343); list the hold first, or bound the state "
                    f"by a setting of its own, longer than the hold")
            continue
        longest = max(high for _, high in longest_of)
        soonest = min(low for low, _ in soonest_of)
        if not (soonest <= longest if first else soonest < longest):
            continue
        tie = (", and the timeout, listed first, wins the frame both end on"
               if soonest == longest else "")
        found.append(
            f"state {state.name!r} ends the trial {_target_name(bound.to)} after "
            f"{_seconds_said(waits, soonest_of, 'as soon as', soonest)}, while its "
            f"{hold.guard.window!r} hold takes "
            f"{_seconds_said(takes, longest_of, 'up to', longest)}{tie}: the hold starts "
            f"only when the gaze arrives, so it never finishes and no answer can be paid "
            f"(XC-343); give the timeout more than {longest:g} s, or hold in a state of "
            f"its own bounded longer, as the reference tasks hold their target")
    return found


#: **A macaque's saccadic reaction time with no gap, about 200 ms** (fischer1983saccadic, its
#: abstract, as decisions.md reads it): the least time a hold that starts only when the gaze
#: arrives needs between a state's start and its timeout, beyond the hold itself (the C3 plan's
#: science review, I-6). One number for every animal, an engineering default on the published
#: figure, until a per-animal latency is kept.
SACCADE_LATENCY_S = 0.2


def _little_time(structure: Trial, sources: dict[str, tuple]) -> list[str]:
    """**The near miss of `_cut_off`** (the C3 plan's science review, I-6): a `Hold` and a plain
    `After` on its state to no right answer, where the timeout's soonest end leaves less than a
    saccade's latency (`SACCADE_LATENCY_S`) after the hold's longest. The hold starts only when the
    gaze arrives, a latency after the state begins, so only an anticipation answers in time --
    unless the gaze is in the window as the state begins, as in a state that holds a target
    already looked at, which this cannot tell. A warning, not a refusal (TSK-51): a trial can
    still be won. Judged by bounds, as `_cut_off`; one setting read by both is one number, so a
    hold listed first gains nothing on it; a combination `_cut_off` refuses is not said again.
    Each sentence names the state, the margin and the fix."""
    found: list[str] = []
    for state, hold, bound, first, takes, waits, longest_of, soonest_of in _hold_bounds(
            structure, sources):
        if longest_of is None:  # one setting read by both
            if not first:
                found.append(
                    f"state {state.name!r} ends the trial {_target_name(bound.to)} after "
                    f"`{takes.name}`, which its {hold.guard.window!r} hold takes too: the "
                    f"hold starts only when the gaze arrives, a saccade's latency, about "
                    f"{SACCADE_LATENCY_S:g} s, after the state begins, so only an "
                    f"anticipation answers in time; bound the state by a setting of its "
                    f"own, at least {SACCADE_LATENCY_S:g} s longer than the hold")
            continue
        longest = max(high for _, high in longest_of)
        soonest = min(low for low, _ in soonest_of)
        if soonest <= longest if first else soonest < longest:
            continue
        # A margin of the latency exactly, to the nanosecond, is one: 0.6 - 0.4 is no
        # less than 0.2 to an author.
        if round(soonest - longest, 9) >= SACCADE_LATENCY_S:
            continue
        found.append(
            f"state {state.name!r} ends the trial {_target_name(bound.to)} after "
            f"{_seconds_said(waits, soonest_of, 'as soon as', soonest)}, "
            f"{soonest - longest:g} s past the most its {hold.guard.window!r} hold takes "
            f"({_seconds_said(takes, longest_of, 'up to', longest)}): the hold starts only "
            f"when the gaze arrives, a saccade's latency, about {SACCADE_LATENCY_S:g} s, "
            f"after the state begins, so only an anticipation answers in time, unless "
            f"the gaze is in the window as the state begins; give the timeout at least "
            f"{longest + SACCADE_LATENCY_S:g} s")
    return found


def _arrays(structure: Trial, sources: dict[str, tuple]) -> list[tuple[str, Array, _Made]]:
    """**Every array a trial of one condition can show**: what a `Show` or an `Update` gives its
    stimulus, as written or a value `sources` gives the setting it reads, each with its
    stimulus's name and its `_form`, once."""
    found: list[tuple[str, Array, _Made]] = []
    seen: set[str] = set()

    def walk(name: str, value: object, form: object) -> None:
        if isinstance(form, _Made) and form.kind is Array:
            key = repr((name, form))
            if key not in seen:
                seen.add(key)
                found.append((name, value, form))
        elif isinstance(form, _Of):
            for raw, option in zip(form.raw, form.held or ()):
                walk(name, raw, option)

    for _, action in actions_of(structure):
        if isinstance(action, Show):
            walk(action.stimulus.name, action.stimulus.looks,
                 _form(action.stimulus.looks, sources))
        elif isinstance(action, Update) and "looks" in action.changes():
            walk(action.stimulus, action.looks, _form(action.looks, sources))
    return found


def _same_looks(arrays: list[tuple[str, Array, _Made]],
                sources: dict[str, tuple]) -> tuple[list[str], list[str]]:
    """**XC-343's second combination, a target that looks like its distractors** (engine build
    C3's spec §9, item 2): an array that can show distractors, two objects or more, whose target
    and distractor appearances one trial can resolve to the same value (`_alike`). Each sentence
    names the array, the settings its looks read with what they can hold, and the fix: the
    refusals, for arrays found by their look, then the warnings, for arrays a cue names the
    target of, saying a cue must name it (`_cued`; the PI, 2026-10-31, "Refuse only odd-one-out
    tasks")."""
    found: list[str] = []
    warned: list[str] = []
    for name, array, form in arrays:
        parts = dict(form.parts)
        if _targetless(array) or _counts(parts["n"], 2, math.inf) is not True:
            continue
        if _alike(parts["looks"], parts["among"], one=True) is not True:
            continue
        given = _settings_said((array.looks, array.among), sources)
        alike = (f"array {name!r}'s target, {_looks_said(array.looks)}, and its distractors, "
                 f"{_looks_said(array.among)}, can look the same{f' ({given})' if given else ''}")
        if _cued(array):
            warned.append(f"{alike}, and a cue names the target (found_by 'cue'): the target must "
                          f"be named by a cue; check that one is shown")
        else:
            found.append(f"{alike}: no object stands out, so no answer can be chosen (XC-343); "
                         f"give the target a look its distractors never have")
    return found, warned


def _swapped(pairs: list[tuple]) -> list[tuple[tuple, tuple]]:
    """**XC-343's third combination, two objects whose looks swap** (engine build C3's spec §9,
    item 3): among a block's arrays that can show two objects, each distinct pair of looks
    (`(looks, among, conditions, said)`), the pairs in which one trial's target and distractor
    appearances can be another trial's distractor and target (`_alike`, two trials), **both ways**:
    then one display can call for either answer (the spec's own reason). A chain whose displays
    differ (red among green beside a green square among red) has its answer on each display, so
    it loads (the controller's ruling, 2026-10-30, under the PI's warnings over refusals, TSK-51).
    A pair with itself is two trials of its conditions, judged where both of its looks can be other
    values (a swap needs the target and the distractors each to take two); one that cannot is one
    trial's own look, `_same_looks`' to judge (fix round 1, the review's Minor 1)."""
    crossed: list[tuple[tuple, tuple]] = []
    for at, one in enumerate(pairs):
        for other in pairs[at:]:
            if other is one:
                if _one_way(one[0]) or _one_way(one[1]):
                    continue
                meets = _alike(one[0], one[1], one=False)
            else:
                meets = _every((_alike(one[0], other[1], one=False),
                                _alike(other[0], one[1], one=False)))
            if meets is True:
                crossed.append((one, other))
    return crossed


def _one_way(form: object) -> bool:
    """Whether a form resolves to one value only: no setting in it that can hold two, and no
    continuous draw."""
    if isinstance(form, _Of):
        return form.held is None or (len(form.held) == 1 and _one_way(form.held[0]))
    if isinstance(form, _Spread):
        return False
    if isinstance(form, _Made):
        return all(_one_way(part) for _, part in form.parts)
    if isinstance(form, _Seq):
        return all(_one_way(item) for item in form.items)
    return True


def _looks_said(looks: object) -> str:
    """An array's looks as a sentence names them: a setting by name, a look as written."""
    return f"`{looks.name}`" if isinstance(looks, P) else _said(looks)


def _held_said(options: tuple) -> str:
    """What a setting can hold on a trial, for a sentence: its one value, or each it can be, a
    continuous draw's as its span."""
    said = [f"{option.low:g} to {option.high:g}" if isinstance(option, _Spread) else _said(option)
            for option in options]
    return said[0] if len(said) == 1 else "one of " + ", ".join(said)


def _settings_said(values: tuple, sources: dict[str, tuple]) -> str:
    """Each setting `values` read and what it can hold, for a sentence."""
    names = dict.fromkeys(ref.name for value in values for ref in _iter_param_refs(value))
    return "; ".join(f"`{name}` {_held_said(sources[name])}" for name in names
                     if name in sources)


def _conditions_said(names: list[str]) -> str:
    """Conditions as a sentence names them."""
    quoted = ", ".join(map(repr, names))
    return f"condition {quoted}" if len(names) == 1 else f"conditions {quoted}"


def _pair_said(one: tuple, other: tuple) -> str:
    """Two of `_swapped`'s pairs of looks as its sentence names them: the conditions of each, with
    what their looks' settings hold."""
    def said(pair: tuple) -> str:
        return _conditions_said(pair[2]) + (f" ({pair[3]})" if pair[3] else "")

    if other is one:
        return f"{said(one)}, whose trials can swap them"
    return f"{said(one)} beside {said(other)}"


def _impossible_faults(task: Task) -> list[Finding]:
    """**The trials no animal can get right, at load** (engine build C3's spec §9; the PI,
    2026-10-30, Q10, "Refuse in file and live"): `impossible` over the plain run's one block,
    under the task's draws, and each plan's blocks, at the task's starting values (`Param.start`).
    A setting with no start that no condition or draw gives is not judged here: a run's
    pre-flight refuses a number nothing gives, and judges the run's own values (the C3 plan's
    Task 11)."""
    starts = {param.name: param.start for param in task.params if param.start is not None}
    plain = Block("session", [Condition("session", {}, target=1)])
    found = [dataclasses.replace(finding, detail=f"the plain run: {finding.detail}")
             for finding in impossible(task, [plain], starts, cued=True, specials="every")]
    for name, plan in task.plans.items():
        found += [dataclasses.replace(finding, detail=f"plan {name!r}: {finding.detail}")
                  for finding in impossible(task, plan.blocks, starts, cued=True,
                                            specials="every")]
    return found + _little_time_faults(task, starts)


def _little_time_faults(task: Task, starts: dict) -> list[Finding]:
    """**A hold its state's timeout leaves less than a saccade's latency after**, warned,
    `little-time-to-answer`, and accepted in every kind (the C3 plan's science review, I-6;
    `_little_time`): over the plain run's one block and each plan's blocks, their factorials
    expanded, at the task's starting values, each condition's values and draws as `impossible`
    reads them (`_sources`); one finding per sentence, naming each `"block: condition"` it is
    true of. Only at load: a live change is judged for what no animal can get right
    (`impossible`), never warned for this. **Each special kind's structure too**, whatever its
    percentage, on each condition playing the default structure (`_played_by`; TSK-69 revised),
    each sentence naming the kind."""
    declared = {param.name: param for param in task.params}
    specials = _specials_judged(task, starts, "every")
    blocks = [("the plain run", Block("session", [Condition("session", {}, target=1)]))]
    blocks += [(f"plan {name!r}", block) for name, plan in task.plans.items()
               for block in plan.blocks]
    said: dict[str, list[str]] = {}
    for where, block in blocks:
        if not isinstance(block, Block):
            continue
        block = expanded(block)
        for condition in block.conditions if isinstance(block.conditions, list) else ():
            if not (isinstance(condition, Condition) and isinstance(condition.values, dict)
                    and isinstance(condition.structure, (str, type(None)))):
                continue
            played = _played_by(task, condition, specials)
            if not played:
                continue
            sources = _sources(task, block, condition, starts, frozenset(), {}, declared)
            for named, structure in played:
                for sentence in _little_time(structure, sources):
                    said.setdefault(f"{where}: {named}{sentence}", []).append(
                        f"{block.name}: {condition.name}")
    return [Finding("little-time-to-answer", detail, blocking=False, accepted_in=SESSION_KINDS,
                    subjects=tuple(dict.fromkeys(names)))
            for detail, names in said.items()]


#: **An answer that can come inside the saccade detector's warm-up** (XC-505; the PI, 2026-11-14,
#: asked in the UI: "Warn when settings allow it"): a warning in every kind, at load and at the
#: values set (`laid_out`, so the run's pre-flight and each live change), never a refusal, and
#: nothing else changes -- the detector stays per trial (S5 §5; `gaze.py`'s docstring).
ANSWER_INSIDE_WARMUP = "answer-inside-saccade-warmup"

#: **The frame period a check counts a trial's frames by where its caller names none**: the rig
#: file's own refresh where it names none (`geometry.Rig`'s `refresh_hz` default, the rate `wlx run`
#: and a no-op display run at), which `tests/test_saccade_warmup.py` holds this equal to; since
#: build E a session runs at its display's reported mode (`display.Mode.frame_period`), not at a
#: constant. A session's own (`SessionSpec.frame_period`) is passed where a session judges it: its pre-flight (`preflight.task`, `preflight.laid_out`), its run's
#: start (`taskd.Session.run`) and each live change (`taskd.Session._layouts`).
FRAME_PERIOD = 1 / 240

#: The guards the saccade detector decides (`gaze.Tracked.happened`): a state with one, or with a
#: clock one starts, waits on a saccade.
_DETECTED = (SaccadeTo, SaccadeOnset)


def blind_frames() -> int:
    """**The frames of a trial before the rig's saccade detector is ready**, one sample a frame:
    `saccade.Detector` takes its first velocity on the trial's fifth sample, its five-sample
    window full (`saccade.HALF_WINDOW` either side), and is ready only once it has
    `Params().warmup_samples` of them, on sample 54 at the defaults; before that it reports no
    saccade at all. `tests/test_saccade_warmup.py` holds this to the detector itself."""
    return SaccadeParams().warmup_samples + 2 * SACCADE_HALF_WINDOW


def _waits_on_saccade(state: object) -> bool:
    """Whether `state` has an exit the saccade detector decides (`_DETECTED`), or one timed from it."""
    for edge in getattr(state, "go", None) or ():
        guard = getattr(edge, "guard", None)
        if isinstance(guard, _DETECTED) or (
                isinstance(guard, After) and isinstance(guard.since, _DETECTED)):
            return True
    return False


def _whole_frames(seconds: float, frame_period: float) -> int:
    """The frames a wait of `seconds` takes at least, as the trial loop counts them (`run._Loop`):
    the first frame whose time since its zero reaches it, to a rounding (0.05 s is 12 frames at
    240 Hz, never 13 for its floating-point remainder)."""
    return max(0, math.ceil(round(seconds / frame_period, 6)))


def _wait_said(seconds: object, sources: dict[str, tuple], least: float) -> "str | None":
    """How a sentence names a wait at its least: a setting by name and value, "at its least" where
    it can be other values; a number as written, where it is above 0; else nothing."""
    if isinstance(seconds, P):
        options = _spans(_form(seconds, sources)) or []
        one = all(low == high for low, high in options) and len({low for low, _ in options}) == 1
        return f"`{seconds.name}` {least:g} s" + ("" if one else " at its least")
    return f"a {least:g} s wait as written" if least > 0.0 else None


def _step(edge: object, sources: dict[str, tuple],
          frame_period: float) -> "tuple[int, str | None] | None":
    """**The fewest frames `edge` can take, from its state's entry to its own**, as the trial loop
    runs it (`run._Loop.frame`, `_take`), with what it names; `None` where no number says, and for
    an edge the detector decides. A state entered on frame n is judged from n + 1: a gaze edge or
    any other the world says (`Entered`, `Exited`, `Onscreen` ...) on that frame at the soonest;
    a plain `After` of t when n + frames reaches t, at least one frame (its pass, a frame of none,
    is `_entries`'); a `Hold` of t likewise, its first frame counting; an `After` timed from
    another guard one frame after that guard at the soonest. **A detected edge** (`SaccadeTo`,
    `SaccadeOnset`, or an `After` timed from one) fires only once the detector is ready, so what it
    enters is never inside the warm-up: not followed."""
    guard = getattr(edge, "guard", None)
    if isinstance(guard, _DETECTED) or (
            isinstance(guard, After) and isinstance(guard.since, _DETECTED)):
        return None
    if isinstance(guard, (After, Hold, HoldTouch)):
        spans = _spans(_form(guard.seconds, sources))
        if not spans:
            return None
        least = min(low for low, _ in spans)
        if not math.isfinite(least):
            return None
        least = max(least, 0.0)
        frames = _whole_frames(least, frame_period)
        said = _wait_said(guard.seconds, sources, least)
        if isinstance(guard, After) and guard.since is not None:
            return 1 + frames, said
        return max(1, frames), said
    return 1, None


def _passes(state: object, sources: dict[str, tuple]) -> "tuple[list, bool]":
    """**The edges of `state` that can be its pass, and whether one surely is** (TSK-78;
    `run._Loop.passes`): the loop's pass is the first plain `After` whose seconds are 0 or less on
    the trial, taken on the frame its state is entered, no other edge judged. Each plain `After`
    that can be 0 or less can be it, in order, until one that can only be (every value 0 or
    less): that one surely is, if none before it was, so no later edge is ever judged."""
    can: list = []
    for edge in getattr(state, "go", None) or ():
        guard = getattr(edge, "guard", None)
        if not (isinstance(guard, After) and guard.since is None):
            continue
        spans = _spans(_form(guard.seconds, sources))
        if not spans:
            continue
        if min(low for low, _ in spans) <= 0.0:
            can.append(edge)
            if max(high for _, high in spans) <= 0.0:
                return can, True
    return can, False


def _entries(structure: Trial, sources: dict[str, tuple],
             frame_period: float) -> "dict[str, tuple[int, list[str]]]":
    """**The fewest frames from a trial's start to each state's entry, and the waits on the way
    named** (XC-505), each setting at the least `sources` gives it, a draw at its lowest: a
    shortest path over the states' edges (`_step`). The start state is entered at frame 0 and
    judged from frame 1; a state entered on frame n from n + 1. **A state entered by an edge, not
    by a pass, takes its pass on that frame**, at no frame (`_passes`): where one surely is, it
    alone leaves; at most one pass a frame, so a state a pass entered, and the start state, judge
    a zero wait a frame later, as `run._Loop._take` does. An edge no number decides, and one the
    detector decides, is not followed. Between trials, never in a frame."""
    states = {state.name: state for state in getattr(structure, "states", None) or ()
              if isinstance(getattr(state, "name", None), str)}
    start = getattr(structure, "start", None)
    if start not in states:
        return {}
    # A node is a state and whether it may take its pass: not the start's first frame, nor one a
    # pass entered.
    best: dict[tuple[str, bool], int] = {(start, False): 0}
    came: dict[tuple[str, bool], tuple] = {}
    queue = [(0, start, False)]

    def reach(node: tuple[str, bool], frames: int, origin: tuple, said) -> None:
        if frames < best.get(node, math.inf):
            best[node] = frames
            came[node] = (origin, said)
            heapq.heappush(queue, (frames, *node))

    while queue:
        frames, name, may_pass = heapq.heappop(queue)
        if best.get((name, may_pass), math.inf) < frames:
            continue
        edges = list(getattr(states[name], "go", None) or ())
        if may_pass:
            can, surely = _passes(states[name], sources)
            for edge in can:
                if isinstance(edge.to, str) and edge.to in states:
                    seconds = edge.guard.seconds
                    reach((edge.to, False), frames, (name, may_pass),
                          _wait_said(seconds, sources, 0.0))
            if surely:
                continue
        for edge in edges:
            to = getattr(edge, "to", None)
            if not isinstance(to, str) or to not in states:
                continue
            step = _step(edge, sources, frame_period)
            if step is None:
                continue
            took, said = step
            reach((to, True), frames + took, (name, may_pass), said)
    found: dict[str, tuple[int, list[str]]] = {}
    for node, frames in sorted(best.items(), key=lambda item: item[1]):
        if node[0] in found:
            continue
        waits: list[str] = []
        at = node
        while at in came:
            at, said = came[at]
            if said is not None:
                waits.append(said)
        found[node[0]] = (frames, waits[::-1])
    return found


def _early_answers(structure: Trial, sources: dict[str, tuple],
                   frame_period: float) -> list[tuple[str, str]]:
    """**Each state waiting on a saccade that a trial can enter before the detector is ready**
    (XC-505), with its sentence: entered on frame n (`_entries`), it is judged from n + 1, and a
    saccade there before the detector's `blind_frames()` is never seen, so the state ends on its
    other exits, the task's error. Warned where n is below `blind_frames()`."""
    blind = blind_frames()
    period = frame_period
    found: list[tuple[str, str]] = []
    states = [state for state in getattr(structure, "states", None) or ()
              if isinstance(getattr(state, "name", None), str)]
    entries = _entries(structure, sources, frame_period)
    for state in states:
        if not _waits_on_saccade(state) or state.name not in entries:
            continue
        frames, waits = entries[state.name]
        if frames >= blind:
            continue
        # What is missing, a frame more (a wait at its one-frame floor gains a frame less than it
        # is lengthened by), up to the next millisecond, so the fix said is never short of it.
        short = math.ceil(round((blind - frames + 1) * period * 1000, 6)) / 1000
        how = ", ".join([*waits, "a frame for each other step"] if waits else [
            "a frame for each step"])
        found.append((state.name, (
            f"an answer can come {frames * period:.3g} s into a trial, in state {state.name!r}, "
            f"which waits on a saccade ({how}), but the saccade detector is not ready until "
            f"frame {blind} of each trial, {blind * period:.3g} s at {1 / period:g} Hz (its "
            f"warm-up), so an answer that early goes unseen and is scored as the task's error; "
            f"lengthen the waits before it by {short:g} s or more in all")))
    return found


def _answer_sources(task: Task, values: dict) -> dict[str, tuple]:
    """**What each setting can hold, for `answers_inside_warmup` at the values set**: the task's
    starts under its own draws (the plain run's, `_sources`), and over them each of `values` -- a
    number itself, a `(least, most)` pair a draw's or a staircase's span (`at_values`' reading),
    anything else itself."""
    declared = {param.name: param for param in task.params}
    starts = {param.name: param.start for param in task.params if param.start is not None}
    plain = Block("session", [Condition("session", {}, target=1)])
    sources = _sources(task, plain, plain.conditions[0], starts, frozenset(), {}, declared)
    for name, value in values.items():
        if isinstance(value, tuple) and len(value) == 2 and all(_finite(v) for v in value):
            least, most = sorted(float(v) for v in value)
            sources[name] = (least,) if least == most else (_Spread(least, most),)
        else:
            sources[name] = (value,)
    return sources


#: How many of a plan's conditions a load sentence names before it counts the rest.
_PLACES_NAMED = 3


def _places_said(places: "list[tuple[str | None, str]]") -> str:
    """Where a load sentence holds: "the plain run", and each plan by name with up to
    `_PLACES_NAMED` of its "block: condition"s, the rest counted."""
    plain = any(plan is None for plan, _ in places)
    plans: dict[str, list[str]] = {}
    for plan, place in places:
        if plan is not None and place not in plans.setdefault(plan, []):
            plans[plan].append(place)
    said = ["the plain run"] if plain else []
    for plan, named in plans.items():
        more = len(named) - _PLACES_NAMED
        listed = ", ".join(named[:_PLACES_NAMED]) + (f" and {more} more" if more > 0 else "")
        said.append(f"plan {plan!r} ({listed})")
    return " and ".join(said)


def _loaded_answers(task: Task, period: float) -> list[Finding]:
    """**At load** (`answers_inside_warmup`, no `values`): over the plain run's one block and each
    plan's blocks, their factorials expanded, each condition's values and draws over the task's
    starts as `impossible` reads them (`_sources`: a block's draw, a condition's value or its own
    range, a staircase's levels), each structure a trial of it can play, each special kind's
    included (`_played_by`'s reading, whatever its percentage); one finding for each state and
    sentence, naming where it holds (`_places_said`) unless that is everywhere the task can run.
    A setting with no start that nothing gives is not judged here: a run's pre-flight judges the
    run's own values (`laid_out`)."""
    declared = {param.name: param for param in task.params}
    starts = {param.name: param.start for param in task.params if param.start is not None}
    specials = _specials_judged(task, starts, "every")
    blocks: list[tuple[str | None, object]] = [
        (None, Block("session", [Condition("session", {}, target=1)]))]
    blocks += [(name, block) for name, plan in task.plans.items()
               for block in getattr(plan, "blocks", None) or ()]
    said: dict[tuple[str, str, str], list] = {}
    judged: set = set()
    for plan, block in blocks:
        if not isinstance(block, Block):
            continue
        block = expanded(block)
        for condition in block.conditions if isinstance(block.conditions, list) else ():
            if not (isinstance(condition, Condition) and isinstance(condition.values, dict)
                    and isinstance(condition.structure, (str, type(None)))):
                continue
            played = condition.structure or task.default
            names = [played] + ([special.structure for special in specials]
                                if played == task.default else [])
            sources = _sources(task, block, condition, starts, frozenset(), {}, declared)
            judged.add((plan, f"{block.name}: {condition.name}"))
            for name in dict.fromkeys(names):
                structure = task.structures.get(name)
                if not isinstance(structure, Trial):
                    continue
                for state, sentence in _early_answers(structure, sources, period):
                    said.setdefault((name, state, sentence), []).append(
                        (plan, f"{block.name}: {condition.name}"))
    # Where it holds is said only where it does not hold everywhere the task can run.
    each = [(name, Finding(ANSWER_INSIDE_WARMUP, sentence if set(places) >= judged
                           else f"{sentence} (in {_places_said(places)})",
                           blocking=False, accepted_in=SESSION_KINDS,
                           subjects=(f"state {state!r}",)))
            for (name, state, sentence), places in said.items()]
    return in_structures(each) if len(task.structures) > 1 else [f for _, f in each]


def answers_inside_warmup(task: Task, values: dict | None = None,
                          frame_period: float | None = None) -> list[Finding]:
    """**`ANSWER_INSIDE_WARMUP`, wherever the settings let an answer come before the saccade
    detector is ready** (XC-505; the PI, 2026-11-14, "Warn when settings allow it"): for each
    structure, each state waiting on a saccade (`SaccadeTo`, `SaccadeOnset`, or a clock one
    starts) that a trial can enter sooner than `blind_frames()` frames at `frame_period`
    (`FRAME_PERIOD` where none is named) from its start, every wait on the shortest way there at
    its value, a draw at its lowest (`_early_answers`). **At load** (`values` `None`;
    `check_task`): the plain run and every plan's blocks and conditions (`_loaded_answers`).
    **At the values set** (`laid_out`): `values` over the task's starts and draws, every
    structure. A warning in every kind; one for each state, named by its structure in a task of
    several (`in_structures`), its subject the state, so a change that keeps it true is no new
    warning (`taskd.Session._laid_out`). Between trials, never in a frame."""
    period = FRAME_PERIOD if frame_period is None else frame_period
    if not (_finite(period) and period > 0):
        return []
    if values is None:
        return _loaded_answers(task, period)
    sources = _answer_sources(task, values)
    each: list[tuple[str, Finding]] = []
    for name, structure in task.structures.items():
        if not isinstance(structure, Trial):
            continue
        for state, detail in _early_answers(structure, sources, period):
            each.append((name, Finding(ANSWER_INSIDE_WARMUP, detail, blocking=False,
                                       accepted_in=SESSION_KINDS,
                                       subjects=(f"state {state!r}",))))
    return in_structures(each) if len(task.structures) > 1 else [f for _, f in each]


def _head_faults(task: Task, deployment: "Deployment | None") -> list[Finding]:
    """A task that needs a fixed head, in any session not declared head-fixed (`RIG_FIXED`; engine
    spec §20.1; STE-25), is **a warning, not a refusal** (the PI, 2026-10-11: "in general, I think
    you have been too gung ho on refusals ... the experimenter needs free control most of the
    time"): the run goes ahead, the warning saying why that may be a bad idea, accepted in every
    session kind. Given in every deployment but `RIG_FIXED` (the engine C1 plan's call 16), a
    cage-side session as much as a chaired one; it reads the deployment, not the head's state
    (XC-347). A load-time finding, so it reaches the pre-flight's warnings item and `wlx run`'s
    `--accept-warnings` as every task warning does, and `preflight.gate` and `Service._start` stay
    as they are."""
    if task.needs_fixed_head and deployment is not None and deployment is not Deployment.RIG_FIXED:
        return [Finding("head-not-fixed", (
            f"the task needs a fixed head, and this session's deployment, {deployment.value}, does "
            f"not declare one fixed: the task tracks gaze and the rig has no head tracking, so "
            f"with the head free its gaze decisions (holding fixation, where a saccade lands) may "
            f"be wrong (engine spec §20.1)"), blocking=False, accepted_in=SESSION_KINDS)]
    return []


def _unreachable_states(trial: Trial) -> list[Finding]:
    """S1 §9 check 2: every state is reachable from the start state. One that is not can never
    take effect: **a review note, never a refusal** (XC-352's A7; the PI, 2026-10-11)."""
    by_name = {state.name: state for state in trial.states}
    seen: set[str] = set()
    frontier = [trial.start]
    while frontier:
        name = frontier.pop()
        if name in seen or name not in by_name:
            continue
        seen.add(name)
        frontier.extend(
            edge.to for edge in by_name[name].go if isinstance(edge.to, str)
        )
    return [
        Finding("unreachable-state", (
            f"no transition reaches {name!r}: it can never take effect, which is probably a "
            f"mistake"), blocking=False)
        for name in (s.name for s in trial.states)
        if name not in seen
    ]


def _unbounded_waits(trial: Trial) -> list[Finding]:
    """S1 §9 check 4: every wait has a time bound, or says it has none.

    The S1 bake-off produced exactly this defect while writing the permissive
    form of a fixation task -- a hold loop with no timeout, invisible on reading.
    A state whose transitions are all event-guarded can wait forever if the event
    never arrives, which for a fixation hold means an animal that has looked away.

    **An `After` with a `since` does not count.** Its clock is started by an event --
    a photodiode confirmation -- so if the flip is dropped or the patch occluded it
    never arms, and a state relying on it alone waits forever while looking bounded
    on the page. That is the same defect this check exists to catch, wearing the
    type that normally satisfies it.
    """
    return [
        Finding(
            "unbounded-wait",
            f"state {state.name!r} has no unconditional `After` transition and does "
            f"not declare `unbounded=True`"
            + (
                " -- an `After` with a `since` is started by an event, so it is not "
                "a bound"
                if any(
                    isinstance(edge.guard, After) and edge.guard.since is not None
                    for edge in state.go
                )
                else ""
            ),
        )
        for state in trial.states
        if not state.unbounded
        and not any(
            isinstance(edge.guard, After) and edge.guard.since is None
            for edge in state.go
        )
    ]


def _touch_membership(trial: Trial) -> list[Finding]:
    """**`Touching` is the trial loop's question, never a task's** (`task.Touching`): refused at
    load, `touch-membership`, as a guard or what a timer runs from. A state waiting on it would
    fire on a finger resting from before, the held-finger defect the PI's rule of 2026-12-07
    closes (`Touched` counts a new touch; `HoldTouch` a held one)."""
    findings: list[Finding] = []
    for state in trial.states:
        for edge in state.go:
            for guard in (edge.guard, getattr(edge.guard, "since", None)):
                if isinstance(guard, Touching):
                    findings.append(Finding("touch-membership", (
                        f"state {state.name!r} waits on Touching({guard.window!r}), the trial "
                        f"loop's own question of whether a finger is down, whenever it came "
                        f"down; a task writes Touched for a new touch, HoldTouch for a held one "
                        f"and Untouched for a lift")))
    return findings


def _by_hand_without_a_dot(trial: Trial) -> list[Finding]:
    """**A hold accepted by key is a hold on something shown** (`task.ByHand`; the eye-calibration
    block's design §3): refused at load, `by-hand-without-a-dot`, where a state waits on `ByHand` and
    no stimulus is on the display on every path into it, its own entry actions included
    (`_visible_on_entry`, a must analysis). A key that paid with nothing up would reward the animal
    for nothing it was shown, and a calibration would take a reading at no place."""
    findings: list[Finding] = []
    waiting = [state for state in trial.states
               if any(isinstance(edge.guard, ByHand) for edge in state.go)]
    if not waiting:
        return findings
    entry = _visible_on_entry(trial)
    for state in waiting:
        shown = set(entry[state.name])
        for action in state.enter:
            if isinstance(action, Show):
                shown.add(action.stimulus.name)
            elif isinstance(action, Hide):
                shown.discard(action.stimulus)
        if not shown:
            findings.append(Finding("by-hand-without-a-dot", (
                f"state {state.name!r} waits on ByHand, a hold a person accepts by key, and shows "
                f"no stimulus on every path into it: the key would pay with nothing on the "
                f"screen; show the dot before, or in, the state that waits on it")))
    return findings


def _wait_kind_faults(trial: Trial) -> list[Finding]:
    """**A wait's seconds that no trial can time are refused at load**, `bad-wait` (XC-273's fix
    round 1, the review's I2): an `After`'s or a `Hold`'s seconds are a number or a setting. A
    word or `None` made `check()` raise until `_span` read a literal that is no number as bounding
    nothing (XC-273), and then loaded clean, for the first trial to raise on (`run.run_trial`
    compares the elapsed time with it); one written as text or a `bool` loaded clean before that
    too; and a NaN compares false with every time, so the wait never ends. **An infinity, or an
    integer past a float's range, is a wait that never ends**, read as one of any length
    (`_waits`), and is not refused here. A setting's choices are not read here."""
    findings: list[Finding] = []
    for state in trial.states:
        for edge in state.go:
            guard = edge.guard
            if not isinstance(guard, (After, Hold, HoldTouch)) or isinstance(guard.seconds, P):
                continue
            seconds = guard.seconds
            what = (f"state {state.name!r} holds {guard.window!r} for"
                    if isinstance(guard, (Hold, HoldTouch))
                    else f"state {state.name!r} times out after")
            if not _is_number(seconds):
                findings.append(Finding("bad-wait", (
                    f"{what} {_said(seconds)}, which is not a number of seconds, and a trial "
                    f"would stop where it is first timed; write a number of seconds, or a "
                    f"setting")))
            elif seconds != seconds:  # a NaN; `math.isnan(10**400)` raises
                findings.append(Finding("bad-wait", (
                    f"{what} nan, which no trial can time: a NaN compares false with every time, "
                    f"so the wait never ends; write a number of seconds")))
    return findings


def _states_with_no_outcome_path(trial: Trial) -> list[Finding]:
    """S1 §9 check 3: from every state, some path reaches a terminal outcome.

    Reachability run backwards. A state that cannot reach an outcome is a trap:
    the trial never scores, never ends, and never says why -- it simply stops
    producing trials while the console still shows a session running.
    """
    by_name = {state.name: state for state in trial.states}
    escapes: set[str] = set()
    changed = True
    while changed:
        changed = False
        for state in trial.states:
            if state.name in escapes:
                continue
            if any(
                isinstance(edge.to, Outcome) or edge.to in escapes
                for edge in state.go
            ):
                escapes.add(state.name)
                changed = True
    return [
        Finding(
            "no-outcome-path",
            f"state {name!r} cannot reach any terminal outcome",
        )
        for name in by_name
        if name not in escapes
    ]


def _shadowed_transitions(trial: Trial) -> list[Finding]:
    """S1 §9 check 10, in the form it takes once order is defined.

    The check was written as "no two transitions can fire on the same frame
    without a declared priority." Transitions now fire in **declared order**
    (M0 §4), which resolves the ambiguity that phrasing was worried about --
    so what is left to detect is the decidable half: a guard repeated on one
    state means every later copy is unreachable.

    That is dead code rather than a race, and it is a shape a generated task
    produces readily, since repeating a guard with a different destination looks
    entirely reasonable in isolation. **A review note, never a refusal** (XC-352's A7;
    the PI, 2026-10-11).
    """
    findings: list[Finding] = []
    for state in trial.states:
        seen: set[object] = set()
        for edge in state.go:
            if edge.guard in seen:
                findings.append(
                    Finding(
                        "shadowed-transition",
                        f"state {state.name!r} repeats guard {edge.guard!r}; "
                        f"the later transition can never fire, which is probably a mistake",
                        blocking=False,
                    )
                )
            seen.add(edge.guard)
    return findings


def _unallocated_codes(trial: Trial, allocation: Allocation) -> list[Finding]:
    """S1 §9 check 1: every event code a task names exists in the allocation.

    The cheapest guardrail in the design against a model-authored task (P15), and
    the one that fails loudest. A model asked for a stimulus-onset code will emit a
    plausible number; nothing about 4097 looks wrong on the page, and the recording
    it produces carries timing with no meaning. The allocation is the only thing
    that knows.

    Refused at **load** rather than at run: the point is to catch it before an
    animal is in the chair, not when the first trial strobes.
    """
    return [
        Finding(
            "unallocated-code",
            f"state {name!r} emits code {action.code}, which is not in the "
            f"allocation; codes are allocated in wl-exptasks, never invented in a task",
        )
        for name, action in actions_of(trial)
        if isinstance(action, Mark) and action.code not in allocation
    ]


def _framework_codes(trial: Trial, allocation: Allocation) -> list[Finding]:
    """**A task's `Mark` of a code the framework strobes itself** (XC-382): one the allocation
    gives an event of `codes.FRAMEWORK_EVENTS` -- a pause, a resume, an operator's mark, a manual
    reward, a setting applied, the head fixed or released, a run's start or end, a session
    resumed, a kiosk's touch a guard decided on. `_unallocated_codes` accepts it, as it is in the
    allocation, but the recording reads it as the framework's own event, which no controls or
    change row explains, and wl-preproc times each of those rows by the strobes of the code the
    row carries (its `event_code`), the n-th row by the n-th strobe, so a count one too many
    leaves every row carrying it untimed: a pause's, a resume's, a mark's, a manual reward's, a
    change's or the release's. **No row carries a run's start or end, the head's fixing, a resume
    of the session or a touch today**, so the sentence says "any row" (the review's m2), true of
    each. **A warning in every kind, never a refusal** (the PI's warnings over refusals,
    2026-10-11), once for each place the task strobes it."""
    framework = {code: name for code, name in allocation.task_events.items()
                 if name in FRAMEWORK_EVENTS}
    return [
        Finding(
            "framework-code",
            f"state {name!r} emits code {action.code}, which the allocation gives "
            f"{framework[action.code]!r}, an event the framework strobes itself: the recording "
            f"would read the task's strobe as the framework's own {framework[action.code]}, which "
            f"no controls or changes row explains, and wl-preproc times each of those rows by the "
            f"strobes of the code it carries (`event_code`), so one too many would leave any row "
            f"carrying {action.code} untimed; give the task's event a code of its own",
            blocking=False,
            accepted_in=SESSION_KINDS,
        )
        for name, action in actions_of(trial)
        if isinstance(action, Mark) and action.code in framework
    ]


#: **Every light a trial puts on the whole screen**, each held alike (declared, an absolute light,
#: readable, within the panel): its backgrounds and what it shows between trials (`Trial.between`;
#: DISP-35, the PI's "A setting per task" of 2026-11-21). The backgrounds alone are what a contrast
#: or a cone color is relative to (`_backgrounds`); the screen between trials is no stimulus's.
_SCREEN_LIGHTS = ("background", "background_left", "background_right", "between")


def _light_named(attr: str) -> str:
    """One of `_SCREEN_LIGHTS` as a finding names it, after "the trial's"."""
    return "screen between trials" if attr == "between" else attr.replace("_", " ")


def _iter_param_refs(value: object) -> list[P]:
    """Every parameter reference anywhere inside a value.

    Walks dataclass fields generically rather than knowing the guard and action
    vocabularies, so a new vocabulary member is covered by this check the day it
    is added rather than the day someone remembers to update a list here.
    """
    if isinstance(value, P):
        return [value]
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        found: list[P] = []
        for f in dataclasses.fields(value):
            found.extend(_iter_param_refs(getattr(value, f.name)))
        return found
    if isinstance(value, (list, tuple)):
        return [ref for item in value for ref in _iter_param_refs(item)]
    return []


def parameters_used(trial: Trial) -> frozenset[str]:
    """Every parameter a task references anywhere -- its states, its windows and the
    stimuli they name -- by name: what its trials resolve (`run._resolve`), and so what a
    run must have a value for (`preflight.values`, P4d-2b b3a-2). `_iter_param_refs`,
    from the task down, so a new vocabulary member is covered the day it is added."""
    return frozenset(ref.name for ref in _iter_param_refs(trial))


def _undeclared_parameters(trial: Trial) -> list[Finding]:
    """S1 §9 check 6: every parameter a task references is declared.

    An undeclared reference has no range, no widget and no place in the per-trial
    snapshot -- so it is either live-editable to any value or not editable at all,
    and nothing distinguishes the two from the task file.
    """
    declared = {param.name for param in trial.params}
    findings: list[Finding] = []
    for state in trial.states:
        for ref in _iter_param_refs(state):
            if ref.name not in declared:
                findings.append(
                    Finding(
                        "undeclared-parameter",
                        f"state {state.name!r} references parameter "
                        f"{ref.name!r}, which the task does not declare",
                    )
                )
    for attr in _SCREEN_LIGHTS:
        for ref in _iter_param_refs(getattr(trial, attr)):
            if ref.name not in declared:
                findings.append(
                    Finding(
                        "undeclared-parameter",
                        f"the trial's {_light_named(attr)} references parameter "
                        f"{ref.name!r}, which the task does not declare",
                    )
                )
    return findings


def _custom_components(trial: Trial, components: Registry) -> list[Finding]:
    """S1 §9 check 9: every `Custom` component resolves to reviewed framework code.

    Two findings rather than one, because they are different statements. A name
    that resolves to nothing **refuses the load** -- the seam is being used as a
    hole, and the behaviour would simply not exist at run time. A name that does
    resolve is **accepted and flagged**: using the seam is legitimate and still
    puts the task on the human-review list beside the welfare-critical modules.
    """
    findings: list[Finding] = []
    for name, action in actions_of(trial):
        if not isinstance(action, Custom):
            continue
        if action.name in components:
            findings.append(
                Finding(
                    "custom-component-needs-review",
                    f"state {name!r} uses custom component "
                    f"{action.name!r}; this task needs human review",
                    blocking=False,
                )
            )
        else:
            findings.append(
                Finding(
                    "unresolved-custom-component",
                    f"state {name!r} names custom component "
                    f"{action.name!r}, which resolves to no reviewed component",
                )
            )
    return findings


def _span(
    value: object, params: dict[str, Param], least: float = -math.inf
) -> tuple[float, float]:
    """The least and the greatest a value a range check reads can be over every setting the
    console allows: a window's coordinate or radius, an array's size, ring or target index, a
    stereogram's correlation, a time bound's seconds. **The one reading of a declared range
    every range check shares** (`_widest`, which read a setting with one bound as 0 to 0, is
    gone since Task 10's review, fix round 2).

    A literal is itself (one that is no number bounds nothing, failing closed; XC-273); a
    parameter is **its declared range**, because every value in it is one an experimenter can
    dial in live, or the least and greatest of its choices. Checking
    the range rather than a value proves a task cannot be broken from the console, instead of
    proving it happens not to be today.

    **A side it does not bound reaches as far as that side can go** (Task 10's review, I2):
    `least` below -- 0 for a radius, a count or seconds, which mean nothing lower, and without
    end for a position, an index or a correlation -- and without end above, so that no check
    reads a setting with one bound, or none, as the 0 it was once read as, and passes what a
    value it accepts would fail. A bound or a choice that is no finite number bounds nothing,
    failing closed, and so does an undeclared setting (`_undeclared_parameters` refuses it). A
    value widened past its one bound (`widened`) moves that bound and leaves the other side
    unbounded.
    """
    if not isinstance(value, P):
        # A literal that is no number bounds nothing, failing closed (XC-273: `float("x")` raised
        # out of `check()`), and is refused where its kind is checked; one past a float's range is
        # the infinity it is past (`_literal`; `float(10**400)` raised too).
        number = _literal(value)
        return (least, math.inf) if number is None else (number, number)
    param = params.get(value.name)
    if param is None:
        return (least, math.inf)
    if param.choices:
        offered = [float(c) for c in param.choices if _finite(c)]
        if len(offered) < len(param.choices):
            return (least, math.inf)
        return (min(offered), max(offered))
    return (float(param.low) if _finite(param.low) else least,
            float(param.high) if _finite(param.high) else math.inf)


def _finite(value: object) -> bool:
    """Whether `value` is a finite number, and not a `bool`."""
    return _is_number(value) and _real(value)


class _Unbounded(Exception):
    """A value check 8 cannot bound. Its one argument names the parameter."""


class _Unmeasurable(_Unbounded):
    """A position check 8 cannot measure, named: a choice of a whole-position setting that is no
    point, or is a point with an infinity, a NaN or an integer past a float's range in it (XC-421);
    or a literal position that is no position. The arguments are the setting's name (`None` for a
    literal) and the value; `_offscreen_stimuli` names both."""


class _Unreal(_Unbounded):
    """**A number no float holds finitely** -- an infinity, a NaN, an integer past a float's range
    -- where a check reads a number (`_floats`; XC-423), named: the setting's name (`None` for a
    literal) and the value. Every check that catches `_Unbounded` refuses or passes over it, so
    none raises on one; each that says why says this (`_unreal_said`)."""


def _floats(values, name: str | None) -> list[float]:
    """**Finite or refused** (XC-423): `values`, each a number, as floats, or `_Unreal` naming
    `name` and the first that is no finite number (`_real`). The one reading of a number every
    check that computes with one shares, but `_waits`, which reads one as a wait of any length
    (`_seconds`) and refuses nothing: `float(10**400)` raises `OverflowError`, an infinite ring
    has no extent (`geometry.circle_extent_deg` raises), and a NaN compares false with everything,
    so passes every rule it meets; none is computed with."""
    for value in values:
        if not _real(value):
            raise _Unreal(name, value)
    return [float(value) for value in values]


def _unreal_said(unreal: _Unreal) -> str:
    """What an `_Unreal` is, as a refusal says it: "'x' can be inf", or "it holds inf" for a
    literal."""
    name, value = unreal.args
    return f"{name!r} can be {_said(value)}" if name is not None else f"it holds {_said(value)}"


def _domain(value: object, params: dict[str, Param]) -> list:
    """Every value that matters for a property check 8 measures.

    A literal is itself. A parameter is **every choice it offers**, or **both ends of
    its declared range**, because every value between them is one an experimenter
    can dial in live. Anything else -- undeclared, no range, half a range -- can be
    dialled anywhere, so it is `_Unbounded` rather than the 0 it was once read as,
    which is the one place every field contains (XC-038).
    """
    if not isinstance(value, P):
        return [value]
    param = params.get(value.name)
    if param is None:
        raise _Unbounded(value.name)
    if param.choices:
        return list(param.choices)
    if param.low is not None and param.high is not None:
        return [param.low, param.high]
    raise _Unbounded(value.name)


def _numbers(value: object, params: dict[str, Param]) -> list[float]:
    """`_domain`, for a property that is a number: a choice that is not one is not
    something the field can be tested at, and one that is no finite number is `_Unreal`
    (`_floats`; XC-423)."""
    found = _domain(value, params)
    if not all(_is_number(v) for v in found):
        raise _Unbounded(value.name if isinstance(value, P) else repr(value))
    return _floats(found, value.name if isinstance(value, P) else None)


def _is_number(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _options(value: object, params: dict[str, Param]) -> list:
    """Every value a field that is not a number can hold -- a light, a contrast, an
    appearance: a literal is itself, a parameter **each of its choices**. A parameter that
    offers none (undeclared, or a range of numbers where a light belongs) has nothing to
    read, so it is `_Unbounded`, as check 8 fails closed."""
    if not isinstance(value, P):
        return [value]
    param = params.get(value.name)
    if param is None or not param.choices:
        raise _Unbounded(value.name)
    return list(param.choices)


def _reach(value: object, params: dict[str, Param]) -> list[float]:
    """Every number a field can hold, for a rule a literal is held to: a literal number is
    itself, a parameter each choice or both ends of its range (`_numbers`, `_Unbounded`
    when it offers neither), and anything else no number this rule reads. One that is no finite
    number, written or chosen, is `_Unreal` (`_floats`; XC-423)."""
    if isinstance(value, P):
        return _numbers(value, params)
    return _floats([value], None) if _is_number(value) else []


#: Why a position with an infinity, a NaN or an integer past a float's range in it is none.
_NOT_FINITE = "A position holds no infinity, NaN or number past a float's range"


_NOT_A_POSITION = "not a position: "


def _said(value: object) -> str:
    """A value as a sentence prints it, a `Polar` or a pair as every position in the review
    report is (`review.position_words`: eccentricity and direction first), an integer past a
    float's range as its magnitude, anything else as written and cut at 60 characters."""
    from wl_xcon.review import position_words

    if isinstance(value, int) and not isinstance(value, bool) and not _real(value):
        return f"{Decimal(value):.6g}"
    try:
        words = position_words(value, (value,))
    except Exception:
        words = None
    if words is not None and words.startswith(_NOT_A_POSITION):
        words = words[len(_NOT_A_POSITION):]  # the review's own prefix; inside a sentence it garbles
    said = repr(value) if words is None else words
    return said if len(said) <= 60 else said[:57] + "..."


def _position_said(value: object, choices) -> str:
    """`value` in the review report's words where it is a position (`review.position_words`, a pair
    one where `choices` declare it), its "not a position" prefix left out as `_said` leaves it; any
    other value as Python writes it, in full."""
    from wl_xcon.review import position_words

    try:
        words = position_words(value, choices)
    except Exception:
        words = None
    if words is None:
        return repr(value)
    return words[len(_NOT_A_POSITION):] if words.startswith(_NOT_A_POSITION) else words


def _real(number: object) -> bool:
    """Whether a number is one a float holds and a calculation can use: finite, and not an
    integer past a float's range (`math.isfinite(10**400)` raises `OverflowError`)."""
    try:
        return math.isfinite(float(number))
    except OverflowError:
        return False


def _parts_of(point: object) -> tuple:
    """The two numbers of a point `task.is_point` accepts."""
    return ((point.eccentricity, point.direction) if isinstance(point, Polar)
            else (point[0], point[1]))


def _points(at: object, params: dict[str, Param]) -> list[tuple[float, float]]:
    """Every centre a position can take.

    A pair is each coordinate's values, crossed. A **whole position as one
    parameter** (`at=P("pos")`) is the points it offers as choices, a `Polar` of numbers
    converted (`polar_deg`); indexing it as a pair was a `TypeError` that would have crashed
    `taskd`'s load (XC-036). A range, or choices that are not points, names no place to test.
    **A choice of `None`, of the whole or of a part, is left out**: a setting that can hold no
    value is refused in a sentence of its own (`_position_kind_faults`; XC-415), with the rig's
    field or without, so check 8 measures the choices that are values and never says it "cannot
    be bounded" for want of one. `check` already hands it the choices less `None` (`_valued`);
    this leaves it out where it is a setting's every choice, which `_valued` leaves as it is.
    """
    if isinstance(at, P):
        # Each choice a point as `task.is_point` reads one, the console's test too (XC-401's
        # second fix round, N1), so the two cannot read a setting differently.
        offered = [point for point in _domain(at, params) if point is not None]
        for point in offered:
            if not is_point(point):
                raise _Unmeasurable(at.name, point)
            if not all(_real(part) for part in _parts_of(point)):
                raise _Unmeasurable(at.name, point)
        return [polar_deg(float(point.eccentricity), float(point.direction))
                if isinstance(point, Polar) else (float(point[0]), float(point[1]))
                for point in offered]
    if not isinstance(at, Polar) and not (isinstance(at, (tuple, list)) and len(at) == 2):
        raise _Unmeasurable(None, at)
    # A part no float can hold (an infinity, a NaN, an integer past a float's range) is named
    # before anything converts it: `float(10**400)` and `polar_deg(inf, 0)` raise.
    for part in (at.eccentricity, at.direction) if isinstance(at, Polar) else at:
        for number in (_domain(part, params) if isinstance(part, P) and part.name in params
                       and params[part.name].choices else [part]):
            if (_is_number(number) and not _real(number)) or (
                    not isinstance(part, P) and not _is_number(number)):
                raise _Unmeasurable(part.name if isinstance(part, P) else None, number)
    if isinstance(at, Polar):
        # Every direction a range allows, not its ends alone: 20° out over 0° to 120° is 20° up
        # at 90°. The corners of each piece's per-axis box (`polar_box_deg`), which a field, a
        # per-axis rectangle, holds exactly when it holds the piece.
        return [(x, y)
                for es in _polar_sides(at.eccentricity, params, bounded=True)
                for ds in _polar_sides(at.direction, params, bounded=False)
                for xs, ys in (polar_box_deg(es, ds),) for x in xs for y in ys]
    return [(x, y) for x in _coordinates(at[0], params) for y in _coordinates(at[1], params)]


def _coordinates(value: object, params: dict[str, Param]) -> list[float]:
    """`_numbers`, for a coordinate of a position: a choice of `None` is left out (`_points`)."""
    if isinstance(value, P) and value.name in params and params[value.name].choices:
        offered = [c for c in params[value.name].choices if c is not None]
        if not all(_is_number(c) for c in offered):
            raise _Unbounded(value.name)
        return [float(c) for c in offered]
    return _numbers(value, params)


def _polar_sides(
    value: object, params: dict[str, Param], bounded: bool
) -> list[tuple[float, float]]:
    """The values a polar position's eccentricity or direction can take, as intervals: a literal
    or each choice a point, a range one interval. One check 8 cannot bound is `_Unbounded`, as
    every other is, but for a direction (`bounded` false), which without bounds is every one. A
    choice of `None` is left out (`_points`)."""
    if not isinstance(value, P):
        if not (_is_number(value) and _real(value)):
            raise _Unmeasurable(None, value)
        return [(float(value), float(value))]
    param = params.get(value.name)
    offered = [c for c in param.choices if c is not None] if param is not None else []
    if param is not None and param.choices and all(_finite(c) for c in offered):
        return [(float(c), float(c)) for c in offered]
    if (param is not None and not param.choices and _finite(param.low)
            and _finite(param.high)):
        return [(float(param.low), float(param.high))]
    if bounded:
        raise _Unbounded(value.name)
    return [(-180.0, 180.0)]


def _form_reach(patch: RDS, params: dict[str, Param]) -> tuple[float, float]:
    """The least and greatest depth a stereogram's form reaches, over **every
    combination** of its parameters' values: evaluating each at its upper bound alone
    measured an amplitude over [-8, 0.1] as 0.1."""
    names = sorted({ref.name for ref in _iter_param_refs((patch.form, patch.aperture))})
    lows, highs = [], []
    for values in itertools.product(*(_numbers(P(name), params) for name in names)):
        low, high = patch.disparity_range(dict(zip(names, values)))
        lows.append(low)
        highs.append(high)
    return (min(lows), max(highs))


def _reachable(
    stimulus: Stimulus, params: dict[str, Param], vergence: float = 0.0
) -> list[tuple[float, float]]:
    """Every point one eye's image of a stimulus can reach, in that eye's own degrees:
    after disparity and, through the stereoscope, the vergence offset.

    The left eye's image sits at `x − d/2 + v` and the right eye's at `x + d/2 − v`,
    `v = atan(E/D)` (engine spec §5.4; optics drawing §6), so straight ahead at 11° the
    left eye's image is at 12.45°, behind a ±12° mask. Per-eye positions are already
    each eye's own direction. Only the eyes that see the stimulus are measured.

    Raises `_Unbounded` when a property it depends on cannot be bounded.
    """
    if stimulus.at_left is not None and stimulus.at_right is not None:
        bases = {-1.0: _points(stimulus.at_left, params), 1.0: _points(stimulus.at_right, params)}
        shift = 0.0
    else:
        points = _points(stimulus.at, params)
        bases = {-1.0: points, 1.0: points}
        shift = vergence
    signs = {"left": (-1.0,), "right": (1.0,)}.get(stimulus.eye, (-1.0, 1.0))
    halves = _numbers(stimulus.disparity, params)
    reached: list[tuple[float, float]] = []
    for looks in _domain(stimulus.looks, params):
        half = halves
        if isinstance(looks, RDS) and looks.form is not None:
            # A disparity *field* has no single value to displace by, so the
            # extremes of the form are added to the stimulus's own disparity: a
            # patch centred safely can still push one eye's image off the panel at
            # the extreme of its corrugation, and only that eye's.
            low, high = _form_reach(looks, params)
            half = [value + reach for value in halves for reach in (low, high)]
        for sign in signs:
            centres = bases[sign]
            if isinstance(looks, Array):
                # An array's objects sit on a true circle about the stimulus position
                # (`Array.positions`), so the thing that can leave the field is an *object*,
                # never the center: the corners of the circle's box in per-axis degrees, which
                # off the axes reaches further than its radius (`geometry.circle_extent_deg`).
                # The extreme is the widest legal radius: with n a parameter too, every
                # smaller set is a subset of those positions.
                widest = max(_numbers(looks.radius, params))
                centres = [
                    (x + sx * across, y + sy * up)
                    for x, y in centres
                    for across, up in (circle_extent_deg(x, y, widest),)
                    for sx in (1.0, -1.0, 0.0)
                    for sy in (1.0, -1.0, 0.0)
                ]
            reached.extend(
                (x + sign * (d / 2 - shift), y) for x, y in centres for d in (min(half), max(half))
            )
    return reached


#: The properties an `Update` can change that the display checks measure.
_UPDATED = ("at", "looks", "disparity", "at_left", "at_right", "eye", "combine")


def _as_updated(trial: Trial) -> dict[int, list[Stimulus]]:
    """What each `Update` can leave on the display, keyed by the action's `id`.

    An update sets what it names and leaves every other property as an earlier
    `Show` or `Update` of that stimulus left it. Which earlier one is a question
    about paths through the task, so each unset property takes **any** value a
    `Show` or another `Update` of that name gives it. That can only add
    combinations, never lose one, so what passes here passes on every path.
    """
    shows: dict[str, list[Stimulus]] = {}
    updates: dict[str, list[Update]] = {}
    for _, action in actions_of(trial):
        if isinstance(action, Show):
            shows.setdefault(action.stimulus.name, []).append(action.stimulus)
        elif isinstance(action, Update):
            updates.setdefault(action.stimulus, []).append(action)
    result: dict[int, list[Stimulus]] = {}
    for name, these in updates.items():
        shown = shows.get(name, [])
        if not shown:
            continue  # nothing to update: `_display_faults` reports that
        for update in these:
            sets = update.changes()
            options = {}
            for prop in _UPDATED:
                values = (
                    [sets[prop]]
                    if prop in sets
                    else [getattr(s, prop) for s in shown]
                    + [other.changes()[prop] for other in these if prop in other.changes()]
                )
                unique: list = []
                for value in values:  # by equality: values need not be hashable
                    if not any(value == seen for seen in unique):
                        unique.append(value)
                options[prop] = unique
            # The first `Show` supplies only the stimulus's name; every property
            # that matters here comes from `options`.
            result[id(update)] = [
                dataclasses.replace(shown[0], **dict(zip(_UPDATED, combo)))
                for combo in itertools.product(*(options[prop] for prop in _UPDATED))
            ]
    return result


def _offscreen_stimuli(trial: Trial, geometry: Geometry | None,
                       unstarted: frozenset[str] = frozenset()) -> list[Finding]:
    """S1 §9 check 8: every stimulus can actually be shown.

    Checked **per eye, after disparity**, not at the cyclopean position. Disparity is
    applied as equal and opposite horizontal offsets, so a stimulus comfortably inside
    the field can still put one eye's image outside it -- and only that eye's. On a
    split-screen stereoscope that is a stimulus the animal fuses on one side and loses
    on the other, a far stranger failure than simply not seeing it.

    **And after the vergence offset** through the stereoscope (engine build A1): the
    drawer moves each eye's image by `atan(E/D)`, so the check measures where the
    image is drawn.

    **Against the setup's own field** (direct-view spec §2, §4): the whole panel less
    the light sensors' housings in direct view, the mask through the stereoscope. A
    stimulus under a housing is refused exactly as one off the panel is.

    **It fails closed** (XC-036 to XC-038). Every value a parameter offers is
    measured, an `Update` is measured like the `Show` it changes, and a property that
    cannot be bounded is refused rather than read as 0: a check that passes what it
    could not measure reports safety it does not provide.

    Skipped when no geometry is supplied: a task is not wrong for being checked
    without a rig, it is unchecked, and the caller knows which it wanted. **`taskd` and
    `wlx check` supply one** (`wlx run --rig --view` and `wlx check --rig`, which take
    the field from the rig file); `check()` without a geometry is only for the tests, and for
    `wlx check` on a task whose `view` it does not recognize, which `unknown-view` refuses
    (`wlx review` checks nothing).
    """
    if geometry is None:
        return []
    params = {p.name: p for p in trial.params}
    updated = _as_updated(trial)
    vergence = geometry.vergence_half_deg
    field = (
        f"the \u00b1{geometry.half_field_h_deg:.1f}\u00b0 \u00d7 "
        f"\u00b1{geometry.half_field_v_deg:.1f}\u00b0 {geometry.view} field"
        + (", less the light sensors' housings" if geometry.housings else "")
        + (f", each eye's image after the {vergence:.2f}\u00b0 vergence offset" if vergence else "")
    )
    findings: list[Finding] = []
    for name, action in actions_of(trial):
        if isinstance(action, Show):
            stimuli = [action.stimulus]
            what = f"shows a stimulus at ({_described(action.stimulus.at)})"
        elif isinstance(action, Update) and id(action) in updated:
            stimuli = updated[id(action)]
            what = f"updates stimulus {action.stimulus!r}"
        else:
            continue
        try:
            bad = [
                point
                for stimulus in stimuli
                for point in _reachable(stimulus, params, vergence)
                if not geometry.can_show(*point)
            ]
        except _Unmeasurable as unmeasurable:
            setting, choice = unmeasurable.args
            findings.append(
                Finding(
                    "stimulus-off-screen",
                    f"state {name!r} {what} whose extent cannot be bounded: "
                    + (f"{setting!r} can be" if setting else "its position holds")
                    + f" {_said(choice)}, which no position can be, so it cannot be proved "
                    f"inside {field}",
                )
            )
            continue
        except _Unreal as unreal:
            # A disparity, a ring radius or a coordinate's bound no float holds (XC-423).
            findings.append(
                Finding(
                    "stimulus-off-screen",
                    f"state {name!r} {what} whose extent cannot be bounded: "
                    f"{_unreal_said(unreal)}, which is not a finite number, so it cannot be "
                    f"proved inside {field}",
                )
            )
            continue
        except _Unbounded as unbounded:
            if unbounded.args[0] in unstarted:
                # An open side with no start: left to the run's start (the console settings
                # design's §4), which judges it at the run's values (`preflight.laid_out`).
                continue
            findings.append(
                Finding(
                    "stimulus-off-screen",
                    f"state {name!r} {what} whose extent cannot be bounded: "
                    f"{unbounded.args[0]!r} has neither a two-sided range nor choices "
                    f"check 8 can measure, so it cannot be proved inside {field}",
                )
            )
            continue
        if not bad:
            continue
        disparities = sorted({str(s.disparity) for s in stimuli if s.disparity})
        findings.append(
            Finding(
                "stimulus-off-screen",
                f"state {name!r} {what} which can reach "
                f"{bad[0][0]:.1f}, {bad[0][1]:.1f} -- outside {field}"
                + (f", with disparity {', '.join(disparities)}" if disparities else ""),
            )
        )
    return findings


def _described(at: object) -> str:
    """Where a `Show` places its stimulus, as check 8's sentence names it: a setting by its name,
    a `Polar` as its eccentricity and direction, **the direction from 0° to 360° and none at the
    center** (`shown_direction`; the PI, 2026-10-30), a pair as its two coordinates."""
    def part(v: object) -> str:
        if isinstance(v, P):
            return v.name
        return f"{v:g}" if _is_number(v) and _real(v) else _said(v)

    if isinstance(at, P):
        return at.name
    if isinstance(at, Polar):
        e, d = at.eccentricity, at.direction
        if _is_number(e) and e == 0 and (isinstance(d, P) or _is_number(d) and _real(d)):
            return "eccentricity 0"  # never -0 (review 1's M2)
        if _is_number(d) and _real(d):  # as printed, so what prints as 360 is 0
            d = shown_direction(float(f"{shown_direction(d):g}"))
        return "eccentricity " + ", direction ".join(part(v) for v in (e, d))
    if isinstance(at, (tuple, list)):
        return ", ".join(part(v) for v in at)
    return _said(at)


def _unallocated_outcomes(trial: Trial, allocation: Allocation) -> list[Finding]:
    """S1 §9 check 5: every terminal outcome maps to an allocated marker.

    An outcome with no marker is a trial that ends without saying how: the
    recording carries the timing of a decision whose result exists only in our
    files, and the pairing between the two is exactly what the hardware-truth rule
    exists to avoid depending on.
    """
    seen: list[object] = []
    for state in trial.states:
        for edge in state.go:
            if isinstance(edge.to, Outcome) and edge.to not in seen:
                seen.append(edge.to)
    return [
        Finding(
            "unallocated-outcome",
            f"outcome {outcome.name} maps to no allocated marker",
        )
        for outcome in seen
        if outcome not in allocation.outcomes
    ]


def _window_refs(value: object) -> list[str]:
    """Window names referenced anywhere. Walks generically, like `_iter_param_refs`,
    so a new guard naming a window is covered the day it is added."""
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        found: list[str] = []
        for f in dataclasses.fields(value):
            attribute = getattr(value, f.name)
            if f.name == "window" and isinstance(attribute, str):
                found.append(attribute)
            else:
                found.extend(_window_refs(attribute))
        return found
    if isinstance(value, (list, tuple)):
        return [name for item in value for name in _window_refs(item)]
    return []


def _undeclared_windows(trial: Trial) -> list[Finding]:
    """S1a §1: every window a task names is declared.

    A task referring to a gaze window nothing declares has no fixation criterion --
    no position, no radius, nothing an experimenter can tune. It is the same defect
    as an undeclared parameter and would read just as reasonably in a generated file.
    """
    declared = _declared_window_names(trial)
    findings: list[Finding] = []
    for state in trial.states:
        for name in _window_refs(state):
            if name not in declared:
                findings.append(
                    Finding(
                        "undeclared-window",
                        f"state {state.name!r} references window {name!r}, "
                        f"which the task does not declare",
                    )
                )
    return findings


# --- What is on the display ------------------------------------------------
#
# Every check above this line inspects the transition graph. None of them models
# the screen, so the class of defect they cannot see is "correct graph, wrong
# experiment" -- and the first reference task carried one: it showed a fixation
# point in one state and asked for a hold on it in the next, which under the
# original state-scoped `Show` removed the point at the exact frame the animal was
# asked to hold it. Ten checks passed. Found by review 2026-08-31.


def _uncoupled_windows(trial: Trial) -> list[Finding]:
    """Every window says what it scores, or says `REMEMBERED`.

    Unset cannot be allowed to mean "nothing there": that would make the
    nothing-to-look-at check opt-in, and the tasks most likely to skip it are the
    ones written fastest. A memory-guided saccade is a real paradigm and its blank
    location is the point -- so it is spelled out rather than defaulted into.
    """
    return [
        Finding(
            "uncoupled-window",
            f"window {window.name!r} does not say which stimulus it scores; give it "
            f"on='<stimulus>', or on=REMEMBERED if nothing is displayed there",
        )
        for window in trial.windows
        # An `ObjectWindows` family always couples to its array, by construction.
        if not isinstance(window, ObjectWindows) and window.on is None
    ]


def _visible_on_entry(trial: Trial) -> dict[str, frozenset[str]]:
    """For each state, the stimuli on the display on *every* path into it.

    A **must** analysis, not a may: visible on some route in is not visible. A task
    whose one branch shows the target and whose other does not works for a hundred
    trials and then scores a hold against a blank screen on the branch nobody ran.

    Iterated to a fixpoint over the graph rather than walked once, because states
    reachable by several routes -- and cycles, which the vocabulary permits -- have
    no single predecessor to inherit from.
    """
    every = frozenset(
        action.stimulus.name for _, action in actions_of(trial) if isinstance(action, Show)
    )
    by_name = {state.name: state for state in trial.states}
    entry: dict[str, frozenset[str]] = {
        name: (frozenset() if name == trial.start else every) for name in by_name
    }

    def after(visible: frozenset[str], actions: list) -> frozenset[str]:
        for action in actions:
            if isinstance(action, Show):
                visible = visible | {action.stimulus.name}
            elif isinstance(action, Hide):
                visible = visible - {action.stimulus}
        return visible

    for _ in range(len(by_name) + 1):
        arriving: dict[str, list[frozenset[str]]] = {name: [] for name in by_name}
        for state in trial.states:
            leaving = after(entry[state.name], state.enter)
            for edge in state.go:
                if isinstance(edge.to, Outcome):
                    continue
                arriving[edge.to].append(after(leaving, edge.do))
        settled = {
            name: (
                frozenset()
                if name == trial.start
                else frozenset.intersection(*inbound) if inbound else frozenset()
            )
            for name, inbound in arriving.items()
        }
        if settled == entry:
            break
        entry = settled
    return entry


def _windows_left_behind(trial: Trial) -> list[Finding]:
    """**An array's object window asked about after an `Update` or a `Show` that can draw the
    array as no array, warned** (the XC-402 review, I2, and its round-1 re-review; the
    controller's ruling of 2026-10-27, pending the PI). No objects are drawn then, so their
    windows stay where the objects were last drawn (`task.placements`), and gaze there is scored
    as on them: right for a memory-guided design that blanks the array on purpose, wrong if it was
    not meant. A `Hide` of the array is refused
    instead (`nothing-to-look-at`). A **may** analysis, unlike `_visible_on_entry`'s must: one
    path into a state on which the array is drawn as no array is enough to say so. An appearance a
    setting holds counts as no array when any of its choices is not one, or it has none. A warning
    in every kind (the PI, 2026-10-11: warnings over refusals)."""
    families = {w.of for w in trial.windows if isinstance(w, ObjectWindows)}
    if not families:
        return []
    params = {p.name: p for p in trial.params}

    def no_array(looks: object, inside: frozenset[str] = frozenset()) -> bool:
        if isinstance(looks, P):
            param = params.get(looks.name)
            if param is None or not param.choices:
                return True
            return any(no_array(choice, inside | {looks.name}) for choice in param.choices
                       if not (isinstance(choice, P) and choice.name in inside))
        return not isinstance(looks, Array)

    def after(blanked: frozenset[str], actions: list) -> frozenset[str]:
        # A `Show` as an `Update`: one that draws the array as no array leaves its windows behind
        # too, shown again after a `Hide` (the round-1 re-review).
        for action in actions:
            if isinstance(action, Show) and action.stimulus.name in families:
                name, looks = action.stimulus.name, action.stimulus.looks
            elif (isinstance(action, Update) and action.stimulus in families
                  and "looks" in action.changes()):
                name, looks = action.stimulus, action.looks
            else:
                continue
            blanked = blanked | {name} if no_array(looks) else blanked - {name}
        return blanked

    entry = _may_reach(trial, after)
    findings: list[Finding] = []
    for state in trial.states:
        blanked = after(entry[state.name], state.enter)
        for edge in state.go:
            window = getattr(edge.guard, "window", None)
            if window is None or not isinstance(
                edge.guard, (Entered, Exited, Hold, SaccadeTo, Touched, HoldTouch, Untouched)
            ):
                continue
            for of in sorted(blanked):
                if not _object_window_of(window, of):
                    continue
                finding = Finding(
                    "windows-left-behind",
                    f"state {state.name!r} scores {window!r}, an object window of array {of!r}, "
                    f"after a Show or an Update that can draw {of!r} as no array; its object "
                    f"windows stay where its objects were last drawn, and gaze there is scored "
                    f"as on them: right for a memory-guided design that blanks the array on "
                    f"purpose, wrong if it was not meant (a Hide of the array is refused instead)",
                    blocking=False,
                    accepted_in=SESSION_KINDS,
                )
                if finding not in findings:
                    findings.append(finding)
    return findings


def _may_reach(trial: Trial, after) -> dict[str, frozenset]:
    """**What may hold on entering each state, along any path into it**: `after(facts, actions)`
    applied to each state's entry actions and to each edge's, from nothing at the start, joined
    over every edge into a state, to a fixpoint (`_windows_left_behind`, `_cyclopean_windows`). A
    may analysis, unlike `_visible_on_entry`'s must: one path is enough. Each `after` adds and
    removes facts by the actions alone, so the fixpoint is reached within a pass per state."""
    entry: dict[str, frozenset] = {state.name: frozenset() for state in trial.states}
    for _ in range(len(entry) + 1):
        arriving: dict[str, frozenset] = {name: frozenset() for name in entry}
        for state in trial.states:
            leaving = after(entry[state.name], state.enter)
            for edge in state.go:
                if not isinstance(edge.to, Outcome) and edge.to in arriving:
                    arriving[edge.to] = arriving[edge.to] | after(leaving, edge.do)
        if arriving == entry:
            break
        entry = arriving
    return entry


def _object_window_of(window: str, of: str) -> bool:
    """Whether `window` names an object window of array `of`: one of its objects, as
    `ObjectWindows.expand` names them, or its `<of>.target` or `<of>.distractor`."""
    return window in (f"{of}.target", f"{of}.distractor") or _object_index(window, of) is not None


def _cyclopean_windows(trial: Trial) -> list[Finding]:
    """**An array's object window scored where the array can be drawn with a position per eye or
    a disparity, warned** (XC-412). Its object windows stay on a ring about its cyclopean
    position, `at`, whatever it is drawn with (EYE-29's choice 5). With a position per eye the
    screen draws nothing there: each eye's objects are on a ring about that eye's own position
    (`screen._eyes`). With a disparity each eye's image is half of it to one side, so the two
    eyes' mean is on an object when the animal fixates it in depth, and one eye alone is half
    the disparity off it. A stimulus is read as `_per_eye_content` and `_stereo_content` read it:
    a position per eye given, a disparity not provably zero (`_disparity_is_zero`); an `Update`
    giving either adds it and one clearing it, or a `Show`, takes it away. A may analysis, as
    `_windows_left_behind`'s (`_may_reach`). A warning in every kind (the PI, 2026-10-11:
    warnings over refusals)."""
    families = {w.of for w in trial.windows if isinstance(w, ObjectWindows)}
    if not families:
        return []

    def after(drawn: frozenset, actions: list) -> frozenset:
        for action in actions:
            if isinstance(action, Show) and action.stimulus.name in families:
                shown = action.stimulus
                drawn = drawn - {(shown.name, "per-eye"), (shown.name, "disparity")}
                if shown.at_left is not None or shown.at_right is not None:
                    drawn = drawn | {(shown.name, "per-eye")}
                if not _disparity_is_zero(shown.disparity, trial):
                    drawn = drawn | {(shown.name, "disparity")}
            elif isinstance(action, Update) and action.stimulus in families:
                changes = action.changes()
                eyes = [changes[eye] for eye in ("at_left", "at_right") if eye in changes]
                if eyes:
                    fact = (action.stimulus, "per-eye")
                    drawn = (drawn | {fact} if any(at is not None for at in eyes)
                             else drawn - {fact})
                if "disparity" in changes:
                    fact = (action.stimulus, "disparity")
                    drawn = (drawn - {fact} if _disparity_is_zero(changes["disparity"], trial)
                             else drawn | {fact})
        return drawn

    why = {
        "per-eye": ("a position per eye", "where with a position per eye the screen draws "
                    "nothing: each eye's objects are on a ring about that eye's own position, and "
                    "gaze on them is inside a window only as far as that position is near `at`"),
        "disparity": ("a disparity", "midway between each object's two images, one for each "
                      "eye, half the disparity either side: the two eyes' mean is on an object "
                      "when the animal fixates it in depth, but one eye alone, as a window scoring "
                      "one eye judges it, is half the disparity off it"),
    }
    entry = _may_reach(trial, after)
    findings: list[Finding] = []
    for state in trial.states:
        drawn = after(entry[state.name], state.enter)
        for edge in state.go:
            window = getattr(edge.guard, "window", None)
            if window is None or not isinstance(
                edge.guard, (Entered, Exited, Hold, SaccadeTo, Touched, HoldTouch, Untouched)
            ):
                continue
            for of, how in sorted(drawn):
                if not _object_window_of(window, of):
                    continue
                drawn_with, where = why[how]
                finding = Finding(
                    "cyclopean-windows",
                    f"state {state.name!r} scores {window!r}, an object window of array {of!r}, "
                    f"which can be drawn with {drawn_with}; its object windows stay on a ring "
                    f"about its cyclopean position, `at` (EYE-29), {where}",
                    blocking=False,
                    accepted_in=SESSION_KINDS,
                )
                if finding not in findings:
                    findings.append(finding)
    return findings


def _display_faults(trial: Trial) -> list[Finding]:
    """Guards and actions checked against what is actually on the screen."""
    scores = _coupling(trial)
    entry = _visible_on_entry(trial)
    findings: list[Finding] = []

    for state in trial.states:
        visible = set(entry.get(state.name, frozenset()))
        for action in state.enter:
            findings += _one_action(state.name, action, visible)

        # Guards are evaluated against the display as the state *begins*, after its
        # entry actions: a state that shows a target and holds it is legal.
        for edge in state.go:
            window = getattr(edge.guard, "window", None)
            if window is not None and isinstance(
                edge.guard, (Entered, Exited, Hold, SaccadeTo, Touched, HoldTouch, Untouched)
            ):
                on = scores.get(window)
                if isinstance(on, str) and on not in visible:
                    findings.append(
                        Finding(
                            "nothing-to-look-at",
                            f"state {state.name!r} scores {window!r} against stimulus "
                            f"{on!r}, which is not on the display there; a hold on a "
                            f"stimulus that has been taken down cannot be satisfied "
                            f"by the animal doing the task correctly",
                        )
                    )
            for action in edge.do:
                findings += _one_action(state.name, action, set(visible))
    return findings


def _one_action(state: str, action, visible: set[str]) -> list[Finding]:
    """Check one display action against the current screen, and apply it."""
    if isinstance(action, Show):
        if action.stimulus.name in visible:
            return [
                Finding(
                    "duplicate-stimulus",
                    f"state {state!r} shows {action.stimulus.name!r}, which is "
                    f"already on the display; two live stimuli under one name make "
                    f"Hide and Update ambiguous",
                )
            ]
        visible.add(action.stimulus.name)
        return []
    if isinstance(action, Hide):
        if action.stimulus not in visible:
            return [
                Finding(
                    "absent-stimulus",
                    f"state {state!r} hides {action.stimulus!r}, which is not on "
                    f"the display",
                )
            ]
        visible.discard(action.stimulus)
        return []
    if isinstance(action, Update):
        found = []
        if action.stimulus not in visible:
            found.append(
                Finding(
                    "absent-stimulus",
                    f"state {state!r} updates {action.stimulus!r}, which is not on "
                    f"the display",
                )
            )
        if not action.changes():
            found.append(
                Finding(
                    "empty-update",
                    f"state {state!r} updates {action.stimulus!r} without changing "
                    f"anything",
                )
            )
        return found
    return []


# --- Colour ----------------------------------------------------------------


def _appearances(trial: Trial):
    """Every appearance a trial can put on screen, including the ones only a
    parameter selects.

    **Parameter choices count.** Pop-out is expressed as an appearance parameter --
    a red target among green distractors is the same task as a circle among squares
    with a different value -- so an appearance reachable only through `Param.choices`
    is as real as one written into a `Show`, and checking only the latter would skip
    exactly the stimuli this vocabulary was extended to express.
    """
    from wl_xcon.task import Appearance, Show, Update

    seen = []
    for _, action in actions_of(trial):
        looks = None
        if isinstance(action, Show):
            looks = action.stimulus.looks
        elif isinstance(action, Update) and not isinstance(action.looks, P):
            looks = action.looks
        if isinstance(looks, Appearance):
            seen.append(looks)
    for param in trial.params:
        seen.extend(c for c in param.choices if isinstance(c, Appearance))
    for looks in list(seen):
        if isinstance(looks, Array):
            seen.extend(m for m in (looks.looks, looks.among) if isinstance(m, Appearance))
    return seen


def _combined(trial: Trial, params: dict[str, Param]) -> list[tuple[object, object]]:
    """Each appearance a stimulus can show, paired with how that stimulus combines with what
    is below it (engine spec §4.4), so a rule can ask what a combination needs of a light.

    A `Show` pairs its looks with its own `combine`. An `Update` of `looks` pairs them with
    the `combine` of each `Show` of that name, since an update cannot change one, or with
    `None` when nothing shows that name, which no rule exempts. An `Array`'s objects combine
    as the array does, and a parameter's choices as the stimulus whose looks it is. An
    appearance `_appearances` finds that this pairs with nothing (a parameter's choice no
    stimulus shows) has no combination to exempt it from any rule."""
    from wl_xcon.task import Appearance

    shown: dict[str, list[str]] = {}
    for _, action in actions_of(trial):
        if isinstance(action, Show):
            shown.setdefault(action.stimulus.name, []).append(action.stimulus.combine)
    pairs: list[tuple[object, object]] = []

    def walk(looks, how, inside: frozenset[str]) -> None:
        if isinstance(looks, P):
            if looks.name in inside:
                return  # refused as referring to itself (`_self_referring`)
            param = params.get(looks.name)
            for choice in (param.choices if param is not None else ()):
                walk(choice, how, inside | {looks.name})
        elif isinstance(looks, Appearance):
            pairs.append((looks, how))
            if isinstance(looks, Array):
                walk(looks.looks, how, inside)
                walk(looks.among, how, inside)

    for _, action in actions_of(trial):
        if isinstance(action, Show):
            walk(action.stimulus.looks, action.stimulus.combine, frozenset())
        elif isinstance(action, Update) and "looks" in action.changes():
            for how in shown.get(action.stimulus, [None]):
                walk(action.looks, how, frozenset())
    return pairs


def _literal(value) -> float | None:
    """A literal number, or None for a parameter, a missing value or anything else. **An integer
    past a float's range is its sign's infinity** (XC-423): `float(10**400)` raised out of
    `check()` here (a disparity's `_disparity_is_zero`); every question this answers -- zero,
    black, nonzero -- it answers as the integer would, and where it is computed with it is
    refused (`_floats`)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        return float(value)
    except OverflowError:
        return math.inf if value > 0 else -math.inf


def _colors(trial: Trial, params: dict[str, Param]):
    """Every color a trial can put on screen, with what carries it: each appearance's,
    each block's (a flat fill, a grating's mean, an outline), and the backgrounds. A color,
    or a `Look`'s fill or outline, that is a parameter is each of its choices; a color
    offering none to read is refused by `_light_faults`, and a value that is not a color by
    `_block_faults`, so neither is one here. An appearance a parameter offers is named as
    that parameter's choice (every one it is, when the same object is offered twice), so the
    choices' findings say which is which."""
    from wl_xcon import look

    offered: dict[int, list[str]] = {}
    for param in trial.params:
        for at, choice in enumerate(param.choices, 1):
            offered.setdefault(id(choice), []).append(f"choice {at} of parameter {param.name!r}")

    def each(what, color):
        try:
            choices = _options(color, params)
        except _Unbounded:
            return
        for choice in choices:
            if isinstance(choice, Color):
                yield (what if choice is color
                       else f"{what} (a choice of parameter {color.name!r})"), choice

    for looks in _appearances(trial):
        what = kind_words(looks)
        chosen = f" ({', '.join(offered[id(looks)])})" if id(looks) in offered else ""
        if isinstance(looks, look.Look):
            for written in (looks.fill, looks.outline):
                # A fill or an outline that is a parameter is each fill or outline its choices
                # offer, through any parameter among them (`_parts`; the A2 final review's I3).
                parts, by = [written], ""
                if isinstance(written, P):
                    parts = [part for part in _parts(written, params)
                             if isinstance(part, (look.Fill, look.Outline))]
                    by = f" (a choice of parameter {written.name!r})"
                for part in parts:
                    for attr in ("color", "mean"):
                        yield from each(f"{what}'s {type(part).__name__}{by}{chosen}",
                                        getattr(part, attr, None))
        else:
            yield from each(f"{what}{chosen}", getattr(looks, "color", None))
    for attr in _SCREEN_LIGHTS:
        yield from each(f"the trial's {_light_named(attr)}", getattr(trial, attr))


def _color_faults(trial: Trial, panel: Calibration | None) -> list[Finding]:
    """Colour checked against a display somebody measured.

    RGB is a set of instructions to one panel, so a colour that is not checked
    against a measurement is a colour nobody knows. The specific failure this
    prevents: a monitor asked for a colour outside its gamut clips silently, and a
    clipped colour has neither the requested chromaticity nor the requested
    luminance -- so an isoluminant pair stops being isoluminant and a chromatic
    experiment's control condition quietly becomes a luminance manipulation.
    """
    params = {p.name: p for p in trial.params}
    backgrounds = _background_lights(trial, params)
    findings: list[Finding] = []
    # Each color that claims isoluminance on the default, for the task's one warning, and where
    # that warning goes among the findings (the warnings-over-refusals review's M8).
    isoluminant: list[str] = []
    at = 0
    for what, color in _colors(trial, params):
        # With no calibration at all -- a direct `check()` call; no session runs without one
        # since XC-352's E1 (2026-10-11), the default standing in for a record that will not
        # load -- an absolute luminance is not checked here; on the default it is the session's
        # one warning (`warnlist.of_calibration`, accepted at the open). Any other color with no
        # calibration is unmeasured once, as written; with one,
        # it is checked as each light it can be.
        if panel is None and isinstance(color, Gray):
            continue
        if what.startswith("the trial's ") and isinstance(color, CONE_COLORS):
            continue  # a background is an absolute light, and `_block_faults` refuses one that is not
        if (panel is not None and panel.standard
                and _claims_isoluminance(color, params, panel, backgrounds)):
            # Spec §7.3 asked a measured calibration for isoluminance; since COL-03's revision
            # (the PI, 2026-10-11, XC-352's A19: "a warning everywhere") it is a warning in every
            # kind, saying the colors are only nominally isoluminant: **one per task, naming each
            # color that claims it** (below; the warnings-over-refusals review's M8). Asked of the
            # color as written, before its values are read, so a `lum` whose range crosses 0
            # claims it too (XC-269). Its lights are still held to the panel's reach, below.
            if not isoluminant:
                at = len(findings)
            if what not in isoluminant:
                isoluminant.append(what)
        try:
            lights = [color] if panel is None else _lights(color, params)
        except _Unbounded:
            continue  # refused as a bad block: it cannot be bounded
        if panel is not None and isinstance(color, ColorSetLight) and isinstance(
                color.luminance, P):
            # **A luminance setting's values the panel cannot show at all are no refusal of the
            # task** (XC-494): checked up to its reachable top, and the rest warned of
            # (`_desaturated_range`'s `color-set-unreachable`), refused only as a value.
            lights = _within_reach(lights, panel)
        # What a clip of these lights is about (`Finding.subjects`): what asks for them and the
        # color as the task wrote it, before `_lights` reads each value it can take. Two things
        # asking for one written color clip alike; two written colors of one appearance type
        # are two things a value can newly clip (Task 10's review, I1).
        about = f"{what} asking for {color}"
        for light in lights:
            for finding in _one_color(what, light, panel, backgrounds, about=about):
                if not _among(finding, findings):  # one value's corners can say the same
                    findings.append(finding)
    if isoluminant:
        findings.insert(at, Finding("isoluminance-on-default", (
            f"the default calibration is the sRGB standard, measured by nobody, so this task's "
            f"colors that claim isoluminance are only nominally isoluminant on an unmeasured "
            f"panel: the luminance they hold constant is {HELD_STANDARD}, and what this panel "
            f"shows of it is unknown (engine spec §7.3); the colors that claim it: "
            f"{'; '.join(isoluminant)}"), blocking=False, accepted_in=SESSION_KINDS))
    if panel is not None:
        findings += [f for f in _modulation_faults(trial, params, panel, backgrounds)
                     if f not in findings]
        # One clip warning per task, each light once (`_clips`; the review's M8).
        findings = _clips(findings)
    if panel is not None and panel.standard:
        findings += _default_faults(trial, params)
    if panel is not None and not panel.standard and panel.spectra is None:
        findings += _spectra_faults(trial, params, panel)
    if panel is not None:
        findings += _color_set_faults(trial, params, panel)
    return findings


def _color_set_faults(trial: Trial, params: dict[str, Param], panel: Calibration) -> list[Finding]:
    """What a panel does to a task's color sets (the pop-out search plan, Task 2; its spec, §3.2).
    **A set it cannot show as written** is shown with every color moved toward the set's apex by
    one share (`photometry.realize`): **one warning per set, in every session kind**, naming the
    share lost and the colors as shown, since a desaturated set is still the set, equal in
    luminance and unclipped, but less saturated than asked (the spec: "the load check warns saying
    by how much"). A set whose apex the panel cannot show at all is refused where its lights are
    checked (`unrealizable-color`). **On a calibration measured without spectra**, macaque
    luminance is wl-style's model of the sRGB primaries, as on the default: a warning in every
    kind, as cone colors have there (`cone-colors-without-spectra`).

    **Each light is read at its own saturation** (`ColorSetLight.saturation`; the console settings
    design's §6): a light whose every saturation is 0 is the set's gray, its apex, whatever its hue,
    so no chroma of the set is drawn for it and the set's loss of chroma at its luminance is no
    loss of what it shows -- it adds no `color-set-desaturated` (the pop-out revision's seam, defect
    1: a fixation point at saturation 0). Its luminance is still held through the set's macaque
    model, so it is named among the lights `color-set-without-spectra` names.

    **And a light its saturation puts outside the panel's gamut** (COL-39: saturation scales its
    CAM16-UCS chroma at a fixed hue, a path that is no straight line in xy, so a light between the
    apex and its color, both shown, need not be one the panel shows): it is moved toward the apex
    in xy by the least share that brings it inside (`photometry.colorset_xy`), as the set's own
    colors are, its luminance held, and warned once per set (`color-set-desaturated`, naming the
    light, its saturation and the share), read at each saturation it can take -- a choice each, a
    range at `SATURATION_STEPS` steps from end to end, since its ends never need it -- at each
    luminance it can take, read by its ends."""
    from wl_xcon.photometry import colorset_xy

    sets: list[tuple] = []
    pulled: dict = {}
    for what, color in _colors(trial, params):
        if not isinstance(color, ColorSetLight):
            continue
        try:
            gray = all(v == 0.0 for v in _reach(color.saturation, params))
        except (_Unbounded, _Unreal):
            gray = False  # refused where its fields are checked (`_block_faults`)
        try:
            at = ([] if gray else [color.colorset.luminance_cd_m2] if color.luminance is None
                  else _reach(color.luminance, params))
        except (_Unbounded, _Unreal):
            at = []  # refused where its fields are checked (`_block_faults`)
        for saturation in ([] if gray else _saturations(color.saturation, params)):
            for luminance in at:
                try:
                    _, share = colorset_xy(ColorSetLight(color.colorset, color.color,
                                                         luminance=luminance,
                                                         saturation=saturation), panel)
                except (ValueError, TypeError, ArithmeticError):
                    continue  # refused where its lights are checked (`_one_color`)
                named = f"{what} in {color.color}"
                most = pulled.setdefault(color.colorset, {}).get(named)
                if share > 0.0 and (most is None or share > most[0]):
                    pulled[color.colorset][named] = (share, saturation, luminance)
        named = ([color.luminance.name] if isinstance(color.luminance, P) and not gray else [])
        for colorset, whats, values, names, chroma in sets:
            if colorset == color.colorset:
                if what not in whats:
                    whats.append(what)
                values += [v for v in at if v not in values]
                names += [n for n in named if n not in names]
                chroma.append(not gray)
                break
        else:
            sets.append((color.colorset, [what], list(at), named, [not gray]))
    findings: list[Finding] = []
    name = panel.id or panel.measured_on
    for colorset, whats, values, names, chroma in sets:
        if not any(chroma):
            continue  # every light of it the set's gray: no chroma of it drawn
        ranged = [float(v) for v in values if _is_number(v) and v > 0.0]
        if names and ranged and len(set(ranged)) > 1:
            findings += _desaturated_range(colorset, panel, sorted(set(ranged)), names, whats)
            continue
        try:
            shown = realized(colorset, panel, ranged[0] if ranged else None)
        except ValueError:
            continue  # refused where its lights are checked (`_one_color`)
        if shown.desaturation > 0.0:
            findings.append(Finding("color-set-desaturated", (
                f"calibration {name} cannot show color set {colorset.name!r} as written at "
                f"{shown.luminance:g} cd/m² of macaque luminance, so every color in it "
                f"gives up {100 * shown.desaturation:.1f}% of its distance from the apex "
                f"({colorset.apex[0]:.4f}, {colorset.apex[1]:.4f}) in CIE 1931 xy, together: their "
                f"luminance holds and none is clipped, but each is less saturated than asked "
                f"(the pop-out search spec §3.2); shown as "
                f"{', '.join(f'{c} x={x:.4f}, y={y:.4f}' for c, (x, y) in shown.xy.items())}; "
                f"asked for by {'; '.join(whats)}"),
                blocking=False, accepted_in=SESSION_KINDS,
                subjects=(f"color set {colorset.name!r}",)))
    for colorset, lights in pulled.items():
        if not lights:
            continue
        said = "; ".join(
            f"{what} at saturation {saturation:g} and {luminance:g} cd/m², by {100 * share:.1f}%"
            for what, (share, saturation, luminance) in lights.items())
        findings.append(Finding("color-set-desaturated", (
            f"calibration {name} cannot show some saturations of color set {colorset.name!r}'s "
            f"lights as asked: a saturation scales a color's CAM16-UCS chroma at its hue, a path "
            f"that is no straight line in CIE 1931 xy, and at these it leaves the panel's gamut, so "
            f"each is moved toward the apex ({colorset.apex[0]:.4f}, {colorset.apex[1]:.4f}) in xy "
            f"by the least share that shows it, its luminance held and none clipped, as the set's "
            f"own colors are (COL-39), less saturated than asked; the most each gives up of its "
            f"distance from the apex: {said}"),
            blocking=False, accepted_in=SESSION_KINDS,
            subjects=(f"color set {colorset.name!r}",)))
    if sets and not panel.standard and panel.spectra is None:
        findings.append(Finding("color-set-without-spectra", (
            f"calibration {name} was measured without spectra, so this task's color-set lights "
            f"hold their macaque luminance (L + M at L:M 1, CIE 2006 2°) through "
            f"{MACAQUE_WITHOUT_SPECTRA}, whose fit to this panel is unknown: they are equal in "
            f"macaque luminance only nominally; the lights it names: "
            f"{'; '.join(what for _, whats, _, _, _ in sets for what in whats)}"),
            blocking=False, accepted_in=SESSION_KINDS))
    return findings


#: How finely `_desaturated_range` finds where a color set starts to lose chroma, in cd/m².
DESATURATED_STEP = 0.05

#: **The steps a saturation's range is read at for a light its saturation puts outside the gamut**
#: (`_color_set_faults`): 20, every 0.05 of a range from 0 to 1, its ends included. Its ends never
#: need it (a saturation of 1 is its color as the set is shown, 0 its apex), so the reading is of
#: the path between; a light a finer step would catch is still moved inside as it is drawn
#: (`photometry.colorset_xy`) and written as drawn (`light_xy`), only not warned at load. Live, a
#: value set is read as itself.
SATURATION_STEPS = 20


def _saturations(value: object, params: dict[str, Param]) -> list[float]:
    """Each saturation a light's `saturation` is read at for its gamut (`_color_set_faults`): a
    number as itself, a setting's choices each, a range at `SATURATION_STEPS` steps from its lowest
    to its highest; none where it cannot be bounded (refused where its fields are checked)."""
    try:
        ends = _reach(value, params)
    except (_Unbounded, _Unreal):
        return []
    param = params.get(value.name) if isinstance(value, P) else None
    if param is None or param.choices or len(ends) != 2:
        return [float(v) for v in ends if 0.0 <= v <= 1.0]
    low, high = (float(v) for v in ends)
    return [v for v in (low + (high - low) * k / SATURATION_STEPS
                        for k in range(SATURATION_STEPS + 1)) if 0.0 <= v <= 1.0]


def _desaturated_range(colorset, panel: Calibration, values: list[float], names: list[str],
                       whats: list[str]) -> list[Finding]:
    """**`color-set-desaturated` over the luminances a setting lets a color set be at** (the
    pop-out search build's fix round; the PI's "warnings over refusals", 2026-10-11): a warning,
    never a refusal, in every session kind, **saying which part of the range desaturates** -- from
    about the least luminance where the panel cannot show the set as written, found by bisection to
    `DESATURATED_STEP`, to the highest it can be -- and how much chroma every color gives up
    together at the highest it can still show. A panel can show a set at a lower luminance wherever
    it can at a higher one (its gamut at one luminance holds every dimmer one's), so the share only
    grows with luminance. Nothing where the panel shows the set as written over the whole range.

    **A range whose upper part the panel cannot show at all, not even the apex** (XC-494; the PI's
    "warnings over refusals"), is a warning too, `color-set-unreachable`, naming the reachable top
    (`reachable_top`): a value above it is refused only where a person sets it live
    (`taskd.Session._impossible`, `unshowable`), never the task, and a run starting above it starts
    at it, with a warning (`in_reach`; the PI, 2026-11-20). One the
    panel cannot show at any luminance of the range is refused where the lights are checked
    (`_one_color`, `unrealizable-color`). At load, never in a frame; each luminance probed is
    realized uncached (`photometry.realize`)."""

    def share(luminance: float) -> float | None:
        try:
            return realize(colorset, panel, luminance).desaturation
        except ValueError:
            return None

    low, high = values[0], values[-1]
    by = ", ".join(repr(n) for n in names)
    name = panel.id or panel.measured_on
    top = reachable_top(colorset, panel, low, high)
    if top is None:
        return []  # refused where its lights are checked (`_one_color`)
    findings: list[Finding] = []
    if top < high:
        findings.append(Finding("color-set-unreachable", (
            f"calibration {name} cannot show color set {colorset.name!r} at all above about "
            f"{top:.3g} cd/m² of macaque luminance, of the {low:g} to {high:g} cd/m² setting {by} "
            f"allows, not even its apex ({colorset.apex[0]:.4f}, {colorset.apex[1]:.4f}): this "
            f"panel's reachable top for it is about {top:.3g} cd/m², a value above that is "
            f"refused when a trainer sets it live, and a run starting above it starts at it, with "
            f"a warning to accept; the task runs at any value up to it; asked for by "
            f"{'; '.join(whats)}"),
            blocking=False, accepted_in=SESSION_KINDS,
            subjects=(f"color set {colorset.name!r}",)))
    shown_high = share(top)
    if not shown_high:
        return findings
    if share(low):
        start = low
        where = f"at any luminance setting {by} allows, {low:g} to {high:g} cd/m²"
    else:
        lo, hi = low, top
        while hi - lo > DESATURATED_STEP:
            middle = (lo + hi) / 2.0
            lo, hi = (lo, middle) if share(middle) else (middle, hi)
        start = hi
        where = (f"above about {start:.3g} cd/m², of the {low:g} to {high:g} cd/m² setting {by} "
                 f"allows")
    shown = realize(colorset, panel, top)
    at = f"{top:g}" if top == high else f"about {top:.3g}"
    return findings + [Finding("color-set-desaturated", (
        f"calibration {name} cannot show color set {colorset.name!r} as written {where}: there "
        f"every color in it gives up a shared share of its distance from the "
        f"apex ({colorset.apex[0]:.4f}, {colorset.apex[1]:.4f}) in CIE 1931 xy, together -- "
        f"{100 * shown_high:.1f}% at {at} cd/m² -- so their luminance holds and none is "
        f"clipped, but each is less saturated than asked (the pop-out search spec §3.2); shown "
        f"at {at} as "
        f"{', '.join(f'{c} x={x:.4f}, y={y:.4f}' for c, (x, y) in shown.xy.items())}; asked for "
        f"by {'; '.join(whats)}"),
        blocking=False, accepted_in=SESSION_KINDS, subjects=(f"color set {colorset.name!r}",))]


#: **Whether a panel shows a color set at a luminance at all**, by the two objects' identities and
#: the luminance, holding both objects (`_shows`, `reachable_top`): at most `_SHOWN_KEPT`, the oldest
#: forgotten first. `photometry.realize` is pure, and a set and a calibration are frozen, so a probe
#: asked again answers as it did; the layout checks ask the same probes for every structure, block and
#: draft (XC-595: a draft's judge spent most of its time in them). Holds a yes or a no, never what
#: `realize` returns, so no probe fills `photometry.realized`'s store.
_SHOWN: dict = {}
#: An engineering default, not a measurement: room for every set, panel and probed luminance of a
#: session several times over.
_SHOWN_KEPT = 4096


def _shows(colorset, panel: Calibration, luminance: float) -> bool:
    """**Whether `panel` shows `colorset` at `luminance` at all** (`photometry.realize` does not
    raise there), once per set, panel and luminance (`_SHOWN`)."""
    key = (id(colorset), id(panel), float(luminance))
    kept = _SHOWN.get(key)
    if kept is not None and kept[0] is colorset and kept[1] is panel:
        return kept[2]
    try:
        realize(colorset, panel, luminance)
    except ValueError:
        shown = False
    else:
        shown = True
    if len(_SHOWN) >= _SHOWN_KEPT:
        _SHOWN.pop(next(iter(_SHOWN)))
    _SHOWN[key] = (colorset, panel, shown)
    return shown


def reachable_top(colorset, panel: Calibration, low: float, high: float) -> float | None:
    """**The highest luminance from `low` to `high` at which `panel` can show color set
    `colorset` at all**, even its apex alone (`photometry.realize` raises above it): `high` where
    it shows it there, else the highest multiple of `DESATURATED_STEP` it shows it at, found by
    bisection over those multiples -- so the load's warning and a refusal of a value name the same
    top, whatever range each searched -- or `low` where none above it does; `None` where it cannot
    show it even at `low`. A panel that shows a set at a luminance shows it at every dimmer one.
    Between trials or at load, never in a frame; each luminance probed is realized uncached, so no
    probe fills `photometry.realized`'s store."""

    def shows(luminance: float) -> bool:
        return _shows(colorset, panel, luminance)

    if shows(high):
        return high
    if not shows(low):
        return None
    step = DESATURATED_STEP
    below = math.ceil(low / step - 1e-9)
    if below * step > high or not shows(below * step):
        return low
    above = math.floor(high / step + 1e-9)
    if shows(above * step):
        return round(above * step, 10)
    while above - below > 1:
        middle = (below + above) // 2
        below, above = (middle, above) if shows(middle * step) else (below, middle)
    return round(below * step, 10)


def unshowable(task: Task, values: dict, calibration: Calibration | None) -> list[tuple[str, str]]:
    """**Each luminance setting whose value in `values` `calibration` cannot show its color set at,
    not even the apex** (XC-494; the PI's "warnings over refusals": the load warns of a range's
    unreachable part, `color-set-unreachable`, and only such a value is refused), as `(setting,
    sentence)`, the sentence naming the panel's reachable top for the set (`reachable_top`); empty
    where every one shows, for a task with no color-set light whose luminance is a setting, and
    with no calibration. **For a person's live value** (`taskd.Session._impossible`, ahead of
    welfare-listed `Session.set`); a run's starting value past the top starts at the top instead,
    with a warning (`in_reach`; the PI, 2026-11-20, "Start at the brightest it can, warn").
    Between trials or before a run, never in a frame."""
    from wl_xcon.declarations import color_set_lights

    if calibration is None:
        return []
    found: list[tuple[str, str]] = []
    seen: set = set()
    panel = calibration.id or calibration.measured_on
    for light in color_set_lights(task):
        if not isinstance(light.luminance, P) or light.luminance.name not in values:
            continue
        setting, value = light.luminance.name, values[light.luminance.name]
        if not (_is_number(value) and math.isfinite(value) and value > 0.0):
            continue  # no luminance: refused as a value of the wrong kind elsewhere
        key = (setting, light.colorset.name)
        if key in seen:
            continue
        seen.add(key)
        top = reachable_top(light.colorset, calibration, DESATURATED_STEP, float(value))
        if top is not None and top >= value:
            continue
        reach = ("at no luminance from 0.05 cd/m²" if top is None
                 else f"up to about {top:.3g} cd/m² of macaque luminance")
        found.append((setting, (
            f"calibration {panel} cannot show color set {light.colorset.name!r} at {value:g} "
            f"cd/m² of macaque luminance, not even its apex: this panel shows it {reach}, its "
            f"reachable top")))
    return found


#: **A run started at the panel's reachable top** (`in_reach`; the PI, 2026-11-20): the code of
#: the warning that says a starting luminance was brought down to it.
START_AT_REACHABLE_TOP = "start-at-reachable-top"


def in_reach(task: Task, values: dict, calibration: Calibration | None
                 ) -> tuple[dict, list[Finding], list[tuple[str, str]]]:
    """**A run's starting luminances brought within the panel's reach** (the PI, 2026-11-20, from
    his try-out of the page, asked in the UI: "Start at the brightest it can, warn"; his standing
    "warnings over refusals"; XC-494): for each luminance setting whose value in `values` -- a
    run's starting values, the task's under the run's -- `calibration` cannot show its color set
    at, not even the apex, **the value the run starts at instead**, the panel's reachable top for
    the set (`reachable_top`, searched from the least the setting allows, its declared lowest or
    `DESATURATED_STEP`; the least over every set the setting lights), and **a warning saying so**,
    `START_AT_REACHABLE_TOP`, naming the setting, the value asked, the value used and why, which
    the run's warnings item asks a person to accept (`preflight.warnings`, as the page's start
    shows it) and `wlx run --accept-warnings` accepts. **Where no value the setting allows shows
    the set, the run is refused**, as `(setting, sentence)`: no trial could be drawn (XC-494's
    other side; the load refuses such a task first, `_one_color`, `unrealizable-color`).

    `(used, warnings, refused)`, each empty with no calibration. **One function for the three
    starts** -- the pre-flight (`service.Service._preflight`, `preflight.values`), `Session.run` and
    `wlx run` -- so each starts at the same value; the value used is the run's own, recorded as its
    start. A value set live above the top is still refused (`unshowable`,
    `taskd.Session._impossible`). Between trials or before a run, never in a frame; each luminance
    probed is realized uncached."""
    from wl_xcon.declarations import color_set_lights

    if calibration is None:
        return {}, [], []
    declared = {param.name: param for param in task.params}
    panel = calibration.id or calibration.measured_on
    tops: dict = {}
    sets: dict = {}
    refused: list[tuple[str, str]] = []
    seen: set = set()
    for light in color_set_lights(task):
        if not isinstance(light.luminance, P) or light.luminance.name not in values:
            continue
        setting, value = light.luminance.name, values[light.luminance.name]
        if not (_is_number(value) and math.isfinite(value) and value > 0.0):
            continue  # no luminance: refused as a value of the wrong kind elsewhere
        key = (setting, light.colorset.name)
        if key in seen:
            continue
        seen.add(key)
        asked = float(value)
        if reachable_top(light.colorset, calibration, asked, asked) is not None:
            continue  # shown as asked
        param = declared.get(setting)
        low = None if param is None else param.low
        least = float(low) if _finite(low) and low > 0.0 else DESATURATED_STEP
        top = None if least >= asked else reachable_top(light.colorset, calibration, least, asked)
        if top is None:
            refused.append((setting, (
                f"calibration {panel} cannot show color set {light.colorset.name!r} at {asked:g} "
                f"cd/m² of macaque luminance, not even its apex, nor at any value from {least:g} "
                f"cd/m² the setting allows, so no trial could be drawn")))
            continue
        if setting not in tops or top < tops[setting]:
            tops[setting] = top
        sets.setdefault(setting, []).append(light.colorset.name)
    for setting, _ in refused:
        tops.pop(setting, None)
    warnings = []
    for setting, top in tops.items():
        named = sets[setting]
        asked = float(values[setting])
        warnings.append(Finding(START_AT_REACHABLE_TOP, (
            f"setting {setting!r} starts at {top:g} cd/m², not the {asked:g} cd/m² asked: "
            f"calibration {panel} cannot show color set{'s' if len(named) > 1 else ''} "
            f"{', '.join(repr(one) for one in named)} at {asked:g} cd/m² of macaque luminance, "
            f"not even the apex, and {top:g} cd/m² is the brightest it can show "
            f"{'them' if len(named) > 1 else 'it'} at, its reachable top; the run is recorded at "
            f"{top:g}, and a value set live above it is refused"), blocking=False,
            accepted_in=SESSION_KINDS, subjects=tuple(f"color set {one!r}" for one in named)))
    return tops, warnings, refused

def _spectra_faults(trial: Trial, params: dict[str, Param], panel: Calibration) -> list[Finding]:
    """Cone colors on a measured calibration without spectra, which convert as the default's do
    (COL-18's conversion): **a warning in every kind** (the PI, 2026-10-11, XC-352's E3: "convert
    as the default does, with COL-18's sentence"; refused until then, so a panel measured without
    spectra ran fewer tasks than the unmeasured default). One per task, naming its cone colors."""
    named = sorted({what for what, color in _colors(trial, params)
                    if isinstance(color, CONE_COLORS)})
    if not named:
        return []
    return [Finding("cone-colors-without-spectra", (
        f"calibration {panel.id or panel.measured_on} was measured without spectra, so this task's "
        f"cone colors (DKL, cone contrast) convert as the default's do, through the inverse of the "
        f"CIE's LMS-to-XYZ_F,10 matrix applied to its measured CIE 1931 XYZ, a use outside the "
        f"CIE's definition, so how far each is from the cone contrast it names is unknown, and the "
        f"luminance they hold constant is its measured CIE 1931 Y (COL-18); the colors it names: "
        f"{'; '.join(named)}"), blocking=False, accepted_in=SESSION_KINDS)]


def _modulation_faults(trial: Trial, params: dict[str, Param], panel: Calibration,
                       backgrounds: list) -> list[Finding]:
    """**The lights a contrast makes, held to the panel's reach** (engine spec §7.4, "for every
    space"; the A2 research note §3, step 5: "check both extremes of a grating"): a flat
    `Weber` light is its background times one plus its contrast, a sine grating's brightest and
    darkest bars its mean times one plus and one minus its `Michelson` contrast -- the mean it
    declares, absolute or a cone color on each background, or else each lit background. At each
    value a parameter can take, the mean's own included (the plan's review, E-C1: a parameter in
    a cone mean reached `cone_xyz` unbound). **Against the background only** (the plan's call 18):
    drawn over another stimulus, a pattern's mean is that stimulus's light, and a sum of added
    ones is not known here; the exact drawer clips a pixel the panel cannot make
    (`exact.output_levels`; XC-306). A window, a scotoma and a multiplier
    draw no light of their own and are left out. **Each is one part of the task's one warning,
    naming the light the panel shows** (`_unrealizable`, `_clips`; XC-352's A20)."""
    from wl_xcon.photometry import Michelson, Weber, cone_xyz

    combined = _combined(trial, params)
    findings: list[Finding] = []

    def held(what: str, about: str, base: xyY, factor: float, said: str) -> None:
        light = xyY(base.x, base.y, base.Y * factor)
        why = unrealizable(light, panel)
        if why is not None:
            finding = _unrealizable(f"{what}'s {said} reaches {light}", why, light, panel,
                                    what=what, about=about)
            if not _among(finding, findings):
                findings.append(finding)

    for looks in _appearances(trial):
        if _multiplied([combine for shown, combine in combined if shown == looks]):
            continue
        light = _light(looks)
        if light is None:
            continue
        kind, _, contrast, mean = light
        what = kind_words(looks)
        try:
            contrasts = [c for c in _options(contrast, params) if isinstance(c, (Weber, Michelson))]
            means = [None] if mean is None else _options(mean, params)
            values = {id(c): _reach(c.value, params) for c in contrasts}
        except _Unbounded:
            continue  # refused where it is read: it cannot be bounded
        for c in contrasts:
            for value in values[id(c)]:
                # What each clip is about (`Finding.subjects`): what asks for the light, and its
                # contrast and mean as the task wrote them (Task 10's review, I1).
                if kind == "flat" and isinstance(c, Weber):
                    for background in backgrounds:
                        held(what, f"{what} asking for {c}", background, 1.0 + value,
                             f"Weber contrast of {value:g} on a background of {background}")
                if kind != "grating" or not isinstance(c, Michelson):
                    continue
                for declared in means:
                    about = (f"{what} asking for {c} about "
                             f"{'its background' if declared is None else declared}")
                    if declared is None:
                        bases = [(b, f"mean, its background {b}") for b in backgrounds]
                        values_of_mean = []
                    else:
                        try:
                            values_of_mean = _lights(declared, params)  # each value it can take
                        except _Unbounded:
                            continue  # refused where it is read: it cannot be bounded
                        bases = [(m, f"mean {m}") for m in values_of_mean
                                 if isinstance(m, xyY) and m.Y > 0.0]
                    for m in values_of_mean:
                        if not isinstance(m, CONE_COLORS):
                            continue
                        for b in backgrounds:
                            try:
                                X, Y, Z = cone_xyz(m, panel, b)
                            except ValueError:
                                continue  # the mean itself is refused where it is checked
                            if Y > 0.0:
                                bases.append((xyY(X / (X + Y + Z), Y / (X + Y + Z), Y),
                                              f"mean {m} on {b}"))
                    for base, said in bases:
                        for sign, bar in ((1.0, "brightest"), (-1.0, "darkest")):
                            held(what, about, base, 1.0 + sign * value,
                                 f"{bar} bar at Michelson {value:g} about its {said}")
    return findings


def _multiplied(how: list) -> bool:
    """Whether every stimulus that can show an appearance draws no light of its own: a
    multiplier draws only its modulation, a window or a scotoma (`screen.LIGHTLESS`) none
    (spec §4.4). Shared by the rules that would hold such a light to something."""
    from wl_xcon.screen import LIGHTLESS

    return bool(how) and all(combine == "multiply" or combine in LIGHTLESS for combine in how)


def _background_lights(trial: Trial, params: dict[str, Param]) -> list:
    """Every lit light an eye's background can be, as an `xyY`, for a cone color's conversion:
    each choice of a background parameter, each corner of a `Gray`'s or an `xyY`'s ranges
    (`_lights`; exact for a luminance range, corners only for a chromaticity one, the engine A2
    plan's call 11). Black is left out (`cone-color-on-black` refuses a cone color there), as is
    one that cannot be bounded or is not an absolute light (`_block_faults` refuses it)."""
    found: list = []
    for background in _backgrounds(trial):
        try:
            values = _options(background, params)
        except _Unbounded:
            continue
        for value in values:
            if not isinstance(value, (Gray, xyY)):
                continue
            try:
                lights = _lights(value, params)
            except _Unbounded:
                continue
            for light in lights:
                if light.Y > 0.0 and light not in found:
                    found.append(light)
    return found


#: How near zero a color's luminance contrast may be and still claim isoluminance: half a
#: percent (the engine A2 plan's Q2, A; call 15). A hand-written cone contrast near V_F,10's
#: ratio is a claim, and so is a DKL `lum` written as 0.001.
ISOLUMINANT_WITHIN = 0.005


def _claims_isoluminance(color, params: dict[str, Param], panel: Calibration,
                         backgrounds: list) -> bool:
    """Whether a color claims isoluminance (the PI, N§4 batch 1: "DKL `lum=0` with a chromatic
    component"; the engine A2 plan's Q2, A): its luminance contrast under V_F,10 can be within
    `ISOLUMINANT_WITHIN` of 0 **and** it can be chromatic. Written as literals, both halves say
    it the same way, so one light gets one verdict however it is spelled; with parameters, each
    half asks it its own way.

    A `DKL` color's contrast is `lum`, and it is chromatic when `l_m` or `s_lm` is other than 0
    (`lum` scales every cone alike). **The DKL half asks each separately** (`_can_be`): whether
    `lum` can be in the band, and whether `l_m` or `s_lm` can be other than 0, each at any value
    its parameter can take, not at one value of them all. So `DKL(lum=P("c"), l_m=P("c"))`, c 0
    or 0.1, claims, though at no value is it both: a refusal of a color that is not
    isoluminant, the safe direction.

    A `ConeContrast`'s contrast is the V_F,10 weighted change of L and M on each lit background
    (`_background_lights`), and it is chromatic when L, M and S are not all equal. **The
    ConeContrast half asks at one value of its parameters**, per combination of their values:
    choices exactly, one by one; a range by the ends of each (the contrast is linear in each
    component, and a parameter in two components has one value), which claims when they span
    the band, unless the color is achromatic at every value of the combination (L, M and S the
    same literal or the same parameter).

    **Both fail closed**: a value that cannot be read can be anything, and a chromatic range
    crossing 0 claims, though at 0 it is the background (the plan's call 15). A component that
    is no number names no light (`_lights`), and `_block_faults` refuses it."""
    tol = ISOLUMINANT_WITHIN
    if isinstance(color, DKL):
        return (_can_be(color.lum, params, lambda v: abs(v) <= tol,
                        lambda lo, hi: lo <= tol and hi >= -tol)
                and any(_can_be(v, params, lambda v: v != 0.0,
                                lambda lo, hi: lo != 0.0 or hi != 0.0)
                        for v in (color.l_m, color.s_lm)))
    if not isinstance(color, ConeContrast):
        return False
    parts = (color.L, color.M, color.S)
    names = sorted({v.name for v in parts if isinstance(v, P)})
    if not all(isinstance(v, P) or _is_number(v) for v in parts):
        return False
    try:
        # Per parameter: its choices (each exact), or its range (the ends, together).
        domains = {name: _domain(P(name), params) for name in names}
    except _Unbounded:
        return True
    if not all(_is_number(v) for values in domains.values() for v in values):
        return True
    ranged = {name for name in names if not (params[name].choices)}
    # The same parameter, or the same literal, in all three: a name never equals a number.
    achromatic = len({v.name if isinstance(v, P) else float(v) for v in parts}) == 1
    excitations = []
    for background in backgrounds:
        try:
            excitations.append(background_cones(panel, background))
        except ValueError:
            continue
    fixed = [name for name in names if name not in ranged]
    for chosen in itertools.product(*(domains[name] for name in fixed)):
        bound = dict(zip(fixed, chosen))
        corners = [dict(bound, **dict(zip(sorted(ranged), ends))) for ends in itertools.product(
            *(domains[name] for name in sorted(ranged)))]
        lights = [tuple(float(point[v.name]) if isinstance(v, P) else float(v) for v in parts)
                  for point in corners]
        if not ranged and len({*lights[0]}) == 1:
            continue  # one value, achromatic
        if ranged and achromatic:
            continue  # achromatic at every value
        for excited in excitations:
            contrasts = [luminance_contrast(L, M, excited) for L, M, _ in lights]
            if min(contrasts) <= tol and max(contrasts) >= -tol:
                return True
    return False


def _can_be(value, params: dict[str, Param], holds, spans) -> bool:
    """Whether `value` can satisfy `holds`: a literal number itself, a parameter any of its
    choices or, with a range of numbers, `spans(low, high)` (low first, however it was
    declared). Anything else can, failing closed: a bound that is no number, which
    `_block_faults` refuses, is read as no bound (the A2 final review's I1)."""
    if isinstance(value, P):
        param = params.get(value.name)
        if param is not None and param.choices:
            return any(not _is_number(c) or holds(float(c)) for c in param.choices)
        if param is not None and _is_number(param.low) and _is_number(param.high):
            return spans(*sorted((float(param.low), float(param.high))))
        return True
    return not _is_number(value) or holds(float(value))


def _within_reach(lights: list, panel: Calibration) -> list:
    """Color-set lights `_lights` read at each luminance a setting can take, each above the set's
    reachable top on `panel` (`reachable_top`) read at that top instead, each once; all as given
    where the panel cannot show the set at the least of them either (refused as a light,
    `_one_color`)."""
    luminances = [light.luminance for light in lights if _is_number(light.luminance)]
    if not luminances:
        return lights
    top = reachable_top(lights[0].colorset, panel, min(luminances), max(luminances))
    if top is None:
        return lights
    capped: list = []
    for light in lights:
        if _is_number(light.luminance) and light.luminance > top:
            light = dataclasses.replace(light, luminance=top)
        if light not in capped:
            capped.append(light)
    return capped


def _lights(color, params: dict[str, Param]) -> list:
    """Each light `color` can be, for a calibration to test, at each value a parameter in it
    can take (`_reach`: each choice, or both ends of a range): a `Gray` is D65 white at each
    luminance, an `xyY` each combination of its `x`, `y` and `Y` (XC-261). A component that
    is no number names no light; `_block_faults` refuses it.

    The ends of the ranges are enough: the panel's gamut is convex, and xyY to XYZ maps a box
    of values with y > 0 into the convex hull of its corners' images (projective in x and y,
    linear in Y)."""
    if isinstance(color, Gray):
        return [xyY(D65[0], D65[1], v) for v in _reach(color.cd_m2, params)]
    if isinstance(color, xyY):
        return [xyY(x, y, Y) for x, y, Y in itertools.product(
            *(_reach(v, params) for v in (color.x, color.y, color.Y)))]
    if isinstance(color, DKL):
        return [DKL(lum, l_m, s_lm) for lum, l_m, s_lm in itertools.product(
            *(_reach(v, params) for v in (color.lum, color.l_m, color.s_lm)))]
    if isinstance(color, ConeContrast):
        return [ConeContrast(L, M, S) for L, M, S in itertools.product(
            *(_reach(v, params) for v in (color.L, color.M, color.S)))]
    if isinstance(color, ColorSetLight):
        # Its luminance as each value it can take, as its fraction (the pop-out search build's
        # fix round): the panel's gamut is convex, so both ends of each range are enough.
        luminances = [None] if color.luminance is None else _reach(color.luminance, params)
        # And its saturation (the console settings design's §6), each end: a saturation between
        # that its CAM16-UCS path takes outside the gamut is moved inside as it is drawn
        # (`photometry.colorset_xy`; COL-39), so none is clipped, and that move is warned where the
        # set's own are (`_color_set_faults`).
        return [ColorSetLight(color.colorset, color.color, fraction, luminance, saturation)
                for fraction in _reach(color.fraction, params) for luminance in luminances
                for saturation in _reach(color.saturation, params)]
    return [color]


def _one_color(what: str, color, panel: Calibration | None, backgrounds: list, *,
               about: str) -> list[Finding]:
    """One light against the calibration, or against its absence: a cone color against each lit
    light the trial's background can be (`_background_lights`), since its conversion and so its
    reach depend on the background (COL-10). A clip of it is about `about` (`_unrealizable`)."""
    if panel is None:
        return [
            Finding(
                "uncalibrated-color",
                f"{what} asks for {color}, but no display calibration was "
                f"supplied; colour is a physical claim and this one is "
                f"unmeasured",
            )
        ]
    # Isoluminance is the lab observer's V_F,10 (A2's Q5), named by `cones.CIE2006_10` and
    # recorded with the session; a measured calibration names its own photometry's observer or
    # does not load (`Calibration`), so nothing is left for a finding here (engine build A2).
    if isinstance(color, CONE_COLORS):
        return [_unrealizable(f"{what} asks for {color} on a background of {background}", why,
                              color, panel, background, what=what, about=about)
                for background in backgrounds
                if (why := unrealizable(color, panel, background)) is not None]
    why = unrealizable(color, panel)
    if why is not None:
        return [_unrealizable(f"{what} asks for {color}", why, color, panel, what=what,
                              about=about)]
    return []


def _unrealizable(said: str, why: str, light, panel: Calibration, background=None, *,
                  what: str, about: str) -> Finding:
    """A light the panel cannot make (engine spec §7.4; COL-08, COL-34, COL-36), `said` naming
    `what` asks for it, and `why` what `photometry.unrealizable` said of it: **a warning naming the
    primary weights it needs and the light the panel shows instead**, accepted in every session
    kind (the PI, 2026-10-11, XC-352's A20: "a warning, and the drawer records the light actually
    shown beside the one asked for"), which `warnings.jsonl` records with the light asked for once
    it is accepted: one part of the task's one `unrealizable-color` warning (`_clips`). A part's
    `subjects` are two: `what`, which its sentence starts with, and `about`, what asks for the
    light and the color as the task wrote it, which the warning is about (`Finding.subjects`).
    **A light that does not convert at all stays a refusal**, saying `why`: a cone color on a
    calibration with no cone matrix, or against a black background, or a weight that is no
    number, has no light to clip (`_clipped`)."""
    clipped = _clipped(light, panel, background)
    if clipped is None:
        return Finding("unrealizable-color", f"{said}: {why}")
    weights, shown = clipped
    return Finding("unrealizable-color", (
        f"{said}: primary weights {weights}, outside [0, 1], so the panel shows {shown}"),
        blocking=False, accepted_in=SESSION_KINDS, subjects=(what, about))


def _clips(findings: list[Finding]) -> list[Finding]:
    """**One `unrealizable-color` warning per task**, where its first part stood, naming each light
    the panel cannot make, what asks for it and the light it shows (the warnings-over-refusals
    review's M8: a warning per light ran the search task's warnings item to thousands of
    characters). A light several things ask for is said once, naming each once -- two written
    colors of one appearance type can ask for the same light. The warning is about what each part
    is (`_unrealizable`), each once (`Finding.subjects`). A light that does not convert at all
    stays its own refusal."""
    parts = [f for f in findings if f.code == "unrealizable-color" and f.is_warning]
    if not parts:
        return findings
    asking: dict[str, list[str]] = {}
    about: list[str] = []
    for part in parts:
        what, subject = part.subjects
        whats = asking.setdefault(part.detail[len(what):], [])
        if what not in whats:
            whats.append(what)
        if subject not in about:
            about.append(subject)
    said = []
    for rest, whats in asking.items():
        if len(whats) > 1 and rest.startswith(" asks for "):
            said.append(f"{', '.join(whats[:-1])} and {whats[-1]} ask for "
                        f"{rest[len(' asks for '):]}")
        else:
            said += [what + rest for what in whats]
    first = findings.index(parts[0])
    rest = [f for f in findings if f not in parts]
    return rest[:first] + [Finding("unrealizable-color", (
        "; ".join(said) + "; the drawer clips each primary weight to [0, 1], and a clipped light "
        "is neither the chromaticity nor the luminance asked for (engine spec §7.4)"),
        blocking=False, accepted_in=SESSION_KINDS, subjects=tuple(about))] + rest[first:]


def _clipped(light, panel: Calibration, background=None) -> "tuple[tuple, str] | None":
    """The primary weights `light` needs on `panel`, to three places, and the light the panel shows
    for it, in words: its weights clipped to [0, 1], as the drawer clips a pixel (`exact.shown`)
    -- or `None` when it names no light the panel can be asked for (a cone color that does not
    convert, a weight that is no number)."""
    import numpy as np

    from wl_xcon import exact
    from wl_xcon.photometry import colorset_xyz, cone_xyz, to_xyz

    try:
        if isinstance(light, CONE_COLORS):
            if background is None:
                return None
            xyz = cone_xyz(light, panel, background)
        elif isinstance(light, xyY):
            xyz = to_xyz(light)
        elif isinstance(light, ColorSetLight):
            xyz = colorset_xyz(light, panel)
        else:
            return None
        weights = tuple(round(float(w), 3) for w in panel.weights_of(xyz))
        X, Y, Z = (float(v) for v in exact.shown(np.array([[xyz]], dtype=float), panel)[0, 0])
    except (ValueError, TypeError, OverflowError):
        return None
    total = X + Y + Z
    if not total > 0.0:
        return weights, "black, every primary off"
    return weights, f"x={X / total:.4f}, y={Y / total:.4f}, Y={Y:.4g} cd/m²"


def _default_faults(trial: Trial, params: dict[str, Param]) -> list[Finding]:
    """What the default calibration makes nominal (engine spec §7.2; N§R4: "Yes, from the task
    file"): a task that names a color, or one a parameter of which sets a light or a contrast --
    this build's reading of "a design factor or a procedure-controlled value", until build C lets
    a task declare its factors (Question 2). Each is one warning per task, **accepted in every
    session kind, recording included** (COL-02, revised by the PI on 2026-10-11, XC-352's A21: "a
    warning in recording too"; refused in recording until then), saying that the session's
    `config.json` names the default. Since engine build A2 the color finding also says how the
    default's cone colors converted and which luminance they held."""
    findings = []
    colors = [(what, color) for what, color in _colors(trial, params)
              if isinstance(color, (xyY, ColorSetLight, *CONE_COLORS))]
    named = sorted({what for what, _ in colors})
    # A color set's lights hold macaque luminance through a model on the default (Task 2 of the
    # pop-out search plan), said before the colors' names, which nothing bounds.
    sets = (f"; its color-set lights hold their macaque luminance through "
            f"{MACAQUE_WITHOUT_SPECTRA}"
            if any(isinstance(color, ColorSetLight) for _, color in colors) else "")
    if named and any(isinstance(color, CONE_COLORS) for _, color in colors):
        # 2026-10-08's Q2 (COL-18): the default's cone colors convert through the CIE's matrix
        # outside its definition, and the warning a person accepts says so, and which luminance
        # isoluminance held there (the review's S-I2), so the record does too. Both come before
        # the colors' names, which nothing bounds, so a screen showing a warning's first
        # `link.NOTE_LIMIT` characters shows them (the re-review's M4).
        findings.append(Finding("color-on-default", (
            "on the default calibration, the sRGB standard, measured by nobody (engine spec "
            "§7.2), this task's cone colors (DKL, cone contrast) convert through the inverse of "
            "the CIE's LMS-to-XYZ_F,10 matrix, a use outside the CIE's definition, so how far "
            "each is from the cone contrast it names is unknown, and the luminance they hold "
            f"constant is {HELD_STANDARD}; every color in the data is nominal, and the "
            f"session's config.json names the default calibration{sets}; the colors it names: "
            f"{'; '.join(named)}"),
            blocking=False, accepted_in=SESSION_KINDS))
    elif named:
        findings.append(Finding("color-on-default", (
            f"the default calibration is the sRGB standard, measured by nobody, so every color "
            f"this task names is nominal, in a recording as in training, and the session's "
            f"config.json names the default calibration (engine spec §7.2){sets}; the colors it "
            f"names: {'; '.join(named)}"),
            blocking=False, accepted_in=SESSION_KINDS))
    set_by = _parameter_lights(trial, params)
    if set_by:
        findings.append(Finding("contrast-on-default", (
            f"parameter(s) {', '.join(repr(name) for name in set_by)} set a light, a contrast or "
            f"an opacity, which this build counts as a design factor until a task can declare its "
            f"own (engine build C): on the default calibration every such value is nominal, in a "
            f"recording as in training, and the session's config.json names the default "
            f"calibration (engine spec §7.2)"),
            blocking=False, accepted_in=SESSION_KINDS))
    return findings


def _parameter_lights(trial: Trial, params: dict[str, Param]) -> list[str]:
    """The parameters that set a light, a contrast or an opacity anywhere a trial can show, by
    name, sorted (the engine B plan, call 24): every parameter inside what lights an
    appearance (`_lit`), a background or a shown or updated stimulus's `opacity` (spec §4.4:
    front covers back by it), **and inside each choice such a parameter offers** -- so a
    parameter that is a `Look`'s whole fill or outline counts and its fills or outlines are
    read (XC-271's shape, and XC-273's outline) -- and an appearance parameter whose
    choices differ in what lights them, an `Array`'s objects included (`_shown`). A parameter
    met again inside its own choices adds nothing more: `_self_referring` refuses it."""
    from wl_xcon.task import Appearance

    names: set[str] = set()

    def walk(value, inside: frozenset[str]) -> None:
        for ref in _iter_param_refs(value):
            names.add(ref.name)
            param = params.get(ref.name)
            if param is None or ref.name in inside:
                continue
            for choice in param.choices:
                walk(_lit(choice), inside | {ref.name})

    for looks in _appearances(trial):
        walk(_lit(looks), frozenset())
    for attr in _SCREEN_LIGHTS:
        walk(getattr(trial, attr), frozenset())
    for _, action in actions_of(trial):
        if isinstance(action, Show):
            walk(action.stimulus.opacity, frozenset())
        elif isinstance(action, Update):
            walk(action.opacity, frozenset())
    for param in trial.params:
        lit = [_shown(choice, params) for choice in param.choices if isinstance(choice, Appearance)]
        if any(other != lit[0] for other in lit[1:]):
            names.add(param.name)
    return sorted(names)


def _shown(looks, params: dict[str, Param], inside: frozenset[str] = frozenset()) -> list:
    """What lights an appearance, for comparing an appearance parameter's choices: `_lit`, with
    an `Array`'s objects read in turn, and an appearance parameter among them as what each of its
    choices shows. **Being named in an `Array` never makes a parameter a light factor**; its
    own choices decide that. One undeclared, or met again inside its own choices, is read as
    itself, so two of them differ by name: it fails closed."""
    if isinstance(looks, P):
        param = params.get(looks.name)
        if param is None or looks.name in inside:
            return [looks]
        return [_shown(choice, params, inside | {looks.name}) for choice in param.choices]
    if isinstance(looks, Array):
        return [_shown(looks.looks, params, inside), _shown(looks.among, params, inside)]
    return _lit(looks)


def _lit(value) -> list:
    """What lights `value`, as written, for `_parameter_lights` (the review's I5): an
    appearance's or a fill's `color`, `contrast` and `mean`, whichever it has -- read
    generically, so a `Checkerboard`, `Plaid`, `Noise` or `RDS`, whose light `_light` leaves
    to a later build, is read too -- a `Look`'s fill and its outline's color; anything else,
    a color, a contrast or a parameter, is its own light. **A `Look`'s fill and outline are
    read as written**: one that is a parameter is its own light, whose choices the walk
    reads (XC-271, XC-273), and one of another kind, which `_block_faults` refuses, is never
    asked for a color (`check()` raised AttributeError doing that until the A1 follow-ups'
    fix wave)."""
    from wl_xcon import look
    from wl_xcon.task import Appearance

    if isinstance(value, look.Look):
        return [_lit(value.fill), _lit(value.outline)]
    if isinstance(value, look.Outline):
        return [value.color]
    if isinstance(value, (Appearance, look.Fill)):
        return [getattr(value, attr, None) for attr in ("color", "contrast", "mean")]
    return [value]


# --- Light and contrast (engine build A1) ----------------------------------

#: Block fields that are full widths in degrees, so must be positive (spec §5.2).
_SIZES = ("size", "width", "height", "length", "thickness", "outer", "sigma", "aperture")

#: Block fields that hold a number or a parameter (XC-245): every size, the rest the drawer
#: reads as one, a contrast's `value`, a `Gray`'s `cd_m2`, an `xyY`'s `x`, `y` and `Y`, a
#: `DKL`'s `lum`, `l_m` and `s_lm`, and a `ConeContrast`'s `L`, `M` and `S`.
#: `None` is a value of one only where its block's own default is `None` (a grating's
#: `direction`).
_NUMBERS = (*_SIZES, "inner", "sides", "sf", "phase", "tf", "direction", "orientation", "value",
            "cd_m2", "x", "y", "Y", "lum", "l_m", "s_lm", "L", "M", "S")

#: What a refusal of an infinite size adds (`_block_faults`; the review's m4): the shape for a
#: light over the whole screen.
_WHOLE_SCREEN = "; a light over the whole screen is the shape look.WholeScreen()"

#: Block fields that hold a light: a `Color`, `None`, or a parameter offering those (XC-264).
_LIGHTS = ("color", "mean")


def _light(looks) -> tuple | None:
    """What lights a stimulus, as `(kind, color, contrast, mean)`: kind `"flat"` for one
    light, `"grating"` for a sine grating about a mean; `None` for an appearance whose
    light a later build of the engine defines (noise, dots, pictures, ...)."""
    from wl_xcon import look
    from wl_xcon.task import Annulus, Bar, Cross, Disc, Gabor, Grating, Polygon, Square

    if isinstance(looks, (Disc, Square, Bar, Cross, Polygon, Annulus)):
        return ("flat", looks.color, looks.contrast, None)
    if isinstance(looks, (Gabor, Grating)):
        return ("grating", looks.color, looks.contrast, None)
    if isinstance(looks, look.Look) and isinstance(looks.fill, look.Flat):
        return ("flat", looks.fill.color, looks.fill.contrast, None)
    if isinstance(looks, look.Look) and isinstance(looks.fill, look.SineGrating):
        return ("grating", None, looks.fill.contrast, looks.fill.mean)
    return None


def _backgrounds(trial: Trial) -> list:
    """The background each eye sees: one in direct view, two through the stereoscope."""
    if trial.view == "stereoscope":
        return [trial.background_left or trial.background,
                trial.background_right or trial.background]
    return [trial.background]


def _luminance(color):
    """A light's luminance as written, a number or a parameter: a `Gray`'s `cd_m2`, an
    `xyY`'s `Y`; `None` for anything else."""
    if isinstance(color, Gray):
        return color.cd_m2
    if isinstance(color, xyY):
        return color.Y
    return None


def _black(color, params: dict[str, Param], inside: frozenset[str] = frozenset()) -> bool:
    """Whether a background can be black: the default, a zero luminance, or a parameter
    whose choices or range reach one, the background's own or its luminance's (a `Gray`'s
    or an `xyY`'s, XC-266). One that cannot be read or bounded can, failing closed. A
    parameter met again inside its own choices adds none: they are being read already, and
    it is refused as referring to itself (`_self_referring`)."""
    try:
        if isinstance(color, P):
            if color.name in inside:
                return False
            return any(_black(choice, params, inside | {color.name})
                       for choice in _options(color, params))
        if color is None:
            return True
        return any(v <= 0.0 for v in _reach(_luminance(color), params))
    except _Unbounded:
        return True


def _background_fix(backgrounds: list, params: dict[str, Param]) -> str:
    """What to write so no eye's background is black, for every way `_black` finds one can
    be (XC-268): each parameter whose values reach black, named with what to change -- the
    low end of its range, its black choices, or a bound it lacks -- and each eye whose
    background is unset or written black, told to declare one (naming the eye on the
    stereoscope when only one is). A parameter met again inside its own choices adds
    nothing: `_self_referring` refuses it."""
    fixes: list[str] = []
    unset: list[int] = []
    written: list[int] = []

    def fix(said: str) -> None:
        if said not in fixes:
            fixes.append(said)

    def dark(color) -> bool:
        """Black as written: no light, or a literal luminance of 0."""
        luminance = _literal(_luminance(color))
        return color is None or (luminance is not None and luminance <= 0.0)

    def walk(color, eye: int, inside: frozenset[str]) -> None:
        if isinstance(color, P):
            if color.name in inside:
                return
            param = params.get(color.name)
            if param is None or not param.choices:
                fix(f"give parameter {color.name!r} lit colors as its choices")
                return
            black = [choice for choice in param.choices if dark(choice)]
            if black:
                fix(f"remove {', '.join(map(repr, black))} from parameter {color.name!r}'s choices")
            for choice in param.choices:
                if not dark(choice):
                    walk(choice, eye, inside | {color.name})
            return
        if color is None:
            unset.append(eye)
            return
        light = _luminance(color)
        try:
            reached = [v for v in _reach(light, params) if v <= 0.0]
        except _Unreal as unreal:  # XC-423
            fix(f"give parameter {light.name!r} finite numbers above 0: {_unreal_said(unreal)}"
                if isinstance(light, P) else
                f"write the background's light as a finite number above 0: "
                f"{_unreal_said(unreal)}")
            return
        except _Unbounded:
            fix(f"bound parameter {light.name!r} above 0: it has neither a two-sided range nor "
                f"numeric choices, so it can be anything")
            return
        if not reached:
            return
        if not isinstance(light, P):
            written.append(eye)
        elif params[light.name].choices:
            fix(f"remove {', '.join(f'{v:g}' for v in reached)} from parameter {light.name!r}'s "
                f"choices")
        else:
            fix(f"raise the low end of parameter {light.name!r}'s range above 0")

    for eye, background in enumerate(backgrounds):
        walk(background, eye, frozenset())

    def whose(eyes: list[int]) -> str:
        if len(backgrounds) == 1 or len(eyes) == len(backgrounds):
            return "the trial's"
        return ("the left eye's", "the right eye's")[eyes[0]]

    if unset:
        fix(f"declare {whose(unset)} background")
    if written:
        fix(f"declare {whose(written)} background lit: as written it is black")
    return " and ".join(fixes) or "declare the trial's background"


def _bare(contrast, params: dict) -> bool:
    """A contrast with no convention: a number, or a parameter whose values are numbers."""
    from wl_xcon.photometry import Contrast

    if _literal(contrast) is not None:
        return True
    if isinstance(contrast, P) and contrast.name in params:
        choices = params[contrast.name].choices
        return not (choices and all(isinstance(c, Contrast) for c in choices))
    return False


def _through(*values) -> str:
    """How a finding names the parameters a value came through, if any."""
    names = [repr(v.name) for v in values if isinstance(v, P)]
    return f" (through parameter {', '.join(names)})" if names else ""


def _light_faults(trial: Trial) -> list[Finding]:
    """Engine spec §4.12, §4.3, §7.5: every stimulus has a light, every contrast names its
    convention, and a light relative to the background has a background to be relative
    to. An invisible stimulus is not a rendering problem: the trial would score as a miss
    indistinguishable from behavior.

    **A light written as a parameter is held to these rules at each of its choices**, and
    one that offers no choices to read is refused: a check that read only literals passed
    exactly the lights the lab makes live.

    **What a light must be depends on how it is combined** (`_combined`), and an appearance
    is exempt only when every stimulus that can show it is. A window or a scotoma draws
    none of its own light (`screen.LIGHTLESS`; call 3, XC-257), so its light is held to
    none of these rules; how it is written still is (`bare-contrast`, a parameter with no
    choices to read), and its outline, which is drawn, still needs a light. A multiplying
    grating draws only its modulation, so a mean it lacks is not a light it lacks on black
    (the multiplying half of XC-256); one it declares is refused where the combination is
    (`_placement_faults`)."""
    from wl_xcon import look
    from wl_xcon.photometry import Contrast, Michelson, Weber
    from wl_xcon.screen import LIGHTLESS

    params = {p.name: p for p in trial.params}
    backgrounds = _backgrounds(trial)
    on_black = any(_black(b, params) for b in backgrounds)
    fix = _background_fix(backgrounds, params)
    combined = _combined(trial, params)
    findings: list[Finding] = []

    def found(code: str, detail: str, blocking: bool = True, accepted_in: tuple = ()) -> None:
        finding = Finding(code, detail, blocking=blocking, accepted_in=accepted_in)
        if finding not in findings:  # one parameter's choices can repeat a finding
            findings.append(finding)

    def unread(what: str, name: str) -> None:
        found("bad-block", (
            f"{what} is parameter {name!r}, which offers no choices, so its light cannot be "
            f"read; a light written as a parameter offers its lights as choices"))

    for attr in _SCREEN_LIGHTS:
        try:
            _options(getattr(trial, attr), params)
        except _Unbounded as unbounded:
            unread(f"the trial's {_light_named(attr)}", unbounded.args[0])
    for looks in _appearances(trial):
        what = kind_words(looks)
        # Only an `Outline` has a color to read: one of another kind is `_block_faults`' to
        # refuse, and one written as a parameter is read by no rule yet (XC-273).
        if isinstance(looks, look.Look) and isinstance(looks.outline, look.Outline):
            color = looks.outline.color
            try:
                if any(choice is None for choice in _options(color, params)):
                    found("unlit", f"{what}'s outline has no color{_through(color)}")
            except _Unbounded as unbounded:
                unread(f"{what}'s outline color", unbounded.args[0])
        light = _light(looks)
        if light is None:
            continue
        kind, color, contrast, mean = light
        if _bare(contrast, params):
            found("bare-contrast", (
                f"{what} gives a contrast with no convention; write it as Weber(...), "
                f"Michelson(...) or RMS(...), whose value may be a parameter (engine "
                f"spec §4.12)"))
            continue
        try:
            each = list(itertools.product(*(_options(v, params) for v in (color, contrast, mean))))
        except _Unbounded as unbounded:
            unread(f"{what}'s light", unbounded.args[0])
            continue
        # A list, not a set: a `combine` that is not a string is refused, not hashed.
        how = [combine for shown, combine in combined if shown == looks]
        if how and all(combine in LIGHTLESS for combine in how):
            continue
        # A window or a scotoma reads no mean either, so with a multiplier it is still unread.
        multiplied = _multiplied(how)
        what += _through(color, contrast, mean)
        for color, contrast, mean in each:
            if kind == "flat":
                if color is None and contrast is None:
                    found("unlit", (
                        f"{what} has no light: give it a color, such as Gray(40) for 40 "
                        f"cd/m², or a Weber contrast against a declared background"))
                if color is not None and contrast is not None:
                    found("overspecified-color", (
                        f"{what} sets an absolute colour and a contrast of {contrast}; both "
                        f"claim to set the same physical quantity. Use one"))
                if isinstance(contrast, Contrast) and not isinstance(contrast, Weber):
                    found("contrast-convention", (
                        f"{what} is one flat light, and {type(contrast).__name__} contrast "
                        f"describes a pattern about its mean; a flat light takes a color or "
                        f"a Weber contrast"))
                if isinstance(contrast, Weber) and on_black:
                    found("weber-on-black", (
                        f"{what} is a Weber contrast against the background, and an eye's "
                        f"background is or can be black; {fix} (engine spec §7.5)"))
                continue
            if contrast is None:
                found("unlit", (
                    f"{what} has no contrast, so it is its mean alone; give it "
                    f"Michelson(...)"))
            elif isinstance(contrast, Contrast) and not isinstance(contrast, Michelson):
                found("contrast-convention", (
                    f"{what} is a sine grating, drawn at a Michelson contrast in this build; "
                    f"{type(contrast).__name__} contrast for patterns arrives with the "
                    f"pattern fills (engine build A3)"))
            if mean is None and on_black and not multiplied:
                found("unlit", (
                    f"{what}'s mean is whatever is behind it, and an eye's background is "
                    f"or can be black, so it may draw nothing; {fix}, or declare its mean"))
            if (mean is not None and not isinstance(mean, P) and not _isoluminant_as_written(mean)
                    and any(mean != b for b in backgrounds)):
                found("luminance-step", (
                    f"{what}'s mean {mean} differs from the background, so a luminance step "
                    f"sits under the pattern (engine spec §4.3: always a warning)"),
                    blocking=False,
                    accepted_in=SESSION_KINDS)  # Always a warning, in every kind (N§R3).
    findings += _cone_color_faults(trial, params, on_black, fix)
    return findings


def _isoluminant_as_written(color) -> bool:
    """A cone color with no luminance step as written: a `DKL` whose `lum` is a literal 0
    (`DKL()` among them), or a `ConeContrast` changing S alone. A grating about such a mean has
    no luminance step under it, so `luminance-step` does not list one (the engine A2 plan's call
    29). One whose L and M sit at V_F,10's ratio still lists one: that ratio needs the
    calibration, which `_light_faults` does not read."""
    if isinstance(color, DKL):
        return _literal(color.lum) == 0.0
    if isinstance(color, ConeContrast):
        return _literal(color.L) == 0.0 and _literal(color.M) == 0.0
    return False


def _cone_color_faults(trial: Trial, params: dict[str, Param], on_black: bool,
                       fix: str) -> list[Finding]:
    """A cone color (`DKL`, `ConeContrast`) is a contrast about its background in cone terms, so
    **it needs a background that is lit** (engine spec §7.5; the PI, N§4 batch 3: "It must
    declare one"; A1's call 6) **and one background**: through the stereoscope, a trial whose
    eyes' backgrounds differ as written is refused one, since the same color would be two
    different lights (the engine A2 plan's call 10). One finding each, naming every carrier."""
    carriers = sorted({what for what, color in _colors(trial, params)
                       if isinstance(color, CONE_COLORS) and not what.startswith("the trial's ")})
    if not carriers:
        return []
    findings = []
    if on_black:
        findings.append(Finding("cone-color-on-black", (
            f"{'; '.join(carriers)}: a cone color is relative to the background, and an eye's "
            f"background is or can be black; {fix} (engine spec §7.5)")))
    left, right = (_backgrounds(trial) * 2)[:2]
    if trial.view == "stereoscope" and left != right:
        findings.append(Finding("cone-color-two-backgrounds", (
            f"{'; '.join(carriers)}: a cone color is relative to the background, and the two eyes' "
            f"backgrounds differ ({left} and {right}), so it would be two lights; give both eyes "
            f"one background, or write the color as an absolute light (xyY)")))
    return findings


def _parts(value, params: dict[str, Param], inside: frozenset[str] = frozenset()) -> list:
    """`value` and every block inside it, depth first, **a parameter's choices included**.
    It stops at an `Array` and at an appearance a parameter offers: `_appearances` yields
    both as appearances of their own, so descending would report a fault in one twice. It
    stops too at a parameter it is already inside, whose choices it is walking already;
    `_self_referring` refuses that parameter, once (XC-263)."""
    from wl_xcon.task import Appearance

    if isinstance(value, P):
        if value.name in inside:
            return []
        param = params.get(value.name)
        return [
            part
            for choice in (param.choices if param is not None else ())
            if not isinstance(choice, Appearance)
            for part in _parts(choice, params, inside | {value.name})
        ]
    if not dataclasses.is_dataclass(value):
        return []
    found = [value]
    if isinstance(value, Array):
        return found
    for f in dataclasses.fields(value):
        found.extend(_parts(getattr(value, f.name), params, inside))
    return found


def _self_referring(params: dict[str, Param]) -> list[str]:
    """Every parameter whose choices name it, directly or through other parameters'
    choices (XC-263). It has no value a trial could bind, since each would hold itself, and
    a walk that follows a parameter into its choices would follow it round forever: those
    walks stop where they meet a name they are inside, and it is refused here."""
    named = {name: {ref.name for ref in _iter_param_refs(param.choices)}
             for name, param in params.items()}
    found = []
    for name in named:
        seen: set[str] = set()
        frontier = list(named[name])
        while frontier:
            other = frontier.pop()
            if other == name:
                found.append(name)
                break
            if other not in seen:
                seen.add(other)
                frontier.extend(named.get(other, ()))
    return found


def _area(points) -> float | None:
    """The area a closed outline through `points` encloses (the shoelace formula), or
    `None` when a point is not a pair of literal numbers."""
    if not all(isinstance(point, (tuple, list)) and len(point) == 2
               and all(_is_number(c) for c in point) for point in points):
        return None
    ring = list(points)
    return abs(sum(x0 * y1 - x1 * y0
                   for (x0, y0), (x1, y1) in zip(ring, ring[1:] + ring[:1]))) / 2.0


def _block_faults(trial: Trial) -> list[Finding]:
    """Degenerate values in what is drawn, refused here so the drawer never meets them:
    a size is a positive full width, a contrast stays inside its convention, a light is
    not negative, a ring's inside is inside it, a shape has enough points (engine spec
    §4.2, §5.2). In the stimuli and in the backgrounds.

    **Each rule holds at every value a parameter can take**, each choice or both ends of its
    range, as check 8 measures a position; a parameter in one of these fields that offers
    neither cannot be bounded, and is refused rather than passed (engine A1 final review).

    **And every value is of its field's kind** (XC-245, XC-264, XC-265): a number where a
    number belongs, a color where a light does, an appearance where a stimulus's looks do,
    and a shape, a fill, an edge or an outline where a `Look`'s are, each choice of a
    parameter included; an array's set size and target index a whole number, its ring radius
    a finite number, and a polygon's sides a whole number (XC-273). A value of another kind
    passed every rule above unread, and `resolve` met it first. A parameter whose choices name
    it is refused too (XC-263)."""
    from wl_xcon import look
    from wl_xcon.photometry import Michelson, Weber
    from wl_xcon.screen import LIGHTLESS
    from wl_xcon.task import Annulus, Appearance, Polygon

    params = {p.name: p for p in trial.params}
    findings: list[Finding] = []

    def bad(detail: str) -> None:
        finding = Finding("bad-block", detail)
        if finding not in findings:  # one parameter, or one block, met twice
            findings.append(finding)

    def values(part, attr: str, size: bool = False) -> list[tuple[float, str]]:
        """Each number `part.attr` can be, with how to say it ("Disc.size is 0", "Disc.size
        can be -1 (parameter 's')"); a parameter that cannot be bounded is refused here. **An
        infinite size** (`size`) names the whole screen's shape (the review's m4; the PI's item 2
        of 2026-11-07, kept a refusal): a disc of infinite size drew as a light over the whole
        screen, which `look.WholeScreen()` says."""
        raw = getattr(part, attr)
        name = f"{type(part).__name__}.{attr}"
        try:
            reached = _reach(raw, params)
        except _Unreal as unreal:
            _, value = unreal.args
            whole = (_WHOLE_SCREEN if size and _literal(value) == math.inf else "")
            bad(f"{name} can be {_said(value)} (parameter {raw.name!r}), which is not a finite "
                f"number{whole}" if isinstance(raw, P) else
                f"{name} is {_said(value)}, which is not a finite number{whole}")
            return []
        except _Unbounded as unbounded:
            bad(f"{name} is parameter {unbounded.args[0]!r}, which has neither a two-sided "
                f"range nor numeric choices, so it cannot be bounded")
            return []
        if isinstance(raw, P):
            return [(v, f"{name} can be {v:g} (parameter {raw.name!r})") for v in reached]
        return [(v, f"{name} is {v:g}") for v in reached]

    def first(pairs, fails) -> None:
        """Refuse the first value that fails, with what it says."""
        for v, said in pairs:
            if fails(v):
                bad(said)
                return

    def kind(what: str, raw, fits, noun: str, say=repr) -> None:
        """Refuse the first value `raw` can hold that is not `noun`: a literal, or each
        choice of a parameter (one offering none is refused where the field is read), each said
        by `say`."""
        if isinstance(raw, P):
            offered = params[raw.name].choices if raw.name in params else ()
            pairs = [(c, f"{what} can be {say(c)} (parameter {raw.name!r})") for c in offered]
        else:
            pairs = [(raw, f"{what} is {say(raw)}")]
        first([(v, f"{said}, not {noun}") for v, said in pairs], lambda v: not fits(v))

    def light(v) -> bool:
        return v is None or isinstance(v, Color)

    def absolute(v) -> bool:
        return v is None or isinstance(v, (Gray, xyY))

    def shown(what: str, looks) -> None:
        """An appearance: a parameter offering none is refused, as one of another kind is."""
        if isinstance(looks, P) and not (looks.name in params and params[looks.name].choices):
            bad(f"{what} is parameter {looks.name!r}, which offers no appearances as choices")
        else:
            kind(what, looks, lambda v: isinstance(v, Appearance), "an appearance")

    lightless = [looks for looks, how in _combined(trial, params) if how in LIGHTLESS]
    for circular in _self_referring(params):
        bad(f"parameter {circular!r} refers to itself: one of its choices names it, directly or "
            f"through another parameter's choices, so it has no value a trial could bind")
    for _, action in actions_of(trial):
        if isinstance(action, Show):
            shown(f"{action.stimulus.name!r}'s appearance", action.stimulus.looks)
        elif isinstance(action, Update) and "looks" in action.changes():
            shown(f"{action.stimulus!r}'s appearance", action.looks)
    blocks = [part for looks in _appearances(trial) for part in _parts(looks, params)]
    for attr in _SCREEN_LIGHTS:
        blocks += _parts(getattr(trial, attr), params)
        kind(f"the trial's {_light_named(attr)}", getattr(trial, attr), absolute,
             "an absolute light, Gray or xyY: the whole screen with nothing on it"
             if attr == "between" else
             "an absolute light, Gray or xyY: what a contrast or a cone color is relative to")
    for part in blocks:
        name = type(part).__name__
        for f in dataclasses.fields(part):
            raw = getattr(part, f.name)
            if f.name in _NUMBERS:
                kind(f"{name}.{f.name}", raw,
                     lambda v, f=f: _is_number(v) or (v is None and f.default is None), "a number")
            if f.name in _LIGHTS and not isinstance(part, ColorSetLight):
                kind(f"{name}.{f.name}", raw, light, "a color")
            if f.name in _SIZES:
                first([(v, f"{said}; a size is a positive full width in degrees")
                       for v, said in values(part, f.name, size=True)], lambda v: v <= 0.0)
        if isinstance(part, Array):
            for attr in ("looks", "among"):
                shown(f"Array.{attr}", getattr(part, attr))
            # **Its set size and target index are whole numbers, its ring radius a finite number
            # of degrees** (XC-273), as written and among a setting's choices: a word made
            # `check()` raise, `n=3.5` drew 3 objects (`Array.positions` reads it through `int`),
            # and the array checks read none of these (`_counted`).
            for attr in ("n", "target"):
                kind(f"Array.{attr}", getattr(part, attr), _whole_number, "a whole number", _said)
            kind("Array.radius", part.radius, _finite, "a finite number of degrees", _said)
            # **Its target's place** (`task.Array.place`; the drawings' try-out revision): a
            # place, "any" or "chosen", as written or among a place setting's choices; and its
            # target then a setting, which the place a trial draws is written to.
            if part.place is not None:
                place = part.place
                if isinstance(place, P) and not (place.name in params
                                                 and is_place(params[place.name])):
                    offered = tuple(params[place.name].choices) if place.name in params else ()
                    bad(f"Array.place is parameter {place.name!r}, which is no place setting "
                        f"(its choices {offered!r}); a place setting's choices are exactly "
                        f"{' and '.join(map(repr, PLACES))} (`task.is_place`)")
                else:
                    kind("Array.place", place, lambda v: isinstance(v, str) and v in PLACES,
                         f"a place, {' or '.join(map(repr, PLACES))}")
                if not isinstance(part.target, P):
                    bad(f"Array.target is {_said(part.target)} on an array whose place is set "
                        f"(Array.place): it names its target's position by a setting, which the "
                        f"place each trial draws is written to")
        if isinstance(part, Michelson):
            first([(v, f"{said}, outside [0, 1]") for v, said in values(part, "value")],
                  lambda v: not 0.0 <= v <= 1.0)
        if isinstance(part, Weber):
            first([(v, f"{said}: below -1 asks for negative light")
                   for v, said in values(part, "value")], lambda v: v < -1.0)
        if isinstance(part, Gray):
            first([(v, f"{said}: negative light") for v, said in values(part, "cd_m2")],
                  lambda v: v < 0.0)
        if isinstance(part, ColorSetLight):
            # Its `color` was held to its set's names when it was made; its share of the set's
            # luminance is a number, 0 or above (the pop-out search plan, Task 2).
            kind(f"{name}.fraction", part.fraction, _is_number, "a number")
            first([(v, f"{said}: negative light") for v, said in values(part, "fraction")],
                  lambda v: v < 0.0)
            # Its set's luminance at full, where it names one: a number of cd/m² above 0, or a
            # setting of them (the pop-out search build's fix round).
            if part.luminance is not None:
                kind(f"{name}.luminance", part.luminance, _is_number, "a number")
                first([(v, f"{said}: a color set's luminance is a number of cd/m² above 0")
                       for v, said in values(part, "luminance")], lambda v: v <= 0.0)
            # Its saturation, a fraction of the way from the set's apex to its color, 0 to 1 (the
            # console settings design's §6): hard at both ends, as a fraction is.
            kind(f"{name}.saturation", part.saturation, _is_number, "a number")
            first([(v, f"{said}: a saturation is a fraction of the way from the set's apex, "
                    f"0 to 1") for v, said in values(part, "saturation")],
                  lambda v: not 0.0 <= v <= 1.0)
        if isinstance(part, xyY):
            for attr in ("x", "y", "Y"):
                # Bounded here; whether the panel makes each value is `_color_faults`' test.
                values(part, attr)
        if isinstance(part, CONE_COLORS):
            for field in dataclasses.fields(part):
                # Bounded here, as an `xyY`'s are; whether the panel makes each is `_color_faults`'.
                values(part, field.name)
        if isinstance(part, (look.Ring, Annulus)):
            inner, outer = values(part, "inner"), values(part, "outer", size=True)
            first(inner, lambda v: v < 0.0)
            if inner and outer and max(inner)[0] >= min(outer)[0]:
                bad(f"{name}'s inner diameter is not inside its outer: {max(inner)[1]}, "
                    f"{min(outer)[1]}")
        if isinstance(part, (look.RegularPolygon, Polygon)):
            # A whole number (XC-273): `sides=3.5` drew a triangle (`exact` reads it through `int`).
            first([(v, f"{said}; a polygon has a whole number of sides, at least 3")
                   for v, said in values(part, "sides")], lambda v: v < 3 or not v.is_integer())
        if isinstance(part, look.Vertices):
            if len(part.points) < 3:
                bad(f"Vertices has {len(part.points)} points; a polygon has at least 3")
            elif (area := _area(part.points)) is not None and area < 1e-12:
                bad(f"Vertices through {part.points} encloses no area: its points lie on one "
                    f"line, or its outline goes back over itself")
        if isinstance(part, look.Path) and len(part.points) < 2:
            bad(f"Path has {len(part.points)} point; a line has at least 2")
        if isinstance(part, look.Edge) and part.applies not in (None, *look.EDGE_APPLIES):
            bad(f"{name} applies to {part.applies!r}; one of {', '.join(look.EDGE_APPLIES)}")
        if isinstance(part, look.SineGrating):
            first([(v, f"{said}; tf is a speed in cycles per second, and `direction` says "
                       f"which way the bars move (engine spec §5.1)")
                   for v, said in values(part, "tf")], lambda v: v < 0.0)
        if isinstance(part, look.Look):
            # A block where its block belongs: `resolve` reads each as one, and met a value of
            # another kind first, as a bare TypeError (`check` itself, for an outline).
            kind("Look.shape", part.shape, lambda v: isinstance(v, look.Shape),
                 "a shape, such as look.Circle(size=1.0)")
            kind("Look.fill", part.fill, lambda v: isinstance(v, look.Fill),
                 "a fill, such as look.Flat(color=Gray(40.0))")
            kind("Look.edge", part.edge, lambda v: isinstance(v, look.Edge),
                 "an edge, such as look.Hard()")
            kind("Look.outline", part.outline, lambda v: v is None or isinstance(v, look.Outline),
                 "an outline, such as look.Outline(width=0.05, color=Gray(40.0)), or None")
            try:
                fills = _options(part.fill, params)
            except _Unbounded as unbounded:
                bad(f"the Look's fill is parameter {unbounded.args[0]!r}, which offers no "
                    f"choices, so its drift direction cannot be read")
                fills = []
            for fill in fills:
                if isinstance(fill, look.SineGrating) and fill.direction is not None:
                    _direction_faults(part, fill, params, bad)
                # One light has no contrast of its own to fade, and the drawer would fade its
                # opacity instead: the same light over the background, a different one over
                # another stimulus (call 2, XC-249).
                if isinstance(fill, look.Flat) and getattr(part.edge, "applies", None) == "contrast":
                    bad(f"{type(part.edge).__name__}.applies is 'contrast' on a flat fill: a flat "
                        f"light's edge fades its light, so `applies` is \"opacity\" (or left "
                        f"unset); \"contrast\" applies to a pattern")
            # A window or a scotoma draws no light, so has no contrast for its edge to shape:
            # the edge shapes what shows through it, whatever the fill (call 5).
            if getattr(part.edge, "applies", None) == "contrast" and any(
                    part == shown for shown in lightless):
                bad(f"{type(part.edge).__name__}.applies is 'contrast' on a window or a scotoma: "
                    f"it draws no light of its own, so its edge shapes what shows through it and "
                    f"`applies` is \"opacity\" (or left unset)")
    return findings


def _direction_faults(looks, grating, params: dict[str, Param], bad) -> None:
    """A grating's drift `direction` is across its bars: orientation + 90 or + 270 degrees
    (engine spec §5.1; PI, 2026-10-07). Every (orientation, direction) pair the two fields
    can take is held to it. A range names directions that are not across the bars, and one
    cannot be checked against a fixed direction, so either must offer choices."""
    direction, orientation = grating.direction, looks.orientation

    def choices(value, what: str, why: str) -> list[float] | None:
        try:
            if not isinstance(value, P):
                return _reach(value, params)
            offered = params[value.name].choices if value.name in params else ()
            if not offered or not all(_is_number(c) for c in offered):
                bad(f"{what} is parameter {value.name!r}, which offers no numeric choices; {why}")
                return None
            return _floats(offered, value.name)
        except _Unreal as unreal:  # XC-423: `float(10**400)` raised out of `check()`
            name, number = unreal.args
            bad(f"{what} is parameter {name!r}, which can be {_said(number)}, not a finite number; "
                f"give {name!r} finite numbers" if name is not None
                else f"{what} is {_said(number)}, not a finite number")
            return None

    directions = choices(direction, "SineGrating.direction", (
        "a range names directions that are not across the bars, so offer choices such as "
        "(orientation + 90, orientation + 270)"))
    orientations = choices(orientation, "the grating's orientation", (
        "a range cannot be checked against a fixed direction, so offer choices, or leave "
        "`direction` out to drift toward orientation + 90"))
    def shown(direction: float) -> str:
        """From 0° to 360° as printed (`shown_direction`; the PI, 2026-10-30)."""
        printed = float(f"{shown_direction(direction):g}")
        return f"{shown_direction(printed):g}"

    for o in orientations or []:
        for d in directions or []:
            if abs(math.sin(math.radians(d - (o + 90.0)))) > 1e-9:
                bad(f"a grating with orientation {o:g} cannot drift toward {shown(d)} degrees: "
                    f"that is not across its bars. Write direction={shown(o + 90)} or "
                    f"{shown(o + 270)}, or leave `direction` out to drift toward {shown(o + 90)}")
                return


# --- Arrays ----------------------------------------------------------------


def _whole(value: float) -> float:
    """A count or an index as the run reads it (`int`, as `Array.positions` and
    `ObjectWindows.expand` do), and one without end as it is (`_span`)."""
    return value if math.isinf(value) else int(value)


def _whole_number(value: object) -> bool:
    """Whether `value` is a finite whole number, never a `bool`: 4 or 4.0, never 4.5, an infinity
    or a word. What an array's set size and target index are (`_block_faults`; XC-273)."""
    return _finite(value) and float(value).is_integer()


def _counted(value: object) -> bool:
    """**Whether the array checks read an array's set size, target index or ring radius**: a
    setting, read over its declared range or its choices (`_span`, failing closed), or a literal
    finite number. Any other literal -- a word, `None`, an infinity, a NaN, an integer past a
    float's range -- is refused by its kind (`_block_faults`; XC-273) and read by none of them, so
    none says of it what it is not (an array of "as few as 0 objects", a ring of 0° or of NaN),
    and none raises on it (`_whole` of a NaN does)."""
    return isinstance(value, P) or _finite(value)


def _declared_window_names(trial: Trial) -> set[str]:
    """Window names a task has, including every one an array generates.

    An array's objects are named `<of>.<i>` and are as declared as anything an author
    typed -- the whole point is that the author cannot type them, because how many
    there are is not known until a trial runs. Each the task names is declared when its
    index is below the most objects the set size can reach (`_span`), any index when it has
    no highest. **Only the ones the task names are listed**: listing every index up to the
    highest set size made a value sent past its range cost as many names as it is large,
    in the widened check run between two trials (Task 10's review, fix round 2).

    **Over every array a `Show` or an `Update` gives** (`task.array_actions`), as written or among a
    setting's choices: since XC-402 an array's object windows follow an `Update` that changes it,
    so an object only an `Update`'s array has is scored, and was refused as undeclared while this
    read only a `Show`'s array (XC-411).
    """
    params = {p.name: p for p in trial.params}
    most: dict[str, float] = {}
    for _, name, _, array in array_actions(trial):
        reach = _whole(_span(array.n, params, 0.0)[1]) if _counted(array.n) else math.inf
        most[name] = max(most.get(name, reach), reach)
    named = set(_window_refs(trial.states))
    names: set[str] = set()
    for window in trial.windows:
        if isinstance(window, ObjectWindows):
            names |= {f"{window.of}.target", f"{window.of}.distractor"}
            if window.of in most:
                names |= {name for name in named
                          if (index := _object_index(name, window.of)) is not None
                          and index < most[window.of]}
        else:
            names.add(window.name)
    return names


def _object_index(name: str, of: str) -> int | None:
    """The index of the object of array `of` that `name` names, exactly as
    `ObjectWindows.expand` names it (`<of>.<i>`), or `None` for any other name: `search.05`
    names no window a trial has."""
    suffix = name[len(of) + 1:] if name.startswith(f"{of}.") else ""
    if not suffix.isdecimal() or suffix != str(int(suffix)):
        return None
    return int(suffix)


def _coupling(trial: Trial) -> dict[str, object]:
    """Which stimulus each window scores, generated families included."""
    scores: dict[str, object] = {}
    for name in _declared_window_names(trial):
        scores[name] = None
    for window in trial.windows:
        if isinstance(window, ObjectWindows):
            for name in list(scores):
                if name.startswith(f"{window.of}."):
                    scores[name] = window.of
        else:
            scores[window.name] = window.on
    return scores


def _array_faults(trial: Trial) -> list[Finding]:
    """An array's target must be one of its objects, for every legal setting.

    Set size and target index are both live parameters, so an experimenter can put
    the target at position 6 of a four-object array between one trial and the next.
    Reasoning over declared ranges is the only way to catch that before it is a
    session rather than a load.

    Each is read over its declared range or its choices (`_span`). **A side either leaves
    undeclared cannot be proved inside the array**, so it gives this finding, saying so (Task
    10's review, fix round 2): a set size with no lowest can be no objects, and a target
    index with no highest past any, or with no lowest below 0, where the target window is
    never one of the objects. Read as 0, either passed at load and widened past its bound. The
    sentence then names the setting and the fix (`_open_sides`; the PI kept this refusal on
    2026-10-14, the final review's I4). A set size with no highest is refused too, by
    `_unbounded_set_sizes`.

    **Every array a `Show` or an `Update` gives** (`task.array_actions`), as written or among a
    setting's choices: since XC-402 an array's windows follow an `Update` that changes it, and
    a run builds each one's windows before its first frame, where a target outside the objects
    raises (the XC-402 review, I1).
    """
    params = {p.name: p for p in trial.params}
    findings: list[Finding] = []
    for state, name, updated, looks in array_actions(trial):
        if not (_counted(looks.n) and _counted(looks.target)):
            continue  # refused by its kind (`_block_faults`; XC-273)
        if looks.place is not None:
            # **A placed target is always one of the objects** (`task.Array.place`; the PI,
            # 2026-11-28): "any" is drawn among them, and a chosen position past the ring falls
            # back to "any", warned at the values (`_past_ring`), never refused.
            continue
        lowest_n = _whole(_span(looks.n, params, 0.0)[0])
        lowest_t, highest_t = (_whole(v) for v in _span(looks.target, params))
        if lowest_t < 0 or highest_t >= lowest_n:
            index = (f"reaching {highest_t}" if math.isfinite(highest_t)
                     else "with no declared highest")
            if math.isinf(lowest_t):
                index += " that can be below 0, its lowest undeclared"
            findings.append(
                Finding(
                    "target-outside-array",
                    f"state {state!r} "
                    + (f"updates {name!r} to an array" if updated else "shows an array")
                    + f" of as few as {lowest_n} objects "
                    f"with a target index {index}; the target must be "
                    f"one of the objects for every setting the console allows, not "
                    f"only the one it has today"
                    + _open_sides(((looks.n, ("lowest",)),
                                   (looks.target, ("lowest", "highest"))), params),
                )
            )
    return findings


def _unbounded_set_sizes(trial: Trial) -> list[Finding]:
    """**A set size declared with no highest is refused at load** (the PI, 2026-10-14, asked of
    "how many items the array has" missing a limit: "Refuse at load"; the final review's I4):
    it can be any number a console sends, inside its range, so the checks widened to a value past
    its highest never run (`beyond_range`, `_overlapping_objects`), and a run builds every object
    and its window before a trial's first frame, so a large enough set size stalls it, a stop, a
    pause and the out-of-cage limit unheard (the final fix wave's concern 1). One declared by
    choices that are all finite numbers has a highest; one with a choice that is no finite number
    has none, failing closed (`_span`). A set size with no lowest is `_array_faults`' to name."""
    params = {p.name: p for p in trial.params}
    findings: list[Finding] = []
    for name, array in _shown_arrays(trial):
        if not isinstance(array.n, P) or array.n.name not in params:
            continue  # a literal is its own highest; an undeclared setting is refused at load
        if math.isfinite(_span(array.n, params, 0.0)[1]):
            continue
        # The fix: the missing limit, or, for choices, a choice that is a finite number (the
        # final re-review's m7).
        fix = (f"; {array.n.name!r} offers a choice that is no finite number; give every choice "
               f"as a finite number" if params[array.n.name].choices
               else _open_sides(((array.n, ("highest",)),), params))
        findings.append(Finding("unbounded-set-size", (
            f"array {name!r} can be shown with any number of objects: its set size has no "
            f"declared highest, so a console can send one too large to draw, and a run builds "
            f"every object and its window before a trial's first frame, where a large enough set "
            f"size stalls it, a stop, a pause and the out-of-cage limit unheard" + fix)))
    return findings


def _open_sides(values: tuple, params: dict[str, Param]) -> str:
    """A refusal's last clause naming each setting among `values` -- `(value, sides)`, the sides
    of its range the refusal turns on -- that declares a range and leaves one of those sides
    open, and the fix: "; 'ti' declares no lowest; declare both limits", or "" for none. The PI
    kept these refusals at load (2026-10-14, the final review's I4: "The task author adds the
    missing limit, a one-line fix")."""
    said: dict[str, list[str]] = {}
    for value, sides in values:
        param = params.get(value.name) if isinstance(value, P) else None
        if param is None or param.choices:
            continue
        bounds = {"lowest": param.low, "highest": param.high}
        for side in sides:
            if not _finite(bounds[side]) and side not in said.get(value.name, []):
                said.setdefault(value.name, []).append(side)
    return "".join(f"; {name!r} declares no {' or '.join(sides)}"
                   for name, sides in said.items()) + ("; declare both limits" if said else "")


# --- Stereograms -----------------------------------------------------------


def _stereogram_faults(trial: Trial) -> list[Finding]:
    """A stereogram is a relationship between two images, so it needs both.

    Its correlation is read over its declared range or its choices (`_span`): **a side it
    leaves undeclared reaches past -1 or +1**, so it gives `impossible-correlation`, saying
    so, naming the setting and the fix (`_open_sides`; the PI kept this refusal on 2026-10-14,
    the final review's I4); read as 0, it passed at load and widened past its bound (Task 10's
    review, fix round 2).
    """
    params = {p.name: p for p in trial.params}
    findings: list[Finding] = []
    for state, action in actions_of(trial):
        stimulus = getattr(action, "stimulus", None)
        looks = getattr(stimulus, "looks", None)
        if not isinstance(looks, RDS):
            continue
        low, high = _span(looks.correlation, params)
        if low < -1.0 or high > 1.0:
            reached = [f"{v:g}" for v, out in ((low, low < -1.0), (high, high > 1.0))
                       if out and math.isfinite(v)]
            said = [f"reaches {' and '.join(reached)}"] if reached else []
            said += [f"has no declared {side}" for v, side in ((low, "lowest"), (high, "highest"))
                     if math.isinf(v)]
            findings.append(
                Finding(
                    "impossible-correlation",
                    f"state {state!r} shows a stereogram whose correlation "
                    f"{' and '.join(said)}; correlation runs from -1 "
                    f"(anticorrelated) through 0 (uncorrelated) to +1. A value "
                    f"outside that is not a stronger stimulus, it is not a stimulus"
                    + _open_sides(((looks.correlation, ("lowest", "highest")),), params),
                )
            )
        if getattr(stimulus, "eye", "both") != "both":
            # A warning, not a refusal (XC-352's A11; the PI, 2026-10-11): a monocular control
            # is the experimenter's to choose; the warning says what its trials are not.
            findings.append(
                Finding(
                    "monocular-stereogram",
                    f"state {state!r} shows a stereogram to the "
                    f"{stimulus.eye} eye only; with one eye there is no disparity, only a "
                    f"field of random dots, so these trials are not a disparity condition and "
                    f"are not to be analyzed as one (the task, which each run names by its "
                    f"content hash, says which eye)",
                    blocking=False,
                    accepted_in=SESSION_KINDS,
                )
            )
    return findings


# --- Which eye ---------------------------------------------------------------

EYES = ("both", "left", "right")


def _eye_faults(trial: Trial) -> list[Finding]:
    """Per-eye criteria must name an eye, and must name one that can see.

    A window scoring the eye a stimulus is *not* shown to runs, records, and aborts
    every trial for a reason invisible in the data: the animal was doing the task
    perfectly with the eye nobody scored. **A warning, not a refusal** (XC-352's A10; the
    PI, 2026-10-11), saying so; an eye that is not one of `EYES` is still refused.
    """
    findings: list[Finding] = []
    shown_to = {
        action.stimulus.name: getattr(action.stimulus, "eye", "both")
        for _, action in actions_of(trial)
        if isinstance(action, Show)
    }
    for window in trial.windows:
        eye = window.eye
        name = getattr(window, "name", None) or f"{window.of}.*"
        if eye not in EYES:
            findings.append(
                Finding(
                    "unknown-eye",
                    f"window {name!r} scores eye {eye!r}; it must be one of "
                    f"{', '.join(EYES)}. An unrecognised eye is not a criterion, "
                    f"it is a guard that is silently never true",
                )
            )
            continue
        on = getattr(window, "on", None)
        if not isinstance(on, str):
            continue
        stimulus_eye = shown_to.get(on)
        if stimulus_eye is None or stimulus_eye == "both" or eye == "both":
            continue
        if stimulus_eye != eye:
            findings.append(
                Finding(
                    "wrong-eye-criterion",
                    f"window {name!r} scores the {eye} eye against stimulus "
                    f"{on!r}, which is shown only to the {stimulus_eye} eye; the "
                    f"animal can do the task perfectly with the seeing eye and fail every "
                    f"trial, for a reason the data will not show",
                    blocking=False,
                    accepted_in=SESSION_KINDS,
                )
            )
    return findings


# --- Reasoning over the whole parameter space ---------------------------------
#
# A task with live parameters is not one configuration, it is a space of them. A
# check against current values proves the task happens not to be broken today; a
# check against declared ranges proves an experimenter cannot break it from the
# console between two trials **with any value inside them**. Since XC-352's D2 a
# console can send a value outside its range too, and that value is checked again
# with the ranges widened to it (`beyond_range`).


#: One place a window's center can be (`_places`): its two values as intervals, whether they are an
#: eccentricity and a direction, and for a window placed by a whole-point setting the words naming it.
_Place = tuple[list[tuple[float, float]], list[tuple[float, float]], bool, str]


class _Approach(NamedTuple):
    """What `_approach` finds of two windows: the least `gap` between their centers, the greatest
    `reach` their radii sum to (`None` where a radius is no number: nothing to compare), the
    `overlapping` combinations of choices as words, nearest first, how many `combinations` of
    whole-point choices were compared (0 where neither window is placed by a whole-point setting),
    the `settings` that place the windows, and whether the combinations are `paired` (both windows
    placed by settings) or are one setting's choices against a literal."""

    gap: float
    reach: float | None
    overlapping: list[str]
    combinations: int
    settings: tuple[str, ...] = ()
    paired: bool = False


def _approach(
    a: Window, b: Window, params: dict[str, Param],
    places: "dict[str, list[_Place]] | None" = None,
) -> _Approach:
    """Least possible centre separation, greatest possible summed radius (`_span`), and **which
    choices bring the windows together**.

    **Each centre is the regions it can be in** (`_centres`): a coordinate given by choices is
    each choice, a point, and one given by a range is that interval, so a window at x -10° or
    10° is never at 0 (the final review's I2: read as the interval between them, it was said to
    come within 0.00° of a window at the centre, and a value sent past its range that made the
    two truly collide was then the same pair only larger, a warning). The corners of the ranges
    alone were wrong whenever the ranges overlap on an axis (Task 10's review, I2): a target
    window over x 0-16° and y ±8° sits on a fixation window at the center at (0, 0), while every
    corner is 8° or more from it. Settings shared between the axes or the windows are read as
    independent, which can only make the separation smaller: a warning, never a pass.

    **The separation is true visual angle, where the centers are** (the PI, 2026-10-19), as a
    window holds gaze (`gaze.Tracked.in_window`), a center written as a `Polar` read as every
    eccentricity and direction its values allow: the least over every pair of regions, searched
    without crossing forty choices an axis into 2.5 million pairs (the final re-review's m4;
    `geometry.least_separation_deg`). Per axis, the hypotenuse of the gaps misread it off the
    axes: windows at (25°, 0°) and (25°, 4.2°) are 3.81° apart, not 4.2°. A whole position as
    one setting (`at=P("pos")`) is read over every choice it offers (XC-156; `_places`), each a
    point, as a window whose coordinates are settings is read over theirs: a pairing of the two
    windows' choices is compared whole, never a coordinate of one choice with a coordinate of
    another, which no choice offered, and every pairing is compared, not choice i of one with choice i
    of the other; **except two windows placed by one setting**, which hold one choice at a time and are
    compared choice by choice. **Every pairing that comes within the radii is named** (`overlapping`, as words in
    the review report's: eccentricity and direction first), the window placed by a literal left out
    of it. Choices that are no position, and a window with none left, a literal that is no position,
    a literal radius that is no finite number, and a radius setting's choice that is none, and a
    window whose radius setting offers no other, are left out (`bad-placement` refuses each,
    `_position_kind_faults`; `_radius`, XC-426): this check never raises on them. `places` holds
    each window's places already made, by name, so that a check making many comparisons builds
    them once."""
    def built(window: Window) -> "list[_Place]":
        if places is None:
            return _places(window, params)
        if window.name not in places:
            places[window.name] = _places(window, params)
        return places[window.name]

    radii = [_radius(window.radius, params) for window in (a, b)]
    reach = None if None in radii else sum(radii)
    first, second = built(a), built(b)
    named = any(place[3] for place in first + second)
    # Two windows at one setting hold one choice between them at a time: choice by choice, never
    # across choices, which no moment has (a window at each of two places never happens).
    same = isinstance(a.at, P) and isinstance(b.at, P) and a.at.name == b.at.name
    pairs = zip(first, second) if same else itertools.product(first, second)
    best, found, count = math.inf, [], 0
    for one, two in pairs:
        count += 1
        gap = least_separation_deg(one[0], one[1], two[0], two[1],
                                   polar_a=one[2], polar_b=two[2])
        best = min(best, gap)
        if reach is not None and named and gap < reach:
            found.append((gap, " with ".join(said for said in (one[3], two[3]) if said)))
    found.sort(key=lambda item: item[0])
    settings = tuple(dict.fromkeys(w.at.name for w in (a, b) if isinstance(w.at, P)))
    return _Approach(best, reach, [said for _, said in found], count if named else 0,
                     settings, isinstance(a.at, P) and isinstance(b.at, P))


def _radius(radius: object, params: dict[str, Param]) -> float | None:
    """The greatest a window's radius can be: a literal itself, the greatest choice of a setting
    that is a finite number, or the highest of a setting's range (`_span`; without end where it
    declares none). **A choice that is no finite number is left out** (XC-426), as `_places`
    leaves out a choice that is no position: `_position_kind_faults` refuses it, and read through
    `_span` it made the overlap sentence say a setting that declares its choices "has no declared
    highest". `None` for a literal that is no finite number and a setting none of whose choices
    is one, both refused there too: nothing to compare."""
    if not isinstance(radius, P):
        return float(radius) if _finite(radius) else None
    param = params.get(radius.name)
    if param is not None and param.choices:
        offered = [float(choice) for choice in param.choices if _finite(choice)]
        return max(offered) if offered else None
    return _span(radius, params, 0.0)[1]


def _places(window: Window, params: dict[str, Param]) -> "list[_Place]":
    """Each place a window's center can be (`_Place`), built once: the two values of `_centers` as
    intervals (`_intervals`), and for a window placed by a whole-point setting (`at=P("pos")`,
    XC-156) one place for each of its choices that is a position, with the words naming the window,
    the choice and the setting (else `""`). A choice that is no position (`task.is_point`, finite)
    is left out, as is any choice of a setting with none (a free value) or not declared; and a
    literal of no shape the check reads, or with a part that is no finite number, gives none. All
    are refused elsewhere (`_position_kind_faults`), and this check never raises on them."""
    at = window.at
    if isinstance(at, P):
        declared = params.get(at.name)
        places = []
        for choice in (declared.choices or ()) if declared is not None else ():
            if is_point(choice) and all(_real(n) for n in _parts_of(choice)):
                first, second, polar = _centers(choice)
                places.append((_intervals(float(first), params), _intervals(float(second), params),
                               polar, f"{window.name!r} at {_said(choice)}"))
        return places
    if isinstance(at, Polar) or (isinstance(at, (tuple, list)) and len(at) == 2):
        first, second, polar = _centers(at)
        if all(isinstance(part, P) or _finite(part) for part in (first, second)):
            return [(_intervals(first, params), _intervals(second, params), polar, "")]
    return []


def _centers(at: object) -> tuple[object, object, bool]:
    """A window's center as two values and whether they are an eccentricity and a direction
    (a `Polar`) rather than a per-axis pair."""
    if isinstance(at, Polar):
        return at.eccentricity, at.direction, True
    x, y = at
    return x, y, False


def _intervals(
    value: object, params: dict[str, Param], least: float = -math.inf
) -> list[tuple[float, float]]:
    """The values a number can be, as intervals: a literal, or each choice of a setting, a point;
    a range one interval (`_span`, with its `least`). Choices that are not all finite numbers are
    read as `_span` reads them, failing closed. Read by `_places` for a window's
    coordinate (the final review's I2) and by `_overlapping_objects` for a ring (the final
    re-review's m1): a coordinate or a ring of -10° or 10° is never 0."""
    param = params.get(value.name) if isinstance(value, P) else None
    if param is not None and param.choices and all(_finite(c) for c in param.choices):
        return [(float(c), float(c)) for c in param.choices]
    return [_span(value, params, least)]


#: The most choices of a whole-point setting a finding names, and the most combinations where both
#: windows are placed by settings (each names two positions); the rest are counted.
_NAMED = 3
_NAMED_PAIRED = 2


def _which(found: _Approach) -> str:
    """The choices of a whole-point setting that overlap, for the finding's sentence, nearest first:
    ` (4 of 64 combinations overlap, by settings 'a' and 'b': X with Y; Z with W, and 2 more)`, each
    position in the review report's words in full (`_said`: eccentricity and direction first, with
    (x, y) beside them; STE-29). A choice where one window is placed by a setting and the other by a
    literal, a combination where both are; "1 choice overlaps", "1 of 3 choices overlaps",
    "2 of 3 choices overlap". Two combinations are named, or three choices, the rest counted.
    Nothing where neither window is placed by a setting."""
    if not found.combinations:
        return ""
    unit = "combination" if found.paired else "choice"
    shown = _NAMED_PAIRED if found.paired else _NAMED
    count = len(found.overlapping)
    total = f"{count}" if found.combinations == 1 else f"{count} of {found.combinations}"
    noun = f"{unit}s" if found.combinations > 1 else unit
    verb = "overlaps" if count == 1 else "overlap"
    by = ("setting " if len(found.settings) == 1 else "settings ") + " and ".join(
        repr(name) for name in found.settings)
    more = f", and {count - shown} more" if count > shown else ""
    return (f" ({total} {noun} {verb}, by {by}: " + "; ".join(found.overlapping[:shown])
            + more + ")")


def _overlapping_windows(trial: Trial) -> list[Finding]:
    """No two windows a state scores can contain the same point.

    A gaze position inside both satisfies both guards, and the loop takes whichever
    transition is listed first -- so which one scores is decided by editing order.
    That silently relabels errors as correct trials or the reverse, in a task where
    nothing reads as wrong.

    Only windows scored by the *same state* are compared: two windows in different
    states are never both live, and a task that reuses a position across states is
    doing something ordinary. **A warning, not a refusal** (XC-352's A8; the PI,
    2026-10-11): the order is defined (M0 §4) and is part of the task's content, which each
    run names by its hash.
    """
    params = {p.name: p for p in trial.params}
    by_name = {w.name: w for w in trial.windows if not isinstance(w, ObjectWindows)}
    findings: list[Finding] = []
    seen: set[tuple[str, str]] = set()
    places: dict[str, list[_Place]] = {}
    for state in trial.states:
        scored = [
            name
            for edge in state.go
            for name in _window_refs(edge.guard)
            if name in by_name
        ]
        for i, first in enumerate(scored):
            for second in scored[i + 1 :]:
                pair = tuple(sorted((first, second)))
                if first == second or pair in seen:
                    continue
                seen.add(pair)
                found = _approach(by_name[first], by_name[second], params, places)
                gap, reach = found.gap, found.reach
                if reach is not None and gap < reach:
                    radii = (f"their radii sum to {reach:.2f}°" if math.isfinite(reach)
                             else "a radius has no declared highest, so they can be any size")
                    findings.append(
                        Finding(
                            "overlapping-windows",
                            f"state {state.name!r} scores {first!r} and {second!r}, "
                            f"which can come within {gap:.2f}° while {radii}"
                            + _which(found) + "; "
                            f"a gaze position inside both "
                            f"satisfies both guards, and which one scores is decided "
                            f"by the order the transitions happen to be written in, so "
                            f"a look at one can count as the other",
                            blocking=False,
                            accepted_in=SESSION_KINDS,
                            subjects=(f"state {state.name!r}: {pair[0]!r} and {pair[1]!r}",),
                        )
                    )
    return findings


def _unreachable_timeouts(trial: Trial) -> list[Finding]:
    """A time bound that another always beats is dead code.

    It reads as a safety net, so the case it was meant to catch goes unprotected and
    nobody notices -- the line is right there. Ranges again: two bounds whose ranges
    cross are both live, because either can win depending on the setting; a side a setting
    leaves undeclared reaches 0 below and without end above (`_span`), never the 0 to 0 it
    was once read as, which called a bound dead that a setting could still let win. **A
    review note, never a refusal** (XC-352's A7; the PI, 2026-10-11): the state still has its
    other bound.
    """
    params = {p.name: p for p in trial.params}
    findings: list[Finding] = []
    for state in trial.states:
        bounds = [
            (edge, _span(edge.guard.seconds, params, 0.0))
            for edge in state.go
            if isinstance(edge.guard, After) and edge.guard.since is None
        ]
        for index, (edge, (low, _high)) in enumerate(bounds):
            beaten = [
                other
                for position, (other, (_o_low, o_high)) in enumerate(bounds)
                if position != index and o_high < low
            ]
            if beaten:
                findings.append(
                    Finding(
                        "unreachable-timeout",
                        f"state {state.name!r} can never reach its "
                        f"{_target_name(edge.to)} timeout: another `After` on the "
                        f"same state always fires first, for every legal setting, which is "
                        f"probably a mistake",
                        blocking=False,
                    )
                )
    return findings


def _holds_cut_short(trial: Trial) -> list[Finding]:
    """A `Hold` that an `After` on the same state can beat, within their declared ranges, is a hold
    cut off in progress: the trial ends on the timeout, scored as whatever it leads to, while the
    animal is still holding (the engine C2a plan's science review, O2: a held target scored a miss
    when `target_hold` was set past `response_deadline`). **A warning, never a refusal** (the PI,
    2026-10-11: warnings over refusals), naming the state, the hold, the bound and their settings.
    Only a plain `After` is compared -- one with a `since` starts later -- and a bound naming the
    hold's own setting cannot beat it **unless it is listed before the hold**: a state's edges are
    evaluated in order and a tie fires on one frame, so the first listed wins it (an `After` first
    is warned when its lowest is at most the hold's highest). It assumes the hold starts as the
    state is entered; a state the gaze enters later is not modeled. Each setting is read through
    `_span`, as every range check is: a side its range does not bound reaches as far as that
    side can go, so a hold with no highest can be cut short by any timeout, and a timeout with
    no lowest can end at once."""
    params = {p.name: p for p in trial.params}

    def span(value) -> "tuple[float, float] | None":
        if isinstance(value, P) or _is_number(value):
            return _span(value, params, 0.0)
        return None

    def said(value) -> str:
        # `_literal`: `f"{10**400:g}"` raised (XC-273's fix round 1).
        return f"`{value.name}`" if isinstance(value, P) else f"{_literal(value):g} s"

    findings: list[Finding] = []
    for state in trial.states:
        holds = [edge for edge in state.go if isinstance(edge.guard, (Hold, HoldTouch))]
        bounds = [edge for edge in state.go
                  if isinstance(edge.guard, After) and edge.guard.since is None]
        for hold in holds:
            for bound in bounds:
                held, waits = span(hold.guard.seconds), span(bound.guard.seconds)
                if held is None or waits is None:
                    continue
                # Edges are evaluated in order and a tie fires on one frame: a timeout listed
                # first wins it, so it beats a hold up to its highest; listed after, it must
                # fall short of the hold's highest, and its own setting never does.
                first = state.go.index(bound) < state.go.index(hold)
                if not first and bound.guard.seconds == hold.guard.seconds:
                    continue
                if waits[0] <= held[1] if first else waits[0] < held[1]:
                    longest = (f"up to {held[1]:g} s" if math.isfinite(held[1])
                               else "with no longest declared")
                    findings.append(Finding("hold-cut-short", (
                        f"state {state.name!r} ends on its {_target_name(bound.to)} timeout after "
                        f"{said(bound.guard.seconds)}, as soon as {waits[0]:g} s, while its "
                        f"{hold.guard.window!r} hold takes {said(hold.guard.seconds)}, "
                        f"{longest}: an animal still holding is cut off and scored "
                        f"{_target_name(bound.to)}; bound the state by a wait longer than the "
                        f"longest hold"), blocking=False, accepted_in=SESSION_KINDS))
    return findings


def _target_name(target: object) -> str:
    return target.name if isinstance(target, Outcome) else repr(target)


def margin_reaches(plan, params: dict[str, Param]) -> list[str]:
    """**Where a confirmed progression's margin can reach a bar's count** (`ByCriterion.margin`;
    the PI, 2026-11-08, "Stay up until 3 below"; the re-review 2, M-7, the controller's ruling: a
    warning, never a refusal), as sentences, over the settings' ranges (`_span`) -- or at one
    run's values, `params` then holding each setting at its value alone (`taskd.Session
    ._warn_reach`): a suggestion to move up or widen that holds with **none** right of its window,
    the margin at least the answers its bar needs, or one to move back that holds with **every**
    answer right, the margin more than the answers its bar lets be right, is withdrawn by its bar
    never, only by an answer, a move or the stage's end. Empty where no margin can reach."""
    order = plan.order
    if not isinstance(order, ByCriterion):
        return []
    margin = order.margin
    most = (_span(margin, params, 0.0)[1] if isinstance(margin, P)
            else margin if _is_number(margin) else 0)
    if not most:
        return []

    def least(part: object) -> float:
        return (_span(part, params, 0.0)[0] if isinstance(part, P)
                else float(part) if _is_number(part) else math.inf)

    def most_of(part: object) -> float:
        return (_span(part, params, 0.0)[1] if isinstance(part, P)
                else float(part) if _is_number(part) else 0.0)

    said: list[str] = []
    reached: dict[float, list[str]] = {}
    for block in plan.blocks:
        rule = getattr(block, "criterion", None)
        if not (isinstance(rule, tuple) and len(rule) == 2):
            continue
        need = least(rule[0]) * least(rule[1])
        if math.isfinite(need) and most >= need:
            reached.setdefault(need, []).append(repr(block.name))
    for need, names in reached.items():
        stages = (f"stage {names[0]}'s bar" if len(names) == 1
                  else f"stages {', '.join(names[:-1])} and {names[-1]}'s bars")
        said.append(
            f"its suggestions' margin, up to {most:g} answers, can reach {stages} to move up, as "
            f"few as {need:g} right answers: a suggestion to move up or widen there would hold "
            f"with none right, withdrawn by its bar never, only by an answer, a move or the "
            f"stage's end")
    back = order.fall_back
    if isinstance(back, tuple) and len(back) == 2 and len(plan.blocks) > 1:
        room = least(back[1]) * (1.0 - most_of(back[0]))
        if math.isfinite(room) and most > room:
            said.append(
                f"its suggestions' margin, up to {most:g} answers, can be more than the answers its "
                f"bar to move back lets be right of its window, as few as {room:g}: a suggestion to "
                f"move back would hold with every answer right, withdrawn only by a move up met, a "
                f"person or the stage's end")
    return said


def answer_reaches(trial: Trial, params: dict[str, Param]) -> list[tuple[str, str]]:
    """**Each window whose exit starts the answer and can reach an object window of the array the
    answer is scored on** (the re-review, I-2; the controller's ruling of 2026-11-08: a warning, by
    the PI's "warnings over refusals"), as `(window, sentence)`, over the settings' ranges
    (`_span`, as every range check reads them) -- or at one run's values, `params` then holding each
    setting at its value alone (`taskd.Session._apply_staged`). A state that leaves for a state
    scoring a saccade on an array's objects (`SaccadeTo("<array>.<object>")`) when the eye exits
    a window (`On(Exited(window), ...)`) starts the answer on that exit; where that window, about
    its center, and an object window on the array's ring can overlap -- the ring as small as it
    can be and both radii as large, the window's center the array's own or a fixed place -- a
    look landing on an object inside the window never leaves it, so a correct look ends as no
    response, a staircase's failure, with no reward. Empty where no such window can reach."""
    declared = {window.name: window for window in trial.windows if isinstance(window, Window)}
    objects = {window.of: window for window in trial.windows if isinstance(window, ObjectWindows)}
    if not objects:
        return []
    arrays: dict[str, tuple] = {}
    for _, action in actions_of(trial):
        if (isinstance(action, Show) and action.stimulus.name in objects
                and isinstance(action.stimulus.looks, Array)):
            arrays.setdefault(action.stimulus.name, (action.stimulus.at, action.stimulus.looks))
    states = {state.name: state for state in trial.states}
    found: list[tuple[str, str]] = []
    for state in trial.states:
        for on in state.go:
            if not (isinstance(on.guard, Exited) and isinstance(on.to, str)):
                continue
            after = states.get(on.to)
            scored = {guard.window.split(".", 1)[0] for guard in
                      (later.guard for later in (after.go if after is not None else ()))
                      if isinstance(guard, SaccadeTo) and isinstance(guard.window, str)
                      and "." in guard.window}
            window = declared.get(on.guard.window)
            if window is None:
                continue
            for name in sorted(scored & set(arrays)):
                at, array = arrays[name]
                if not (is_point(window.at) and is_point(at)
                        and all(_finite(v) for v in (*window.at, *at))):
                    continue  # a place a setting gives: not judged here
                apart = separation_deg(*window.at, *at)
                widest = _span(window.radius, params, 0.0)[1]
                ring_low, ring_high = _span(array.radius, params, 0.0)
                reached = _window_reach(objects[name], array, params)
                if reached is None:
                    continue  # refused at load (XC-426, `unsized-window`)
                reach = reached[1]
                nearest = (0.0 if ring_low <= apart <= ring_high
                           else min(abs(ring_low - apart), abs(ring_high - apart)))
                if not nearest < widest + reach:
                    continue
                ring = ring_low if apart <= ring_low else apart
                found.append((window.name, (
                    f"window {window.name!r}, whose exit starts the answer (state {state.name!r}), "
                    f"can reach array {name!r}'s object windows: its radius up to {widest:g}° and "
                    f"theirs up to {reach:g}° overlap on a ring as small as {ring:g}° about it, so "
                    f"a look that lands on an object inside the window never leaves it, and a "
                    f"correct look ends as no response, a staircase's failure, with no reward; "
                    f"keep its radius and the objects' together below the ring's")))
    return found


def _answer_windows_reach(trial: Trial) -> list[Finding]:
    """`answer-window-reaches-objects`, a warning in every kind, for each window `answer_reaches`
    finds over the settings' ranges (the re-review, I-2): a value inside them can put an object
    inside the window whose exit starts the answer, which no other check reads -- the windows of
    one state are compared with each other (`_overlapping_windows`), and objects with objects
    (`crowded-array`). A value set live is warned of as it applies (`taskd.Session._apply_staged`)
    where it reaches."""
    params = {p.name: p for p in trial.params}
    findings: list[Finding] = []
    for window, said in answer_reaches(trial, params):
        finding = Finding("answer-window-reaches-objects", said, blocking=False,
                          accepted_in=SESSION_KINDS, subjects=(f"window {window!r}",))
        if finding not in findings:
            findings.append(finding)
    return findings


def _crowded_arrays(trial: Trial) -> list[Finding]:
    """An array's own objects must not overlap, for any legal setting.

    Set size, eccentricity and window radius are all live, so crowding is something
    an experimenter dials in between two trials: twelve objects on a small ring with
    generous windows overlap, and a saccade to one distractor is then scored against
    another, or against the target. **Nobody ever reads these windows** -- they are
    generated, which is the whole point of `ObjectWindows` and the reason this needs a
    check rather than an author's eye.

    The worst case is the most objects on the smallest ring with the largest windows:
    adjacent centers are `2·asin(sin R·sin(π/n))` apart (`geometry.ring_spacing_deg`), the
    objects on a true circle about the array's own direction and each window where its object is
    drawn, at any phase and position (the PI, 2026-10-19, "True circle"; XC-397), and two
    windows touch when that falls below their summed radius. Each is read over its declared
    range or its choices (`_span`), the count as the run reads it, a whole number (`_whole`): a count or a radius
    with no highest can be any size, and crowds; a ring with no lowest can be 0 (Task 10's
    review, I2). **A warning, not a refusal** (XC-352's A9; the PI, 2026-10-11), saying which
    settings crowd it. A set size sent past its range that draws the objects on one another,
    windows or none, is refused (`_overlapping_objects`). **Every array a `Show` or an `Update`
    gives the family's stimulus** (`_shown_arrays`): since XC-402 the windows follow an `Update`
    that changes the array (the XC-402 review, I1). **A place left empty** (a `Blank` among its
    looks) is no object, as a `Blank` stimulus is none (`_neighbors`).
    """
    params = {p.name: p for p in trial.params}
    findings: list[Finding] = []
    for declared in trial.windows:
        if not isinstance(declared, ObjectWindows):
            continue
        for name, array in _shown_arrays(trial):
            if name == declared.of:
                findings += _crowded(declared, array, params)
    unique: list[Finding] = []
    for finding in findings:  # two arrays crowding alike are one warning
        if finding not in unique:
            unique.append(finding)
    return unique


def _crowded(declared: ObjectWindows, array: Array, params: dict[str, Param]) -> list[Finding]:
    """`crowded-array` for one array of a family, or nothing (`_crowded_arrays`). The windows'
    radius is read as a window's (`_radius`): a choice that is no finite number left out, and
    nothing said where there is none to read, each refused at load (XC-426)."""
    reach = _window_reach(declared, array, params)
    widest = None if reach is None else reach[1]
    if widest is None or not (_counted(array.n) and _counted(array.radius)):
        return []  # refused at load (XC-426; `_block_faults`, XC-273)
    most = _whole(_span(array.n, params, 0.0)[1])
    tightest = _span(array.radius, params, 0.0)[0]
    if most < 2 or not _neighbors(array, most):
        return []
    spacing = ring_spacing_deg(tightest, most)
    if spacing >= 2.0 * widest:
        return []
    objects = "any number of" if math.isinf(most) else f"{int(most)}"
    windows = "of any" if math.isinf(widest) else f"of {widest:g}°"
    return [
        Finding(
            "crowded-array",
            f"array {declared.of!r} can put {objects} objects{_by(array.n)} on a "
            f"{tightest:g}° ring{_by(array.radius)}, {spacing:.2f}° apart, with windows "
            f"{windows} radius{_by(_window_setting(declared))}; adjacent objects would overlap and a "
            f"saccade to one would be scored against another",
            blocking=False,
            accepted_in=SESSION_KINDS,
            subjects=(f"array {declared.of!r}",),
        )
    ]


def _by(value: object) -> str:
    """The setting a number of a finding comes from, as " ('set_size')", or "" for a literal: so a
    layout warning names each setting with its value (the console settings plan's Review Focus 3:
    "a warning naming the pair and both values")."""
    return f" ({value.name!r})" if isinstance(value, P) else ""


def _window_setting(declared: ObjectWindows) -> object:
    """What sizes an array's object windows, as declared: their `radius` in degrees, or their
    `scale`, a multiple of each object's radius (`ObjectWindows`)."""
    return declared.radius if declared.scale is None else declared.scale


def _window_reach(declared: ObjectWindows, array: Array,
                  params: dict[str, Param]) -> "tuple[float, float] | None":
    """**An array's object windows' least and greatest radius, in degrees**, over the settings'
    ranges or at the values set: a radius in degrees as `_span` reads it, its greatest as `_radius`
    does (a choice that is no finite number left out, XC-426); **a ratio of each object's radius**
    (`ObjectWindows.scale`; the console settings design's §5), the ratio at its least and its most
    times half the narrowest and the widest object the array can show (`_narrowest`, `_widest`;
    STE-05). `None` where nothing can be read, a literal that is no number or no object's width
    (refused at load: `bad-placement`, `unsized-window`)."""
    if declared.scale is None:
        if not (isinstance(declared.radius, P) or _finite(declared.radius)):
            return None
        most = _radius(declared.radius, params)
        return None if most is None else (_span(declared.radius, params, 0.0)[0], most)
    if not (isinstance(declared.scale, P) or _finite(declared.scale)):
        return None
    low, high = _span(declared.scale, params, 0.0)
    widest = [one[0] for one in (_widest(array.looks, params), _widest(array.among, params))
              if one is not None]
    if not widest:
        return None
    narrowest = min(_narrowest(array.looks, params), _narrowest(array.among, params))
    least = low * narrowest / 2.0 if math.isfinite(narrowest) else 0.0
    return (least, high * max(widest) / 2.0)


#: **A window of no size** (`_sizeless_windows`): a gaze window's radius, or an array's object
#: windows' radius or scale, at or below 0.
WINDOW_RADIUS = "bad-window-radius"


def _sizeless_windows(trial: Trial) -> list[Finding]:
    """**`bad-window-radius`: a gaze window's radius, or an array's object windows' radius or
    scale, that can be 0 or below** (the console settings build's whole-build review, I1; the
    console settings design's §4: "a size or a time below zero" is what cannot be, and a window of
    no size is none either), refused in every kind: no gaze is inside a window of radius 0 or
    less (`gaze.Tracked.in_window` compares the gaze's separation with it), so every trial after
    it ends with no fixation or no answer, and the animal works unrewarded until someone notices.
    Read as a size is read for `bad-block`: a literal, each choice of a setting, a declared lowest
    (`Param.low`). **A side left open is read at the setting's start at load and at the value set
    on every change** (`_at_start`, `at_values`), so `laid_out`'s new-refusal rule refuses a 0 or
    a -2 typed live, and `preflight.laid_out` one a run starts with. A value that is no finite
    number is `bad-placement`'s (`_position_kind_faults`, XC-426); nothing here raises on it."""
    params = {p.name: p for p in trial.params}
    findings: list[Finding] = []

    def least(value: object) -> "float | None":
        if not isinstance(value, P):
            return float(value) if _finite(value) and value <= 0.0 else None
        param = params.get(value.name)
        if param is None:
            return None  # refused as undeclared (`_undeclared_parameters`)
        if param.choices:
            below = [float(c) for c in param.choices if _finite(c) and c <= 0.0]
            return min(below) if below else None
        return float(param.low) if _finite(param.low) and param.low <= 0.0 else None

    for window in trial.windows:
        if isinstance(window, Window):
            subject, what, value = f"window {window.name!r}", "its radius", window.radius
            unit, fix = "°", "a radius above 0"
        elif isinstance(window, ObjectWindows):
            subject = f"the object windows of {window.of!r}"
            value = _window_setting(window)
            what, unit, fix = (("their radius", "°", "a radius above 0") if window.scale is None
                               else ("their scale", " times each object's radius",
                                     "a scale above 0"))
        else:
            continue
        found = least(value)
        if found is None:
            continue
        said = (f"can be {found:g}{unit} ({value.name!r})" if isinstance(value, P)
                else f"is {found:g}{unit}")
        give = f"give {value.name!r} {fix}" if isinstance(value, P) else f"give it {fix}"
        findings.append(Finding(WINDOW_RADIUS, (
            f"{subject}: {what} {said}, and a window of no size holds no gaze, so every trial "
            f"would end with no fixation or no answer; {give}"), subjects=(subject,)))
    return findings


def _unsized_windows(trial: Trial) -> list[Finding]:
    """**`unsized-window`: object windows by `scale` on an array whose looks have no single size**
    (`ObjectWindows.scale`; the console settings design's §5), refused at load: a window that is a
    multiple of its object's radius needs a `Disc`, a `Square`, a `Cross` or a `Polygon`
    (`task.SIZED_LOOKS`) for every object, each of an array's two looks and each choice of a look
    setting, so a look with no `size` -- a `Gabor`, a `Look`, a `Blank` -- names no radius."""
    params = {p.name: p for p in trial.params}
    findings: list[Finding] = []

    def unsized(looks: object, inside: frozenset = frozenset()) -> list[str]:
        if isinstance(looks, P):
            param = params.get(looks.name)
            if param is None or looks.name in inside:
                return []
            return [one for choice in param.choices
                    for one in unsized(choice, inside | {looks.name})]
        return [] if isinstance(looks, SIZED_LOOKS) else [type(looks).__name__]

    for declared in trial.windows:
        if not isinstance(declared, ObjectWindows) or declared.scale is None:
            continue
        for name, array in _shown_arrays(trial):
            if name != declared.of:
                continue
            kinds = list(dict.fromkeys(unsized(array.looks) + unsized(array.among)))
            if not kinds:
                continue
            finding = Finding(UNSIZED_WINDOW, (
                f"the object windows of {declared.of!r} are a multiple of each object's radius "
                f"(scale), and array {name!r} can draw an object as {', '.join(kinds)}, which has "
                f"no single size, so its window has no radius; draw every object as a Disc, a "
                f"Square, a Cross or a Polygon, or give the windows a radius in degrees"),
                subjects=(f"array {name!r}",))
            if not _among(finding, findings):
                findings.append(finding)
    return findings


def _widest(looks: object, params: dict[str, Param],
            inside: frozenset[str] = frozenset()) -> "tuple[float, object] | None":
    """**The greatest full width, in degrees, an array's object can be drawn at**, with what gives
    it (a setting, or the literal): over each appearance `looks` can be -- each choice of a
    parameter -- the widest of the full widths it declares (`_SIZES`; a `Look`'s are its
    shape's), each at the most its setting allows (`_span`). `None` where nothing declares a
    width this check can read, or one can be any size: nothing is judged there. `_narrowest`'s
    other end, for the two layout warnings that ask how large an object is
    (`_windows_inside_objects`, `_objects_touch`)."""
    from wl_xcon import look

    if isinstance(looks, P):
        param = params.get(looks.name)
        if param is None or looks.name in inside or not param.choices:
            return None
        found = [_widest(choice, params, inside | {looks.name}) for choice in param.choices]
        found = [one for one in found if one is not None]
        return max(found, key=lambda one: one[0]) if found else None
    if isinstance(looks, look.Look):
        return _widest(looks.shape, params, inside)
    if not dataclasses.is_dataclass(looks):
        return None
    widths = [getattr(looks, f.name) for f in dataclasses.fields(looks) if f.name in _SIZES]
    found = [(_span(width, params, 0.0)[1], width) for width in widths
             if isinstance(width, P) or _finite(width)]
    found = [one for one in found if math.isfinite(one[0])]
    return max(found, key=lambda one: one[0]) if found else None


def _windows_inside_objects(trial: Trial) -> list[Finding]:
    """**`window-inside-object`: an array's object window smaller than its object** (the console
    settings design's §4: "a window smaller than its disc"), a warning in every kind: over the
    settings' ranges, or at the values set (`laid_out`), the windows' radius at its least below
    the largest object's half-width at its most, so a look landing on an object's edge is outside
    its window and scored as no answer. **A window declared as a ratio of its object's radius**
    (`ObjectWindows.scale`; the console settings design's §5: "a ratio below 1 is a warning")
    is smaller than its object wherever the ratio can be below 1, whatever the object's size."""
    params = {p.name: p for p in trial.params}
    findings: list[Finding] = []
    for declared in trial.windows:
        if not isinstance(declared, ObjectWindows):
            continue
        if declared.scale is not None:
            if not (isinstance(declared.scale, P) or _finite(declared.scale)):
                continue  # refused at load (`_position_kind_faults`)
            ratio = _span(declared.scale, params, 0.0)[0]
            if not ratio < 1.0:
                continue
            for name, array in _shown_arrays(trial):
                if name != declared.of:
                    continue
                finding = Finding("window-inside-object", (
                    f"array {name!r}'s object windows can be {ratio:g} times its objects' radius"
                    f"{_by(declared.scale)}, a ratio below 1, smaller than its objects: a look "
                    f"landing on an object's edge is outside its window, and scored as no answer; "
                    f"keep the ratio at least 1"), blocking=False, accepted_in=SESSION_KINDS,
                    subjects=(f"array {name!r}",))
                if not _among(finding, findings):
                    findings.append(finding)
            continue
        if not (isinstance(declared.radius, P) or _finite(declared.radius)):
            continue  # refused at load (XC-426)
        least = _span(declared.radius, params, 0.0)[0]
        for name, array in _shown_arrays(trial):
            if name != declared.of:
                continue
            sizes = [one for one in (_widest(array.looks, params), _widest(array.among, params))
                     if one is not None]
            if not sizes:
                continue
            width, given = max(sizes, key=lambda one: one[0])
            if not least < width / 2.0:
                continue
            finding = Finding("window-inside-object", (
                f"array {name!r}'s object windows can be {least:g}° in radius"
                f"{_by(declared.radius)}, smaller than its objects, up to {width:g}° across"
                f"{_by(given)}, {width / 2.0:g}° in radius: a look landing on an object's edge is "
                f"outside its window, and scored as no answer; keep each window's radius at least "
                f"its object's"), blocking=False, accepted_in=SESSION_KINDS,
                subjects=(f"array {name!r}",))
            if not _among(finding, findings):
                findings.append(finding)
    return findings


def _objects_touch(trial: Trial) -> list[Finding]:
    """**`objects-touch`: two of an array's objects closer center to center than their sizes'
    mean** (the console settings design's §4: "discs touching"), a warning in every kind: the most
    objects on the smallest ring (`geometry.ring_spacing_deg`, the PI's true circle, 2026-10-19),
    over the settings' ranges or at the values set (`laid_out`), against the largest mean of two
    neighbors' widths -- a target's and a distractor's, or two distractors' where there are three
    objects or more -- so they touch or overlap on the screen, whatever their windows. A set size
    far past where they are drawn on one another was refused as past its highest
    (`_overlapping_objects`); every limit that stays is hard since §4, so no open range reaches
    that refusal, and touching is said here. **A place left empty** (a `Blank` among its looks) is
    no object (`_neighbors`): with the odd one's empty, distractors neighbor distractors alone."""
    params = {p.name: p for p in trial.params}
    findings: list[Finding] = []
    for name, array in _shown_arrays(trial):
        if not (_counted(array.n) and _counted(array.radius)):
            continue  # refused at load (XC-273)
        most = _whole(_span(array.n, params, 0.0)[1])
        # The ring at its least, its distance from 0, each choice a point (`_intervals`), as
        # `_overlapping_objects` reads it (the final re-review's m1).
        ring = min(0.0 if low <= 0.0 <= high else min(abs(low), abs(high))
                   for low, high in _intervals(array.radius, params, 0.0))
        if not (math.isfinite(most) and most >= 2) or not _neighbors(array, most):
            continue
        among = _widest(array.among, params)
        if _drawn_target(array):
            target = _widest(array.looks, params)
            if target is None or among is None:
                continue
            mean = (target[0] + among[0]) / 2.0
            if most >= 3:
                mean = max(mean, among[0])
            given = _by(among[1]) or _by(target[1])
        else:  # the odd one's place empty: distractors neighbor distractors alone
            if among is None:
                continue
            mean, given = among[0], _by(among[1])
        spacing = ring_spacing_deg(ring, most)
        if spacing >= mean:
            continue
        finding = Finding("objects-touch", (
            f"array {name!r} can put {int(most)} objects{_by(array.n)} on a {ring:g}° ring"
            f"{_by(array.radius)}, {spacing:.2f}° apart center to center, closer than their sizes' "
            f"mean ({mean:g}°{given}), so neighbors touch or overlap on the screen"),
            blocking=False, accepted_in=SESSION_KINDS, subjects=(f"array {name!r}",))
        if not _among(finding, findings):
            findings.append(finding)
    return findings


def _overlapping_objects(trial: Trial, raised: dict[str, float]) -> list[Finding]:
    """**A set size sent above its highest** (`raised`, by setting) **whose array would draw its
    objects on one another, refused** (the final review's I1), with object windows or without:
    what D2 refuses as breaking the run (the PI, 2026-10-11, XC-352's D2: "refuse only what would
    break the run"). A run builds every object, and its window, before a trial's first frame
    (`Array.positions`, `expand_windows`) and resolves each every frame, so a set size far past
    its range stalls `taskd` there, a stop, a pause and the out-of-cage limit unheard until it is
    built -- and `crowded-array` cannot say so: it reads windows, which an array need not have,
    and the declared task's warning about the same array, only larger, waives it. No timing is
    claimed: past where adjacent objects overlap a larger set size draws nothing more and only
    adds work, and objects of any size above 0 overlap at some set size (`visual_search`'s 1°
    objects on its 5° ring past 31, computed), so no set size is left to stall the run.

    **The reading** (I1: "the object size as the task declares it, the ring radius at its
    least"): adjacent centers `2·asin(sin R·sin(π/n))` apart on the array's true circle
    (`geometry.ring_spacing_deg`; the PI, 2026-10-19), `n` the value sent and `R` the least the
    ring's radius can be, its distance from 0 -- each choice a point (`_intervals`; the final
    re-review's m1), a range read at its least and 0 where it reaches 0, has no lowest or
    crosses 0, a deliberate fail-closed for a degenerate ring (XC-378) -- against the smallest
    object the array can show, so that the objects are drawn on one another on the tightest ring
    whatever else the console sets (`_narrowest`). The sentence names the fix, the most that ring
    keeps apart (`_most_apart`). A set size sent below its lowest draws fewer objects, further
    apart, and is never refused here. **A place left empty** (a `Blank` among its looks) is no
    object (`_neighbors`), so its size is not the smallest object's."""
    params = {p.name: p for p in trial.params}
    findings: list[Finding] = []
    for name, array in _shown_arrays(trial):
        if not (isinstance(array.n, P) and array.n.name in raised) or not _counted(array.radius):
            continue  # a ring radius of the wrong kind is refused at load (XC-273)
        n = _whole(raised[array.n.name])
        if n < 2 or not _neighbors(array, n):
            continue
        ring = min(0.0 if low <= 0.0 <= high else min(abs(low), abs(high))
                   for low, high in _intervals(array.radius, params, 0.0))
        spacing = ring_spacing_deg(ring, n)
        size = min(_narrowest(array.looks, params) if _drawn_target(array) else math.inf,
                   _narrowest(array.among, params))
        if spacing >= size:
            continue
        most = _most_apart(ring, size)
        across = (f"closer than its smallest object is across ({size:g}°), so they would be drawn "
                  f"on one another, where "
                  + (f"at most {most} stay apart" if most >= 2 else "not even two stay apart")
                  if math.isfinite(size)
                  else "and no object it can show declares a width this check can read, so "
                  "nothing shows them drawn apart")
        on = (f"its {ring:g}° ring" if not isinstance(array.radius, P)
              else f"its ring at its least, {ring:g}°")
        findings.append(Finding("overlapping-objects", (
            f"array {name!r} at {n:g} objects would put adjacent objects {spacing:.2f}° apart on "
            f"{on}, {across}; that breaks the run (XC-352's D2): a run builds every object and "
            f"its window before a trial's first frame, so past where they overlap a larger set "
            f"size only adds work, and far past it the run stalls there, a stop, a pause and the "
            f"out-of-cage limit unheard until it is built")))
    return findings


def _drawn_target(array: Array) -> bool:
    """Whether an array's target's place draws an object: not where its look is a `Blank`, a place
    left empty (the odd one's, on a catch; the pop-out revision design's §4)."""
    return not isinstance(array.looks, Blank)


def _neighbors(array: Array, most: float) -> bool:
    """**Whether an array of at most `most` objects draws two side by side** (`objects-touch`,
    `crowded-array`, `overlapping-objects`), **a place left empty being no object**, as a `Blank`
    stimulus is none: its distractors' look a `Blank`, only its target is drawn; its target's, its
    distractors neighbor one another only where there are three places or more. Neither empty, any
    two places neighbor."""
    if isinstance(array.among, Blank):
        return False
    return _drawn_target(array) or most >= 3


def _most_apart(ring: float, size: float) -> int:
    """The most objects a ring of radius `ring` keeps apart, adjacent centers
    `2·asin(sin R·sin(π/n))` at least `size` (`geometry.ring_spacing_deg`): the fix an
    `overlapping-objects` refusal names (the final re-review's m7). 1 when not even two are,
    across its diameter."""
    if not (ring > 0.0 and 0.0 < size <= ring_spacing_deg(ring, 2)):
        return 1
    share = math.sin(math.radians(size / 2.0)) / math.sin(math.radians(ring))
    most = max(2, math.floor(math.pi / math.asin(min(1.0, share))))
    while most > 2 and ring_spacing_deg(ring, most) < size:
        most -= 1  # rounding at the boundary
    while ring_spacing_deg(ring, most + 1) >= size:
        most += 1
    return most


def _shown_arrays(trial: Trial) -> list[tuple[str, Array]]:
    """Every array a trial can show, with the stimulus that shows it: a `Show`'s looks or an
    `Update`'s, as written or among a parameter's choices."""
    found: list[tuple[str, Array]] = []
    for _, name, _, array in array_actions(trial):
        if (name, array) not in found:
            found.append((name, array))
    return found


def _narrowest(
    looks: object, params: dict[str, Param], inside: frozenset[str] = frozenset()
) -> float:
    """The least width, in degrees, an array's object can be drawn at: over each appearance
    `looks` can be -- each choice of a parameter -- the narrowest of the full widths it declares
    (`_SIZES`; a `Look`'s are its shape's), each at the least its setting allows (`_span`), and a
    polygon's the circle inside its sides, its size being the circle through its corners. Each
    object holds a disc that wide about its centre, so two whose centres are closer than it are
    drawn on one another. **One that declares none** -- a `Blank`, a `Look` drawn by its points
    or over the whole screen, an appearance a parameter offers none of -- **is without end**,
    failing closed: nothing shows such objects drawn apart."""
    from wl_xcon import look
    from wl_xcon.task import Polygon

    if isinstance(looks, P):
        param = params.get(looks.name)
        if param is None or looks.name in inside or not param.choices:
            return math.inf
        return min(_narrowest(choice, params, inside | {looks.name}) for choice in param.choices)
    if isinstance(looks, look.Look):
        return _narrowest(looks.shape, params, inside)
    if not dataclasses.is_dataclass(looks):
        return math.inf
    # A size that is no number is refused at load (`_block_faults`), and read as nothing here.
    widths = [getattr(looks, f.name) for f in dataclasses.fields(looks) if f.name in _SIZES]
    least = min((_span(width, params, 0.0)[0] for width in widths
                 if isinstance(width, P) or _finite(width)), default=math.inf)
    if isinstance(looks, (Polygon, look.RegularPolygon)) and math.isfinite(least):
        # Fewer than 3 sides, or sides that are no number, are refused at load (`_block_faults`).
        sides = looks.sides if isinstance(looks.sides, P) or _finite(looks.sides) else 3.0
        least *= math.cos(math.pi / max(3.0, _span(sides, params, 3.0)[0]))
    return least


# --- Which setup -------------------------------------------------------------

#: What `Trial.view` may say (direct-view spec §3): one setup, or either.
TRIAL_VIEWS = (*VIEWS, "either")


def _nonzero(value) -> bool:
    """Whether a disparity can be other than zero: a parameter can."""
    return isinstance(value, P) or bool(_literal(value))


def _modulates(looks, params: dict[str, Param], inside: frozenset[str] = frozenset()) -> bool:
    """Whether a stimulus can multiply the contrast below it, for every value it can take:
    a pattern, or a flat Weber contrast (a gain of 1 + c). An absolute light names no gain.
    An `Array` modulates only if each of its objects does, and a parameter only if each of
    its choices does; one with no choices to read is `_Unbounded`, naming it. One met again
    inside its own choices adds nothing: they are being read already, and it is refused as
    referring to itself (`_self_referring`)."""
    from wl_xcon.photometry import Weber

    def options(value, field: str) -> list:
        try:
            return _options(value, params)
        except _Unbounded as unbounded:
            raise _Unbounded(unbounded.args[0], field) from None

    if isinstance(looks, P):
        if looks.name in inside:
            return True
        return all(_modulates(choice, params, inside | {looks.name})
                   for choice in options(looks, "appearance"))
    if isinstance(looks, Array):
        return _modulates(looks.looks, params, inside) and _modulates(looks.among, params, inside)
    light = _light(looks)
    if light is None:
        return True  # a fill engine build A3 defines: checked where it is defined
    kind, color, contrast, _ = light
    return kind == "grating" or all(
        c is None and isinstance(k, Weber)
        for c in options(color, "color")
        for k in options(contrast, "contrast")
    )


def _declares_mean(looks, params: dict[str, Param], inside: frozenset[str] = frozenset()) -> bool:
    """Whether a stimulus can be a grating that declares its own mean, at any value it can
    take. Multiplying draws a grating's modulation alone (`exact._gain`), so a mean it
    declares would be ignored without a word (call 1, XC-253). An `Array` can if either of
    its objects can, a parameter if any of its choices can, a mean parameter if any choice is
    a light. One with no choices to read declares none here: it is refused where its light
    or its modulation is read."""
    if isinstance(looks, P):
        if looks.name in inside:
            return False
        param = params.get(looks.name)
        return any(_declares_mean(choice, params, inside | {looks.name})
                   for choice in (param.choices if param is not None else ()))
    if isinstance(looks, Array):
        return (_declares_mean(looks.looks, params, inside)
                or _declares_mean(looks.among, params, inside))
    light = _light(looks)
    if light is None or light[0] != "grating":
        return False
    mean = light[3]
    if isinstance(mean, P):
        param = params.get(mean.name)
        return any(choice is not None for choice in (param.choices if param is not None else ()))
    return mean is not None


def _placement_faults(trial: Trial) -> list[Finding]:
    """How a stimulus is placed and layered, as the drawer needs it (engine spec §4.4,
    §5.4): opacity in [0, 1], a whole-number layer, a known combination, and per-eye
    positions given in pairs (an update may move one eye of a stimulus that has both),
    never with a disparity or an updated `at`, cleared only with an `at`, and only on the
    stereoscope."""
    from wl_xcon.task import COMBINE, Show, Update

    params = {p.name: p for p in trial.params}
    findings: list[Finding] = []

    def refuse(code: str, detail: str) -> None:
        findings.append(Finding(code, detail))

    def unmodulated(looks) -> str:
        """Why `looks` cannot multiply the contrast below it, or "" if it can."""
        try:
            return "" if _modulates(looks, params) else "it can be an absolute light, which has none"
        except _Unbounded as unbounded:
            field = unbounded.args[1] if len(unbounded.args) > 1 else "appearance"
            return (f"its {field} is parameter {unbounded.args[0]!r}, which offers no "
                    f"choices, so its modulation cannot be read")

    updated = _as_updated(trial)
    for _, action in actions_of(trial):
        if isinstance(action, Show):
            s = action.stimulus
            name, looks = s.name, s.looks
            sets = {"opacity": s.opacity, "layer": s.layer, "combine": s.combine,
                    "disparity": s.disparity}
            sets.update({k: v for k, v in (("at_left", s.at_left), ("at_right", s.at_right))
                         if v is not None})
        elif isinstance(action, Update):
            name, looks, sets = action.stimulus, None, action.changes()
            # Every combination `_as_updated` says this update can leave on the
            # display, so an update after another update is checked as well as one
            # after a `Show`.
            left = updated.get(id(action), [])
            if any((c.at_left is not None or c.at_right is not None) and _nonzero(c.disparity)
                   for c in left):
                refuse("per-eye-misused", (
                    f"an update of {name!r} can leave it with both per-eye positions and a "
                    f"disparity, from the update itself or from what it was shown and "
                    f"updated with; they are two ways to say one thing (engine spec §5.4)"))
            why = next((w for c in left if c.combine == "multiply" and (w := unmodulated(c.looks))),
                       "")
            if why:
                refuse("multiply-needs-modulation", (
                    f"an update of {name!r} can leave it multiplying the contrast below it by "
                    f"its own modulation, and {why}; give it a Weber contrast or a pattern"))
            if any(c.combine == "multiply" and _declares_mean(c.looks, params) for c in left):
                refuse("bad-placement", (
                    f"an update of {name!r} can leave it a grating that multiplies the contrast "
                    f"below by its modulation, so its declared mean would be ignored; remove it"))
            # Per-eye positions are drawn in place of `at` (`screen._eyes`), so an `at` that
            # can meet them changes nothing on the screen (XC-259).
            if "at" in sets and any(c.at_left is not None or c.at_right is not None for c in left):
                refuse("per-eye-misused", (
                    f"an update of {name!r} sets `at`, but {name!r} has per-eye positions, so "
                    f"`at` is not used; update `at_left` and `at_right`, or set both to None in "
                    f"the same update to draw it at `at`"))
            # Clearing a per-eye position draws the stimulus at `at` again, so the update that
            # clears one says where (the A1 follow-ups, Task 4's ruling): an `at` left from the
            # `Show` is the one XC-259's refusal tells the author is not used.
            if "at" not in sets and any(eye in sets and sets[eye] is None
                                        for eye in ("at_left", "at_right")):
                refuse("per-eye-misused", (
                    f"an update of {name!r} clears a per-eye position without giving `at`, so "
                    f"it would be drawn at the `at` it was shown with; give `at` and clear both "
                    f"per-eye positions in the same update"))
            # One eye's position alone keeps the other eye's (XC-260), so the other must be
            # there whatever it was shown and updated with. (One never shown at all is
            # `absent-stimulus`.)
            if ("at_left" in sets) != ("at_right" in sets) and any(
                    (c.at_left is None) != (c.at_right is None) for c in left):
                refuse("per-eye-misused", (
                    f"an update of {name!r} gives one eye's position, and {name!r} can be on the "
                    f"display without the other's; give `at_left` and `at_right` together, or "
                    f"show it with both"))
        else:
            continue
        # At every value a parameter can take, as `_block_faults` holds a block's values.
        opacity = sets.get("opacity")
        if "opacity" in sets and not (_is_number(opacity) or isinstance(opacity, P)):
            refuse("bad-placement", f"{name!r}'s opacity is {opacity!r}, not a number")
        try:
            outside = [v for v in _reach(opacity, params) if not 0.0 <= v <= 1.0]
        except _Unreal as unreal:  # XC-423: `10**400` raised out of `check()`
            _, value = unreal.args
            refuse("bad-placement", (
                f"{name!r}'s opacity can be {_said(value)} (parameter {opacity.name!r}), which is "
                f"not a finite number in [0, 1]" if isinstance(opacity, P) else
                f"{name!r}'s opacity is {_said(value)}, which is not a finite number in [0, 1]"))
            outside = []
        except _Unbounded as unbounded:
            refuse("bad-placement", (
                f"{name!r}'s opacity is parameter {unbounded.args[0]!r}, which has neither a "
                f"two-sided range nor numeric choices, so it cannot be bounded to [0, 1]"))
            outside = []
        if outside:
            said = (f"can be {outside[0]:g} (parameter {opacity.name!r})" if isinstance(opacity, P)
                    else f"{outside[0]:g}")
            refuse("bad-placement", f"{name!r}'s opacity {said} is outside [0, 1]")
        # A disparity is degrees, each choice of a parameter included: `_disparity_is_zero`
        # and `screen._eyes` read it as a number.
        if "disparity" in sets:
            disparity = sets["disparity"]
            offered = ([(c, f"can be {c!r} (parameter {disparity.name!r})")
                        for c in (params[disparity.name].choices if disparity.name in params else ())]
                       if isinstance(disparity, P) else [(disparity, f"is {disparity!r}")])
            said = next((said for v, said in offered if not _is_number(v)), None)
            if said is not None:
                refuse("bad-placement", f"{name!r}'s disparity {said}, not a number of degrees")
        layer = sets.get("layer", 0)
        if isinstance(layer, bool) or not isinstance(layer, int):
            refuse("bad-placement", f"{name!r}'s layer {layer!r} is not a whole number")
        if "combine" in sets:
            if sets["combine"] not in COMBINE:
                refuse("bad-placement", (
                    f"{name!r} combines as {sets['combine']!r}; one of {', '.join(COMBINE)}"))
            elif sets["combine"] == "multiply" and (why := unmodulated(looks)):
                refuse("multiply-needs-modulation", (
                    f"{name!r} multiplies the contrast below it by its own modulation, and "
                    f"{why}; give it a Weber contrast or a pattern"))
            if sets["combine"] == "multiply" and _declares_mean(looks, params):
                refuse("bad-placement", (
                    f"{name!r} is a grating that multiplies the contrast below by its "
                    f"modulation, so its declared mean would be ignored; remove it"))
        if isinstance(action, Show) and ("at_left" in sets) != ("at_right" in sets):
            refuse("per-eye-misused", f"{name!r} gives one eye's position without the other's")
        if "at_left" in sets or "at_right" in sets:
            if _nonzero(sets.get("disparity", 0.0)):
                refuse("per-eye-misused", (
                    f"{name!r} gives per-eye positions and a disparity; they are two ways "
                    f"to say one thing (engine spec §5.4)"))
            if trial.view != "stereoscope":
                refuse("per-eye-misused", (
                    f"{name!r} gives per-eye positions in a task written for "
                    f"{trial.view!r}; only the stereoscope shows each eye its own image"))
    return findings


#: What a place with no value cannot be, and why the run cannot have one (XC-415; the PI,
#: 2026-10-30: "A stimulus that cannot be drawn is a case where the run cannot proceed").
_JUDGED = "a window placed by no value cannot be judged"
_DRAWN = "a stimulus placed by no value cannot be drawn"
_SIZED = "a window sized by no value cannot be judged"
_ARRAYED = "an array whose objects are placed by no value cannot be drawn"


class _Written(NamedTuple):
    """One place a position is written (`_written`): `subject`, the words a load-time finding
    opens with; `what`, `"position"` or one eye's; `at`, as written; `whose`, the thing placed, as a
    run-start sentence names it; and `cannot`, what it is with no value (`_JUDGED`, `_DRAWN`)."""

    subject: str
    what: str
    at: object
    whose: str
    cannot: str


class _Sized(NamedTuple):
    """One number that sizes a window or places an array's objects (`_sized`), as `_Written` says a
    position, with `its` the pronoun its finding reads ("its", or "their" for object windows)."""

    subject: str
    its: str
    what: str
    value: object
    whose: str
    cannot: str


def _written(trial: Trial) -> "list[_Written]":
    """**Every place a position is written in `trial`**, in order: each window's center
    (`gaze._placed` judges it), each stimulus's `at`, `at_left` and `at_right` as a `Show` gives
    them (`screen.resolve` draws them), and each an `Update` gives, which is an array's position too
    (`Update("search", at=P("where"))`; the array's objects are placed about it when its world is
    built, `task.placements`, XC-402). All are read through `task.position_of`."""
    found: list[_Written] = []
    for window in trial.windows:
        if isinstance(window, Window):
            found.append(_Written(f"window {window.name!r}", "position", window.at,
                                  f"window {window.name!r}", _JUDGED))
    for state, action in actions_of(trial):
        if isinstance(action, Show):
            stimulus = action.stimulus
            for what, at in (("position", stimulus.at), ("left-eye position", stimulus.at_left),
                             ("right-eye position", stimulus.at_right)):
                if at is not None:
                    found.append(_Written(
                        f"state {state!r} shows stimulus {stimulus.name!r}", what, at,
                        f"stimulus {stimulus.name!r} as state {state!r} shows it", _DRAWN))
        elif isinstance(action, Update):
            for field, what in (("at", "position"), ("at_left", "left-eye position"),
                                ("at_right", "right-eye position")):
                at = action.changes().get(field)
                if at is not None:
                    found.append(_Written(
                        f"state {state!r} updates stimulus {action.stimulus!r}", what, at,
                        f"stimulus {action.stimulus!r} as state {state!r} updates it", _DRAWN))
    return found


def _sized(trial: Trial) -> "list[_Sized]":
    """**Every number that sizes a window or places an array's objects** (the review of XC-415's
    fix, M2): each window's radius and each array's object windows' (`gaze._placed`,
    `ObjectWindows.expand`), and each array's set size, ring radius, phase and target index
    (`Array.positions`, `ObjectWindows.expand`), for every array a `Show` or an `Update` gives, as
    written or among a setting's choices (`task.array_actions`), which a console may choose live."""
    found: list[_Sized] = []
    for window in trial.windows:
        if isinstance(window, Window):
            found.append(_Sized(f"window {window.name!r}", "its", "radius", window.radius,
                                f"window {window.name!r}", _SIZED))
        elif isinstance(window, ObjectWindows):
            found.append(_Sized(f"the object windows of {window.of!r}", "their",
                                "radius" if window.scale is None else "scale",
                                _window_setting(window), f"the object windows of {window.of!r}",
                                _SIZED))
    for state, name, updated, array in array_actions(trial):
        how = "updates" if updated else "shows"
        for field, what in (("n", "set size"), ("radius", "ring radius"), ("phase", "phase"),
                            ("target", "target index")):
            found.append(_Sized(f"state {state!r} {how} stimulus {name!r}", "its", what,
                                getattr(array, field),
                                f"the array of stimulus {name!r} as state {state!r} {how} it",
                                _ARRAYED))
    return found


def _position_parts(at: object) -> "list[tuple[str, object, bool]]":
    """What a position is made of: (name of the part, its value, whether it is the whole)."""
    if isinstance(at, P):
        return [("position", at, True)]
    if isinstance(at, Polar):
        return [("eccentricity", at.eccentricity, False), ("direction", at.direction, False)]
    if isinstance(at, (tuple, list)) and len(at) == 2:
        return [("x coordinate", at[0], False), ("y coordinate", at[1], False)]
    return [("position", at, True)]


def placing(trial: Trial) -> "dict[str, tuple[str, str]]":
    """**Each setting that places something in `trial`**, by name: what it does at the first place
    it fills, in words ("places the direction of window 'w'", "gives the set size of the array of
    stimulus 's' as state 'on' shows it"), and what that place is with no value. A setting placing a
    whole position or a part of one (an eccentricity, a direction, a coordinate) at any place
    `_written` lists, or giving a number `_sized` lists: a window's radius, an array's set size,
    ring radius, phase or target index. What a run must give a value before it starts
    (`unplaced`), and what every check but the refusal reads less `None` (`_valued`)."""
    found: dict[str, tuple[str, str]] = {}
    for place in _written(trial):
        eye = place.what[:-len("position")]  # "left-eye ", "right-eye " or ""
        for part, value, whole in _position_parts(place.at):
            if isinstance(value, P) and value.name not in found:
                found[value.name] = (
                    f"places the {place.what if whole else eye + part} of {place.whose}",
                    place.cannot)
    for sized in _sized(trial):
        if isinstance(sized.value, P) and sized.value.name not in found:
            found[sized.value.name] = (f"gives the {sized.what} of {sized.whose}", sized.cannot)
    return found


def _valued(trial: Trial) -> Trial:
    """`trial` with every setting that places something (`placing`) offering its choices less
    `None`, for every check but `_position_kind_faults`, which refuses a `None` among them in its
    own sentence (XC-415): so no other check reads it as unbounded and says why wrongly -- check 8
    that the place "cannot be bounded", the overlap check that two windows "can come within 0.00°"
    (the review of XC-415's fix, M1), the array checks that a set size has "no declared highest" --
    beside the refusal. A setting whose every choice is `None` is left as it is (it would read as a
    free value), and a trial whose declarations cannot be read is checked as it is."""
    try:
        named = placing(trial)
        params, changed = [], False
        for param in trial.params:
            kept = (tuple(c for c in param.choices if c is not None)
                    if param.name in named else param.choices)
            if kept and len(kept) < len(param.choices):
                param, changed = dataclasses.replace(param, choices=kept), True
            params.append(param)
    except Exception:  # noqa: BLE001 -- the checks say what they say of a malformed trial
        return trial
    return dataclasses.replace(trial, params=params) if changed else trial


def unplaced(task: Task, values: dict, blocks=None) -> "list[tuple[str, str]]":
    """**A place a run would start with no value for** (XC-415; the PI, 2026-10-30, asked whether
    a run whose stimulus is placed by a setting nobody gave a value should refuse to start: "Refuse
    to start (Recommended)", "A stimulus that cannot be drawn is a case where the run cannot
    proceed"): each setting that places a window, a stimulus, an update or an array's objects, or
    sizes a window (`placing`), in a structure the run plays, that `values` -- the task's starting
    values under the run's -- holds no value for, or holds `None`, and that the condition playing
    the structure does not set. `blocks` are those of the plan the run plays; `None` for a plain
    run, which plays the task's default structure alone (`Session._plan`; the review of XC-415's
    fix, I1: a place only another structure has is never drawn, and a whole position cannot be
    given but by a condition). As (setting, sentence), one for each setting, the first place it
    fills named. Read by `preflight.values`, by `wlx run` before its session opens, and by
    `Session.run`, the backstop for a caller that took no pre-flight.

    A setting with `None` among its choices is refused at load (`_position_kind_faults`), and a
    condition sets only a choice of its setting or a finite number (`_plan_faults`), so a live edit
    (`Session.set`, which takes only a choice or a number) and a condition cannot make a place have
    no value once a run has started; this refuses one it would start with. **A place a draw gives
    each trial is given** (engine build C3; the ruling on its plan's prospect run, the plan's call
    24 carried to places): in the plain run one the task draws, in a plan's block one its own draw
    or the task's gives there (`variation.in_force`), as a condition's own range is one of the
    values it sets. **So is one a block's staircase gives each trial** (`Block.staircase`; the
    pop-out search build, 2026-11-07)."""
    tasks = frozenset(name for name, d in task.draws.items() if isinstance(d, Distribution))
    plays = ([(task.default, {}, "", tasks)] if blocks is None else [
        (condition.structure or task.default, condition.values,
         f" in condition {condition.name!r} of block {block.name!r}",
         frozenset(in_force(task, block)) | _stepped(block))
        for block in blocks for condition in block.conditions])
    found: dict[str, str] = {}
    for structure, sets, where, drawn in plays:
        for name, (role, cannot) in placing(task.structures[structure]).items():
            if name in found or name in sets or name in drawn or values.get(name) is not None:
                continue
            said = (f"setting {name!r} {role} and the run's value of it is None"
                    if name in values else
                    f"setting {name!r} {role} and has no value{where}: neither the task"
                    + (", the run nor the condition" if where else " nor the run")
                    + " gives it one")
            found[name] = f"{said}, and {cannot}, so the run does not start"
    return list(found.items())


def _stepped(block: Block) -> frozenset[str]:
    """The setting `block`'s staircase gives each trial (`Block.staircase`), or none."""
    staircase = block.staircase
    return frozenset({staircase.setting} if isinstance(staircase, Staircase) else ())


def _position_kind_faults(trial: Trial) -> list[Finding]:
    """**A position that can be no position** (XC-415, XC-421): refused at load, as the session
    would stop mid-run where the value met it. One rule for every place a position is written
    (`_written`): a window's center (`gaze._placed`), a stimulus's `at`, `at_left` and `at_right`
    (`screen.resolve`), each `Update`'s, which is an array's position too (`Update("search",
    at=P("where"))`; the array's objects are placed about it, XC-402). All read it through
    `task.position_of`. A whole-position setting's every choice is a point (`task.is_point`), a
    coordinate's, an eccentricity's and a direction's a number, and **none has an infinity, a NaN or
    an integer past a float's range in it**; a literal that is no position is refused the same.
    Code `bad-placement`, as a stimulus's opacity that is no number is. **A choice of `None` is
    refused too** (XC-415; the PI, 2026-10-30: "Refuse to start (Recommended)", "A stimulus that
    cannot be drawn is a case where the run cannot proceed"): a setting that can hold no value
    places a window that cannot be judged or a stimulus that cannot be drawn, with the rig's field
    or without it; every other check reads the choices less `None` (`_valued`), so none says it
    otherwise. **So does one that sizes a window or places an array's objects** (`_sized`; the
    review of XC-415's fix, M2): a window's radius, an array's set size, ring radius, phase and
    target index. A run that would start with such a setting unset is refused as it starts
    (`unplaced`). **A window's radius, or an array's object windows', that can be no finite
    number** -- a word, a position, an infinity, an integer past a float's range, as written or
    among a setting's choices -- is refused too (XC-426). **A setting
    with no choices (a free value) is refused where a whole position goes**, since no path outside
    code gives one a position (XC-422); where a number goes it is unchanged."""
    params = {p.name: p for p in trial.params}
    findings: list[Finding] = []

    def fault(subject: str, what: str, name: str, choice: object, why: str, fix: str) -> None:
        findings.append(Finding("bad-placement", (
            f"{subject}: its {what} is parameter {name!r}, which can be {_said(choice)}. "
            f"{why}; {fix}")))

    def place(subject: str, what: str, at: object, cannot: str) -> None:
        for part, value, whole in _position_parts(at):
            eye = what[:-len("position")]  # "left-eye ", "right-eye " or ""
            label = what if whole else eye + part
            if not isinstance(value, P):
                if whole and not isinstance(at, P):
                    findings.append(Finding("bad-placement", (
                        f"{subject}: its {what} is {_said(value)}, which is not a position (a "
                        f"Polar of two numbers, or an (x, y) pair of two)")))
                elif not whole and not _is_number(value):
                    findings.append(Finding("bad-placement", (
                        f"{subject}: its {label} is {_said(value)}, which is not a number of degrees")))
                elif not whole and not _real(value):
                    findings.append(Finding("bad-placement", (
                        f"{subject}: its {label} is {_said(value)}, which is not a finite number "
                        f"of degrees")))
                continue
            declared = params.get(value.name)
            if whole and declared is not None and not declared.choices:
                findings.append(Finding("bad-placement", (
                    f"{subject}: its {what} is parameter {value.name!r}, which has no choices and "
                    f"can only hold a number; a position is a Polar or an (x, y) pair, so give "
                    f"{value.name!r} choices that are positions")))
                continue
            for choice in (declared.choices if declared is not None else ()):
                if choice is None:
                    findings.append(Finding("bad-placement", (
                        f"{subject}: its {label} is parameter {value.name!r}, which can be None, "
                        f"and {cannot}, so the run cannot proceed; remove None from "
                        f"{value.name!r}'s choices")))
                elif whole:
                    if not is_point(choice):
                        fault(subject, label, value.name, choice, "That is not a position (a Polar "
                              "of two numbers, or an (x, y) pair of two)", f"give {value.name!r} "
                              f"positions")
                    elif not all(_real(n) for n in _parts_of(choice)):
                        fault(subject, label, value.name, choice, _NOT_FINITE,
                              f"give {value.name!r} finite positions")
                    else:
                        continue
                elif not _is_number(choice):
                    fault(subject, label, value.name, choice,
                          "That is a whole position, not a number of degrees" if is_point(choice)
                          else "That is not a number of degrees", f"give {value.name!r} numbers"
                          + (f", or place its {what} at P({value.name!r})"
                             if is_point(choice) else ""))
                elif not _real(choice):
                    fault(subject, label, value.name, choice, "That is not a finite number",
                          f"give {value.name!r} finite numbers")
                else:
                    continue
                break

    written = _written(trial)
    windows = [window for window in trial.windows if isinstance(window, Window)]
    # The windows' places come first, one each, and each window's radius is said after its place.
    for window, its in zip(windows, written):
        place(its.subject, its.what, its.at, its.cannot)
        if not isinstance(window.radius, P) and not _finite(window.radius):
            findings.append(Finding("bad-placement", (
                f"window {window.name!r}: its radius is {_said(window.radius)}, which is not "
                f"a finite number of degrees")))
    for its in written[len(windows):]:
        place(its.subject, its.what, its.at, its.cannot)
    # An array's object windows' literal radius, as a window's is above (XC-426): `_crowded`
    # raised on a word.
    for window in trial.windows:
        if (isinstance(window, ObjectWindows) and not isinstance(_window_setting(window), P)
                and not _finite(_window_setting(window))):
            what = ("radius", "degrees") if window.scale is None else ("scale", "times its objects' radius")
            findings.append(Finding("bad-placement", (
                f"the object windows of {window.of!r}: their {what[0]} is "
                f"{_said(_window_setting(window))}, which is not a finite number of {what[1]}")))
    # A window's radius and an array's set size, ring radius, phase and target index: `None` among
    # a setting's choices (the review of XC-415's fix, M2). **A window's radius, or its object
    # windows', placed by a setting with a choice that is no finite number** (XC-426), as a literal
    # of that kind is: a word or a position stopped the session where the window was first judged
    # (`gaze.Tracked.in_window` compares the gaze's separation with it), an infinity or `10**400`
    # held every gaze. Any other value that is no number is refused where each is read (check 8,
    # `_block_faults`, the array checks).
    for sized in _sized(trial):
        value = sized.value
        if not (isinstance(value, P) and value.name in params):
            continue
        offered = params[value.name].choices
        if any(choice is None for choice in offered):
            findings.append(Finding("bad-placement", (
                f"{sized.subject}: {sized.its} {sized.what} is parameter {value.name!r}, which can "
                f"be None, and {sized.cannot}, so the run cannot proceed; remove None from "
                f"{value.name!r}'s choices")))
        unreal = [c for c in offered if c is not None and not _finite(c)]
        if sized.what == "radius" and unreal:
            choice = unreal[0]
            why = ("That is a whole position, not a number of degrees" if is_point(choice)
                   else "That is not a number of degrees" if not _is_number(choice)
                   else "That is not a finite number")
            findings.append(Finding("bad-placement", (
                f"{sized.subject}: {sized.its} radius is parameter {value.name!r}, which can be "
                f"{_said(choice)}. {why}; give {value.name!r} finite numbers of degrees")))
    return findings


#: Where a position or a drift is used, which is what a spelling warning's reason names
#: (`_spelling_uses`): a `Show` or an `Update` places a stimulus, whose entry in the record says
#: where it was; a window is judged where it is placed, and nothing records it; a grating drifts.
_STIMULUS, _WINDOW, _DRIFT = "stimulus", "window", "drift"


def _spelling_uses(trial: Trial) -> tuple[dict, list]:
    """**Where `trial` uses each setting as a direction, an eccentricity or a whole position**, and
    each literal `Polar` below 0, for `_two_spellings` and `_condition_spellings`: `(uses,
    literals)`, `uses` mapping `(role, name)` -- role `"direction"`, `"eccentricity"` or `"whole"`
    -- to `[(where, kind)]` in the order met, kind `_STIMULUS`, `_WINDOW` or `_DRIFT`, and
    `literals` `[(said, polar, kind)]`, `said` the sentence's start. Every place a position is
    written, as `_position_kind_faults` reads them (a window's, a `Show`'s and an `Update`'s, each
    eye's included), and each grating's drift direction (`_appearances`, `_parts`)."""
    from wl_xcon import look

    params = {p.name: p for p in trial.params}
    uses: dict[tuple[str, str], list[tuple[str, str]]] = {}
    literals: list[tuple[str, Polar, str]] = []

    def use(role: str, name: str, where: str, kind: str) -> None:
        uses.setdefault((role, name), []).append((where, kind))

    def place(where: str, what: str, at: object, kind: str) -> None:
        if isinstance(at, P):
            use("whole", at.name, where, kind)
        elif isinstance(at, Polar):
            e, d = at.eccentricity, at.direction
            if isinstance(d, P):
                use("direction", d.name, where, kind)
            if isinstance(e, P):
                use("eccentricity", e.name, where, kind)
            elif _is_number(e) and _real(e) and e < 0:
                literals.append((f"{where}: its {what} is", at, kind))

    for window in trial.windows:
        if isinstance(window, Window):
            place(f"window {window.name!r}", "position", window.at, _WINDOW)
    for state, action in actions_of(trial):
        if isinstance(action, Show):
            stimulus = action.stimulus
            for what, at in (("position", stimulus.at), ("left-eye position", stimulus.at_left),
                             ("right-eye position", stimulus.at_right)):
                if at is not None:
                    place(f"state {state!r} shows stimulus {stimulus.name!r}", what, at,
                          _STIMULUS)
        elif isinstance(action, Update):
            for field, what in (("at", "position"), ("at_left", "left-eye position"),
                                ("at_right", "right-eye position")):
                at = action.changes().get(field)
                if at is not None:
                    place(f"state {state!r} updates stimulus {action.stimulus!r}", what, at,
                          _STIMULUS)
    for looks in _appearances(trial):
        for part in _parts(looks, params):
            if isinstance(part, look.SineGrating) and isinstance(part.direction, P):
                use("direction", part.direction.name, "a grating's drift", _DRIFT)
    return uses, literals


def _spelled(direction: float) -> str:
    """A direction from 0 to 360 as a sentence prints it (`:g`), what prints as 360 being 0."""
    return f"{shown_direction(float(f'{shown_direction(direction):g}')):g}"


def _held_reason(role: str, kinds: set[str], number: float | None) -> str:
    """**Why a setting's value is written two ways, from where it is used** (re-review 1's R2):
    the console and `params` show the number it holds (`number`, an example where one is
    known), while a stimulus's entry records the direction from 0° to 360°, or the position at
    the opposite direction; a window is placed there and nothing records it; a drift's sentences
    say it from 0° to 360°."""
    known = number is not None
    held = ("the console shows the setting's number and `params` records it as it holds it"
            + (f" ({number:g})" if known else ""))
    toward = f" ({_spelled(number)})" if known else ""
    if role == "direction":
        if _STIMULUS in kinds:
            return (f"{held}, while a stimulus's entry records the direction from 0° to 360°"
                    f"{toward}, so one direction is written two ways")
        if _WINDOW in kinds:
            placed = (f"at the direction {_spelled(number)}°" if known
                      else "at its direction from 0° to 360°")
            return (f"{held}, while the window is placed {placed}, every direction being shown "
                    f"from 0° to 360°, and nothing records a window's direction")
        return (f"{held}, while the drift sentences, the checker's and the drawer's, say a drift "
                f"direction from 0° to 360°{toward}")
    if _STIMULUS in kinds:
        return (f"{held}, while a stimulus's entry records the position at a positive "
                f"eccentricity, at the opposite direction")
    return (f"{held}, while the window is placed at a positive eccentricity at the opposite "
            f"direction, and nothing records a window's position")


def _where_reason(kinds: set[str], said_by: str) -> str:
    """Where a literal `Polar` below 0 is, and who says it as written (re-review 1's R2)."""
    if _STIMULUS in kinds:
        return f"which a stimulus's entry records, while {said_by} say it as written"
    return (f"where the window is placed, while {said_by} say it as written, and nothing records "
            f"a window's position")


def _direction_reach(param: Param) -> tuple[list[str], list[str], float | None]:
    """What a direction setting can be outside 0 to 360, and what to write: each choice and its
    start outside [0, 360) ("write 270 for -90"); without choices, its range, read as `_span` reads
    one (a side it does not bound reaches without end), spelled from 0 to 360 where it has one
    spelling -- -90 to -10 is 270 to 350, a range of a whole turn or more is every direction, 0 to
    360 -- and told to offer choices only where it truly crosses 0 (re-review 1's R1, R5). A range
    ending at 360 is not warned: 0 to 360 is how a range says every direction. Each distinct piece
    of advice is given, so a start and a range both outside are each told (re-review 2's S3).
    Third, a number it can be outside, for the reason to show, where it has one."""
    def real(value: object) -> bool:
        return _is_number(value) and _real(value)

    found, write, examples = [], [], []
    for value in param.choices:
        if real(value) and not 0 <= value < 360:
            found.append(f"{value:g}")
            write.append(f"write {_spelled(value)} for {value:g}")
            examples.append(float(value))
    if real(param.start) and not 0 <= param.start < 360:
        found.append(f"its start {param.start:g}")
        write.append(f"write {_spelled(param.start)} for {param.start:g}")
        examples.append(float(param.start))
    if param.choices:
        return found, list(dict.fromkeys(write)), (examples or [None])[0]
    low, high = param.low, param.high
    if not real(low) and not real(high):
        found.append("any number, its range declaring no bounds")
        write.append("declare its range within 0 to 360")
    elif not real(high):
        found.append(f"its range from {low:g}, with no highest")
        write.append("declare its range within 0 to 360")
    elif not real(low):
        found.append(f"its range up to {high:g}, with no lowest")
        write.append("declare its range within 0 to 360")
    elif low < 0 or high > 360:
        found.append(f"its range from {low:g} to {high:g}")
        examples.append(float(low if low < 0 else high))
        start = low % 360.0
        if high - low >= 360:
            write.append("write 0 to 360, which is every direction")
        elif start + (high - low) <= 360:
            write.append(f"write {start:g} to {start + (high - low):g}")
        else:
            write.append("offer choices, as a range across 0 has no one spelling from 0 to 360")
    # Each piece of advice, distinct: a start and a range both outside are each told (re-review
    # 2's S3), so following it leaves the start inside the range.
    return found, list(dict.fromkeys(write)), (examples or [None])[0]


def _eccentricity_reach(param: Param) -> tuple[list[str], list[str], float | None]:
    """What an eccentricity setting can be below 0, and what to write: each choice and its start
    below 0; without choices, its range, a side it does not bound reaching without end (re-review
    1's R5); third, a number below 0 it can be, where it has one."""
    def real(value: object) -> bool:
        return _is_number(value) and _real(value)

    below = [float(value) for value in param.choices if real(value) and value < 0]
    found = [f"{value:g}" for value in below]
    if real(param.start) and param.start < 0:
        found.append(f"its start {param.start:g}")
        below.append(float(param.start))
    give = ("give it eccentricities of 0 or more, at the opposite direction (its direction "
            "+ 180°)")
    write = [give] if found else []
    if param.choices:
        return found, write, (below or [None])[0]
    low, high = param.low, param.high
    if not real(low):
        found.append("any number, its range declaring no bounds" if not real(high)
                     else f"its range up to {high:g}, with no lowest")
        write.append("declare its lowest, 0 or more")
    elif low < 0:
        found.append(f"its range from {low:g} to {high:g}" if real(high)
                     else f"its range from {low:g}, with no highest")
        below.append(float(low))
        write.append(give)
    return found, list(dict.fromkeys(write)), (below or [None])[0]


def _negative_said(said: str, at: Polar, there: str) -> str:
    """A literal `Polar` below 0, `said` the sentence's start up to it and `there` who records it
    where: what it is, and what to write."""
    e, d = at.eccentricity, at.direction
    real = _is_number(d) and _real(d)
    out = (f"{-e:g}° out at {_spelled(d + 180.0)}°" if real
           else f"{-e:g}° out at the opposite direction")
    fix = (f"Polar({-e:g}, {_spelled(d + 180.0)})" if real
           else f"{-e:g}° with {d.name!r}'s directions turned by 180°" if isinstance(d, P)
           else f"{-e:g}° with its direction turned by 180°")
    return (f"{said} {_said(at)}, at an eccentricity below 0: that is the position {out}, "
            f"{there}; write it as a positive eccentricity at the opposite direction, {fix}")


def _two_spellings(trial: Trial) -> list[Finding]:
    """**A value the record, the console or the report would write two ways**, each a warning in
    every kind, never a refusal, saying what to write and why, from where it is used (the PI,
    2026-10-30, both asked in the UI; `_spelling_uses`, `_held_reason`):

    - **`direction-outside-0-360`** ("Warn at load": "A setting used as a direction that offers a
      value outside 0-360 gets a load warning, never a refusal, so the task author writes 270. The
      docs say a setting's number is shown as written."): a setting placing a `Polar`'s direction
      -- a window's, a stimulus's, an update's, each eye's -- or a grating's drift direction is
      shown on the console and recorded in `params` as the number it holds, while a stimulus's
      entry, a window's placing and the drift sentences say the direction from 0° to 360°
      (`geometry.shown_direction`). A choice or a start outside [0, 360), or a range reaching below
      0 or past 360, or open on a side (`_direction_reach`).
    - **`negative-eccentricity`** ("Warn at load": "Says to write it as a positive eccentricity at
      the opposite direction. Never refused."): `Polar(-8, 90)` is the position 8° out at 270°. A
      literal `Polar` (in the review report and the checker's sentences as written), a whole
      position's choice that is one (on the console and in `params` as written), and a setting
      placing a `Polar`'s eccentricity whose choices, start or range go below 0, or with no lowest
      (`_eccentricity_reach`); -0 is the center, and is not.

    A setting is warned once, naming the first place it is used; a plan condition's value is
    `_condition_spellings`'. What is no number is `bad-placement`'s."""
    params = {p.name: p for p in trial.params}
    uses, literals = _spelling_uses(trial)
    findings: list[Finding] = []
    for said, at, kind in literals:
        findings.append(Finding("negative-eccentricity", _negative_said(
            said, at, _where_reason({kind}, "the review report and the checker's sentences")),
            blocking=False, accepted_in=SESSION_KINDS, subjects=(said.split(": its ")[0],)))
    for (role, name), places in uses.items():
        param = params.get(name)
        if param is None:
            continue
        where, kinds = places[0][0], {kind for _, kind in places}
        subject = (f"setting {name!r}",)
        if role == "whole":
            choice = next((c for c in param.choices if isinstance(c, Polar)
                           and _is_number(c.eccentricity) and _real(c.eccentricity)
                           and c.eccentricity < 0), None)
            if choice is not None:
                # The review report shows a setting by its name, never its choices (re-review
                # 2's S1); a plan condition's value it does show (`_condition_spellings`).
                findings.append(Finding("negative-eccentricity", _negative_said(
                    f"setting {name!r}, placing {where}, can be", choice, _where_reason(
                        kinds, "the console and `params`")),
                    blocking=False, accepted_in=SESSION_KINDS, subjects=subject))
        elif role == "direction":
            found, write, example = _direction_reach(param)
            if found:
                findings.append(Finding("direction-outside-0-360", (
                    f"setting {name!r} places the direction of {where} and can be "
                    f"{', '.join(found)}, outside 0 to 360: " + _held_reason(role, kinds, example)
                    + f"; give {name!r} directions from 0 to 360 ({'; '.join(write)})"),
                    blocking=False, accepted_in=SESSION_KINDS, subjects=subject))
        else:
            found, write, example = _eccentricity_reach(param)
            if found:
                findings.append(Finding("negative-eccentricity", (
                    f"setting {name!r} places the eccentricity of {where} and can be "
                    f"{', '.join(found)}, below 0: " + _held_reason(role, kinds, example)
                    + f"; {'; '.join(write)}"),
                    blocking=False, accepted_in=SESSION_KINDS, subjects=subject))
    return findings


def _condition_spellings(task: Task) -> list[Finding]:
    """**A plan condition's value written two ways** (the controller, 2026-10-30, on the C3 plan's
    outline, under the PI's "Warn at load" of that day: a condition gives a setting a value the
    task holds as surely as a choice does): a condition giving a setting used as a direction a
    number outside [0, 360), or one used as an eccentricity a number below 0, or a whole position
    a `Polar` below 0, is warned once per setting and condition, in every kind, its reason from
    where the setting is used in any of the task's structures (`_spelling_uses`), a factorial's
    conditions included (`variation.expanded`; engine build C3): a level is a value the task
    gives. A condition's own range is drawn, and its draws written from 0 to 360. Plans that are
    no plans are `_plan_faults`', and read here only as far as they are."""
    several = len(task.structures) > 1
    uses: dict[tuple[str, str], list[tuple[str, str]]] = {}
    for structure_name, structure in task.structures.items():
        if not isinstance(structure, Trial):
            continue
        found, _ = _spelling_uses(structure)
        for key, places in found.items():
            uses.setdefault(key, []).extend(
                (f"in structure {structure_name!r}: {where}" if several else where, kind)
                for where, kind in places)
    findings: list[Finding] = []

    def real(value: object) -> bool:
        return _is_number(value) and _real(value)

    for plan_name, plan in task.plans.items():
        for block in plan.blocks if isinstance(plan.blocks, (list, tuple)) else ():
            conditions = getattr(expanded(block) if isinstance(block, Block) else block,
                                 "conditions", ())
            for condition in conditions if isinstance(conditions, (list, tuple)) else ():
                values = getattr(condition, "values", None)
                if not isinstance(values, dict):
                    continue
                of = (f"plan {plan_name!r}: block {getattr(block, 'name', '?')!r}'s condition "
                      f"{getattr(condition, 'name', '?')!r} sets")
                subject = (f"plan {plan_name!r}: block {getattr(block, 'name', '?')!r}: condition "
                           f"{getattr(condition, 'name', '?')!r}: setting")
                for setting, value in values.items():
                    if not isinstance(setting, str):
                        continue
                    for role in ("direction", "eccentricity", "whole"):
                        places = uses.get((role, setting))
                        if not places:
                            continue
                        where, kinds = places[0][0], {kind for _, kind in places}
                        if role == "direction" and real(value) and not 0 <= value < 360:
                            detail = (f"{of} {setting!r} to {value:g}, outside 0 to 360, and "
                                      f"{setting!r} places the direction of {where}: "
                                      + _held_reason(role, kinds, float(value))
                                      + f"; write {_spelled(value)} for {value:g}")
                            code = "direction-outside-0-360"
                        elif role == "eccentricity" and real(value) and value < 0:
                            detail = (f"{of} {setting!r} to {value:g}, below 0, and {setting!r} "
                                      f"places the eccentricity of {where}: "
                                      + _held_reason(role, kinds, float(value))
                                      + f"; give it {-value:g} at the opposite direction (its "
                                        f"direction + 180°)")
                            code = "negative-eccentricity"
                        elif (role == "whole" and isinstance(value, Polar)
                              and real(value.eccentricity) and value.eccentricity < 0):
                            detail = _negative_said(
                                f"{of} {setting!r}, placing {where}, to", value, _where_reason(
                                    kinds, "the console, `params` and the review report"))
                            code = "negative-eccentricity"
                        else:
                            continue
                        findings.append(Finding(code, detail, blocking=False,
                                                accepted_in=SESSION_KINDS,
                                                subjects=(f"{subject} {setting!r}",)))
    return findings


def _trial_display_faults(trial: Trial) -> list[Finding]:
    """The trial's own display settings: a known periphery (engine spec §5.3), and per-eye
    backgrounds only on the stereoscope (§4.4)."""
    from wl_xcon.task import PERIPHERY

    findings: list[Finding] = []
    if trial.periphery == "center_scale":
        findings.append(Finding("center-scale-retired", (
            'periphery="center_scale" draws every stimulus at the screen center\'s size per '
            'degree, which the PI retired on 2026-10-19 ("Every stimulus is drawn in true visual '
            'angle; a task declaring center scale is refused at load"): remove it, or write '
            '"true_angle", and each stimulus is drawn in true visual angle about its own '
            "direction, the same size wherever it is")))
    elif trial.periphery not in PERIPHERY:
        findings.append(Finding("bad-periphery", (
            f"periphery {trial.periphery!r} is not one of {', '.join(PERIPHERY)}")))
    if trial.view != "stereoscope" and (
        trial.background_left is not None or trial.background_right is not None
    ):
        findings.append(Finding("per-eye-background", (
            f"a per-eye background in a task written for {trial.view!r}; only the "
            f"stereoscope shows each eye its own")))
    return findings


def _view_faults(trial: Trial, geometry: Geometry | None) -> list[Finding]:
    """A task says which setup it is written for, and is held to it (direct-view
    spec §3).

    **Stereo content needs the stereoscope, with or without a geometry**: it is a
    property of the task, not of the session, so it is refused at every load. **Against
    a geometry, a task written for the other setup is a warning, naming both and saying what
    the other setup changes** (XC-352's A12; the PI, 2026-10-11), unless it is a stereoscope
    task that shows each eye its own image -- a disparity, one eye, a position or a
    background per eye (`_per_eye_content`) -- in direct view, which an unmirrored screen
    cannot show, and that stays refused. The field check holds it to the setup it runs in
    (`_offscreen_stimuli`), so a caller that passes the session's geometry has nothing else
    to do. `taskd` and
    `wlx check` are those callers (`wlx run --rig --view` and `wlx check --rig`, which
    take the field from the rig file); without a geometry (the tests; `wlx review` checks
    nothing) only the stereo-content finding is reachable. An unrecognized `view` is refused
    outright, as an unrecognized eye is: it would be checked as neither.
    """
    if trial.view not in TRIAL_VIEWS:
        return [
            Finding(
                "unknown-view",
                f"the task's view is {trial.view!r}; it must be one of "
                f"{', '.join(TRIAL_VIEWS)}. An unrecognized setup is not a "
                f"declaration, and nothing could be checked against it",
            )
        ]
    findings: list[Finding] = []
    if trial.view != "stereoscope":
        findings += [
            Finding(
                "needs-stereoscope",
                f"{what}, and the task declares view={trial.view!r}; only the "
                f"stereoscope shows each eye its own image, so declare "
                f"view='stereoscope'. On an unmirrored screen both eyes see both "
                f"images, which is not the stimulus the task describes",
            )
            for what in _stereo_content(trial)
        ]
    if geometry is not None and trial.view not in ("either", geometry.view):
        written = (f"the task is written for {trial.view!r} and is checked against "
                   f"{geometry.view!r}")
        both = _stereo_content(trial) + _per_eye_content(trial)
        if geometry.view == "direct" and both:
            findings.append(Finding("wrong-setup", (
                f"{written}: {both[0]}, which an unmirrored screen cannot show, since each eye "
                f"would see both images (direct-view spec §3)")))
        elif geometry.view == "direct":
            findings.append(Finding("wrong-setup", (
                f"{written}: here both eyes see the whole panel, unmirrored, at "
                f"{geometry.viewing_distance_cm:g} cm; it shows nothing that needs each eye "
                f"its own image, so it runs, but it was not designed for this setup "
                f"(direct-view spec §3)"), blocking=False, accepted_in=SESSION_KINDS))
        else:
            stop = ("its field" if geometry.mask_deg is None
                    else f"the ±{geometry.mask_deg:g}° mask")
            findings.append(Finding("wrong-setup", (
                f"{written}: here each eye sees its own half of the panel, inside "
                f"{stop}, through the mirrors at "
                f"{geometry.viewing_distance_cm:.2f} cm; its positions and sizes are degrees, so "
                f"they hold, but it was not designed for this setup (direct-view spec §3)"),
                blocking=False, accepted_in=SESSION_KINDS))
    return findings


def _per_eye_content(trial: Trial) -> list[str]:
    """What a stereoscope task shows each eye that `_stereo_content` does not name: a position
    per eye (engine spec §5.4), by a `Show` or an `Update`, and a background per eye (§4.4). An
    unmirrored screen cannot show either, so neither runs in direct view (`_view_faults`)."""
    found = []
    for state, action in actions_of(trial):
        if isinstance(action, Show) and (
            action.stimulus.at_left is not None or action.stimulus.at_right is not None
        ):
            found.append(f"state {state!r} gives {action.stimulus.name!r} a position per eye")
        elif isinstance(action, Update) and any(
            action.changes().get(eye) is not None for eye in ("at_left", "at_right")
        ):
            found.append(f"state {state!r} gives {action.stimulus!r} a position per eye")
    if trial.background_left is not None or trial.background_right is not None:
        found.append("it gives each eye its own background")
    return found


def _has_rds(looks) -> bool:
    """Whether an appearance is a random-dot stereogram. `_appearances` reports an
    `Array`'s own `looks`/`among` as appearances of their own, so an array of
    stereograms is found through them (review I1(b)), once."""
    return isinstance(looks, RDS)


def _disparity_is_zero(value, trial: Trial) -> bool:
    """Whether a disparity value is provably zero (review I1(a)).

    A literal is zero only at exactly `0.0`, and one that is no number is not provably
    zero (`_placement_faults` refuses it; reading it as a float raised out of `check`). A
    parameter is zero only if it is *declared* and its whole domain is zero: every
    `choices` entry is `0.0`, or `low == high == 0.0`. An undeclared parameter, or one with
    neither a two-sided range nor `choices`, is not provably anything, so it counts as
    stereo content rather than failing open the way the `(0, 0)` that `_widest` read such a
    parameter as did (`_widest` is gone since Task 10's review, fix round 2; `_span`).
    """
    if not isinstance(value, P):
        return _literal(value) == 0.0
    param = next((p for p in trial.params if p.name == value.name), None)
    if param is None:
        return False
    if param.choices:
        return all(choice == 0.0 for choice in param.choices)
    if param.low is not None and param.high is not None:
        return param.low == 0.0 and param.high == 0.0
    return False


def _stereo_content(trial: Trial) -> list[str]:
    """Everything a task shows that only the stereoscope can: disparity, a
    random-dot stereogram (direct-view spec §3), and a stimulus shown to one eye.

    **Parameter choices count**, for `_appearances`' reason: an appearance only a
    parameter selects is as real as one written into a `Show`.
    """
    found = [
        "it can show a random-dot stereogram"
        for looks in _appearances(trial)
        if _has_rds(looks)
    ]
    for state, action in actions_of(trial):
        if isinstance(action, Show):
            name, carrier = action.stimulus.name, action.stimulus
        elif isinstance(action, Update):
            name, carrier = action.stimulus, action
        else:
            continue
        if not isinstance(carrier.disparity, Unchanged) and not _disparity_is_zero(
            carrier.disparity, trial
        ):
            found.append(f"state {state!r} gives {name!r} disparity")
        if not isinstance(carrier.eye, Unchanged) and carrier.eye != "both":
            found.append(f"state {state!r} shows {name!r} to the {carrier.eye} eye only")
    return found
