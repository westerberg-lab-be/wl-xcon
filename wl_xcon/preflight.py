"""Pre-flight: what is checked before a run starts (P4d-2b spec §6.2), under S9a §10's
one rule.

**The rule** (PI, 2026-09-19): **fail** blocks; **unknown** proceeds only on an
acknowledgement, by name, written into the record (`runs.jsonl`); **pass** proceeds. The
failure it is shaped against is a gate that cries wolf and gets clicked through, so it
refuses only on evidence of a problem and records acceptance where evidence is merely
absent. `gate` is the rule; the items are what it is asked about: the task's load-time
checks in the session's setup, the run's warnings not yet accepted this session (engine
build B), its starting values, the animal's bounded config and, in the stereoscope, its
settings, each reward entry the task pays through (`rewards`), the out-of-cage mark and limit,
and the two things nothing measures yet; and, in a demo, whether the task's inputs each have a
number key (`demo_inputs`; demo mode §3.4).

**Welfare-critical: `out_of_cage` and `gate`** (`docs/design/architecture.md`). The first
is what refuses a new run once the out-of-cage limit is reached between runs (spec §6.1);
the second is what lets an unknown through. **And `missing_sizes`, proposed for the list** (the
reward structure's item 10, approved as a design by the PI 2026-12-19; it joins the list with its
code's review, the plan's Task 20): it fails a run whose task pays a size with no maximum. The other items are ordinary: each is an
item a person reads, and a wrong one fails or passes a run that `taskd` still checks
itself -- `Session.run` refuses a blocking finding and a missing mark on its own.
`unmeasured`'s pump rule is off the list by the PI's ruling (2026-09-30), with
`service._Routed.drain`: both were proposed for it at the b3a-1 review and taken back off.

**No pre-flight ends the service**: nothing a task file or its declarations do raises out
of `task` or `values`, and `service.Service._preflight` turns whatever any item's check
raises into that item's fail.
"""

from __future__ import annotations

import dataclasses
import math
from collections.abc import Collection
from datetime import date
from pathlib import Path

from wl_xcon import actor as actors
from wl_xcon import link as _link
from wl_xcon import pointer, warnlist
from wl_xcon.actor import Actor, Box, Member
from wl_xcon.bounds import Bounds, Exceeded
from wl_xcon.check import (
    IMPOSSIBLE, _outside, _staircase_levels, beyond_range, check_task, impossible,
    in_reach, parameters_used, pool_swaps, undrawable, unplaced, unpooled, unstarted,
)
from wl_xcon.check import laid_out as check_laid_out
from wl_xcon.cli import _load_bounds, _load_subject_settings, _load_task_parts, _setup_words
from wl_xcon.findings import Finding
from wl_xcon.library import rig_findings
from wl_xcon.link import Preflight, PreflightItem
from wl_xcon.rewardrules import DEFAULT, Pick
from wl_xcon.sizes import build
from wl_xcon.sizes import lacking as sizes_lacking
from wl_xcon.task import (
    FIXATION_SETTLE, Block, Condition, Distribution, Param, Task, rewards_of,
)
from wl_xcon.variation import directions, expanded, extremes, in_force, own_ranges
from wl_xcon.welfare import OUT_OF_CAGE, Absent, Simulated

PASS, UNKNOWN, FAIL = "pass", "unknown", "fail"

#: The items' names, as a person acknowledges them.
TASK_CHECKS = "task checks"
WARNINGS = "warnings"
STARTING_VALUES = "starting values"
BOUNDED_CONFIG = "bounded config"
SUBJECT_SETTINGS = "subject settings"
OUT_OF_CAGE_MARK = "out of cage"
PUMP_CALIBRATION = "pump calibration"
EYE_TRACKER = "eye tracker"
#: A demo's alone (demo mode §3.4): whether each input the task waits on has a number key.
DEMO_INPUTS = "demo inputs"
#: **Whether every size the run's task pays has a maximum** in the animal's limits
#: (`missing_sizes`; the reward structure's §8, item 10).
REWARD_SIZES = "reward sizes"

#: **When a pump's calibration record is odd enough for a person to look at it** (`unmeasured`): dated
#: after today, or a volume per turn of the pump more than this factor off wl-juicer's nominal 50 µL
#: (its design, at its `5deca59`). The turn is what is compared, not the dose: a pump set to give one
#: to four turns a dose is an ordinary one. **The factor is a starting guess**, an engineering default
#: no one has measured (XC-697). A record's age never asks: it warns (`warnlist.of_pump_calibration`).
NOMINAL_UL_PER_TURN = 50.0
ODD_TURN_FACTOR = 2.0

#: **A layout the pre-flight could not judge** (`laid_out`): a check that raised, refused under a
#: code of its own so the starting values item and the warnings record name no cause nobody found
#: (the console settings build's whole-build review, m2).
LAYOUT_UNJUDGED = "layout-unjudged"
#: **What the starting-values item says of a value given for a setting the run draws** (`values`;
#: the pop-out revision's whole-build review, M5): a warning in words, never a refusal.
DRAWN_GIVEN = "a starting value given for a setting the run draws is not used"


def _said(refused: SystemExit, path: Path) -> str:
    """What a file's `sys.exit` said. A bare `sys.exit()` says nothing, and a fail with
    an empty sentence is one a person cannot act on."""
    code = refused.code
    if isinstance(code, str) and code.strip():
        return code
    return f"{path.name} ended its own load without saying why (exit {code!r})"


def task(path: Path, allocation, geometry, calibration, deployment=None,
         plan: str | None = None,
         start_block: str | None = None,
         frame_period: float | None = None,
         bounds=None, ml_per_dose: float | None = None,
         ) -> tuple[PreflightItem, Task | None, list]:
    """The task's load-time checks in the session's setup: **fail** if it will not load -- a file
    with trials and no task object among them (engine build C1) --, if its checks do not finish,
    or if any finding blocks (`check.check_task`: each structure's and the task object's own).
    Returns the loaded task object too, for `values`. **Nothing a task file does raises out of here**, nor out of
    `values`; and the service contains whatever any item's check raises
    (`Service._preflight`), since it takes a pre-flight on every check and start and a
    raise there would end it.

    **Its findings come back too**, for the run's `warnings` item: a warning is never this
    item's fail, whatever the session's kind; and `calibration` is the session's (the default in
    the place of a record that will not load, since XC-352's E1). **The session's deployment**
    makes a task that needs a fixed head a warning in any but a head-fixed session, never this
    item's fail (engine spec §20.1; XC-277; the PI, 2026-10-11). **A plan the task does not
    declare fails it too** (engine build C2b), so `gate` refuses a start naming one unchanged;
    **and a block of it the run cannot start at** (`start_block`; `check.unstarted`; the pop-out
    search build's Task 6). **Timings are counted in the session's frames** (`frame_period`,
    `check.FRAME_PERIOD` where none is named; XC-505's warning). **And a duplicate name fails it**
    (the paradigms design §5.7; `library.rig_findings`): its declared name another task file beside
    it declares, or two of its configs sharing one, naming both files; a shared code or a home or
    also-in paradigm the rig cannot read is a warning among its findings. **And its sizes, built once
    as its first trial's table would be** (`sizes.build`; the reward structure's §8 and §10),
    against the animal's `bounds` at the session's `ml_per_dose` (a kiosk lane's calibration;
    `None` on a rig): one past 15 doses fails it with the build's sentence, so the run does not
    start. With no `bounds`, no table is built, **nor where a size has no maximum**: the `reward
    sizes` item (`missing_sizes`) fails for that, and asks for it, so one cause fails one item
    (the controller's ruling F37)."""
    try:
        parts = _load_task_parts(path)
        loaded = parts.task
    except SystemExit as refused:
        return PreflightItem(TASK_CHECKS, FAIL, _said(refused, path)), None, []
    except Exception as broken:  # noqa: BLE001 -- a task file is code; its fault is this item's
        return (
            PreflightItem(
                TASK_CHECKS, FAIL, f"{path.name} did not load: {type(broken).__name__}: {broken}"
            ),
            None,
            [],
        )
    try:
        findings = check_task(loaded, allocation, geometry=geometry, calibration=calibration,
                              deployment=deployment, source=path, frame_period=frame_period)
        blocking = [f for f in findings if f.blocking]
        # **The task among its library** (the paradigms design §5.7): a duplicate name fails this
        # item, and a shared code or an unread paradigm joins the run's warnings.
        duplicates, among = rig_findings(path, parts)
        findings = [*findings, *among]
    except Exception as broken:  # noqa: BLE001 -- the checks run on code; their fault is this item's
        # Fix round 1 of Task 8: `check` can raise on a task shape it does not expect (it did,
        # XC-156, closed 2026-10-29; a check is code), and a pre-flight that raised took
        # `wlx taskd` down with the animal out. A check that did not finish has not passed, so
        # it fails.
        return (
            PreflightItem(
                TASK_CHECKS,
                FAIL,
                f"{path.name}'s load-time checks did not finish: "
                f"{type(broken).__name__}: {broken}",
            ),
            loaded,
            [],
        )
    unknown = list(duplicates)
    if plan is not None and plan not in loaded.plans:
        unknown.append(f"the task declares no plan {plan!r}; its plans are "
                       + (", ".join(map(repr, loaded.plans)) or "none"))
    started = unstarted(loaded, plan, start_block)
    if started is not None:
        unknown.append(started)
    # **Not where a size has no maximum** (the controller's ruling F37): the `reward sizes` item
    # (`missing_sizes`) fails for that, with the ask, so one cause fails one item -- and for its
    # own check raising, which that item says (`service.Service._preflight` contains it).
    priced = False
    if bounds is not None and not blocking:
        try:
            priced = missing_sizes(loaded, bounds).result == PASS
        except Exception:  # noqa: BLE001 -- the `reward sizes` item says what raised
            priced = False
    if priced:
        try:
            declared = rewards_of(loaded)
            build(declared, {}, bounds, Pick(declared.default, DEFAULT), ml_per_dose=ml_per_dose)
        except ValueError as refused:
            unknown.append(str(refused))
    if blocking or unknown:
        return (
            PreflightItem(
                TASK_CHECKS, FAIL,
                "; ".join([*(f"{f.code}: {f.detail}" for f in blocking), *unknown]),
            ),
            loaded,
            findings,
        )
    return (
        PreflightItem(
            TASK_CHECKS,
            PASS,
            f"{path.name} passes its load-time checks in "
            f"{_setup_words(geometry.view, geometry.half_ipd_cm)}",
        ),
        loaded,
        findings,
    )


def missing_sizes(task: Task, bounds, where: "str | None" = None) -> PreflightItem:
    """**Welfare-critical, to be listed** (the reward structure's §8 and §16, item 10, approved by
    the PI 2026-12-19; it joins the list at the plan's Task 20). **Fail** naming each size `task`
    pays that has no maximum in the animal's limits (`bounds`), else **pass**: every size its
    reward declaration declares, and the base of each linked size, which covers every size a token
    exchange pays, since one must be declared (the controller's ruling F40). The run does not start
    on a fail (`gate`, unchanged) until a person enters the size's starting value and maximum (the
    console's ask, `link.AddSize`, saved by `sizes.ask`) or adds it to the file this names. **The
    sentence names the bounded config `where` the limits were read from**, by default
    `subjects/<animal>/bounds.py` (the plan's Call 7), the file a kiosk lane's sizes are added to by
    hand; `wlx run`, which has no console, refuses with it, naming its `--bounds` file (the
    controller's follow-up to Task 11)."""
    lacking = sizes_lacking(rewards_of(task), bounds)
    animal = bounds.subject
    where = f"subjects/{animal}/bounds.py" if where is None else where
    if not lacking:
        return PreflightItem(REWARD_SIZES, PASS,
                             f"every size the task pays has a maximum in {animal}'s limits")
    listed = ", ".join(repr(name) for name in lacking)
    has, whose = ("has", "its") if len(lacking) == 1 else ("have", "each one's")
    return PreflightItem(
        REWARD_SIZES, FAIL,
        f"{listed} {has} no maximum in {animal}'s limits ({where}), and a "
        f"size is never paid unbounded: a person enters {whose} starting value and maximum "
        f"before the run starts")


def warnings(entries, kind: str, accepted) -> tuple[PreflightItem, list]:
    """The run's warnings (engine spec §19.2-19.3): the rig's calibration's, the deployment's
    and its task's. **Fail** when the session's kind does not accept one (since the PI's rulings
    on XC-352, 2026-10-11, no warning the rig lists is one; a calibration that will not load or
    is dated after today was); **unknown**, acknowledged by name, when any is not yet accepted this
    session -- returned, so the start that acknowledges them records each; **pass** when each
    was.

    **An unknown says every warning it asks to accept, whole** (XC-353; the PI, 2026-10-11:
    warnings "with an explanation of why it may not be a good idea"): its head -- the count and
    each code, a repeated one named once with its count ("luminance-step ×30"), in the order
    the codes first appear -- then each warning's code and every word of its sentence. One
    acknowledgement of this item accepts them all, so each is shown in full before it is
    accepted, on the page and at a terminal alike. **Nothing here cuts it, and no length fails
    it** (XC-352's B1: a display limit is no reason to refuse a run); it is on a frame only
    between runs (`Session.run` clears it as a run starts).

    **A fail is cut to `link.NOTE_LIMIT` characters and "…"**: it accepts nothing, and the
    gate's refusal quotes it. The warnings returned keep every word: they, never this
    sentence, are what a start accepts and `warnings.jsonl` records."""
    entries = list(entries)
    outside = warnlist.refused(entries, kind)
    if outside:
        return PreflightItem(WARNINGS, FAIL, _link.cut(
            f"a {kind} session does not accept {warnlist.sentence(outside)}", _link.NOTE_LIMIT,
        )), []
    owed = warnlist.owed(entries, accepted)
    if owed:
        counts: dict[str, int] = {}
        for entry in owed:
            counts[entry.code] = counts.get(entry.code, 0) + 1
        codes = ", ".join(code if n == 1 else f"{code} ×{n}" for code, n in counts.items())
        return (
            PreflightItem(
                WARNINGS, UNKNOWN,
                f"{len(owed)} not yet accepted this session ({codes}): "
                f"{warnlist.sentence(owed)}",
            ),
            owed,
        )
    return PreflightItem(
        WARNINGS, PASS, f"{len(entries)} warning(s), each accepted this session" if entries else "none",
    ), []


def starting(task: Task, given: dict) -> dict:
    """A run's starting values: its task's own (`Param.start`), with what a console sent over
    them (P4d-2b spec §6.2; S8 §3.4)."""
    starts = {param.name: param.start for param in task.params if param.start is not None}
    return {**starts, **given}


def beyond(task: Task | None, given: dict, allocation, geometry, calibration, deployment,
           plan: str | None = None) -> list:
    """**A run's starting values outside their declared ranges** (the PI, 2026-10-11, XC-352's D2):
    the load-time checks run again with each range widened to its value (`check.beyond_range`),
    the session's setup, calibration and deployment theirs. Its warnings join the run's warnings
    item and what blocks fails the starting values item (`values`). **Nothing raises out of
    here**: a check that does not finish refuses the values, saying only what is known -- that
    the checks could not run, and why -- since what raised can be a bound that cannot be compared
    with any value, and no value need be outside its range (Task 10's review, M3). **And each
    condition of the run's plan**, its values over the starting ones (engine build C2b): a value
    a condition sets is held to its range as a starting value is, each finding naming it, its
    factorial expanded (engine build C3).

    **And what the run draws** (engine build C3's spec §11): each draw in force where a condition
    of the run plays -- the task's, a block's own, a condition's own range -- that can reach past
    its setting's declared range is checked widened to each end it reaches, as a starting value
    is: a warning, refused where it breaks the run, each finding naming the plan, block,
    condition and draw (`_widened`). **And the trials no animal can get right** (the spec's §9;
    the PI, 2026-10-30, Q10, "Refuse in file and live"; the C3 plan's review, I-5): judged at the
    run's starting values, each refused, so the starting values item fails (`_impossible`). A
    check that does not finish refuses, saying which could not run."""
    if task is None:
        return []
    try:
        found = _widened(task, starting(task, given), allocation, geometry, calibration,
                         deployment, plan)
    except Exception as broken:  # noqa: BLE001 -- the checks run on code; their fault refuses
        found = [Finding("outside-range", (
            f"the load-time checks could not be run again with each range widened to its "
            f"starting value ({type(broken).__name__}: {broken}), so what the starting values "
            f"would break is unknown"))]
    try:
        found += _impossible(task, given, plan)
    except Exception as broken:  # noqa: BLE001 -- the check runs on code; its fault refuses
        found.append(Finding(IMPOSSIBLE, (
            f"the check for a trial no animal can get right could not be run at the starting "
            f"values ({type(broken).__name__}: {broken}), so whether they make one is unknown")))
    return found


def laid_out(task: Task | None, given: dict, plan: str | None, allocation, geometry, calibration,
             deployment, frame_period: float | None = None, fixation_codes: bool = True) -> list:
    """**The layout at the run's values** (the console settings design's §4: "warnings come from
    the layout actually set"; `check.laid_out`): at its starting values (`starting`), for each
    block and condition it plays, the condition's values over them, and each setting a draw gives
    -- the task's, the block's own, the condition's own range -- and each staircase's setting
    judged over its two ends (`variation.extremes`, `check._staircase_levels`), as a `(least,
    most)` span the checks reason over whole. **A finding that blocks fails the starting values
    item** (`values`'s `refused`; a stimulus off the field), and **each warning is offered for
    acceptance at the start** with the run's others (`Service._preflight`), each naming the plan,
    block and condition where the run first meets it, and one met at several said once. A check
    that raises is a blocking finding saying it could not be run (`LAYOUT_UNJUDGED`). **And two
    objects whose looks the pool swaps** (`check.pool_swaps`, `pool-swaps-at-two-objects`; XC-475),
    a warning judged over the blocks the run plays at its starting values, each staircase read
    there rather than over its settings' declared ranges. Returns the findings, as
    `beyond` does. Timings are counted in the session's frames (`frame_period`; XC-505's
    warning), and `fixation_codes` says whether the run strobes its fixations (`check.laid_out`).
    Between runs, never in a frame."""
    if task is None:
        return []
    try:
        start = starting(task, given)
        declared = {param.name: param for param in task.params}
        turned = directions(task)
        asked: dict[tuple, list] = {}
        found: list = []
        said: list = []
        for block in _played(task, plan):
            drawn = in_force(task, block)
            for condition in block.conditions:
                values = {**start, **condition.values}
                for name, (draw, _) in {**drawn, **own_ranges(condition)}.items():
                    ends = extremes(draw, declared.get(name), direction=name in turned)
                    if ends:
                        values[name] = (min(ends), max(ends)) if len(ends) > 1 else ends[0]
                staircase = block.staircase
                if staircase is not None:
                    levels = [level for level in _staircase_levels(staircase, declared)
                              if isinstance(level, (int, float)) and not isinstance(level, bool)
                              and math.isfinite(level)]
                    if levels:
                        values[staircase.setting] = (min(levels), max(levels))
                key = tuple(sorted((name, repr(value)) for name, value in values.items()))
                if key not in asked:
                    asked[key] = check_laid_out(task, values, allocation=allocation,
                                                geometry=geometry, calibration=calibration,
                                                deployment=deployment, frame_period=frame_period,
                                                fixation_codes=fixation_codes)
                where = ("the plain run" if plan is None else
                         f"plan {plan!r}, block {block.name!r}, condition {condition.name!r}")
                for finding in asked[key]:
                    if finding in said:
                        continue
                    said.append(finding)
                    found.append(dataclasses.replace(finding, detail=f"in {where}: "
                                                                     f"{finding.detail}"))
        # **Two objects whose looks the pool swaps** (XC-475; the PI, 2026-12-03, "Check the
        # actual settings, warn"): over the blocks the run plays at its starting values, a block's
        # staircase read at them (`check.pool_swaps`), a warning each block names itself in.
        run = "the plain run" if plan is None else f"plan {plan!r}"
        found += [dataclasses.replace(finding, detail=f"in {run}, {finding.detail}")
                  for finding in pool_swaps(task, _played(task, plan), start, specials="set")]
        return found
    except Exception as broken:  # noqa: BLE001 -- the checks run on code; their fault refuses
        return [Finding(LAYOUT_UNJUDGED, (
            f"the layout at the run's values could not be judged ({type(broken).__name__}: "
            f"{broken}), so whether a stimulus leaves the field is unknown"))]


def _played(task: Task, plan: str | None) -> list[Block]:
    """The blocks a run plays, as `Session._plan` plays them: a plan's, each with its factorial
    expanded (`variation.expanded`), or the plain run's one block, under the task's draws (engine
    build C3). No block for a plan the task does not declare, which fails the task checks item."""
    if plan is None:
        return [Block("session", [Condition("session", {}, target=1)])]
    if plan not in task.plans:
        return []
    return [expanded(block) for block in task.plans[plan].blocks]


def _widened(task: Task, start: dict, allocation, geometry, calibration, deployment,
             plan: str | None) -> list:
    """`beyond`'s widened checks (`check.beyond_range`): the starting values'; in a run of a
    plan, each condition's values over them; and each draw that can reach past its setting's
    declared range, at each extreme past it alone (`_ends`), with the starting values and its
    condition's. **Asked once per distinct set of values outside their ranges**, which is all
    `beyond_range`'s answer depends on (the C3 plan's call 27), so a factorial's cells under one
    draw cost one check. **A draw's finding is said once**, where the run first reaches it, and
    never one the starting values or a condition's values gave already."""
    declared = {param.name: param for param in task.params}
    turned = directions(task)
    asked: dict[tuple, list] = {}

    def wide(values: dict) -> list:
        past = tuple(sorted((name, repr(value)) for name, value in values.items()
                            if name in declared and _outside(declared[name], value)))
        if past not in asked:
            asked[past] = beyond_range(task, values, allocation, geometry=geometry,
                                       calibration=calibration, deployment=deployment)
        return asked[past]

    found = list(wide(start))
    said = list(found)
    blocks = _played(task, plan)
    for block in blocks:
        for condition in block.conditions:
            for finding in wide({**start, **condition.values}):
                if finding in found:
                    continue
                said.append(finding)
                found.append(dataclasses.replace(finding, detail=(
                    f"in plan {plan!r}, block {block.name!r}, condition "
                    f"{condition.name!r}: {finding.detail}")))
    for block in blocks:
        drawn = in_force(task, block)
        for condition in block.conditions:
            for name, (draw, key) in {**drawn, **own_ranges(condition)}.items():
                for reach in _ends(draw, declared.get(name), name in turned):
                    for finding in wide({**start, **condition.values, name: reach}):
                        if finding in said:
                            continue
                        said.append(finding)
                        found.append(dataclasses.replace(finding, detail=(
                            f"{_drawn_where(plan, block, condition, key, reach)}: "
                            f"{finding.detail}")))
    return found


def _ends(draw: Distribution, declared: Param | None, direction: bool = False) -> list[float]:
    """**Each extreme of a draw past its setting's declared range** (engine build C3's spec §11):
    the least and the most it can give (`variation.extremes`: a value of weight 0 left out, a set
    of no numbers none), each one outside the declared range (`check._outside`). None for a
    setting the task does not declare, nor for a draw the load refuses (`check.undrawable`),
    which no run takes. **A direction setting** (`direction`; `variation.directions`) is asked of
    `undrawable` as the load asks, and its draw is judged on the circle by arc containment
    (`variation.extremes`; the final whole-branch review's Minor 1), so a draw across 0 inside a
    range declared [0, 360], or in signed terms [-180, 180], is no warning, and an end past it is
    given as far past as the draw reaches, the range widened to it then holding the draw."""
    if declared is None or undrawable(draw, declared, direction=direction) is not None:
        return []
    return [end for end in extremes(draw, declared, direction=direction)
            if _outside(declared, end)]


def _drawn_where(plan: str | None, block: Block, condition: Condition, key: tuple,
                 reach: float) -> str:
    """Where a draw's widened finding arose, and which draw: the plain run, or the plan's block
    and condition; the draw by its key's first part (the C3 plan's call 7), at the extreme
    reached."""
    whose = {"task": "the task's draw", "block": "the block's draw"}.get(key[0], "its own range")
    said = f"{whose} of {key[-1]!r} at {reach:g}"
    if plan is None:
        return f"in the plain run, {said}"
    return f"in plan {plan!r}, block {block.name!r}, condition {condition.name!r}, {said}"


def _impossible(task: Task, given: dict, plan: str | None) -> list:
    """**The trials no animal can get right at a run's start** (engine build C3's spec §9; the
    PI, 2026-10-30, Q10, "Refuse in file and live"; the C3 plan's review, I-5): `check.impossible`
    over the blocks the run plays at its starting values (`starting`), each finding named by the
    plain run or the plan, as the load names it (`check._impossible_faults`). **But one the task's
    own starts give**: the load refused it, so the task checks item fails for it already, and the
    starting values item says only what the run's own values add. **A cued array is warned, never
    refused** (`cued`; the PI, 2026-10-31, on the engine C3 plan's Appendix B, item 17): what the
    two look checks find where a cue names the target is `cued-target`, a warning the run's
    warnings item lists, said only where the run's own values add it, as a refusal is."""
    blocks = _played(task, plan)
    run = "the plain run" if plan is None else f"plan {plan!r}"
    own = impossible(task, blocks, starting(task, {}), cued=True)
    return [dataclasses.replace(finding, detail=f"{run}: {finding.detail}")
            for finding in impossible(task, blocks, starting(task, given), cued=True)
            if finding not in own]


def values(task: Task | None, given: dict, refused=(), plan: str | None = None,
           calibration=None, fixation_codes: bool = True) -> PreflightItem:
    """A run's starting values -- its task's own (`Param.start`), with what a console
    sent over them (P4d-2b spec §6.2; S8 §3.4) -- against the task's declarations, the union of
    its trial structures' (engine spec §3.5):
    **fail** for a name it does not declare, a word where it takes a number, a choice it does
    not offer, or a declaration it cannot be compared with; for what `refused` holds, the
    findings that block once the checks are run again with a range widened to a value outside
    it (`beyond`; the PI, 2026-10-11, XC-352's D2: a value outside its range is a warning,
    never this item's fail, unless it breaks the run); and **for a number the task uses that
    nothing gives a value** (the
    b3a-2 plan, decision 2): a run started without one faults at its first trial
    (`run._resolve`), after `RUN_START`, so it is refused here instead, naming each. **And for
    a categorical parameter that places a window, a stimulus, an update or an array's objects,
    or sizes a window, that nothing gives a value** (`check.unplaced`; XC-415; the PI,
    2026-10-30: "Refuse to start", "A stimulus that cannot be drawn is a case where the run cannot
    proceed"), naming it and where: a whole position is given by a plan's condition, or by its
    setting's start where that is one of its choices (`Param.start`; XC-517), since nothing over
    the wire is one. **And for a task's pool naming
    no pairing** (`check.unpooled`; the pop-out search build's Task 5). A stimulus's appearance left
    unset is not refused: nothing in this build draws a trial's screen before the display process
    (engine build E), and the record writes `drawn` null for it (`record._stimuli`). Checked as
    `Session.set` checks a live value, non-finite numbers included. **Nothing a task's
    declarations hold raises out of here.** **A run of a plan** (engine build C2b) needs the
    numbers of the structures its conditions play only, and one that every condition playing a
    structure that uses it sets is given; so is a place. **A plain run's numbers are read over
    every structure, failing closed (the engine C1 plan's call 15), and its places over the default
    structure alone**, the one it plays (`Session._plan`; the review of XC-415's fix, I1), since a
    whole position can be given by nothing but a condition. **A number a draw gives is given**
    (engine build C3's spec §11 and call 24: no run is refused for a number "nothing gives"): in
    the plain run, one the task draws; in a plan's, one the block's own draw or the task's gives
    there (`variation.in_force`) or the condition draws from its own range, its factorials
    expanded, so the structure a factor's conditions play needs its numbers too. **A settle before
    the fixation code given to a run that strobes none** (`task.FIXATION_SETTLE`, without
    `fixation_codes`: a kiosk's lane) does nothing, and is said, never refused."""
    if task is None:
        return PreflightItem(
            STARTING_VALUES, FAIL, "the task did not load, so its values cannot be checked"
        )
    try:
        declared = {param.name: param for param in task.params}
        starts = {
            name: param.start for name, param in declared.items() if param.start is not None
        }
        # The numbers of every structure the run can play: a plain run's, every structure's,
        # failing closed (the engine C1 plan's call 15), less what the task draws; a plan's, the
        # structures its conditions play (engine build C2b), its factorials expanded, less what
        # each condition playing it sets or draws from its own range and what its block draws
        # (engine build C3's call 24: a drawn setting is given). Its places are read over the plan
        # as it plays, each factorial expanded, as `Session.run`'s backstop reads them (the ruling
        # on the plan's prospect run).
        blocks = _played(task, plan) if plan is not None and plan in task.plans else None
        if plan is None or plan not in task.plans:
            used = frozenset().union(
                *(parameters_used(s) for s in task.structures.values())) - frozenset(task.draws)
        else:
            used = frozenset()
            for block in blocks:
                drawn = in_force(task, block)
                used |= {
                    name for c in block.conditions
                    for name in parameters_used(task.structures[c.structure or task.default])
                    if name not in c.values and name not in drawn
                }
        merged = {**starts, **given}
        # Each place nothing gives a value, by its setting's name (XC-415).
        unset = dict(unplaced(task, merged, blocks))
        # **A starting value given for a setting the run draws** (the pop-out revision's
        # whole-build review, M5: `wlx demo --set fix_hold=...` was silently beaten by the draw):
        # every trial takes its own drawn value, so the one given does nothing; said, never
        # refused ("warnings over refusals"). A plain run's draws are the task's; a plan's, those
        # in force in every block it plays.
        if blocks is None:
            overdrawn = sorted(name for name in given if name in task.draws)
        else:
            overdrawn = sorted(name for name in given
                               if blocks and all(name in in_force(task, block) for block in blocks))
    except Exception as broken:  # noqa: BLE001 -- a task's declarations are code's output
        return PreflightItem(
            STARTING_VALUES,
            FAIL,
            f"the task's parameter declarations could not be read: "
            f"{type(broken).__name__}: {broken}",
        )
    wrong, outside = [], []
    for name, value in merged.items():
        param = declared.get(name)
        # **Fails closed per value** (the b3a-1 final review, Important 1): `Param` checks
        # none of its fields, so a bound typed as text or `choices` that are not a
        # collection pass `check()` and raise here -- and a raise out of a pre-flight
        # ended `wlx taskd` with the animal out. It fails this value and names it.
        try:
            if param is None:
                wrong.append(f"{name!r} is not a parameter this task declares")
            elif param.choices:
                if value not in param.choices:
                    wrong.append(f"{name!r} may only be one of {param.choices}")
            elif isinstance(value, bool) or not isinstance(value, (int, float)):
                wrong.append(f"{name!r} takes a number ({param.unit}), and {value!r} is not one")
            elif not math.isfinite(value):
                wrong.append(f"{name!r} is {value!r}, which is not a real number")
            elif param.whole and not float(value).is_integer():
                # **A whole setting's starting value that is a fraction** (`Param.whole`; the
                # console interface plan's Task 4, the controller's ruling: a run's starting values
                # judged whole, as a live value is in `Session._value_faults`), ahead of its bounds.
                wrong.append(f"{name!r} is a whole number of {param.unit}, and {value:g} is not one")
            elif (param.low is not None and value < param.low) or (
                param.high is not None and value > param.high
            ):
                outside.append(name)
        except Exception as broken:  # noqa: BLE001 -- see above
            wrong.append(
                f"{name!r} could not be checked against its declaration: "
                f"{type(broken).__name__}: {broken}"
            )
    for name in sorted(used):
        param = declared.get(name)
        if param is None:
            wrong.append(f"{name!r} is used by the task and is not declared")
        elif not param.choices and name not in merged:
            wrong.append(
                f"{name!r} is used by the task and has no starting value: the task "
                f"declares none, and none was sent"
            )
        elif name in unset and name not in merged:
            # A setting with choices left unset. One given a value none of them, `None` among
            # them, failed above, as `Session.set` refuses it; one with `None` among its choices
            # fails the task checks (`bad-placement`).
            wrong.append(unset[name])
    # **A pool naming no pairing** (`check.unpooled`; the pop-out search build's Task 5): its
    # trials would have nothing to draw, so the run is refused here, as `Session.run` refuses it.
    try:
        wrong += [said for _, said in unpooled(task, merged)]
    except Exception as broken:  # noqa: BLE001 -- a task's declarations are code's output
        wrong.append(f"the task's pool could not be checked: {type(broken).__name__}: {broken}")
    # **A luminance the session's panel (`calibration`) cannot show a color set at, not even its
    # apex, at any value its setting allows** (`check.in_reach`; XC-494): no trial could be
    # drawn, so the run is refused here. One some lower value it allows shows starts at the
    # panel's reachable top instead, with a warning the warnings item asks a person to accept
    # (the PI, 2026-11-20, "Start at the brightest it can, warn"; `Service._preflight`), so it
    # is never refused here.
    try:
        # Each named by its setting (the re-review's N4: two settings at one value said one
        # sentence twice, naming neither).
        wrong += [f"{name!r}: {said}" for name, said in in_reach(task, merged, calibration)[2]]
    except Exception as broken:  # noqa: BLE001 -- as above
        wrong.append(f"the task's color sets could not be checked: {type(broken).__name__}: "
                     f"{broken}")
    wrong += [f"{f.code}: {f.detail}" for f in refused]
    unused = "" if not overdrawn else (
        f"; {DRAWN_GIVEN} ({', '.join(repr(name) for name in overdrawn)}): the run draws "
        f"{'it' if len(overdrawn) == 1 else 'each'} every trial, so the value given does nothing; "
        f"set a value live, or change the draw, to hold one")
    if not fixation_codes and FIXATION_SETTLE in given and FIXATION_SETTLE in declared:
        unused += (f"; {FIXATION_SETTLE!r} was given and does nothing here: no eye tracker reads an "
                   f"animal at a kiosk, so no fixation code is sent for it to time")
    if wrong:
        return PreflightItem(STARTING_VALUES, FAIL, "; ".join(wrong) + unused)
    if outside:
        return PreflightItem(STARTING_VALUES, PASS, (
            f"{len(merged)} starting value(s), each declared; {len(outside)} outside its declared "
            f"range ({', '.join(repr(name) for name in outside)}), a warning the warnings item "
            f"asks to accept{unused}"))
    return PreflightItem(
        STARTING_VALUES, PASS,
        f"{len(merged)} starting value(s), each declared and in range{unused}"
    )


def files(bounds_path: Path, subject: str, settings_path: Path | None) -> list[PreflightItem]:
    """The animal's files, read again (spec §6.2: "fail if refused"): the bounded config
    loads and names this animal, and in the stereoscope its settings load. **The session runs
    under what it loaded when it opened**; a bounded config that no longer loads or names
    another animal, or settings that no longer load, are a sign something about this animal's
    files has gone wrong since, and block a new run. Settings naming another animal, or a
    half-IPD outside the drawn optics, pass, saying whose they are: each is a warning, which
    the run's warnings item lists from the session's open (the PI, 2026-10-11, XC-352's C7 and
    C8)."""
    items = []
    try:
        found = _load_bounds(bounds_path)
        if found.subject != subject:
            raise SystemExit(
                f"{bounds_path} now holds {found.subject!r}'s bounded config, and this "
                f"session is {subject!r}'s"
            )
        items.append(
            PreflightItem(
                BOUNDED_CONFIG,
                PASS,
                f"{bounds_path} loads and names {subject!r}; the session runs under the "
                f"config it loaded when it opened",
            )
        )
    except SystemExit as refused:
        items.append(PreflightItem(BOUNDED_CONFIG, FAIL, _said(refused, bounds_path)))
    except Exception as broken:  # noqa: BLE001 -- a bounds file is code
        items.append(
            PreflightItem(
                BOUNDED_CONFIG,
                FAIL,
                f"{bounds_path} did not load: {type(broken).__name__}: {broken}",
            )
        )
    if settings_path is not None:
        try:
            found = _load_subject_settings(settings_path)
            items.append(
                PreflightItem(
                    SUBJECT_SETTINGS,
                    PASS,
                    f"{settings_path} loads and gives {found.subject!r}'s half-IPD of "
                    f"{found.half_ipd_cm:g} cm; the session runs under the setup it opened with",
                )
            )
        except SystemExit as refused:
            items.append(PreflightItem(SUBJECT_SETTINGS, FAIL, _said(refused, settings_path)))
        except Exception as broken:  # noqa: BLE001 -- a settings file is code
            items.append(
                PreflightItem(
                    SUBJECT_SETTINGS,
                    FAIL,
                    f"{settings_path} did not load: {type(broken).__name__}: {broken}",
                )
            )
    return items


#: **The entry a calibration pays through, and the one it is started from** (the eye-calibration
#: block's design §11; the PI, 2026-12-12): half of it, the same maximum.
CALIBRATION_ENTRY, CORRECT_ENTRY = "reward_calibration", "reward_correct"


def _line_to_add(ref: str, bounds: Bounds) -> str:
    """The calibration's ceiling, `ref`, as a person types it into a bounds file's `ceilings`: half
    the file's `reward_correct` and its maximum (the design's §11). **Never the full reward**."""
    correct = bounds.ceilings[CORRECT_ENTRY]
    return (f'"{ref}": Ceiling(value={correct.value / 2:g}, maximum={correct.maximum:g}, '
            f'unit="{correct.unit}"),')


def reward_sizes(task: Task, bounds: Bounds, where: "str | None" = None) -> PreflightItem:
    """**The run's `reward sizes` item**: `missing_sizes`, whose result and sentence are its own, and,
    for a calibration whose own entry is the one lacking (the eye-calibration block's design §11;
    the PI, 2026-12-13, W1: "start at half reward_correct, same maximum, refuse to start without
    it"), **the line its entry starts from**, so a person answering the page's ask, or adding it to
    the file, sees the numbers. Never the full reward, and never entered by itself. Also `wlx run`'s
    refusal (`cli.main`), `Session.trials`' backstop and a rerun's (`Session._rerun_task`)."""
    item = missing_sizes(task, bounds, where)
    if item.result != FAIL or CALIBRATION_ENTRY not in sizes_lacking(rewards_of(task), bounds) \
            or CORRECT_ENTRY not in bounds.ceilings:
        return item
    return dataclasses.replace(item, said=(
        f"{item.said}; a calibration's starts at half the correct-trial reward, with the same "
        f"maximum: {_line_to_add(CALIBRATION_ENTRY, bounds)}"))


def out_of_cage(session) -> PreflightItem:
    """**Welfare-critical.** The out-of-cage mark and limit, on the session's own clock:
    **fail** when `welfare.preflight` refuses (no departure, the animal recorded home, a
    head-fixed session not fixed) or `welfare.must_stop` says the limit is reached --
    spec §6.1: "reached between runs, it refuses a new run, and the page asks for the
    return". `welfare` decides both; this reads them."""
    wall = session.wall_now()
    try:
        session.welfare.preflight(wall)
    except Exceeded as refused:
        return PreflightItem(OUT_OF_CAGE_MARK, FAIL, str(refused))
    stop = session.welfare.must_stop(wall)
    if stop is not None:
        return PreflightItem(
            OUT_OF_CAGE_MARK,
            FAIL,
            f"{stop}; no run starts past the limit -- end the session (End session) and "
            f"record the animal's return",
        )
    seconds = session.welfare.out_of_cage_seconds(wall)
    if seconds is None:
        return PreflightItem(
            OUT_OF_CAGE_MARK,
            PASS,
            "no out-of-cage interval bounds this deployment (the session is cage-side), "
            "so there is no departure to mark and no limit to reach",
        )
    warning = session.welfare.approaching_limit(wall)
    if warning is not None:
        return PreflightItem(OUT_OF_CAGE_MARK, PASS, warning)
    limit = session.welfare.bounds.ceilings[OUT_OF_CAGE].value
    if seconds >= limit:
        return PreflightItem(
            OUT_OF_CAGE_MARK,
            PASS,
            f"the animal is at its {limit:.0f} s out-of-cage limit ({seconds:.0f} s), "
            f"not past it; a session stops once it is past the limit, which is "
            f"moments away -- bring the animal back",
        )
    return PreflightItem(
        OUT_OF_CAGE_MARK,
        PASS,
        "the departure is marked and the out-of-cage limit is not reached",
    )


def _microliters(ul: float) -> str:
    """A volume in µL in words, to the hundredth: 50, 46.5, 5000."""
    return f"{ul:.2f}".rstrip("0").rstrip(".") + " µL"


def _odd_calibration(calibration, today: date, resumed: bool) -> list[tuple[str, str]]:
    """What is odd in a pump's calibration record as it is read on `today`, each as its pre-flight
    item's name and what is odd in plain words: dated after `today`, but for a lane `resumed`, or a
    volume per turn of the pump more than `ODD_TURN_FACTOR` times off `NOMINAL_UL_PER_TURN`.

    **Each has a name of its own, the record's date and its volume per turn in it** (`unmeasured`)."""
    turn = calibration.ul_per_revolution
    record = f"{PUMP_CALIBRATION} of {calibration.measured_on} at {_microliters(turn)} a turn"
    odd = []
    if date.fromisoformat(calibration.measured_on) > today and not resumed:
        odd.append((f"{record}: dated after today",
                    f"it is dated after today ({today.isoformat()}), so its date or this computer's "
                    f"clock is wrong"))
    off = (f"more than {ODD_TURN_FACTOR:g} times" if turn > NOMINAL_UL_PER_TURN * ODD_TURN_FACTOR else
           f"less than 1/{ODD_TURN_FACTOR:g} of" if turn < NOMINAL_UL_PER_TURN / ODD_TURN_FACTOR
           else None)
    if off is not None:
        odd.append((f"{record}: odd volume",
                    f"one turn of the pump gives {_microliters(turn)}, {off} the "
                    f"{_microliters(NOMINAL_UL_PER_TURN)} that wl-juicer's pump nominally gives"))
    return odd


def unmeasured(pump: object, demo: bool = False, calibration=None,
               today: date | None = None, resumed: bool = False,
               eye_source: str = "") -> list[PreflightItem]:
    """The items spec §6.2 names as **unknown until measured**. Each says what it
    waits for, so the next reader can find it rather than believe it (CLAUDE.md).

    **The pump calibration is acknowledgeable only while the pump is one no valve is
    behind** (S9a §10's dated dependency, V10): `welfare.Simulated` or `welfare.Absent`.
    Any other pump is a driver someone wrote, and a driver with no measured calibration
    is a **fail** here -- the rule this item is an exception to must be revisited when
    a real driver exists, and until it is, the code refuses rather than trusting that
    someone remembers.

    **Revisited for the first real driver, the kiosk's USB bridge** (the kiosk plan's Task 21, its
    code waiting for the PI's welfare approval): a driver's item **passes with `calibration`, the
    measured record the session converts its doses with** (`kiosk.DoseCalibration`, the kiosk's own
    snapshot), and says it, claiming nothing of how it was measured, which the record does not say;
    without one it fails as before, and nobody can acknowledge it. A kiosk with no record opens no
    lane at all (`Kiosk.calibrate`). **An odd record is an unknown instead** (`_odd_calibration`,
    read on `today`, the service's calendar day; the coordinator's ruling, 2026-12-12): asked, never
    refused and never passed unsaid, since one file a person wrote sets every dose's volume in the
    water record. **Each thing odd is an item of its own, under a name of its own**, since an unknown
    is acknowledged by name (`gate`): an approval that names the pump calibration, an earlier record,
    or another oddity of this one covers none of them, so a person is asked about each. **Its age
    never asks**: past its days the kiosk page warns (`warnlist.of_pump_calibration`) and the item
    passes, as the display calibration's age only warns, since a lane kept shut could cost an animal
    its water. **Nor does its date, of a lane `resumed`** after a restart: its session judged it as
    it opened, so a date after today then says this computer's clock may be wrong, and the page warns
    of that.

    **In a demo** (`demo`; demo mode §3.7) the eye tracker's item says the session's gaze is
    the mouse on its demo page, still an unknown to acknowledge: nothing reports a tracker's
    health, and whoever starts the run reads, and acknowledges, that the eye is a hand. **With a live
    source** (`eye_source`, its name; the eye-calibration block's Task 9) the item says the gaze is
    that tracker's, still an unknown to acknowledge."""
    if isinstance(pump, (Simulated, Absent)):
        pump_items = [PreflightItem(
            PUMP_CALIBRATION,
            UNKNOWN,
            "no pump calibration has been measured (V10), so no milliliter is known to "
            "be what the valve gives; this rig's pump is the simulator. Acknowledgeable "
            "only because no water is behind it: a real pump's driver passes on its measured "
            "calibration and on nothing else (S9a §10)",
        )]
    elif calibration is not None:
        dose = (f"a dose is {_microliters(calibration.ml_per_dose * 1000)}, measured on "
                f"{calibration.measured_on} by {calibration.measured_by} with {calibration.fluid} "
                f"and tube batch {calibration.tube_batch}")
        pump_items = [PreflightItem(name, UNKNOWN, _link.cut(
            f"the pump's calibration record needs a person to check it before any animal is paid by "
            f"it: {odd}. It says {dose}", _link.NOTE_LIMIT))
            for name, odd in _odd_calibration(calibration, today, resumed)
        ] or [PreflightItem(PUMP_CALIBRATION, PASS, dose)]
    else:
        pump_items = [PreflightItem(
            PUMP_CALIBRATION,
            FAIL,
            f"this rig's pump is a {type(pump).__name__}, a real pump driver, and no pump "
            f"calibration has been measured (V10): S9a §10 lets the calibration be an "
            f"acknowledged unknown only while no real driver exists, so it blocks until "
            f"a calibration is measured and this rule is revisited",
        )]
    return [
        *pump_items,
        PreflightItem(
            EYE_TRACKER,
            UNKNOWN,
            "this session's gaze is the mouse on its demo page: no eye tracker is read, so "
            "none reports its health, and a hand is slower than an eye, so no time window "
            "can be judged (demo mode §3.3)"
            if demo else
            f"this session's gaze is a live tracker, --eye-source {eye_source}, polled by a thread "
            f"of its own so no frame waits on it; nothing reports its health yet (V3, the eye "
            f"loop's stall census, is the measurement it waits on), and what a poll costs a frame "
            f"is measured on the dev machine alone (docs/measurements/dev-machine)"
            if eye_source else
            "nothing reports the eye tracker's health yet (V3, the eye loop's stall "
            "census, is the measurement it waits on); this rig's gaze is the simulated "
            "animal's",
        ),
    ]


def with_eye_tracker(tracker, task: Task | None, items: list) -> list:
    """`items` (`unmeasured`'s) with the eye tracker's judged by `tracker` (`xgaze.Tracker`) where the
    session is told to one: **fail**, which no one can acknowledge away, while a person has a choice to
    make, or for a task that reads the eyes where nobody looks for them. Else its item stays the
    unknown it is, saying where the gaze comes from, since no sample of this tracker is read yet
    (XC-971). A task that did not load is judged as one that reads them."""
    if tracker is None:
        return items
    from wl_xcon import calblock
    from wl_xcon.taskd import _reads_gaze

    reads = task is None or calblock.is_block(task) or _reads_gaze(task)
    why = tracker.run_refused(reads)
    if why is None:
        off = tracker.not_looked_for()
        why = (f"the eyes are not looked for, and this task does not read them: {off}" if off
               else "the eye tracker has the session open, with the head as it was last said")
        status, more = UNKNOWN, "; "
    else:
        status, more = FAIL, None
    return [PreflightItem(EYE_TRACKER, status, _link.cut(
                why if more is None else why + more + item.said, _link.NOTE_LIMIT))
            if item.name == EYE_TRACKER else item for item in items]


def demo_inputs(task: Task | None, animals: "tuple[str, ...]" = ()) -> PreflightItem:
    """**A demo's keys** (demo mode §3.4): **fail** for a task one of whose trial structures waits
    on more inputs than a demo has number keys (`pointer.KEYS`), naming those past them
    (`pointer.TooManyInputs`), since it cannot be played by hand; otherwise **pass**, naming each
    input's key. Every structure is asked, since a run's plan may play any, and each trial numbers
    its own (`pointer.worlds`). Each sentence is cut to `link.NOTE_LIMIT`, since a task names its
    devices. A demo's pre-flight only (`service.Service._preflight`).

    **A demo kiosk's** (`animals`, key k the k-th; the kiosk plan's Task 13, its review): the number
    keys say who is at the screen and the mouse button is the finger, so it **passes** saying so,
    and **fails** a task that waits on any input, which would have no key of its own."""
    if task is None:
        return PreflightItem(
            DEMO_INPUTS, FAIL, "the task did not load, so its inputs cannot be given keys")
    if animals:
        return _kiosk_inputs(task, tuple(animals))
    several = len(task.structures) > 1
    keyed = []
    for name, structure in task.structures.items():
        where = f" (trial structure {name!r})" if several else ""
        try:
            found = pointer.inputs(structure)
        except pointer.TooManyInputs as many:
            return PreflightItem(DEMO_INPUTS, FAIL, _link.cut(f"{many}{where}", _link.NOTE_LIMIT))
        if found:
            keyed.append(", ".join(f"{item.key} {item.label}" for item in found) + where)
    if not keyed:
        return PreflightItem(
            DEMO_INPUTS, PASS, "the task waits on no input but the gaze, so no key is needed")
    return PreflightItem(DEMO_INPUTS, PASS, _link.cut(
        "each input the task waits on has a number key: " + "; ".join(keyed), _link.NOTE_LIMIT))


def _kiosk_inputs(task: Task, animals: "tuple[str, ...]") -> PreflightItem:
    """`demo_inputs` for a demo kiosk (its docstring)."""
    waiting: list[str] = []
    for structure in task.structures.values():
        try:
            found = pointer.inputs(structure)
        except pointer.TooManyInputs:
            return PreflightItem(DEMO_INPUTS, FAIL, (
                "a demo kiosk's number keys say who is at the screen, and this task waits on more "
                "inputs than a demo has keys; play it in a demo without --kiosk"))
        waiting += [item.label for item in found if item.label not in waiting]
    if waiting:
        return PreflightItem(DEMO_INPUTS, FAIL, _link.cut(
            "a demo kiosk's number keys say who is at the screen, so no key is left for the "
            f"inputs this task waits on ({', '.join(waiting)}); play it in a demo without --kiosk",
            _link.NOTE_LIMIT))
    keys = ", ".join(f"{number} {animal}" for number, animal in enumerate(animals, start=1))
    return PreflightItem(DEMO_INPUTS, PASS, _link.cut(
        f"a demo kiosk: the number keys say who is at the screen ({keys}), and the mouse button "
        "down on the screen is the finger", _link.NOTE_LIMIT))


#: The warning `finger` gives: a dot a finger rests on is not drawn wider than the finger.
DOT_UNDER_FINGER = "dot-under-finger"
#: The warning `finger_judged` gives in its place when the check itself could not finish.
FINGER_NOT_JUDGED = "finger-not-judged"


def finger(task: Task | None, values: dict, distance_cm: float,
           finger_mm: "float | None") -> list:
    """**A dot a finger rests on, not drawn wider than the finger** (the kiosk plan's Task 13b; the
    PI, 2026-12-07: "the size of the fixation dot should be larger than the finger, so the animal
    can see it disappear"): one warning, `DOT_UNDER_FINGER`, for each stimulus a window a touch hold
    waits on (`task.HoldTouch`) shows, drawn as a `Disc` or a `Square`, whose width on the panel at
    its own place (`touch.width_mm`, forward through `D · tan`; never a mean pixels-per-degree) at
    `values` is not more than `finger_mm` -- or, given `None` (no width sent), the placeholder
    `touch.FINGER_MM`, which the sentence names as unmeasured. **A warning, never a refusal** (the
    PI's warnings over refusals, 2026-10-11), accepted in every kind. Another look is not judged.
    A setting `values` gives as a span, `(least, most)` (a draw's two ends, as
    `taskd.Session._layouts` judges them), is judged at each end; **a setting declared as a whole
    position** -- its choices points, or its start one (`review.declares_position`,
    `task.is_point`) -- is a place, `(x, y)`, never a span, whatever its value's shape (the Task
    13b re-review's R1: `at=P("pos")` was split into two ends and raised). A kiosk lane's pre-flight
    (`service.Service._preflight`), at the run's starting values, and each change of a value in
    the run (`taskd.Session.layout_also`, the Task 13b review's M2)."""
    from wl_xcon.findings import SESSION_KINDS
    from wl_xcon.review import declares_position
    from wl_xcon.task import (Disc, HoldTouch, P, Show, Square, Update, Window, _value,
                              actions_of, is_point, position_of, size_at)
    from wl_xcon.touch import FINGER_MM, width_mm

    if task is None:
        return []
    placeholder = finger_mm is None
    finger_mm = FINGER_MM if finger_mm is None else finger_mm
    # A span by the setting's declared kind, never by its value's shape: a whole position's
    # value is two numbers too.
    places_by = {param.name for param in task.params
                 if declares_position(param.choices) or is_point(param.start)}
    spans = {name: value for name, value in values.items() if name not in places_by
             and isinstance(value, tuple) and len(value) == 2
             and all(isinstance(end, (int, float)) for end in value)}
    ends = [values] if not spans else [
        {**values, **{name: span[k] for name, span in spans.items()}} for k in (0, 1)]
    found: list = []
    for values, structure in ((at, one) for at in ends for one in task.structures.values()):
        windows = {window.name: window for window in structure.windows
                   if isinstance(window, Window) and isinstance(window.on, str)}
        held = {windows[edge.guard.window].on for state in structure.states for edge in state.go
                if isinstance(edge.guard, HoldTouch) and edge.guard.window in windows}
        places: dict = {}
        looks: list = []
        for _, action in actions_of(structure):
            if isinstance(action, Show) and action.stimulus.name in held:
                places.setdefault(action.stimulus.name, action.stimulus.at)
                looks.append((action.stimulus.name, action.stimulus.looks))
            elif (isinstance(action, Update) and action.stimulus in held
                  and "looks" in action.changes()):
                looks.append((action.stimulus, action.looks))
        for name, look in looks:
            if isinstance(look, P):
                look = _value(look, values)
            if not isinstance(look, (Disc, Square)) or name not in places:
                continue
            x_deg, y_deg = position_of(places[name], values)
            size = size_at(_value(look.size, values), (x_deg, y_deg))
            wide = width_mm(x_deg, y_deg, size, distance_cm)
            if wide > finger_mm:
                continue
            warning = Finding(DOT_UNDER_FINGER, _link.cut(
                f"the dot {name!r} is {wide:.1f} mm across on the panel at ({x_deg:g}°, "
                f"{y_deg:g}°), {size:g}° wide, which is not wider than a finger "
                f"({finger_mm:g} mm, the kiosk's finger_mm"
                f"{', none given: the placeholder, not measured' if placeholder else ''}"
                f"); a finger resting on it can hide "
                f"it, so the animal may not see it dim at go. Draw it larger, or set finger_mm "
                f"to the lab's measured finger width", _link.NOTE_LIMIT),
                blocking=False, accepted_in=SESSION_KINDS)
            if warning not in found:
                found.append(warning)
    return found


def finger_judged(task: Task | None, values: dict, distance_cm: float,
                  finger_mm: "float | None") -> list:
    """**`finger`, never raising** (the Task 13b re-review's R1): its warnings, or, where it could
    not finish, one warning in their place, `FINGER_NOT_JUDGED`, saying so and why. What the kiosk
    lane's pre-flight and `taskd.Session.layout_also` call: the check only warns, so its own fault
    must neither refuse a change of a value (an exception in `taskd.Session._layouts` does) nor
    leave a run's start silent about the dot. A warning, accepted in every kind."""
    from wl_xcon.findings import SESSION_KINDS

    try:
        return finger(task, values, distance_cm, finger_mm)
    except Exception as error:  # noqa: BLE001 -- any fault becomes the warning below
        return [Finding(FINGER_NOT_JUDGED, _link.cut(
            f"the held dot could not be judged against a finger ({type(error).__name__}: "
            f"{error}); check by eye that it is drawn wider than a finger, so the animal can see "
            f"it dim at go", _link.NOTE_LIMIT), blocking=False, accepted_in=SESSION_KINDS)]


def gate(preflight: Preflight, acknowledged: Collection[str]) -> str | None:
    """**Welfare-critical: S9a §10's one rule.** Why the run may not start, or `None`.

    **Any fail blocks**, acknowledged or not. **Each unknown needs its name in
    `acknowledged`**, which is what a person sent; one not named blocks, and the
    sentence names it. **A result that is neither pass nor unknown counts as a fail**,
    so an item this rule does not know closes the gate rather than opening it.

    **It fails closed on what it is handed**: a bare string as `acknowledged` (whose
    `in` is a substring test, so a sentence containing an item's name would open the
    gate), and a pre-flight with no out-of-cage item (a caller that left the one item
    that bounds the animal out of its list)."""
    if isinstance(acknowledged, (str, bytes)):
        return (
            "pre-flight refused: the acknowledgement must be a collection of item names, "
            "not one string, which would match any item whose name it merely contains"
        )
    named = frozenset(acknowledged)
    if not any(item.name == OUT_OF_CAGE_MARK for item in preflight.items):
        return (
            f"pre-flight failed, so the run does not start: it has no {OUT_OF_CAGE_MARK!r} "
            f"item, and nothing else says the animal's interval is open and inside its limit"
        )
    failed = [item for item in preflight.items if item.result not in (PASS, UNKNOWN)]
    if failed:
        return "pre-flight failed, so the run does not start: " + "; ".join(
            f"{item.name}: {item.said}" for item in failed
        )
    owed = [
        item.name
        for item in preflight.items
        if item.result == UNKNOWN and item.name not in named
    ]
    if owed:
        return (
            f"pre-flight has {len(owed)} unknown item(s) nobody has acknowledged: "
            f"{', '.join(owed)}. Each proceeds only on a named acknowledgement written "
            f"into the record (S9a §10); acknowledge them by name to start"
        )
    return None


def rows(
    preflight: Preflight, by: Actor | None, acknowledged: Collection[str], carried=None
) -> list[dict]:
    """The pre-flight as `runs.jsonl` records it: every item, and **who acknowledged
    each unknown one** -- `by`, for exactly the unknowns named in `acknowledged` (what
    was sent, not what the result implies). Acknowledging with no one to name is
    refused: a record that says an unknown was accepted by nobody is not a record.
    **A carried acknowledgement** (`carried`, by item name: who accepted it at an earlier
    run) is recorded under that name and marked carried."""
    if isinstance(acknowledged, (str, bytes)):
        raise ValueError("the acknowledgement must be a collection of item names, not a string")
    named = frozenset(acknowledged)
    signed = [i for i in preflight.items if i.result == UNKNOWN and i.name in named]
    if signed and not (isinstance(by, (Box, Member)) and by.name.strip()):
        raise ValueError(
            f"{len(signed)} unknown item(s) are acknowledged but the record has no name "
            f"for who acknowledged them"
        )
    carried = dict(carried or {})
    return [
        {
            "name": item.name,
            "result": item.result,
            "said": item.said,
            # Who acknowledged it: named here, or accepted at an earlier run of this session
            # with the same sentence, and carried (engine spec §20.1; the engine B plan, call 6).
            "acknowledged_by": (
                actors.to_map(by)
                if item in signed
                else actors.to_map_or_none(carried[item.name])
                if item.result == UNKNOWN and item.name in carried
                else None
            ),
            "carried": item not in signed and item.result == UNKNOWN and item.name in carried,
        }
        for item in preflight.items
    ]
