"""`taskd` — running a session end to end.

The pieces joined: a task loaded and checked, a world to run it against, blocks drawn
from a scheduler, ceilings that can end the session, and the record written as it
goes. On a rig the world is hardware; here it is a behaviour agent. **The loop cannot
tell them apart** (S6 §6), which is the property that makes a simulated session
evidence about a real one rather than a rehearsal of it.

**A session is the block session with one block.** A run of N trials is expressed as
a single unnamed block rather than as a second loop, because a second loop is a
second place for the ceilings to be checked -- and a limit enforced in one of two
paths is a limit that depends on which path a session took.

**Reached over the link.** `Session.link` drains commands into `Session.set` and
publishes telemetry, once per trial boundary and never per frame (below); `wlx run
--link` and `wlx taskd` bind it to ZMQ (`link.ZmqLink`), and `wlx console` and `wlx
serve` are the other end. **A run `wlx taskd` starts is checked before it starts**
(`preflight.py`, under S9a §10's rule); a `wlx run` run is not, and the two refusals
below stand before every run of either.

**Two refusals stand between a session and its first trial**, and both are the shape
this file exists to hold. A task with a blocking finding does not run, because a
session that begins and *then* discovers the task is malformed has already put an
animal in a chair. And a session that has not satisfied `welfare.preflight` does not
run: a rig session needs the mark that starts the eight-hour out-of-cage clock (PI,
2026-09-19), and `Deployment.RIG_FIXED` additionally needs the head-fixation that
records restraint, while a cage-side one declares `Deployment.CAGE_SIDE` and needs
neither. The declaration is on `SessionSpec` rather than inferred, because a rig
session nobody marked and a kiosk session with nothing to mark are indistinguishable
to anything that guesses.

**Three deployment kinds since 2026-09-20 (PI)**, and this file is where two of the
consequences land: `head_released` is emitted at the end of a run only for the kind
that was fixed, and `link.Telemetry` carries the declaration so a console can say
which absence it is looking at. `welfare.Deployment` has the table.
"""

from __future__ import annotations

import dataclasses
import inspect
import json
import math
import statistics
import threading
import time
from collections import deque
from collections.abc import Callable, Generator
from enum import Enum
from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType
from typing import ClassVar

from wl_xcon import calblock
from wl_xcon import codelog
from wl_xcon import eyemaps as _eyemaps
from wl_xcon import hostclock
from wl_xcon import display as _display
from wl_xcon import drift as _drift
from wl_xcon import drawings as _drawings
from wl_xcon import exchange as _exchange
from wl_xcon import handoff
from wl_xcon import link as _link
from wl_xcon import pour as _pour
from wl_xcon import resume as _resume
from wl_xcon import rewardrules as _rules
from wl_xcon import shm as _shm
from wl_xcon import software as _software
from wl_xcon import sizes as _sizes
from wl_xcon import tokens as _tokens
from wl_xcon import trialstream
from wl_xcon import variation
from wl_xcon import xgaze as _xgaze
from wl_xcon.actor import Actor, System, to_map_or_none
from wl_xcon.animals import animal_id, is_id
from wl_xcon.assignment import CONFIG_KEY as ASSIGNMENT_KEY
from wl_xcon.bounds import Bounds, Exceeded, _finite
from wl_xcon.check import (
    IMPOSSIBLE, LONG_REWARD_DELAY, PAST_LIMIT, _among, _outside, _staircase_levels, _whole_numbers,
    beyond_range, check_task, impossible, in_reach, laid_out, margin_reaches, pool_swaps,
    start_at, undrawable, unplaced, special_share, unpooled, unshowable, unstarted,
)
from wl_xcon.cli import (
    _clock, _load_allocation, _load_task, _load_task_parts, _printable, _shown,
)
from wl_xcon.codes import (
    BLOCK_END, CALIBRATION_END, CALIBRATION_START, RUN_END_MARKER, TRIAL_END, TRIAL_START,
    Allocation,
)
from wl_xcon.declarations import (
    canonical, color_set_lights, color_sets, content_hash, is_reward_setting, resolved,
)
from wl_xcon.dio import Absent as NoCard
from wl_xcon.encode import (
    TRIAL_NUMBER,
    words_for,
    words_for_block,
    words_for_run,
)
from wl_xcon.calibration import Model, constellation, quality
from wl_xcon.eye import SourceFacts
from wl_xcon.eyecodes import fixation as _fixation
from wl_xcon.eyes import EyeRule, Eyes
from wl_xcon.findings import SESSION_KINDS, kind_named
from wl_xcon.geometry import DISPARITY_CONVENTION, Geometry, separation_deg, shown_direction
from wl_xcon.levels import Levels, Position
from wl_xcon.library import paradigm_versions, rig_findings
from wl_xcon.photometry import (
    SRGB, Calibration, ColorSetLight, colorset_xyz, cone_record, macaque_row, realized, srgb_hex,
)
from wl_xcon.record import (
    INTERLUDE,
    CONFIG,
    CONTROLS,
    WELFARE_NOTES,
    XCON_DIRNAME,
    SessionRecord,
    _local,
    append_note,
    welfare_note,
    welfare_note_line,
    write_whole,
)
from wl_xcon.record import unwritable as record_unwritable
from wl_xcon.scheduler import (
    BACK,
    DRUM_SCOPES,
    DRUM_WARNING,
    EVERY_TRIAL,
    MOVE_BACK,
    MOVE_UP,
    MOVE_WIDEN,
    NEXT,
    RULE,
    RUN,
    RUN_TIME,
    TRAINING,
    Block,
    Condition,
    Draw,
    Scheduler,
)
from wl_xcon.simeye import NOISE_DEG, Eye
from wl_xcon.simulate import _GAZE, Census, Subject, Tally, agent
from wl_xcon.run import (
    Interrupted,
    LONGEST_TRIAL_S, Result, TokenShow, longest_trial_frames, rig_rt_s, run_trial,
)
from wl_xcon.screen import Resolver
from wl_xcon.task import (
    COUNTED, OWED, RIGHT, SPENT, UNPAID, ByCriterion, Entered, Exited, ObjectWindows, Outcome, P, Param,
    NORMAL, Plan, ReactionTime, SaccadeTo, Scaled, Show, Special, Staircase,
    Task, Trial, actions_of, at_hardest, chosen_places, color_choices, limit_reason, place_targets,
    position_of, set_light,
    size_at, size_settings, sized_places, staircase_verdict, section_of, step_of, turn_settings,
    CEILINGS,
    OTHER, OTHER_STEP, UNIT_STEPS,
)
from wl_xcon.task import ByHand, Hold
from wl_xcon.gaze import Tracked
from wl_xcon.task import (
    BY_CONDITIONS, EASIER, EXPECTED, FIXATION_SETTLE, FRESH, HARDER, NOT_DIFFICULTY, SAME,
    SHAPES, SHAPING, ANIMAL_DEFAULT, Background, ByChance, ByCondition, BySchedule, ByStreak,
    Distribution, EndOfBlock, Factorial, Listed, Rewards, rewards_of,
)
from wl_xcon.variation import easier
from wl_xcon.warnlist import (
    PAUSE_UNMARKED,
    POUR_UNFINISHED,
    REFRESH_WITHIN,
    REWARD_CAPPED,
    TOKEN_DEBT,
    Entry,
    of_eye_calibration,
    of_no_eye,
    of_findings,
    of_sizes,
    sentence,
)
from wl_xcon.welfare import (
    OUT_OF_CAGE,
    WARN_WITHIN_DEFAULT,
    Absent as NoPump,
    Deployment,
    Rig,
    SessionClock,
    Welfare,
)

#: How long the paused loop waits for a console between its housekeeping passes --
#: draining commands, publishing a frame, and asking `welfare.must_stop` -- in
#: seconds (P4d-2b spec §5.1). The wait ends early when a mark or a command arrives
#: (`link.Link.idle`), so a resume or a stop is read as soon as it lands; this bounds
#: only how long a paused session goes between frames, and between limit checks,
#: when nothing arrives. A responsiveness choice, not a measurement of this system.
PAUSE_HOUSEKEEPING_S = 0.5

#: **How many signals a calibration trial reads off the mark socket before it opens** (the
#: eye-calibration block's plan, Task 7, Review Focus 1): the calibration key's presses waiting from
#: before the dot is up, so none counts for it, and any mark among them stamped between trials.
#: Bounded, so a flood of presses never holds a boundary; those past it are read in the trial's
#: frames, one a frame, and pay nothing either (`Session._backlog`).
PRESSES_READ_OFF = 64

#: **How a press of the calibration key went** (`link.BY_HAND`; the design's §3), each the sentence
#: its `by_hand` row and the changes feed say, `index` the trial it was pressed in or, between
#: trials, the trial about to run. One press pays once; any other pays nothing, and says so.
PRESS_SAID = {
    "accepted": "the calibration key accepted the hold on the dot in trial {index}, frame {frame}",
    "again": ("the calibration key, pressed again in trial {index}, frame {frame}, before its first "
              "press was read, paid nothing: one press pays once"),
    "unread": ("the calibration key, pressed in trial {index}, frame {frame}, paid nothing: the "
               "trial ended before it was read"),
    "not_waiting": ("the calibration key, pressed in trial {index}, frame {frame}, paid nothing: "
                    "the trial was in a state that does not take the key, and a press never "
                    "counts for a later one"),
    "no_key": ("the calibration key, pressed in trial {index}, frame {frame}, paid nothing: this "
               "task has no hold a key accepts"),
    "between": ("the calibration key, pressed between trials before trial {index}, paid nothing: "
                "it counts only while a dot is up, never for the next"),
    "before": ("the calibration key, pressed before the dot of trial {index} was up and read on its "
               "frame {frame}, paid nothing: it counts only while a dot is up"),
    "paused": ("the calibration key, pressed while paused before trial {index}, paid nothing: no "
               "dot is up in a pause"),
    "outside": "the calibration key, pressed with no run in progress, paid nothing",
}


def _hold_states(trial: Trial) -> frozenset:
    """**The states of `trial` that wait on a hold** (`task.Hold` on any of their edges), whose time
    the console's live view counts as held (`link.GazeNow.hold_s`). Between trials."""
    return frozenset(state.name for state in trial.states
                      if any(isinstance(edge.guard, Hold) for edge in state.go))


def _waits_by_hand(trial: Trial) -> bool:
    """Whether any state of `trial` waits on the calibration key (`task.ByHand`). Between trials."""
    return any(isinstance(edge.guard, ByHand) for state in trial.states for edge in state.go)


#: **The rig itself, as the display process** (`actor.System`; build E's Task 9; its design §5.7 and
#: §9 item 3, the PI's "Resume by itself" of 2026-11-20): who pauses a session whose display died --
#: a trial that ended `FAULT` on it, or a boundary that found it dead -- and who resumes it when the
#: display is back in the session's mode. Accepted by wl-preproc as written, 2026-11-24.
SYSTEM_DISPLAY = System("display")
#: **Automatic drift correction, as the one who shifted the map** (the eye-calibration block's
#: design §8: "who or 'automatic'"): a part of the rig, so the wire never carries it from a person.
SYSTEM_AUTOMATIC = System("automatic")

#: **The rig itself, as its pump** (the reward structure's §12; the PI's item 11, 2026-12-19): who
#: pauses a session whose pump has not finished the last reward within the wait's bound
#: (`Session._await_pour`, `pour.hold`). Never resumed by the rig: a person resumes it.
SYSTEM_PUMP = System("pump")

#: **The rig itself, for its eye tracker** (`_tracker_ready`; XC-958): who pauses a session whose
#: eyes cannot be trusted. Never resumed by the rig: a person resumes it, and it is asked again.
SYSTEM_EYES = System("eye tracker")
#: **What ends a trial that reads the eyes on the frame after its head was released** (`_play`), or its
#: End pressed: raised again each time, so ending one builds nothing (`run.Interrupted`).
_HEAD_RELEASED = Interrupted(Outcome.TRACKER_LOST)


def _while_permitted(each_frame: Callable[[int], None], permission) -> Callable[[int], None]:
    """**`each_frame`, and the permission for the eye lamp looked at after it** (`eyelamp.Permission`):
    one attribute read a frame, no lock, no wait and nothing built. The thread a release came on has
    ended it before it sends anything, so the trial ends as the lamp goes dark, not before it."""

    def looked(frame: int) -> None:
        each_frame(frame)
        if permission.held is None:
            raise _HEAD_RELEASED

    return looked


#: How long a boundary waits for the eye tracker's answer before it takes another pass, so that an
#: answer that comes at once costs no pass. An engineering default, unmeasured.
TRACKER_SETTLE_S = 0.05

#: **What a person's resume is told while the display is down and the pause is the rig's** (build E's
#: Call 7; Review Focus 2): refused, since the next trial would only fault, and the session goes on
#: by itself once the display is back.
DISPLAY_NOT_BACK = "the display process is not back; the session resumes by itself when it is"


def _other_rate(now_mhz: float, paced_mhz: float, whose: str, which: str) -> str:
    """**The display at another rate than the frames are paced at**, the clause both refusals share
    (build E's Task 9's paused loop, `Session._display_not_back`; the whole-build review's I2, a run's
    start): `"the display process is back at X Hz, and <whose> frames are paced at Y Hz, <which>"`."""
    return (f"the display process is back at {now_mhz / 1000:g} Hz, and {whose} frames are paced at "
            f"{paced_mhz / 1000:g} Hz, {which}")

#: **What the changes feed says while a demo run's next trial waits for its page's pointer**
#: (`pointer.Worlds.waiting`; demo mode's Task 10, every trial since the whole-build review's I3),
#: once each time it begins to wait: why nothing goes on, and what begins it.
POINTER_AWAITED = (
    "the run's next trial waits for the demo's pointer: point at the demo screen, and it begins "
    "(before the first screen there is nothing to point at, and an eye nobody steers is tracker "
    "loss)"
)

#: The bounded config's entry one manual reward delivers (PI, 2026-09-28): asked how
#: much one press gives, he chose "Same as a correct trial" -- `reward_correct`, the
#: entry the reference tasks pay a correct trial from, at the value it holds when the
#: press is given. **The only one**: a config without it refuses the press by name,
#: and no other entry stands in (`Session._manual_reward`).
MANUAL_REWARD_ENTRY = "reward_correct"

#: The phases of a `wlx taskd` session in which no run is in progress and a manual
#: reward is given (P4d-2b spec §6.0; `Session._manual_reward`): between runs, and after
#: *End session* while the animal's return is awaited.
OUTSIDE_A_RUN = ("between_runs", "awaiting_return")

#: An allowance for accumulated floating-point error in a sum of deliveries
#: (`welfare.commanded += ml`, once per reward), so an "after X mL" schedule ends at
#: its amount rather than one reward past it (Task 7 fix round 1: "after 0.8 mL"
#: stopped at 0.8999999999999999, eleven deliveries at 0.1 mL each rather than ten).
#: **Not a measurement and not a welfare figure** -- it never touches a ceiling or
#: any welfare limit's own comparison; it only keeps a scheduled stop's boundary
#: from reading one reward past where it should, because of how binary floats sum.
FLUID_TOLERANCE_ML = 1e-9


def _gap(later: float | None, earlier: float | None) -> float | None:
    """`later - earlier`, or `None` when either instant is unknown: a mark's gaps are
    recorded as the clocks read, and one nobody read is not a gap of zero."""
    if later is None or earlier is None:
        return None
    return later - earlier


def _next_occurrence(hhmm: str, wall: float) -> float:
    """The first instant after `wall` at which this host's local clock reads `hhmm`
    (P4d-2b spec §5.1: "the next occurrence of that time, within 24 hours").

    **`wall` is the session's anchored clock** (`Session.wall_now`), so a scheduled
    stop is read on the clock every welfare instant is on, and a host clock stepped
    mid-session moves it no more than it moves the out-of-cage limit. Local time is
    the host's zone, as the departure mark's clock time is (`cli._wall_clock_time`),
    and `time.mktime` with `tm_isdst=-1` lets the platform say whether daylight
    saving applies on the day, and rolls day 32 into the next month.

    **Exactly now counts as past**: `hhmm` read at 14:30:00 names tomorrow's 14:30,
    because the spec's occurrence is the next one. The schedule's own words then
    carry the date (`Session._schedule`), so the slip is read, not waited for."""
    hour, minute = (int(part) for part in hhmm.split(":"))
    today = time.localtime(wall)
    for days in (0, 1):
        target = time.mktime(
            (today.tm_year, today.tm_mon, today.tm_mday + days, hour, minute, 0, 0, 0, -1)
        )
        if target > wall:
            return target
    # Unreachable: tomorrow's `hhmm` is after `wall` on every calendar day. Said
    # rather than looped past, so a platform where it is not fails here, by name.
    raise ValueError(f"no occurrence of {hhmm} after {wall} within a day")


def _overrides_said(named: tuple[str, ...]) -> str:
    """**What a live edit overrides, as its line on the changes feed says it** (engine spec §14.7;
    the engine C2b plan's science review, I5; TSK-19): the conditions of the run's plan that set or
    draw the setting (`Session._overrides`), whose value the edit replaces until it is handed back
    (engine build C3's spec §6; typing the old value back does not hand it back). The card and the
    staged change name them too since telemetry schema 19, and this line stays. Empty where none
    does."""
    if not named:
        return ""
    if len(named) == 1:
        return f"; until handed back it overrides what condition {named[0]} sets or draws"
    return f"; until handed back it overrides what conditions {', '.join(named)} set or draw"


def _draw_said(key: tuple) -> str:
    """A draw named by its key (`variation.in_force`'s, `own_ranges`'), as a sentence says it."""
    if key[0] == "task":
        return f"the task's draw of {key[1]!r}"
    if key[0] == "block":
        return f"block {key[1]!r}'s draw of {key[2]!r}"
    return f"condition {key[1]!r}'s own range for {key[2]!r}"


def _back_to(change: int) -> str:
    """The moment a revert goes back to, as a sentence names it (`Session._revert`): a change by
    its id, or the run's start, 0."""
    return "the run's start" if change == 0 else f"change {change}"


def _kept_missing(number: int, repeat_of: int) -> str:
    """The changes feed's warning when a trial repeats one whose draws were not kept (the
    scheduler's `waiting` and `Session._kept`'s pruning disagree): its `same` settings are drawn
    anew, so what the animal saw may differ from what the repeat should show."""
    return (f"trial {number} shows trial {repeat_of} again, but its drawn values were not kept; "
            f"its settings that should stay the same were drawn anew")


def _luminances(lights: list, values: dict) -> dict[str, list[float]]:
    """**The luminances a trial draws each color set at** (`photometry.ColorSetLight.at`; the
    pop-out search build's fix round), by set name, each once, in order: each color-set light's
    own (a setting's value in `values`) or its set's. A light whose setting has no number here is
    left out: the trial's own drawing of it says why."""
    found: dict[str, list[float]] = {}
    for light in lights:
        luminance = light.luminance
        if isinstance(luminance, P):
            luminance = values.get(luminance.name)
        try:
            at = dataclasses.replace(light, luminance=luminance).at()
        except ValueError:
            continue
        kept = found.setdefault(light.colorset.name, [])
        if at not in kept:
            kept.append(at)
    return found


def _realization(shown, row) -> dict:
    """One realization of a color set (`photometry.Realized`) as the record writes it: the
    luminance it is at, each color's chromaticity as shown, the share of chroma every color gave
    up together (`desaturation`), each color's light at full in CIE XYZ, cd/m² (`xyz`), and its
    output levels, red, green and blue (`drive`); and **the calibration's macaque luminance row**
    (`macaque_row`, `row`; the console settings build, told to wl-preproc 2026-11-17), the weights
    that turn an XYZ into its macaque luminance, so a reader computes any light's XYZ from the
    record alone: from its look's `light_xy` on the trial line (`record._light`), its fraction
    and its luminance (`photometry.colorset_xyz`'s rule; accepted by wl-preproc 2026-11-18)."""
    return {
        "luminance_cd_m2": shown.luminance,
        "desaturation": shown.desaturation,
        "xy": {color: list(xy) for color, xy in shown.xy.items()},
        # Each color's light at full, CIE XYZ in cd/m², so a reader has each light's CIE Y
        # without the calibration (the re-review, M-5).
        "xyz": {color: list(xyz) for color, xyz in shown.xyz.items()},
        "drive": {color: list(levels) for color, levels in shown.drive.items()},
        "macaque_row": list(row),
    }


def _color_sets(task: Task, calibration: Calibration, values: dict) -> dict | None:
    """**Each color set the task declares, defined once for its run** (the pop-out search build's
    final fixes, 2026-11-07, told to wl-preproc before it was written): by name, as the run's start
    row writes it (`color_sets`) -- since every line names a color-set light's set by its name
    alone (`record._written`) -- each set as its file reads it (`photometry.ColorSet.load`'s
    fields) and `realized` as this rig draws it on the run's calibration (`photometry.realized`,
    the screen's own), **a list, one realization for each luminance the run's starting values
    draw the set at** (`_luminances`; the pop-out search build's fix round, the luminance a
    setting): each `_realization`. A luminance a later trial draws it at first is realized as that
    trial is drawn and written on its line (`color_realized`; `Session._realize`). `None` for a task
    with none. A set the calibration cannot show at all is refused at load
    (`unrealizable-color`), before any run."""
    sets = color_sets(task)
    if not sets:
        return None
    at = _luminances(color_set_lights(task), values)
    row = macaque_row(calibration)
    defined = {}
    for name, colorset in sets.items():
        defined[name] = {
            "name": colorset.name,
            "colors": {color: list(xy) for color, xy in colorset.colors.items()},
            "apex": list(colorset.apex),
            "luminance_cd_m2": colorset.luminance_cd_m2,
            "held": colorset.held,
            "source": colorset.source,
            # How the set was generated, where its file says (the console settings build's Task 8,
            # `ColorSet.design`): its design frame, or null.
            "design": None if colorset.design is None else dict(colorset.design),
            "realized": [_realization(realized(colorset, calibration, luminance), row)
                         for luminance in at.get(name, [colorset.luminance_cd_m2])],
        }
    return defined


#: **Each rule's kind, as a run's start row names it** (the reward structure's §6, §13).
_RULE_KINDS = ((ByCondition, "condition"), (ByChance, "chance"), (ByStreak, "streak"),
               (BySchedule, "schedule"))


def _rewards_declared(rewards: Rewards, table: "_sizes.Table", settings: dict,
                      bounds: Bounds) -> dict:
    """**The reward declaration, as a run's start row records it** (the reward structure's §13;
    its plan's Task 9): its `kind` and `default` size; each size in its order, with what it pays as
    the run starts (`table`, the run-start build: its mL paid, asked and after the cap before
    rounding, whether capped, its doses), its `maximum` and `unit` from the animal's limits, its
    `base` and `multiple` (null where it is not linked), its form, groups, gap and delay; and each
    rule in its order, by name, with its kind, what it picks (`size`, or a condition rule's
    `pays`) and its `settings` in force by field (the plan's Call 1 names after the rule's prefix),
    a person's over the task's. Between runs, never in a frame."""
    sizes = []
    for size in rewards.sizes:
        entry = table.sizes[size.name]
        ceiling = bounds.ceilings[size.name]
        record = entry.as_record(0.0)
        for key in ("kind", "why", "at"):
            del record[key]
        sizes.append({**record, "maximum": ceiling.maximum, "unit": ceiling.unit,
                      "base": entry.base, "multiple": entry.multiple})
    held = {**_sizes.defaults(rewards), **settings}
    rules = []
    for rule in rewards.rules:
        prefix = f"{_rules.RULE_PREFIX}{rule.name}:"
        kind = next(said for cls, said in _RULE_KINDS if isinstance(rule, cls))
        picks = ({"pays": dict(rule.pays)} if isinstance(rule, ByCondition)
                 else {"size": rule.size})
        rules.append({"rule": rule.name, "kind": kind, **picks,
                      "settings": {name[len(prefix):]: value for name, value in held.items()
                                   if name.startswith(prefix)}})
    return {"kind": rewards.kind, "default": rewards.default, "sizes": sizes, "rules": rules}


def _generated(blocks, declared: dict[str, Param], turned: frozenset) -> list[dict]:
    """**What each block's factorial made**, as a run's start row lists it (engine build C3's spec
    §4: "each run's start row lists them too, so the record needs no task file"; pitfall P20):
    for each block of `blocks`, as declared, that makes conditions from factors, its name, each
    condition made with its values and its target, and the exclusions applied. A range of its own
    is written as a draw is, every field (`variation.recorded`), its setting's declared range
    filling a normal's cut (`declared`) and a direction's places from 0 to 360 (`turned`); every
    other value as the record writes a value, as given. `[]` where no block makes any."""

    def written(name: str, value: object) -> object:
        if isinstance(value, Distribution):
            return variation.recorded(value, declared.get(name), direction=name in turned)
        return value

    return [
        {
            "block": block.name,
            "conditions": [
                {"name": condition.name,
                 "values": {name: written(name, value) for name, value in condition.values.items()},
                 "target": condition.target}
                for condition in variation.generated(block)
            ],
            "excluded": [{name: written(name, value) for name, value in exclusion.items()}
                         for exclusion in block.factorial.exclude],
        }
        for block in blocks if isinstance(block.factorial, Factorial)
    ]


def _varied_written(varied: dict) -> dict:
    """**What varied in one block, as its end row writes it** (`block_ends`' `varied`; engine build
    C3's spec §10; XC-344): each setting's ways in one order whatever order its trials met them,
    its conditions' first, then its draws in the order its trials first named them, then a
    target's place the rig drew (`PLACE`; the drawings' try-out revision), then a person's scaling
    of a size (`"scaled"`; the console settings design's §5), then a person's held value
    (`Session._vary`)."""
    order = ("condition", "draw", PLACE, "scaled", "person")
    return {name: sorted(ways, key=lambda way: order.index(way["by"]))
            for name, ways in varied.items()}


def _plan_written(planned: tuple | None) -> list | None:
    """**A designed block's plan, as its end row writes it** (`block_ends`' `planned`; engine build
    C3's spec §5 and §10; `scheduler.BlockEnd.planned`): a sequence-balanced block's condition
    names in the order planned, played or not, so a place no trial line's `planned` names was never
    played; a priming block's runs as far as it played, `{"value": v, "length": n}` each (the
    controller's ruling on the engine C3 plan's Task 6), the value written as a setting's is;
    `None` for any other block."""
    if planned is None:
        return None
    return [entry if isinstance(entry, str) else {"value": entry[0], "length": entry[1]}
            for entry in planned]



def _hung(index: int, condition: str, counted: str, owed: int, drummed: bool = False,
          forgiven: bool = False, past: bool = False) -> str:
    """What the console's changes feed says of a trial that reached the longest trial (engine spec
    §6.8; the engine C2a plan, its science review's D4): which trial of which condition, and what
    it did to the count -- a missed acquisition (the PI, 2026-10-11). **For an owed trial it says
    what is true of it**: `drummed` (a drum brings it straight back, whatever its condition
    owes), shown again while the condition `owed` a trial still, `forgiven` where a repeat limit
    wrote a shortfall, not shown again where the block is `past` its targets and nothing is owed.
    A trial the table counts is *counted toward its condition*, not called an answer: under a
    table that scores no fixation it is judged a miss (decision 19)."""
    if drummed:
        owing = "drummed back at once"
    elif owed:
        owing = "shown again"
    elif forgiven:
        owing = "owed, its condition's remaining debt forgiven"
    elif past:
        owing = "not shown again: its block is past its targets"
    else:
        owing = "owed nothing more"
    did = {
        OWED: owing,
        SPENT: "used up as one of the run's trials",
        COUNTED: "counted toward its condition",
        UNPAID: "left unpaid",
    }[counted]
    return (
        f"trial {index} ({condition}) reached the longest trial, {LONGEST_TRIAL_S / 60:g} minutes, "
        f"with no outcome: recorded as a hang, a missed acquisition, and {did}"
    )


def _drum_warned(condition: str, index: int, owed: int, clearing: bool = False) -> str:
    """The changes feed's warning at a drummed trial's tenth failed try in a row (the PI,
    2026-10-12, "After 10 in a row"): drumming goes on. *Clear one* moves past the trial once the
    training aid is switched on (the PI, 2026-10-18) -- while its condition owes a trial; past a
    criterion block's targets it owes none, a clear there is refused, and only *stop drumming*
    ends the drum (the controller's ruling M3 on the plan's revision review). Where *clear* is
    already on, the sentence does not say to switch it on."""
    once = "" if clearing else " once clear is switched on"
    way = (f"clear one moves past it{once}, stop drumming ends it" if owed
           else "stop drumming ends it")
    return (f"{condition} has failed {DRUM_WARNING} tries in a row under drumming, the last trial "
            f"{index}; drumming goes on: {way}")


def _kept_out(index: int, held: list[str], ranged: list[str], *, plays_out: bool = False) -> str:
    """The changes feed's warning the first time in a block a live change keeps a trial out of
    moving up (engine build C3's spec §7; the C3 plan's engineering review, I-2, and its science
    review, I-4): the trial, the settings, and the way back from each -- *hand back* for one a
    person holds, the range as the task writes it or *revert* for one drawn from a range changed
    live. Said once a block for each setting (`Session._eased_said`), and only where the block has
    a rule that moves the animal on (`Scheduler.moves_up`): each trial's line names its own
    (`eased`), and a flood would bury the feed. **A sequence-balanced stage below a training
    progression's top** (`plays_out`) moves up when its sequence is played out, eased trials or
    not (the PI, 2026-10-31, item 10, "Only warn at load"), so it is told that, and how to take
    the change off, never that its trials are kept out."""
    ways = [f"hand {name} back" for name in held] + [
        f"send {name}'s range as the task writes it or revert that change" for name in ranged]
    if plays_out:
        return (f"trial {index} was eased by a live change to {' and '.join(held + ranged)}; "
                f"this stage moves up when its sequence is played out, eased trials or not; "
                f"{', and '.join(ways)}, to take the change off")
    return (f"trial {index} is kept out of moving up: a live change eased "
            f"{' and '.join(held + ranged)}; {', and '.join(ways)}, to count trials toward moving "
            f"up again")


def _unresolved(index: int, entries: list[dict]) -> str:
    """The changes feed's warning at a trial whose line holds a stimulus entry the record could
    not resolve, for a reason not yet said this run (XC-399, the re-review's minor 5 and the scoped
    check's; the PI's warnings over refusals, 2026-10-11): which trial, how many new entries, and
    each stimulus with why -- the setting with no value, or the fault reading it. **Each (stimulus,
    reason) is said once a run** (`Session._unresolved_said`): a later line holding another is
    said, a repeat of one said is not, for every trial like it is recorded the same way and a
    flood would bury the feed."""
    count = len(entries)
    which = "; ".join(f"{entry['name']} ({entry['unresolved']})" for entry in entries)
    return (f"trial {index}'s line could not resolve {count} stimulus "
            f"{'entry' if count == 1 else 'entries'}: {which}; it is recorded so, null where "
            f"unresolved, and each stimulus is said once a run for each reason")


def _minutes(seconds: float) -> str:
    """A time limit in the words a sentence gives it: whole minutes and seconds, or seconds under
    a minute -- "1 minute", "3 minutes 20 s", "45 s" (the engine C2b plan's engineering review,
    Minor 4)."""
    if seconds < 60:
        return f"{seconds:g} s"
    minutes, rest = divmod(round(seconds), 60)
    return f"{minutes} minute{'' if minutes == 1 else 's'}" + (f" {rest} s" if rest else "")


#: **Why a run ended `completed`**, on its end row beside `stop_kind` (`end_reason`; engine build
#: C2b, the plan's science review, I3), for a reader that must not parse the sentence: its plan's
#: last block ended (`plan_done`), the plan's time limit (`plan_time`), the progress check -- every
#: block type opened since its last trial ended before it drew one (`stalled`) -- or a block that
#: can draw nothing and does not end (`cannot_draw`). `None` for a run that ended any other way.
END_REASONS = ("plan_done", "plan_time", "stalled", "cannot_draw")


def _appeared(trial: Trial, result) -> bool:
    """Whether a trial's stimulus had appeared (engine spec §16.2, §16.4; the engine C2a plan's
    call 4): it entered the state its structure's counting table names (`task.Counting.appears`;
    the PI, 2026-10-13, "Task names it, required"), the target's or the array's, a cued task's
    cue. A break before it is owed whatever the structure says of breaks (`task.Counting.of`),
    and the trial's row records it. A structure with no table, or one naming no state -- a test's;
    the load-time check refuses both in a task -- counts every trial as shown."""
    table = trial.counting
    return table is None or table.appears is None or table.appears in result.visited


def _timed(pick) -> bool:
    """Whether `pick` (a `rewardrules.Pick`, or `None`) is a timed schedule's: `why` is
    `schedule every <T> s` (the reward structure's §6)."""
    return (pick is not None and pick.why.startswith("schedule every ")
            and pick.why.endswith(" s"))


def _counts(tally) -> _link.Counts:
    """A tally as the strip's counts, by outcome's wire string as `Telemetry.outcomes`."""
    return _link.Counts(
        outcomes={k.value: v for k, v in tally.outcomes.items()}, hangs=tally.hangs,
        drummed=tally.drummed, right_drummed=tally.right_drummed,
    )


def record_added_sizes(directory: Path, ceilings: dict) -> None:
    """**A session's `config.json` gains sizes a person added** (the reward structure's §8, item
    10; the controller's ruling F10): each of `ceilings`, a name and its `Ceiling`, written into its
    `bounds` as `bounds_record` writes one, the file replaced whole (`record.write_whole`), so a
    resume, which compares the animal's limits with these, takes the session. By
    `Session._add_size` as a size is added, and by `service.Service._resume` for one whose row was
    written and whose `config.json` was not (a process killed between the two)."""
    config = directory / CONFIG
    fixed = json.loads(config.read_text(encoding="utf-8"))
    for name, ceiling in ceilings.items():
        fixed["bounds"]["ceilings"][name] = dataclasses.asdict(ceiling)
    write_whole(directory, CONFIG, json.dumps(fixed, indent=2, sort_keys=True))


def bounds_record(bounds) -> dict:
    """A bounded config as `config.json` records it (P4d-2b spec §6.3), and as a resume
    compares it (XC-026 plan ruling 3): every ceiling and every minimum, in full."""
    return {
        "ceilings": {name: dataclasses.asdict(c) for name, c in bounds.ceilings.items()},
        "minima": {name: dataclasses.asdict(f) for name, f in bounds.minima.items()},
    }


@dataclass(frozen=True)
class Demo:
    """**A demo session's record of what it is** (demo mode §3.7): its gaze is the mouse on its
    demo page, read with the simulated eye's noise (`simeye.NOISE_DEG`, the same constant the
    mouse's `pointer.Source` draws), and whether its field's housings are the stand-ins
    (`geometry.stand_in_housings`, §3.6). `config.json` carries it as `"demo"`
    (`Session._fixed_config`), and no other session has the key; every frame of the session says
    `demo` (`link.Telemetry.of`). The key's name and shape were written for wl-preproc before any
    session wrote it (`docs/pending-wl-preproc-amendments.md`), and accepted as named on 2026-11-14;
    its marking of a demo in what it publishes is XC-502."""

    stand_in_housings: bool
    gaze: str = "mouse"
    noise_deg: float = NOISE_DEG

    def as_record(self) -> dict:
        """The `"demo"` entry of `config.json`, in the design's order (§3.7)."""
        return {"gaze": self.gaze, "noise_deg": self.noise_deg,
                "stand_in_housings": self.stand_in_housings}


@dataclass
class SessionSpec:
    """Everything a session needs before it starts.

    Deliberately a value: a session's inputs are the thing recorded in the config
    snapshot, so they exist as data before they exist as behaviour. The card and the
    pump are not here for that reason -- they are apparatus, not inputs, and a rig is
    not something a config snapshot can describe.
    """

    task: str
    allocation: str
    root: Path
    session_id: str
    subject: str
    trials: int
    frame_period: float
    seed: int
    #: The values trials run with: for `wlx run`'s one run, its values; for a session of
    #: several runs, the run in progress or the last one, **replaced from its `RunSpec`
    #: when each starts** (the b3a-1 plan, decision 3) -- the one dict `Session.set` and
    #: `_apply_staged` read and write, so neither needs a second place to look.
    values: dict
    #: The ceilings this session runs under. **Required**: a session with no bounded
    #: config is a session with no limits, and `Welfare` refuses one missing either
    #: of the two entries a session cannot be bounded without.
    bounds: Bounds
    #: What another deployment already delivered today (S8 §5.2b): what a person enters
    #: at the open, until the rig's signed-in page reads it from wl.works' rig read (its
    #: stage 10c-1, which replaced `prepare-session` on 2026-10-11; XC-100).
    #: **`None` leaves the day's shortfall unknown** rather than
    #: assuming zero -- and it does *not* stop the session paying the animal, because
    #: the daily figure is a floor rather than a ceiling (PI, 2026-09-06).
    already_delivered_today: float | None
    #: Which of the three deployment kinds this is. **Required, with no default**,
    #: because they differ in which welfare limits exist at all and in which marks
    #: the session may carry (`welfare.Deployment`), and a default would be a limit
    #: acquired -- or lost -- by omission.
    deployment: Deployment
    #: The field this session's stimuli are held to: the setup the operator chose at
    #: session start, built from the rig's settings (direct-view spec §3). **Required,
    #: with no default**, as `bounds` is: a session with no field is one whose check 8
    #: never ran, which is how every session ran before direct view part 2 (2026-09-29).
    geometry: Geometry
    #: What the session is for: training, piloting or recording (engine spec §19.1),
    #: chosen at its open and fixed for the session (the PI, 2026-10-08). **Required,
    #: with no default**, as `deployment` is: which warnings refuse it depends on it
    #: (`warnlist`), and a default would be a refusal lost by omission.
    session_kind: str
    #: The display calibration colors are checked against (engine spec §7): the one the rig
    #: names, or `photometry.SRGB`, the default, when it names none (spec §7.1). **Required,
    #: with no default** (the engine B plan, call 14). `None` only from a caller that gives
    #: none -- since XC-352's E1 (2026-10-11) `wlx taskd` and `wlx run` put the default in the
    #: place of a record that will not load -- and `run` then refuses every run.
    calibration: Calibration | None
    #: Blocks given in code -- a test's -- played in order. `None`, with no `plan`, means one
    #: block of `trials` trials, which is the same code path with one block in it.
    blocks: list[Block] | None = None
    #: **The plan the run plays, by its name in the task** (`task.Task.plans`; engine spec §13.1;
    #: engine build C2b), `wlx run --plan`'s; `None` for the plain run of `trials` trials.
    plan: str | None = None
    #: **The block of `plan` the run starts at, by its name** (`wlx run --start-block`; the pop-out
    #: search build's Task 6; its design §3.6, "the trainer picks" where the animal starts), or
    #: `None` for the plan's first.
    start_block: str | None = None
    #: How close to the out-of-cage ceiling the session starts warning, in seconds
    #: (PI, 2026-09-20). Defaulted rather than required, unlike the fields above,
    #: because it bounds nothing: the session ends at the same instant whatever it
    #: is. See `welfare.WARN_WITHIN_DEFAULT` for the figure and why it is a proposal.
    warn_within: float = WARN_WITHIN_DEFAULT
    #: Where `bounds` was loaded from, as the operator named it: S9a §3's "which
    #: bounded config" (P4d-2b spec §3). Written into the config snapshot beside the
    #: task and the allocation, and published from there. Empty when a caller built
    #: `Bounds` in code, as the tests do; a console then says *not given* rather than
    #: inventing a name.
    bounds_config: str = ""
    #: Where the rig's settings and the animal's were loaded from, as the operator
    #: named them (`--rig`, `--subject-settings`): recorded in the config snapshot beside
    #: the bounded config's. Empty when a caller built the field in code, as the tests do,
    #: and for `subject_settings` in direct view, which reads none.
    rig_config: str = ""
    subject_settings: str = ""
    #: The warnings a stereoscope's setup was built with (the PI, 2026-10-11, XC-352's C6, C7
    #: and C8; `warnlist.of_setup`): the nominal half-IPD for an animal with no settings file,
    #: another animal's settings, a half-IPD outside the drawn optics; and a resumed session's
    #: calibration, when it is not the one it opened on (`Service._resume`; the
    #: warnings-over-refusals review's I2); and the animal's names, a folder that gives no animal
    #: ID, two that give one, a Nickname file not used (`warnlist.of_animal`; the rig readings
    #: design §4). A `wlx taskd` run's pre-flight lists them (`Service._preflight`), accepted once
    #: a session.
    setup_warnings: tuple = ()
    #: **A demo session's record of what it is** (`Demo`; demo mode §3.7), or `None` for every
    #: other session: `config.json` carries it as `"demo"` only then, and every frame says so.
    #: Given by `wlx taskd`'s demo path alone (`Service._build`), which also gives the session
    #: its mouse (`Session.run_world`).
    demo: Demo | None = None
    #: **The setup's viewports** (`viewport.viewports(rig, geometry)`: one, `both`, in direct view;
    #: `left` and `right` through the stereoscope), for the setting drawings' description alone
    #: (`Session.drawings`; the setting drawings plan's Task 6), never recorded: given by
    #: `Service._build` and `wlx run`, each from the rig file it loaded. Empty when a caller built
    #: the spec in code, as most tests do; the description then draws no panel.
    viewports: tuple = ()
    #: **The animal's Nickname** (the rig readings design §4.2; `animals.read_nickname`), read from
    #: `nickname.txt` beside its bounds.py at the open (`Service._build`, an open's and a resume's)
    #: or beside `wlx run --bounds` in a folder named as its `--subject`; `None` for none. Shown
    #: beside the animal ID on a console, **never recorded and never sent off the rig as a key**.
    nickname: str | None = None
    #: **The animal whose lane of a kiosk session this is** (the kiosk plan's Call 1; the design's
    #: §5.2), its animal ID, which `subject` is too; `None` for every other session. A lane writes
    #: under `<session_id>/<lane>/xcon/` (`Session.directory`), and is given the kiosk's word log,
    #: clock and trial counter (`Session.words`, `anchored`, `next_index`), writing neither
    #: `words.jsonl` nor `clock.jsonl` itself: those are the kiosk's.
    lane: str | None = None
    #: **The animal's standing assignment as it stood when its lane opened** (`assignment.recorded`'s
    #: map; the design's §5.7), written into `config.json` under `assignment.CONFIG_KEY`; `None`
    #: writes no such key, as every session but a kiosk's lane.
    assignment: dict | None = None
    #: **The systems recording this session**, as ticked at its open (`link.OpenSession.systems`), or
    #: a kiosk lane's, its kiosk's (`Service._kiosk_systems`), and its rig's name: what `config.json`
    #: declares for the data pipeline (`handoff.manifest`; XC-356, XC-678). `None` declares nothing,
    #: so the session is handed to nobody: `wlx run`'s sessions, all simulated.
    expected_systems: tuple[str, ...] | None = None
    rig_name: str = ""
    #: **A kiosk lane's: the instant its kiosk session opened** (the `opened` row's `at`;
    #: `kiosk.Kiosk.opened_at`), which its manifest gives as `started_at` in place of the lane's own
    #: open (XC-678): the sync box's session starts there, and wl-xpreproc's day for each animal
    #: (its `contracts.kiosk.day_start`). `None` for every other session.
    kiosk_opened_at: float | None = None
    #: Rates per second, not per frame (S9/simulate). Roughly: acquires fixation
    #: within a few hundred ms, saccades to a target at a plausible latency, and
    #: breaks fixation about once every twenty seconds of holding.
    hazards: dict = field(
        default_factory=lambda: {
            Entered: 6.0,
            SaccadeTo: 5.0,
            Exited: 0.05,
        }
    )
    #: The share of trials the simulated animal works at all, the hazard `Subject`'s and the
    #: simulated eye's alike.
    engagement: float = 0.85
    #: Per second, so a trial of a few seconds lapses occasionally.
    lapse: float = 0.15
    #: **The simulated eye's behavior** (`simeye.Eye`; XC-456), which plays a trial with gaze guards
    #: through `gaze.Tracked` (`simulate.agent`): how often its answer lands on the target, its
    #: median latency in seconds, and how often it leaves fixation before the go. 85% correct is
    #: the engine spec's "normal" simulated animal (§18.3, TSK-40, the PI's); the latency and the
    #: early rate are engineering defaults. The hazard knobs above, but `engagement`, play the rest.
    accuracy: float = 0.85
    rt_median_s: float = 0.2
    early_rate: float = 0.05
    #: **How often the simulated eye looks away on a catch's go** (`simeye.Eye`'s
    #: `false_alarm_rate`; the pop-out revision's Task 6), 0 to 1: a catch's hold kept is
    #: correct, so an eye that never breaks one never makes a false alarm, and a session's
    #: catches go untested. 0, the default, draws nothing, so a session without catches, or
    #: one at 0, plays as it did before the rate existed.
    false_alarm_rate: float = 0.0
    #: The gap between trials, in seconds, added to the frame clock (`Session.now()`)
    #: after each trial. The animal is out of its cage and in the chair for it, and
    #: the welfare clocks count it as they count everything: on the wall (P4d-2a
    #: spec §10), for however long it actually takes.
    iti: float = 0.5


@dataclass(frozen=True)
class RunConfig:
    """**The config a run was started from** (the paradigms design §5.8; its plan's Task 7 and
    Ruling 2): its name within its task, its version (`library.config_version`) and its settings
    as read at the start, a copy. Put on the run's `RunSpec` by `service.Service._route` after the
    welfare-listed `Service._start` returns, never seen by it: a label of the run, whose values are
    the ones the start sent and the pre-flight judged."""

    name: str
    version: str
    settings: dict


@dataclass
class RunSpec:
    """One run of a session: a task and what it starts with (P4d-2b spec §6.1). A
    session holds several; each is its own task, trial count, seed, starting values and
    plan, while the session's welfare, clocks and record go on across them. **`plan` names
    one of the task's plans** (engine spec §13.1; engine build C2b), chosen at the run's
    start; with none, the plain run of `trials` trials, or `blocks` given in code (a test's)."""

    task: str
    trials: int
    seed: int
    values: dict
    blocks: list[Block] | None = None
    plan: str | None = None
    #: **The block of its plan it starts at, by its name** (the pop-out search build's Task 6), or
    #: `None` for the first.
    start_block: str | None = None
    #: **The config the run was started from** (the paradigms build's Task 7), or `None` for the
    #: task's own starting values: a label, attached after `Service._start` built this spec.
    config: RunConfig | None = None

    @classmethod
    def of(cls, spec: SessionSpec) -> RunSpec:
        """The run a `SessionSpec` describes: `wlx run`'s one run. **Its values are the
        spec's own dict**, not a copy, so a change applied during the run is in
        `spec.values` afterwards, as it always was. A spec that names no task -- a
        `wlx taskd` session's -- describes no run, and is refused."""
        if not spec.task:
            raise ValueError(
                "this session's spec names no task, so it describes no run; pass a "
                "RunSpec, as wlx taskd does for each of its runs"
            )
        return cls(
            task=spec.task,
            trials=spec.trials,
            seed=spec.seed,
            values=spec.values,
            blocks=spec.blocks,
            plan=spec.plan,
            start_block=spec.start_block,
        )


@dataclass(frozen=True)
class Pending:
    """**A hand-back or a live range, offered and not yet applied** (engine build C3's spec §6;
    the engine C3 plan's call 19, the applier's second step): what `Session._hand_back` and
    `Session._range` accept, waiting in `Session._pending` for the next trial boundary, where
    `Session._apply_staged` applies it among the values staged, in the order offered.

    - `kind` is `"hand_back"` or `"range"`, as its change row writes it (`record.KINDS`); `name`
      the setting.
    - `was` and `now` are its row's: for a hand-back, the person's value, then the run's own
      where the run takes the setting back (`to` `"run"`), else `None`; for a range, the draw
      before and after, every field (`variation.recorded`).
    - `by` is who offered it, an `Actor`; `after`, how many values were staged as it was offered
      (`len(Session._staged)`), so it applies after those and ahead of any staged later.
    - `to`, a hand-back's: what takes the setting back in the open block, `"conditions"`,
      `"draw"` or `"run"`.
    - `key`, a range's: its draw's key (`variation.in_force`'s, `("task", name)` or `("block",
      block, name)`); `draw`, the distribution it puts in force there, or `None` to restore the
      one declared.
    - `act`, a revert's (`Session._revert`): the act it belongs to, so that it and the revert's
      other changes take one change id and are written as `revert` rows naming the moment
      (`Session._apply_staged`); `None` for a hand-back or a range offered on its own.
    - **`form`, a person's draw** (kind `"form"`; the console settings build, its design §3):
      the distribution a setting is drawn from once it applies (`Session._form`, `_forms`), its
      row's `now` that draw every field; and on a hand-back of a setting a person's draw gives,
      the draw it ends, its row's `was`.
    - **A training switch** (kind `"shaping"`, `name` `"shaping"`; the console settings design's
      §8): `was` and `now` positions of `task.SHAPING` (`Session._shaping`), applied with no
      strobe and no `sequence` (`Session._apply_shaping`)."""

    kind: str
    name: str
    was: object
    now: object
    by: Actor
    after: int
    to: str | None = None
    key: tuple | None = None
    draw: Distribution | None = None
    act: int | None = None
    form: object = None
    #: **What it answers** (telemetry schema 23; `Session._answered`): the command id its page made,
    #: and the warnings judging it gave; `None` and none for one sent with no id, a revert's.
    cid: str | None = None
    warnings: tuple = ()


@dataclass(frozen=True)
class Moment:
    """**A moment of the run a revert can go back to** (engine build C3's spec §8; the PI,
    2026-10-07, TSK-43, "Yes, with revert": "any earlier state restored in one action"): what the
    run's live layer held just after an act applied (`Session._apply_staged`), or as the run
    started. Kept in `Session._moments`, the run's start first.

    - `change` is the act's change id, or 0 for the run's start. A revert to any change id of the
      run goes back to the latest moment at or before it (`Session._revert`), so a clear's or a
      switch's, which keep none, goes back to what was in force then.
    - `at` is when it was kept, on the session's anchored clock; `said`, the act in the changes
      feed's words, or "the run's start".
    - `held` is each task setting a person held then, by name, with its value; `ranges`, each draw
      changed live then, by its key (`variation.in_force`'s), with the distribution in force;
      `forms`, each setting a person's draw gave then, by name, with the draw (`Session._forms`;
      the console settings build).
      **Never a bounded setting**: a reward size is no task setting a person holds
      (`Session._edited`) and no draw, so no moment holds one, and no revert reaches one."""

    change: int
    at: float
    said: str
    held: dict
    ranges: dict
    forms: dict = field(default_factory=dict)
    #: **The training switch then** (`task.SHAPING`; the console settings design's §8: "a change of
    #: the switch is staged to the next trial, recorded as a change row, and revertible"), `"on"`
    #: at the run's start.
    shaping: str = "on"


#: **The source a trial's line names for a value its block's staircase gave** (`drawn`; wl-preproc's
#: answer of 2026-11-07 to the pop-out search's ask, `docs/pending-wl-preproc-amendments.md`), and
#: what a setting's card says gives it (`Session._source`; telemetry schema 19's `source`).
STAIRCASE = "staircase"

#: **The source a trial's line names for a look its task's pool gave** (`drawn`; `task.Pool`;
#: wl-preproc's answer of 2026-11-07, `docs/pending-wl-preproc-amendments.md`: the pairing travels
#: in `params` as two settings, each marked `drawn: "pool"`), and what each look's card says gives
#: it (`Session._source`).
POOL = "pool"

#: **The source a trial's line names for a value its plan's full task gave** (`drawn`;
#: `task.FullTask`; the console settings build's ask to wl-preproc, XC-513, its group 4: "a new
#: source token beside `task`, `block`, `condition`, `staircase` and `pool`"), each of its
#: `values` and its block's staircase held at its hardest level, and what each such card says
#: gives it (`Session._source`).
FULL = "full"

#: **The source a trial's line names for a target's place it drew** (`drawn`; `task.Array.place`;
#: the drawings' try-out revision, its plan's Ruling 10): the index the rig drew among the trial's
#: own objects for a place at `task.ANY_PLACE`, written into the array's `target` setting
#: (`Session._place`), and `{"by": "place"}` among what varied in its block (`_vary`). A chosen
#: position is no draw: inside the ring it is its own value, and past it the trial's place falls
#: back to "any" while its line keeps the position chosen, unnamed here.
PLACE = "place"

#: **What a card says gives a setting while training is frozen** (`Session._source`; the console
#: settings design's §8: "each frozen value shows on its card"): the open block's staircase's
#: setting, at the level it stopped at, and the pool's setting, at the pairings it holds. A card's
#: word only: a frozen trial's line names its staircase's value `"staircase"` as ever, and says
#: `shaping` `"frozen"`.
FROZEN = "frozen"

#: The switch's positions as the changes feed and a refusal say them.
_SWITCH_SAID = {"on": "on", "frozen": "frozen", "full": "the full task"}

#: **The commands a setting's box sends** (`link.CID_KINDS`; telemetry schema 23), each carrying
#: the command id its page made, which what it stages or refuses answers (`Session._answering_for`),
#: since the console interface plan's Task 4 an apply of several and a withdrawal, and since the
#: pop-out revision's Task 5b a choice's pick.
_BOX = (_link.SetParameter, _link.HandBack, _link.SetRange, _link.SetForm, _link.SetColor,
        _link.SetChoice, _link.ApplyMany, _link.Withdraw)

def _ahead(drained: list) -> tuple[list, list]:
    """**A boundary's drain, its withdrawals first** (`Session.run`; the console interface rework's
    whole-build review, C1): `(early, rest)`, each in arrival order -- `early` every `Withdraw`, read
    before the boundary applies what waits, so a press made from the frame that showed a change
    waiting reaches it in time; `rest` every other command, and a `Withdraw` naming a command id an
    earlier command of this same drain carries, which waits for that act to be read. Decides
    nothing else; between trials."""
    early, rest, seen = [], [], set()
    for command in drained:
        if isinstance(command, _link.Withdraw) and command.cid not in seen:
            early.append(command)
            continue
        rest.append(command)
        cid = getattr(command, "cid", None)
        if cid is not None:
            seen.add(cid)
    return early, rest


#: **How many acts' command ids a run keeps once they apply** (`Session._in_force_cids`), so a
#: withdrawal arriving after its act applied is answered "already in force from trial N": the most
#: recent, the oldest let go first. A withdrawal is pressed in the seconds before a trial starts, and
#: one naming an id older than this many applied acts is answered as finding nothing waiting. A bound
#: on what a peer's presses can grow, an engineering default, not a measurement.
IN_FORCE_KEPT = 256

#: **What an apply of several says of a reward size in it** (XC-527; the console interface design:
#: "A reward size ... keeps its own Apply only"), the sentence `Session._apply_many` refuses with.
REWARD_SENT_ALONE = ("is a reward size, a welfare ceiling, which is sent alone with its own Apply "
                     "and never applied with other settings (XC-527)")

#: **What a reward setting is, as a refusal says it** (`declarations.is_reward_setting`; the reward
#: structure's §6, REW-11 extended): changed by a person between trials, through `Session.set`
#: alone, and never drawn, factored, staircased, carried by a run's starting values, reverted or
#: handed back.
REWARD_SETTING_SAID = "a reward setting, which a person sets between trials"
#: **A reward setting in an apply of several** (`_apply_many`), refused as a reward size is.
REWARD_SETTING_ALONE = (f"is {REWARD_SETTING_SAID}, sent alone with its own Apply and never "
                        f"applied with other settings (REW-11)")
#: **The reward settings that are counts** (`sizes.check_setting`: whole numbers from 1), applied
#: as the whole numbers they are (`Session._reward_applied`).
_REWARD_COUNTS = frozenset({"groups", "one_in", "after", "every"})


#: **The longest a draft's check may take at a boundary for a running rig to answer it** (the setting
#: drawings plan's Call 2): an engineering default, a twentieth of the pop-out's starting
#: `inter_trial`, since boundary work lengthens the gap between trials, and no measurement.
#: `tools/measure_draft_check.py` (the plan's Task 2) holds `Session._judge` to it and decides
#: `Session.JUDGE_WHILE_RUNNING`.
JUDGE_BUDGET_S = 0.05

#: **The most askers a session keeps** (`Session._asked`, `Session._publish`; the setting drawings
#: plan's Call 4): drafts waiting to be judged, one per asker, and answers on every frame, one per
#: asker, each at most this many, the oldest dropped. A bound on work a peer inventing askers can
#: cause, as `link.REFUSAL_HISTORY` is, and room for two people with two tabs each; an engineering
#: default, not a measurement.
JUDGE_ASKERS = 4


class ComposeRefused(Exceeded):
    """**An apply of several refused by one of its changes on its own** (`Session._composed`): the
    sentence that change's box would hear, and `place`, its place in the changes as sent, which
    `_apply_many` names as the culprit (`_refuse_together`)."""

    place: int

    def __init__(self, why: str, place: int) -> None:
        super().__init__(why)
        self.place = place


@dataclass(frozen=True)
class Composed:
    """**What each change of an apply of several asks for, each judged on its own**
    (`Session._composed`): the values it sets by name (`values`), the draws it changes by key
    (`ranges`), the person's draws it gives by name (`forms`), and each range and draw offered as
    `(place, kind, name, declared, key, drawn, new)` (`offers`), in the order sent."""

    values: dict
    ranges: dict
    forms: dict
    offers: tuple


@dataclass(frozen=True)
class LayoutChange:
    """**What a change does to the layout, judged and not yet accepted** (`Session._layout_change`):
    each `Finding` it newly gives (`new`), each in force it would clear (`cleared`), and those of
    `new` that refuse the session's kind (`refusing`)."""

    new: tuple
    cleared: tuple
    refusing: tuple


def _beyond_refused(name: str, value: float, found: list, kind: str) -> str | None:
    """**Why a value outside its declared range is refused, or `None`** (`Session._beyond_range`, and
    the judge of a draft, `Session._judge`): a finding past a hard limit (`past-limit`) first, saying
    the limit's reason, then a finding that refuses this session's `kind`, each in the sentence a box
    hears. Pure."""
    past = [f for f in found if f.code == PAST_LIMIT]
    if past:
        # **A hard limit** (the console settings design's §4; the PI, 2026-11-16, "Hard
        # limits only where impossible"): refused with the limit's reason, nothing accepted.
        return (f"{name!r} at {value:g} is refused, and the previous value stands: "
                + "; ".join(f"{f.code}: {f.detail}" for f in past))
    refusing = [f for f in found if f.refuses(kind)]
    if refusing:
        return (f"{name!r} at {value:g} is outside its declared range, and with the range widened "
                f"to it the load-time checks refuse it: "
                + "; ".join(f"{f.code}: {f.detail}" for f in refusing)
                + "; the previous value stands")
    return None


def _layout_refused(refusing) -> str:
    """**The sentence a change is refused with when the layout it leaves refuses it**
    (`Session._laid_out`, and the judge of a draft, `Session._judge`). Pure."""
    return "the layout it leaves refuses it: " + "; ".join(
        f"{finding.code}: {finding.detail}" for finding in refusing)


def _said_finding(finding) -> str:
    """A finding or a warning's entry as the changes feed says it, `code: detail`."""
    return f"{finding.code}: {finding.detail}"


def _about(name: str, warnings: tuple, names: list) -> tuple:
    """**The warnings of an apply of several that a row of `name` carries** (`Staged.warnings`; the
    console interface plan's Task 4, the controller's ruling): each that names it, `'name'` as the
    rig's sentences quote a setting, and each that names none of the act's settings (`names`), which
    every row of the act carries."""
    return tuple(said for said in warnings
                 if f"'{name}'" in said or not any(f"'{other}'" in said for other in names))


def pool_members(pool, value: object) -> tuple:
    """**A pool's pairings as the pairings grid ticks them** (`link.PoolMember`; telemetry schema 23;
    the console interface design's goal 7, the PI, "4 × 4 grid, add or remove"), in the pool's
    declared order (`task.Pool`): each pairing's number in the pool's value (`bit`, 2 ** its place),
    its two looks' names -- a look's color-set hue (`task.set_light`), a word as written, else the
    look in the rig's words (`review.appearance_words`) -- and their swatches on the sRGB standard at
    each set's own luminance (`photometry.srgb_hex`, approximate, as a color card's are), empty
    where the standard cannot show it or the look shows no color-set light; and whether `value`
    holds it (`on`), none where `value` names no pool (`task.Pool.unpooled`). Between trials,
    never in a frame."""
    from wl_xcon.review import appearance_words

    def named(look: object) -> tuple[str, str]:
        if isinstance(look, str):
            return look, ""
        light = set_light(look)
        if light is None:
            return appearance_words(look) or repr(look), ""
        try:
            swatch = srgb_hex(colorset_xyz(ColorSetLight(light.colorset, light.color), SRGB))
        except ValueError:
            swatch = None
        return light.color, swatch or ""

    held = 0 if pool.unpooled(value) is not None else int(value)
    members = []
    for at, (odd, among) in enumerate(pool.choices):
        (odd_name, odd_hex), (among_name, among_hex) = named(odd), named(among)
        members.append(_link.PoolMember(bit=1 << at, odd=odd_name, among=among_name,
                                        odd_hex=odd_hex, among_hex=among_hex,
                                        on=bool(held >> at & 1)))
    return tuple(members)


@dataclass
class _Climb:
    """**A block's staircase as it runs** (`task.Staircase`; engine spec §15; the pop-out search
    build, 2026-11-07): its `level`, an index into its levels, and its count toward its next step,
    successes in a row toward `down` (`right`) and failures in a row toward `up` (`wrong`). One for
    each block as it opens (`Session._climbing`); stepped by each trial whose value it gave
    (`step`), and moved by a hand-back (`resume`). Between trials, never in a frame."""

    staircase: Staircase
    level: int
    right: int = 0
    wrong: int = 0
    #: **The staircase as the task declares it**, where a setting gives its counts or its step
    #: (`task.Staircase.at`; the pop-out search build's fix round), and whether its setting is one
    #: an array reads as a whole number; `staircase` is it as the run's values made it last
    #: (`restep`). `None` for one that reads no setting.
    declared: "Staircase | None" = None
    whole: bool = False

    @classmethod
    def started(cls, staircase: Staircase, values: dict, level_of, *,
                whole: bool = False) -> "_Climb":
        """A block's staircase started as `values` make it (`task.Staircase.at`), at the level
        `level_of` gives that staircase."""
        now = staircase.at(values, whole=whole)
        return cls(now, level_of(now), declared=None if now is staircase else staircase,
                   whole=whole)

    def restep(self, values: dict) -> None:
        """**The staircase as the run's live values make it now** (the pop-out search build's fix
        round; the PI, 2026-11-07, "everything should be adjustable in the console"), between
        trials, before its value is given: a count changed takes effect at the next step, the
        count so far kept; **a step changed re-derives the levels and puts the staircase at the
        level nearest the value it was at**, its count kept too. Recorded as the setting's own
        change row, nothing else. A value that makes no staircase -- no number, or a step that
        makes too many levels -- leaves it as it was."""
        if self.declared is None:
            return
        try:
            now = self.declared.at(values, whole=self.whole)
        except ValueError:
            return
        if now.levels != self.staircase.levels:
            nearest = now.nearest(self.value)
            self.level = 0 if nearest is None else nearest
        self.staircase = now

    @property
    def value(self) -> object:
        """The value it gives its setting: the level it is at."""
        return self.staircase.levels[self.level]

    def step(self, outcome: Outcome | None, shown: bool) -> bool:
        """**One trial, by how it ended** (`task.staircase_verdict`; TSK-33): a success counts
        toward a step harder and ends a run of failures, a failure counts toward a step easier and
        ends a run of successes, and anything else moves nothing, neither counting nor ending a
        run. **Never past either end**: a step due there leaves the level where it is, and the
        count starts again. **Returns whether the trial counted on it**, a success or a failure:
        its line's `stepped` (the pop-out revision's Task 3; XC-543)."""
        verdict = staircase_verdict(outcome, shown)
        if verdict is None:
            return False
        if verdict:
            self.right, self.wrong = self.right + 1, 0
            if self.right >= self.staircase.down:
                self.level, self.right = min(self.level + 1, len(self.staircase.levels) - 1), 0
        else:
            self.right, self.wrong = 0, self.wrong + 1
            if self.wrong >= self.staircase.up:
                self.level, self.wrong = max(self.level - 1, 0), 0
        return True

    def resume(self, held: object) -> None:
        """**A hand-back** (TSK-32: "a live value on its parameter holds it"; the pop-out search
        plan's Review Focus 1): at the level nearest the value a person held
        (`task.Staircase.nearest`), never where it was before the hold -- where it stopped only
        for a held value that is no number, which no level is near -- its count started again."""
        nearest = self.staircase.nearest(held)
        if nearest is not None:
            self.level = nearest
        self.right = self.wrong = 0


#: **A hand token's reason** on the bank's row (`tokens.Bank.change`), beside who gave it.
_HAND = "hand"


def _tokens_said(count: int, zero: bool = False) -> str:
    """How many tokens a hand token gave or took, in words: "3 tokens given", "1 token taken";
    with `zero`, none of `count` was taken ("0 tokens taken")."""
    many = 0 if zero else abs(count)
    return (f"{many} {'token' if many == 1 else 'tokens'} "
            f"{'given' if count > 0 else 'taken'}")


def _held_exchange(table, balance: int) -> list:
    """**The exchange entries a pay-out of tokens held could pay** (XC-823; the plan's Task 18): for
    each balance from 1 to `balance`, `table`'s exchange entry (every field of it), as the run's end
    row keeps them for `resume.held_after`; none where no trial's table is in force or it holds no
    entry for a balance."""
    if table is None:
        return []
    return [{"balance": held, **dataclasses.asdict(table.exchange[held])}
            for held in range(1, balance + 1) if held in table.exchange]


def _held_table(held) -> "_sizes.Table":
    """**The table a restored hold pays out from** (XC-823; `resume.held_after`): the exchange
    entries the held run's end row recorded, by balance, and no named size, so a pay-out pays what
    the run's last trial's table would have -- checked again against the animal's limits now
    (`exchange.pay_out`, `Welfare.deliver`) -- and a balance it recorded none for is refused."""
    entries = {}
    for recorded in held.exchange:
        fields_of = {key: value for key, value in recorded.items() if key != "balance"}
        fields_of["groups"] = tuple(fields_of.get("groups") or ())
        entries[int(recorded["balance"])] = _sizes.Entry(**fields_of)
    return _sizes.Table(named={}, exchange=entries)


def _held_said(held) -> str:
    """What a resume's `session resumed` row says of tokens held again (`resume.held_after`)."""
    if held is None:
        return ""
    many = "token" if held.balance == 1 else "tokens"
    return (f"; the {held.balance} {many} run {held.run + 1} held for a pay-out are held again, to "
            f"be paid out or lost when the next run starts or the session closes")


def _tokens_resumed(restoration) -> str:
    """**What a resume says of its last run's token bank** (the token design's §10, item T6; the
    reward structure plan's Task 16), for its `session resumed` row: the balance held, which a run
    that goes on from it starts at (`resume.bank_carried`) and any other run loses, and how many trials' token changes may be missing --
    those of each trial its process was stopped in, which wrote no line (`Restoration.in_flight`).
    Nothing for a last run of a task declaring no tokens."""
    last = getattr(restoration, "last_run", None)
    if last is None or _resume.TOKENS_KEY not in last.start:
        return ""
    balance = _resume.bank_carried(last).balance
    flying = getattr(restoration, "in_flight", 0)
    # **Held, never "starts at"** (the final review's I-1): only a run that goes on from it carries
    # the balance; any other run's start loses it, recorded (`resume.held_killed`, `_lose_held`).
    said = (f"; its last run's token balance of {balance} is held: a run going on from it starts "
            f"there, and any other run's start loses it, recorded")
    if not flying:
        return said + ", and no trial's token changes are missing"
    return (said + f", and up to {flying} {'trial' if flying == 1 else 'trials'}' token changes may "
            f"be missing ({flying} {'trial' if flying == 1 else 'trials'} in flight, whose line was "
            f"never written)")


def _at_hardest(climb: "_Climb | None", held: "dict | None") -> bool:
    """**Whether a trial is at its stage's hardest step** (the PI, 2026-11-07, "Hardest step
    reached, 80% there"), between trials: always in a block with no staircase (`climb` `None`);
    the staircase at its last level where it gives the trial its setting (`held` `None`); **and
    where a person holds the setting, whether the value held, in `held`, is at that level or
    beyond it in the harder direction** (`task.at_hardest`; the PI, 2026-11-07, on the build's
    review, I2: "Any trial played at the hardest step counts, whoever set it there"; the
    controller's ruling of 2026-11-08 on the re-review, I-1: a value merely nearest the last level
    is not at it) -- an easier held value is not, and one that is no number is not either. A
    confirmed progression's bar to move up counts only such answers
    (`scheduler.Scheduler.suggestion`), and `Session._eased` eases no such hold; the run
    (`Session.run`) and a replay of its record (`went_on`) both judge it here."""
    if climb is None:
        return True
    if held is None:
        return climb.level == len(climb.staircase.levels) - 1
    return at_hardest(climb.staircase.levels, held.get(climb.staircase.setting))


#: **What became of a suggestion the rig made** (`_Suggested.fate`; the pop-out search build,
#: 2026-11-07): `None` while it stands; withdrawn as its bar stopped holding, missed by more than
#: the plan's margin (the plan's Review Focus 2; the PI, 2026-11-08, "Stay up until 3 below"), declined by a person, confirmed by a person's move, or lapsed as the run left its
#: stage otherwise (a move by hand, or the stage's time). An answer to any but a standing one is
#: refused with a sentence naming which (`Session._unanswerable`).
WITHDRAWN, DECLINED, CONFIRMED, LAPSED = "withdrawn", "declined", "confirmed", "lapsed"
#: **Made again** (the pop-out search build's fix round; the PI, 2026-11-07, "Re-offer the other at
#: once"): the trainer took the other half of its prompt, and it was offered again at once under a
#: new id (`_Suggested.remade_as`), which an answer names instead.
REMADE = "made again"
#: **Withdrawn as training was frozen** (the training switch's `"frozen"`; the console settings
#: design's §8: "no suggestions"; `Session._apply_shaping`), as `_lapse` withdraws one: an answer
#: naming it is refused, saying so.
FROZE = "withdrawn as training was frozen"


def _pool_adds(pool, was: object, now: object) -> bool | None:
    """**Whether the pool's value `now` adds a pairing to `was`**, its value at the boundary before
    (`task.Pool`; the pop-out search build's Task 5), between trials: `None` where it is no change
    the prompt standing is answered by -- the run's first look at its pool (`was` `None`), the same
    value, or one naming no pool, which the trial loop's backstop ends the run on
    (`check.unpooled`) -- else whether `now` holds a pairing `was` did not, a `was` naming no pool
    holding none. **The one rule a widening's answer is read by** (XC-491, wl-preproc's answer of
    2026-11-14): `Session._repooled` confirms the widening standing where it is true and withdraws
    it where it is false, and the change row applying `now` names the widening it confirms
    (`Session._confirms`), so the row and the widening's fate never disagree."""
    if was is None or now == was or pool.unpooled(now) is not None:
        return None
    return (pool.unpooled(was) is not None
            or bool(set(pool.pairings(now)) - set(pool.pairings(was))))


@dataclass
class _Suggested:
    """**A suggestion the rig made in the run in progress** (`scheduler.Suggestion`; the pop-out
    search build, 2026-11-07): the `change` id of its `suggested` row, which a person's answer
    names, the `move`, the stage it was judged in (`block`) and the stage it suggests (`to`), and
    what became of it (`fate`, `None` while it stands)."""

    change: int
    move: str
    block: str
    to: str
    fate: str | None = None
    #: The id it was made again under, where its fate is `REMADE`.
    remade_as: int | None = None
    #: **A widening made again after the trainer took the move up beside it** (the PI,
    #: 2026-11-07, "Re-offer the other at once"): the bar it was met on in the stage left,
    #: `(correct, of, at_hardest)`, which it stands on in the stage moved to, "judged on the window
    #: that met it", until answered or the pool is full; `None` for any other.
    carried: tuple | None = None


#: **How a run's stop reads when Ctrl-C at the terminal ended it** (P4d-2a final review I4): its
#: end row's `stopped_because`, and, with no end row at all, one of the two ways a run stops with
#: its process, which a resumed session's next run goes on from (`went_on`; the pop-out search
#: build's Task 6).
INTERRUPTED = "interrupted at the terminal"


def _with_its_process(last) -> bool:
    """**Whether a run stopped with its process** (`resume.LastRun`): its record holds no end for
    it (killed), or Ctrl-C at the terminal ended it (`INTERRUPTED`) -- what a restart leaves, which
    the next run of a resumed session goes on from (`Session._going_on`, `Session.trials`)."""
    return last is not None and (last.end is None
                                 or last.end.get("stopped_because") == INTERRUPTED)


def _same_run_again(last, task: Task, plan: str | None, start_block: str | None) -> bool:
    """**Whether a run is the run its process stopped in, going on** (the reward structure's §17:
    reward rules hold across a resume; the final review's I-9, closing XC-809): `last` stopped with
    its process (`_with_its_process`), the run names no block to start at, and it plays the same plan
    -- none for a plain run -- of the same task by its content (`versions.task`). A plain run and a
    kiosk lane are included, as a plan's run is; what else a plan's run carries (its stage, its
    staircase) is `Session._going_on`'s."""
    if not _with_its_process(last) or start_block is not None:
        return False
    return (last.start.get("plan") == plan
            and (last.start.get("versions") or {}).get("task") == content_hash(task))


def carry_dropped(last, task: Task, plan: str | None, task_name: str, *, starts: str,
                  at: str | None, down: str, stop: str) -> str | None:
    """**Why a run that would go on from one its process stopped in starts its plan afresh**, as a
    console warning (the PI, 2026-12-07, asked in the UI: "start fresh"; the lab's warnings with an
    explanation), or `None` where nothing was dropped so: its task file changed while the process
    was down -- the stopped run played `plan` of a task whose content (`content_hash`) is not
    `task`'s -- so its stage and that stage's count belong to another task and are not carried,
    while a staff member's scheduled stop and the fluid limits are the session's and still hold.
    One sentence for a kiosk lane (`Kiosk._lane`) and a rig's resumed run (`Session.trials`):
    `starts` names who starts, `at` the stage it starts at (`None`, its first), `down` what was
    down, and `stop` what a person stops if the change was not meant."""
    if plan is None or not _with_its_process(last) or last.start.get("plan") != plan:
        return None
    if (last.start.get("versions") or {}).get("task") == content_hash(task):
        return None
    return (f"{starts} its plan {plan!r} afresh, at {at or 'its first stage'}: its task "
            f"{task_name!r} changed while {down} was down, so where its last run left the plan -- "
            f"its stage and that stage's count of trials -- belongs to a task that is not this one "
            f"and is not carried. Its scheduled stop and its fluid limits still hold. If the change "
            f"was not meant, {stop} and put the task file back")


class _NoReason(Exception):
    """A run's end with no reason for its stop, refused its end row (`Session.trials`)."""


#: **The commands that move a run's place in its plan** (`Session._command`): its owed trials
#: cleared, a drum, training, a block moved on or back, a suggestion declined, shaping. While the
#: run has stepped aside to run the dots again (`Session._step_aside`) each is held until they end.
_AFTER_THE_DOTS = (_link.ClearOwed, _link.Drum, _link.Training, _link.NextBlock, _link.BackBlock,
                   _link.Decline, _link.Shaping)


def _named(task: Task, path: str) -> str:
    """**A task by its declared name** (the paradigms design §5.9), its file's stem, `path`'s, for a
    task declaring none: what the session's levels, each trial's start row and the trial stream
    name it by, so a task file renamed under one name is one task."""
    return task.name or Path(path).stem


def _played(line: dict) -> bool:
    """**Whether a row of `trials.jsonl` is a trial its run played**: a trial's line (no `kind`; a
    kiosk lane's gap row is none) that no interlude stepped aside into (`record.INTERLUDE`; the
    eye-calibration block's plan, Call 9). An interlude's trials name the run they stepped aside
    from and are no trials of it: they belong to no block of it and move no count of it."""
    return line.get("kind", "trial") == "trial" and line.get("interlude") is None


def _stage_lines(lines, stage: str) -> list[dict]:
    """**The trials a run played in the stage it stopped in, since it last entered it**: its last
    lines, back to the first of another block (the PI, 2026-12-07, asked in the UI: "a plan's block
    count carries across a restart"; `Scheduler.carry`). An interlude's lines are passed over
    (`_played`), so a rerun of the dots in the middle of a block neither ends its count nor adds
    to it."""
    played = [line for line in lines if _played(line)]
    kept: list[dict] = []
    for line in reversed(played):
        if line.get("block") != stage:
            break
        kept.append(line)
    return kept[::-1]


def _counted_by(task: Task, plan) -> "Callable[[dict], object]":
    """**The counting table a line's trial counted by, as the run loop took it** (`Scheduler._table`,
    for `rewardrules.carry`; the reward structure plan's Task 13): the own table of the block of
    `plan` the line names, else the table of the structure its condition names, else the task's
    default's; `None` where the line names no block or condition `plan` has, which keeps the one
    before, as the loop keeps it."""
    blocks: dict = {}
    for block in plan.blocks:
        blocks.setdefault(block.name, variation.expanded(block))
    countings = {name: structure.counting for name, structure in task.structures.items()}

    def table_of(line: dict):
        block = blocks.get(line.get("block"))
        if block is None:
            return None
        if block.counting is not None:
            return block.counting
        named = [condition for condition in getattr(block, "conditions", ()) or ()
                 if getattr(condition, "name", None) == line.get("condition")]
        if not named:
            return None
        structure = named[0].structure
        return task.trial.counting if structure is None else countings.get(
            structure, task.trial.counting)

    return table_of


def _stage_carry(last, stage: str) -> list[dict]:
    """**The trials played in `stage` since it was entered, through every restart** (the kiosk
    plan's Task 12 re-review, I3: "40 trials done before the crash leaves 60 after" holds after a
    second crash too): the stopped run's lines in the stage (`_stage_lines`) and, while all its
    trials were in the stage, the lines of the run it went on from, and so on back -- each run
    before (`resume.LastRun.before`) that stopped with its process, of the same plan and task by
    its content, the next having started in the stage (its start row's `start_block`) -- to the
    run in which the stage was entered, or one gone on from nothing. A run of no trial walks on."""
    kept: list[dict] = []
    run = last
    while run is not None:
        tail = _stage_lines(run.lines, stage)
        kept[:0] = tail
        if len(tail) < sum(_played(line) for line in run.lines):
            break
        before = run.before
        if (before is None or not _with_its_process(before)
                or run.start.get("start_block") != stage
                or before.start.get("plan") != run.start.get("plan")
                or (before.start.get("versions") or {}).get("task")
                != (run.start.get("versions") or {}).get("task")):
            break
        run = before
    return kept


def _stop_left(last) -> tuple | None:
    """**The scheduled stop a staff member set in a run that stopped with its process, as its next
    run holds it** (the PI, 2026-12-07, asked in the UI: "staff-set scheduled stops survive a
    restart", on rigs and the kiosk alike), or `None` where none stood: the last `schedule` row of
    its `controls.jsonl` that no `cancel` and no `scheduled_stop` (one fallen due) came after. Its
    target as `Session._schedule` fixed it -- a clock time and a session's mL are the session's own,
    carried as they are -- but a count of trials, which counts in its run: what is left of it, the
    trials played since it was set taken off, none ended `animal_changed` (as `_ends` counts them),
    for the next run to count from its first trial."""
    from wl_xcon.actor import read as _read_actor

    standing = None
    for row in last.controls:
        if row.get("kind") == "schedule":
            standing = row
        elif row.get("kind") in ("cancel", "scheduled_stop"):
            standing = None
    if standing is None:
        return None
    kind, target, said = standing["stop"], float(standing["target"]), str(standing["said"])
    if kind == "trials":
        since = int(standing["trial_index"])
        played = sum(1 for line in last.lines
                     if line.get("kind", "trial") == "trial" and int(line["index"]) >= since
                     and line.get("outcome") != Outcome.ANIMAL_CHANGED.value)
        target = float(max(0, round(target) - since - played))
        said = f"after trial {round(target)} (carried across a restart: {said})"
    return (kind, target, _read_actor(standing["by"]), said)


@dataclass
class _WentOn:
    """**Where a run left its plan** (`went_on`; the pop-out search build's Task 6): the stage it
    was in and its place in the plan (`None` where the plan has no block of that name now); that
    stage's staircase as its last step left it, its count toward the next step with it; the
    pool's value; what its stage's bars judged, in order, for a scheduler to take again
    (`_carried`); the suggestion of a move and the widening the record leaves standing there,
    each its `suggested` row, which only the bars judged again can confirm still stood; and the
    settings a person held at its last trial."""

    stage: str
    position: int | None
    climb: "_Climb | None"
    pool: object
    bars: list
    offered: dict | None
    widen: dict | None
    held: tuple
    #: The run's values as its last rows left them: what a scheduler judges the stage's bars
    #: with again where a criterion or a fall-back names a setting (`Scheduler.values`).
    values: dict = field(default_factory=dict)
    #: **Each stage the run left, by name, with its staircase's value then** (the PI, 2026-11-08,
    #: "Pick up where it left"): what a run that goes on from it resumes a returned-to stage at.
    left: dict = field(default_factory=dict)


def went_on(task: Task, last) -> _WentOn | None:
    """**Where a run left its plan, read from its record** (`resume.LastRun`; the pop-out search
    build's Task 6; the plan's Review Focus 4), between runs, never in a frame, by the engine's
    own rules played again over its rows in the order they happened -- its lines by their place in
    the run, each change and move before the trial it came ahead of:

    - **its stage**: its end row's last block, or the block of its last line, moved on by a
      person's move after it; each stage entered -- by a move, or by a line in another block, the
      plan's own advance -- starts afresh, as a block opened does, its staircase where the run
      left it on a return to a stage of a training progression, as the run resumes it;
    - **the stage's staircase** (`_Climb`), started as `Session._climbing` starts it, on the run's
      values as its start row has them, **set to the level each line it gave says** (a hand-back,
      or a run that itself went on from another, put it there) and stepped by the line's outcome;
      a line whose setting a person held steps nothing; a hand-back starts its count again;
    - **the pool's value**: its last line's, or a change applied after it;
    - **what the stage's bars judged** (`Scheduler.judged`): each line, a hold of a suggestion
      (`decline`) and a change of the pool (`afresh`, which answers every suggestion standing) --
      judged with the training setting "first answers" off, as every run starts with it (XC-379),
      so a run that had switched it on under drumming may come back with its bar's window a
      drummed answer or two apart;
    - **the suggestions standing**: the last `suggested` row of a move, and of a widening, in the
      stage, that no hold, move or pool change answered;
    - **what a person held at its last trial**, but the pool, which is not carried: a person's
      value is a live edit of its run.

    `None` for a run of no plan, or of one its task no longer declares."""
    plan = task.plans.get(last.start.get("plan")) if last.start.get("plan") else None
    if plan is None:
        return None
    blocks = [variation.expanded(block) for block in plan.blocks]
    names = [block.name for block in blocks]
    resolved = dict(last.start.get("resolved") or {})
    pool = task.pool
    # The run's own trials: an interlude's, index -1, are none of its (`_played`).
    lines = [line for line in last.lines if _played(line)]
    events = [((line["index"], 1, 0.0, n), "line", line) for n, line in enumerate(lines)]
    if lines:
        # **A change goes before the first line whose trial is the one it was made ahead of, or
        # later** (XC-684): its `trial_number` is the number of the next trial to start as it was
        # made, the session's last plus one. A session that numbers its own trials makes that the
        # next line's, as `trial_number - index` would; a kiosk lane's trials take their numbers from
        # the kiosk's one counter, so its next is any later number, other lanes' trials between,
        # and a change after its last line goes after it.
        after = lines[-1]["index"] + 1

        def placed(number: int) -> int:
            return next((line["index"] for line in lines if line["trial_number"] >= number), after)

        events += [((placed(row["trial_number"]), 0, float(row.get("at") or 0.0), n), "change",
                    row)
                   for n, row in enumerate(last.changes)
                   if isinstance(row.get("trial_number"), int)]
    # **A move is keyed by the run's index it came ahead of, unmapped** (the Task 16 review, M3):
    # where a line is missing from the run's middle, or the run ended before the trial a move and a
    # change were both made ahead of, the move sorts by that index while the change goes before the
    # next line or after the last, so the two may be taken in another order than they were made. A
    # rig run whose refused write ends it leaves no line missing, and a lane's moves come between
    # its own trials; mapping moves as changes are is the fix if a record ever shows one.
    events += [((row["trial_index"], 0, float(row.get("at") or 0.0), len(last.changes) + n), "move",
                row)
               for n, row in enumerate(last.controls)
               if row.get("kind") in ("next_block", "back_block") and row.get("to") is not None]
    events.sort(key=lambda event: event[0])
    state: dict = {"held": ()}

    whole = _whole_numbers(task)

    def first(staircase: Staircase) -> int:
        start = staircase.start
        if start is None:
            start = staircase.nearest(resolved.get(staircase.setting))
        return 0 if start is None else start

    progression = isinstance(plan.order, ByCriterion)

    def enter(name: str) -> None:
        # The stage left keeps its staircase's value for a return (`Session._climbing`).
        if state.get("climb") is not None and state.get("stage") is not None:
            left[state["stage"]] = state["climb"].value
        block = next((block for block in blocks if block.name == name), None)
        staircase = None if block is None else block.staircase
        climb = None
        if staircase is not None:
            start = first
            if progression and name in left:
                def start(stairs, value=left[name]):
                    nearest = stairs.nearest(value)
                    return first(stairs) if nearest is None else nearest
            climb = _Climb.started(staircase, {**live, **resolved, **current}, start,
                                   whole=staircase.setting in whole)
        state.update(stage=name, climb=climb, bars=[], offered={}, answered=set())
        # A suggestion made again in this stage as the run moved here (`_remake_widening`),
        # written beside the move, whichever row sorts first.
        for row in [row for row in pending if row.get("block") == name]:
            pending.remove(row)
            state["offered"][row["change"]] = row
            state["bars"].append(("suggested", row["change"], row.get("move"), True))

    def changed_pool() -> None:
        # A widening taken beside a move up keeps the move's window, the move made again on it
        # (`Session._repooled`, `_remake_move`).
        kept = state.pop("kept_up", None)
        state["bars"].append(("afresh", True) if kept is not None else ("afresh",))
        state["answered"] |= set(state["offered"]) - ({kept} if kept is not None else set())

    # The run's values as its rows set them, for its staircase's counts and steps (`_Climb`) and
    # what a scheduler judges the stage's bars with again (`_WentOn.values`).
    live: dict = {param.name: param.start for param in task.params if param.start is not None}
    current: dict = {}
    pending: list = []
    # The stages the run had left as it started (its start row's `left`, a run that went on from a
    # stopped one), so a chain of crashes keeps them (the re-review 2, I-2).
    left: dict = dict(last.start.get("left") or {})
    handed: dict = {}
    enter(last.start.get("start_block") or names[0])
    value = resolved.get(pool.setting) if pool is not None else None
    seen = None
    for _, what, row in events:
        if what == "move":
            enter(row["to"])
            continue
        climb = state["climb"]
        if what == "change":
            kind, name = row.get("kind", "set"), row.get("name")
            if kind == "suggested":
                if row.get("remakes") is not None and row.get("block") not in (None,
                                                                              state["stage"]):
                    pending.append(row)
                    continue
                state["offered"][row["change"]] = row
                state["bars"].append(("suggested", row["change"], row.get("move"),
                                      row.get("remakes") is not None))
                if row.get("remakes") is not None and row.get("move") == MOVE_UP:
                    state["kept_up"] = row["change"]
            elif kind == "declined":
                # A hold starts the held move's window afresh, so its bar no longer offers it. Only
                # a hold's `suggestion` is read: a pool change's names the widening it confirmed
                # (XC-491), which the pool's change itself answers here (`changed_pool`).
                held = state["offered"].get(row.get("suggestion"))
                if held is not None:
                    state["bars"].append(("decline", held.get("move")))
            elif (kind in ("hand_back", "revert") and row.get("now") is None
                  and "from" not in row and isinstance(name, str)):
                # Resumed at the next line's stage, as the run resumes it (`Session._climbing`).
                handed[name] = row.get("was")
            if (pool is not None and name == pool.setting and kind in ("set", "hand_back", "revert")
                    and row.get("now") is not None):
                value = row["now"]
            if kind in ("set", "hand_back", "revert") and isinstance(name, str):
                if row.get("now") is not None:
                    current[name] = row["now"]
                elif kind != "set":
                    current.pop(name, None)
            continue
        if row.get("shaping", "on") != "on":
            # **A frozen trial, or one of the full task** (each line's `shaping`; the console
            # settings design's §8): it stepped no staircase and fed no bar, and the full task is
            # no stage a run goes on in -- the stage it left reopens.
            continue
        if row["block"] != state["stage"]:
            enter(row["block"])
            climb = state["climb"]
        params = row.get("params") or {}
        if climb is not None:
            # The staircase as the line's own values made it: its counts and its step.
            climb.restep({**live, **resolved, **current, **params})
            if climb.staircase.setting in handed:
                climb.resume(handed[climb.staircase.setting])
        handed.clear()
        if pool is not None:
            now = params.get(pool.setting)
            if seen is not None and now != seen:
                changed_pool()
            seen = value = now
        giving = (climb is not None
                  and (row.get("drawn") or {}).get(climb.staircase.setting) == STAIRCASE)
        if giving:
            level = climb.staircase.nearest(params.get(climb.staircase.setting))
            if level is not None and level != climb.level:
                climb.level, climb.right, climb.wrong = level, 0, 0
        # As the run judged it (`_at_hardest`): a line whose setting a person held, by its value; a
        # special trial's, by its staircase's level, as any trial it gave.
        hardest = _at_hardest(climb, None if giving or climb is None else params)
        outcome = None if row["outcome"] == "hang" else Outcome(row["outcome"])
        shown = bool(row.get("shown"))
        # **Only a normal trial steps it** (the PI, 2026-11-16, "Only normal trials move it"): a
        # line whose `trial_kind` names a special kind stepped nothing; one written before special
        # trials (no `trial_kind`), or of a task declaring none (null), is normal.
        chosen = bool(chosen_places(task.params, params))
        if giving and row.get("trial_kind") in (None, NORMAL) and not chosen:
            climb.step(outcome, shown)
        # With the values the line ran at, so its boundary is judged as the run judged it
        # (`_carried`; the re-review 2, M-1: a person's margin, say, not carried to the next run).
        # **A line at a chosen target position fed no bar and stepped no staircase**
        # (`task.chosen_places`; TRN-15), so none is replayed, as the run did.
        if not chosen:
            state["bars"].append(("trial", outcome, shown, not row.get("drummed"),
                                  bool(row.get("eased")), hardest,
                                  {**live, **resolved, **current, **params}))
        # What a person held, but the pool, whose value the run carries (a widening is a `set`).
        state["held"] = tuple(name for name in row.get("live") or ()
                              if pool is None or name != pool.setting)
    ended = (last.end or {}).get("blocks_run") or []
    if ended and ended[-1] != state["stage"]:
        enter(ended[-1])
    # A hand-back after the last line resumes the staircase of the stage the run goes on in, as
    # the run would at its next trial (`Session._climbing`).
    climb = state["climb"]
    if climb is not None and climb.staircase.setting in handed:
        climb.resume(handed[climb.staircase.setting])
    if pool is not None and seen is not None and value != seen:
        changed_pool()
    standing = [row for change, row in state["offered"].items()
                if change not in state["answered"]]
    return _WentOn(
        stage=state["stage"],
        position=names.index(state["stage"]) if state["stage"] in names else None,
        climb=state["climb"], pool=value, bars=state["bars"],
        offered=next((row for row in reversed(standing) if row.get("move") != MOVE_WIDEN), None),
        widen=next((row for row in reversed(standing) if row.get("move") == MOVE_WIDEN), None),
        held=state["held"], values={**live, **resolved, **current}, left=dict(left),
    )


def _carried(task: Task, went: _WentOn, scheduler: Scheduler) -> tuple:
    """**The stage's bars taken again, and what of the record's suggestions still stands**
    (`went_on`; the pop-out search build's Task 6): `scheduler`, open at the stage, judges what
    the stage judged, in order, and a suggestion stands where its bar, read now, still offers its
    move -- a widening where the pool still lacks a pairing, too -- as a run's `_suggest` would
    have kept it -- **held at every boundary since it was made, its bar missed by no more than the
    margin** (`Scheduler.holds`; the PI, 2026-11-08, "Stay up until 3 below"), a widening made
    again beside a move up on its own bar. Returns the stage's and the widening's, each a
    `_Suggested` or `None`."""
    alive: dict = {}
    # Each replayed boundary is judged at the values its line ran at; the last, at the values the
    # run goes on with (`scheduler.values` as given).
    given = scheduler.values

    def judge() -> None:
        now = scheduler.suggestion
        for change, (move, carried) in list(alive.items()):
            if not carried and (not scheduler.holds(move) or (
                    move == MOVE_BACK and now is not None and now.move == MOVE_UP)):
                del alive[change]

    for event in went.bars:
        if event[0] == "trial":
            ran = event[6] if len(event) > 6 else None
            scheduler.values = given if ran is None else (lambda ran=ran: ran)
            scheduler.judged(*event[1:6])
            judge()
        elif event[0] == "suggested":
            alive[event[1]] = (event[2], event[3] and event[2] == MOVE_WIDEN)
        elif event[0] == "decline":
            scheduler.decline(event[1])
        else:
            scheduler.afresh(keep_up=len(event) > 1)
    # And at the values the run goes on with, as its first boundary would judge it.
    scheduler.values = given
    judge()
    offered = widen = None
    if went.offered is not None and went.offered.get("change") in alive:
        # Its row's `now` is the stage it suggests.
        offered = _Suggested(went.offered["change"], went.offered.get("move"),
                             scheduler.block.name, went.offered.get("now"))
    pool = task.pool
    # A widening made again beside a move up stands on the bar that met it, as the run kept it.
    remade = went.widen is not None and went.widen.get("remakes") is not None
    if (went.widen is not None and pool is not None and pool.unpooled(went.pool) is None
            and len(pool.pairings(went.pool)) < len(pool.choices)
            and (remade or went.widen.get("change") in alive)):
        bar = went.widen.get("bar") or {}
        widen = _Suggested(went.widen["change"], MOVE_WIDEN, scheduler.block.name, None,
                           carried=((bar.get("correct"), bar.get("of"),
                                     bool(went.widen.get("at_hardest"))) if remade else None))
    return offered, widen


def _went_from(last, subject: str) -> str:
    """**What a run goes on from, its sentence's head** (`Session.continues`, the run's `resumed`
    feed row): the run a resumed session's process stopped in (`last`, a `resume.LastRun`), or,
    with none, a kiosk lane's animal's last kiosk session (`Session.carried_on`)."""
    if last is None:
        return f"it goes on from where {subject}'s last kiosk session left it: "
    return f"it goes on from run {last.run + 1}, which stopped with its process: "


def _went_said(task: Task, went: _WentOn, *, counted: bool = True, standing=()) -> str:
    """Where a run left its plan, in words (`went_on`): its stage; its staircase's level and, with
    `counted`, its count toward a step; its pool; and each suggestion `standing`."""
    said = [f"in {went.stage}"]
    climb = went.climb
    if climb is not None:
        part = f"{climb.staircase.setting} at {climb.value:g}, by its staircase"
        if counted and climb.right:
            part += f", {climb.right} right toward a step harder"
        if counted and climb.wrong:
            part += f", {climb.wrong} wrong toward a step easier"
        said.append(part)
    pool = task.pool
    if pool is not None:
        if pool.unpooled(went.pool) is None:
            places = [at for at in range(len(pool.choices)) if int(went.pool) >> at & 1]
            said.append(f"{pool.setting} {went.pool:g} ("
                        + ", ".join(pool.named(at) for at in places) + ")")
        else:
            said.append(f"{pool.setting} {_link._quoted(went.pool)}")
    for offered in standing:
        said.append(f"the rig's suggestion {offered.change}, {Session._offer_said(offered)}, "
                    f"standing")
    if counted and went.held:
        said.append(f"{', '.join(went.held)} held by a person at its last trial, not carried: hold "
                    f"it again to keep it")
    return "; ".join(said)


def config_changed(params, settings: dict, values: dict) -> list[dict]:
    """**Each setting whose value differs from its config's** (the paradigms design §5.9), for a
    run's start and end rows: over the task's settings (`params`, `Task.params`), each whose value
    in `values` -- the run's, as the row's `resolved` writes them, at its start or its end --
    differs from the config's own (`settings`), else from the task's start, as `{"name", "config",
    "run"}`, sorted by name; a value either side does not hold is `None`. **Compared in the
    record's form** (`canonical(..., every_field=True)`), so a config's `1` and a run's `1.0` are
    one value, as two polar places or appearances written alike are. A condition's or a block's
    own per-trial values are no setting's change and are not here; every move in between is the
    change log's (`record.change`). **Nor is a person's reward setting or size**, no setting of the
    task's: an empty list says the task's settings ran as the config has them, never that it paid as
    declared, which the row's `rewards` says. At a run's start or end, never in a trial."""
    changed = []
    for param in sorted(params, key=lambda param: param.name):
        config = settings[param.name] if param.name in settings else param.start
        run = values.get(param.name)
        if canonical(config, every_field=True) != canonical(run, every_field=True):
            changed.append({"name": param.name, "config": config, "run": run})
    return changed


def ended_said(task: Task, last) -> str | None:
    """**A previous session's end, in words, for a run's start** (the pop-out search build's Task
    6; its design §3.5, "with yesterday's end shown"): the stage its last run of the plan was in,
    its staircase's level as its last step left it and its pool -- shown, never carried (§3.6:
    "nothing carries the stage across sessions on its own"). `None` where its plan is gone."""
    went = went_on(task, last)
    if went is None:
        return None
    return (f"session {last.session_id}'s last run of plan {last.start.get('plan')} ended "
            + _went_said(task, went, counted=False))


def start_rows(task: Task, plan: str | None, values: dict) -> tuple:
    """**What a run's start offers to pick** (the pop-out search build's Task 6; its design §3.5:
    "the stage, the staircase's starting level and the pairings to pick"): each block of `plan`
    as a `link.StageRow` -- its staircase's setting and levels, and the level it would start at
    with `values` over the task's starting values, as `Session._climbing` starts it -- and the
    task's pool as a `link.PoolRow`, or `None`."""
    run = {**{param.name: param.start for param in task.params if param.start is not None},
           **values}
    whole = _whole_numbers(task)
    stages = []
    if plan is not None and plan in task.plans:
        for block in task.plans[plan].blocks:
            staircase = block.staircase
            if staircase is None:
                stages.append(_link.StageRow(block.name))
                continue
            try:
                staircase = staircase.at(run, whole=staircase.setting in whole)
            except ValueError:
                stages.append(_link.StageRow(block.name))
                continue
            start = staircase.start
            if start is None:
                start = staircase.nearest(run.get(staircase.setting))
            stages.append(_link.StageRow(
                block.name, staircase.setting, tuple(staircase.levels),
                0 if start is None else start, staircase.start is not None))
    pool = task.pool
    return tuple(stages), (None if pool is None else _link.PoolRow(
        pool.setting, tuple(pool.named(at) for at in range(len(pool.choices))),
        run.get(pool.setting)))


class Turn(Enum):
    """**What a session's trial loop is told as it is resumed** (`Session.trials`; the kiosk plan's
    Call 2), at the top of each pass: `RUN`, run this pass -- drain, apply what is staged, ask
    whether the run ends, and run the next trial. `Session.run` sends it at every pass; a kiosk sends
    it to the one lane whose animal is at the screen, the others left parked where they yielded.
    `END`, end the run at this boundary, its open block and the run closed on the card as a run that
    ends by design closes them (`BLOCK_END`, `RUN_END`), with the reason its closer set first: a
    kiosk's End and its process stopping (`Session.close_run`), so no lane's run is left open on the
    shared wire (the kiosk wire answers' Q1a, 2026-12-13)."""

    RUN = "run"
    END = "end"


def _finite_or_none(value: object) -> "float | None":
    """A score as the console reads it: a finite number, or `None`."""
    return (float(value) if isinstance(value, (int, float)) and not isinstance(value, bool)
            and math.isfinite(value) else None)


def _reach(task: Task, values: dict) -> "float | None":
    """**How far from straight ahead `task`'s windows reach**, in degrees, at its starting values
    over `values`: the farthest window's center and its radius, of those these values can place.
    Between runs."""
    given = {**{param.name: param.start for param in task.params if param.start is not None},
             **values}
    reach = None
    for trial in task.structures.values():
        for window in trial.windows:
            try:
                x, y = position_of(window.at, given)
                radius = given[window.radius.name] if isinstance(window.radius, P) else window.radius
                far = separation_deg(0.0, 0.0, x, y) + float(radius)
            except Exception:  # noqa: BLE001 -- a window these values cannot place is not judged
                continue
            if math.isfinite(far):
                reach = far if reach is None else max(reach, far)
    return reach


def _reads_gaze(task: Task) -> bool:
    """Whether a trial of `task` can ask about gaze: a guard of any of its structures, or what one
    is timed from, is a gaze guard. Between runs."""
    return any(isinstance(guard, _GAZE)
               for trial in task.structures.values() for state in trial.states
               for edge in state.go for guard in (edge.guard, getattr(edge.guard, "since", None)))


def _center_offset(mapping, which: str, raws: list) -> "tuple[float, float] | None":
    """**Where the center dot was less where `mapping` put eye `which`'s gaze on it**, from the
    median of its readings there, or `None` with none or no map for the eye."""
    if not raws:
        return None
    raw = (statistics.median(x for x, _ in raws), statistics.median(y for _, y in raws))
    gaze = mapping.degrees(which, raw)
    if gaze is None or not all(math.isfinite(value) for value in gaze):
        return None
    return (-gaze[0], -gaze[1])


def _installed_why(chooser: calblock.Chooser) -> str:
    """Why the block's map is put in force now (`eye_maps.jsonl`'s `why`)."""
    if chooser.ended:
        return f"the calibration block's end ({chooser.ended})"
    if chooser.passes == 0:
        return "a rough map from the first dots, each taken by key"
    return f"the end of the calibration block's pass {chooser.passes}"


def _by_key_said(dot, judged) -> str:
    """**A hold the key took, and how each eye's samples were judged** (the design's §3: "the
    screen says which eye was refused and why"); it is paid either way."""
    eyes = "; ".join(
        f"{which} eye {'good' if one.good else 'refused: ' + one.why}"
        for which, one in zip(calblock.EYES, judged))
    return f"the key took the hold on the dot at ({dot[0]:g}°, {dot[1]:g}°), paid: {eyes}"


def _scored(fit) -> str:
    """One map's score, for the changes feed: what it is called, and its miss where it has one."""
    miss = _finite_or_none(fit.miss_deg)
    return fit.quality if miss is None else f"{fit.quality}, off by {miss:.2f}°"


def _eye_said(command: _link.EyeCommand) -> str:
    """A person's say in the calibration block, for the changes feed."""
    if command.act in ("skip", "repeat"):
        return f"calibration dot ({command.dot[0]:g}°, {command.dot[1]:g}°): {command.act}"
    if command.act == "kind":
        return (f"the {command.eye} eye's map: "
                f"{command.kind or 'the better kind'}")
    if command.act == "choose":
        return f"a poor calibration result: {command.choice}"
    return "the calibration block: end now and use this map"


@dataclass
class _Block:
    """**A calibration block under way** (`Session._calibrate`): its chooser of dots, the ring its
    trials' samples are kept in, when it began on the session's trial clock, what it paid and how
    many holds the key took; the dot up, and whether a poor result waits for a person's choice and
    the choice given. Between trials only."""

    chooser: calblock.Chooser
    ring: calblock.HoldSamples
    began: float
    rewards: int = 0
    ml: float = 0.0
    by_key: int = 0
    ask: "calblock.Ask | None" = None
    awaiting: str = ""
    choice: "tuple[str, Actor] | None" = None
    shifted: bool = False
    #: The map in force before the block first put one of its own in force, put back if the run
    #: stops while a poor result awaits a choice, or with no eye the tasks could use
    #: (`Session._stopped_on`, `EyeMaps.put_back`; the design's §7).
    standing: "_eyemaps.Standing | None" = None
    #: The kinds of map a person had chosen as the block's map was last put in force, and who chose
    #: last, so one chosen after the last dot is put in force too (`Session._calibrate`).
    kinds: tuple = (None, None)
    kind_by: "Actor | None" = None
    #: **A rerun stepped aside into in the middle of a task** (`Session._step_aside`; the design's
    #: §9), not a run of the block: and its old map and new side by side as its last pass judged
    #: them (`_Rerun`), `None` before its first pass ends.
    aside: bool = False
    compared: "_Rerun | None" = None
    #: **Each eye's first score in this block** (`EyeFrame.start_*`; the design's §10, "at the
    #: start and now"), kept as its first fit is judged; and, while a poor result waits, its four
    #: choices with the eyes each would have the tasks use (`EyeFrame.choices`), made once as the
    #: wait begins (`_choices`), `None` before.
    start: list = field(default_factory=lambda: [None, None])
    choices: "tuple | None" = None


@dataclass(frozen=True)
class _Rerun:
    """**A rerun's old map and its new, side by side** (the design's §9): each eye's fit of the new
    map from the rerun's holds (`calblock.Chooser.fits`), and the old map in force with its shift,
    scored on the same holds (`eyemaps.scored`); the holds, and the last trial they came from.
    Nothing switches until a person chooses (`use_new`, `keep_old`)."""

    old: tuple
    new: tuple
    holds: tuple
    trial: "int | None"

    def scores(self) -> dict:
        """The two side by side for a `choice` row: each eye's quality and miss, old and new."""
        return {side: {which: {"quality": fit.quality, "miss_deg": _finite_or_none(fit.miss_deg)}
                       for which, fit in zip(calblock.EYES, fits)}
                for side, fits in (("old", self.old), ("new", self.new))}


@dataclass(frozen=True, slots=True)
class Played:
    """**One trial as `Session._play` played it**: how it ended, the world it ran in, the mL the
    session had commanded before it (`commanded_before`), the rig's own list of what it pays
    (`paid`: each reward's size entry and when it was earned, emptied as the trial started and the
    boundary's token exchange added to it after; `None` for a rig that keeps none), and how long its
    start waited for the pour before it (`pour_wait_s`). Its line's fluid and rewards are read from
    these as the line is written (`Session._paid_line`)."""

    result: Result
    world: object
    commanded_before: float
    paid: "list | None"
    pour_wait_s: float


@dataclass(frozen=True, slots=True)
class _Banked:
    """**A token task's trial, for `Session._play`** (the token design's §5 to §8): the run's bank,
    the task whose tokens it holds, the trial's values its numbers in force are read from, and the
    condition whose gains and losses it takes as it ends."""

    bank: "_tokens.Bank"
    task: Task
    values: dict
    condition: str


@dataclass(frozen=True)
class _Dot:
    """**One calibration dot as `Session._hold_dot` played and judged it**, for the loop that
    asked for it to count and record: the trial's values, the map version it started under, how it
    was played, its position and number in the session, each eye's judgment of its hold, and whether
    it was completed or taken by the key."""

    values: dict
    version: "int | None"
    played: Played
    position: Position
    number: int
    judged: tuple
    completed: bool
    by_hand: bool


@dataclass
class Session:
    """One subject's run: blocks, ceilings, a record, and the trial loop.

    `card` and `pump` default to the refusing implementations. That is not caution
    for its own sake -- a session whose card silently accepted every strobe would
    write a record that cannot be aligned to any recording, and a session whose pump
    silently accepted every delivery would work an animal for nothing. Both failures
    are invisible in every artifact the session produces.
    """

    #: **Whether a running rig judges a draft between trials** (`_judge`; the setting drawings
    #: plan's Call 2, the PI, 2026-11-24, "Between trials too"): decided by
    #: `tools/measure_draft_check.py` against `JUDGE_BUDGET_S` (the plan's Task 2). **`False`**,
    #: by the verdict `over` in `docs/measurements/dev-machine/2026-11-24-draft-check.md`, and
    #: again, the judge made about eight times faster (XC-595), in
    #: `docs/measurements/dev-machine/2026-11-25-draft-check.md`.
    JUDGE_WHILE_RUNNING: ClassVar[bool] = False
    #: **Whether a paused rig judges a draft in its pass** (`_publish`; the PI, 2026-11-25, in the
    #: UI: "Make it fast or turn it off"): the same budget binds the paused pass, since boundary
    #: work lengthens a pause's response to Stop, Resume and a manual reward just as it lengthens
    #: the gap between trials. Decided by the same rule from `tools/measure_draft_check.py`:
    #: **`False`**, by the verdict `over` in `docs/measurements/dev-machine/2026-11-25-draft-check.md`
    #: (every judge about 0.04 s, its 99th percentile past `JUDGE_BUDGET_S` in both setups).
    #: **With both this and `JUDGE_WHILE_RUNNING` false the rig judges no draft at all**: every
    #: ask is answered `estimate-only` and `_judge` is never called.
    JUDGE_WHILE_PAUSED: ClassVar[bool] = False

    spec: SessionSpec
    card: object = field(default_factory=NoCard)
    pump: object = field(default_factory=NoPump)
    #: Session time in seconds, **for timing trials and nothing else**. Defaults to a
    #: clock derived from frames, which is what makes a simulated session's trials
    #: deterministic; on a rig, frames *are* the clock. It is also where a recorded
    #: refusal is placed within the session (`record.SessionRecord.refusal`).
    #:
    #: **It is passed to `welfare` nowhere** (P4d-2a spec §10, 2026-09-26). It was
    #: every welfare duration's base until then, and a simulator counts frames
    #: without waiting for them, so it outran the wall the marks were taken on and
    #: the two disagreed -- the restraint cross-check refused a simulated rig
    #: session's first post-loop frame, and its return typed "now".
    clock: object = None
    #: The **wall** clock, in POSIX seconds, and a different base from `clock`. By
    #: default, the session's own `welfare.SessionClock`: `time.time()` as it read when
    #: the session was created, carried forward on a steady clock that counts the time
    #: the host is asleep -- see `wall_now`. **Every welfare duration is read from it**
    #: (P4d-2a spec
    #: §10): the marks an operator gives as clock times (PI, 2026-09-20), the
    #: head-fixation marks beside them, and the readings `out_of_cage_seconds`,
    #: `chair_seconds`, `must_stop` and `approaching_limit` are asked at. Injectable so
    #: that no test reads a real clock -- and so a simulated session that must stop at
    #: its out-of-cage ceiling deterministically is given a wall that advances with
    #: its frames, as `tests/test_taskd.py` does, rather than one that waits on this
    #: host.
    wall_clock: object = None
    #: **The pour wait's clock and its idle** (`_await_pour`; the reward structure's §12): seconds
    #: on a steady clock, the pump's own (`welfare.Simulated`'s `clock`, `bridge.Port`'s), and how
    #: the wait passes time between asks. Injectable, so no test waits on this host.
    pour_clock: Callable[[], float] = time.monotonic
    pour_idle: Callable[[float], None] = time.sleep
    #: Optional. `(trial, values, index) -> World`, called once per trial. Default:
    #: the behaviour agent. **This is the seam hardware plugs into** (S6 §6) -- until
    #: it existed, a session could only ever run against a simulated animal, and the
    #: claim that the loop cannot tell a world from a rig had no way to be exercised
    #: at the session level.
    world: object = None
    #: Optional. `(condition, values, result) -> None`, after each trial's outcome is
    #: recorded. What a calibration block collects its fixations through.
    observe: object = None
    #: Where consoles attach. Drained and published **once per trial boundary, never
    #: per frame** -- a socket call inside `run_trial` would put the network in the
    #: frame budget, which S9 §1 forbids in the sentence that makes the process split
    #: a hard rule. `Absent()` is a real configuration, not a stub: the cage-side kiosk
    #: runs unattended.
    link: object = field(default_factory=_link.Absent)
    #: **Where each trial's record line is published for the live-analysis PC**
    #: (`trialstream`; wl-xlivefeed's plan, Task 2): offered once a trial, right after
    #: `record.trial` writes and flushes it, never in a frame, and an offer never blocks or
    #: raises. `Off()`, the default, publishes nothing. Beside the link, never inside it: the
    #: link, its sockets and `link.SCHEMA` are untouched. **A kiosk lane's is always `Off()`**
    #: (`service.Service._lane_session`): the stream's envelope names no animal.
    trial_stream: object = field(default_factory=trialstream.Off)
    #: Whether this is a `wlx taskd` session, which holds several runs (P4d-2b spec
    #: §6.1; the b3a-1 plan, decision 1): it waits `between_runs` before its first and
    #: after each, keeps its head fixed until `end_runs`, and drops a staged change a
    #: run never applied. `False` -- `wlx run`'s, and every direct caller's -- ends as it
    #: always has: head released at its run's end, then `await_return`.
    service: bool = False
    #: Optional. `(run) -> (trial, values, index) -> World`, called once a run when `world` is
    #: not given: **a run's worlds made from the run itself** -- a demo's mouse, whose noise is
    #: drawn from the run's seed (demo mode §3.3, §14 item 16), since `world` is never told the
    #: run and a `wlx taskd` session's own seed is 0 in every session. `None`: the behavior
    #: agent, as with neither given. A world that has `ended()` is told so at each trial's
    #: boundary (`run`), where a demo's blanks the screen its page shows (§3.9). **Worlds that have
    #: `waiting(index)`** (`pointer.Worlds`) are asked it before each trial, which waits at the
    #: boundary while it is true (`run`; demo mode's Task 10, the whole-build review's I3).
    run_world: object = None
    #: **The display each trial's frames are paced on** (`display.Client`; build E's Task 6): each
    #: trial's world is wrapped in `display.Paced` on it, which publishes a screen's layout when it
    #: changes, writes each frame and waits for the display's tick. `None`: `display.NoOp` at the
    #: session's frame period, which shows every frame on time and resolves nothing, so a session on
    #: the simulators runs as it always has. **Read between trials, never in a frame**: its reports
    #: (`reports`), whether it is alive, and its mode at each run's start (`display_state`).
    display: object = None
    #: **What a display that draws draws the session's screens for** (`display.Setup`: the
    #: viewports, the calibration, the patches, the panel's pixels), given to `display.begin` as each
    #: run starts; `None` for a display that draws nothing (`NoOp`), and a run on one that draws is
    #: refused without it.
    display_setup: object = None
    #: **The host's own clock** (lab-time spec §3.3, §3.5), POSIX seconds: what each clock row's
    #: `host` reads, between two readings of `wall_now`, so wl-preproc can place the host clock
    #: on the anchored one. `time.time` unless a test injects one; read by nothing else.
    host_time: Callable[[], float] = time.time
    #: **A lane's: the kiosk's word log** (`codelog.Timed`, over the kiosk's card; the kiosk plan's
    #: Call 1), which the lane strobes through as every lane does, in place of wrapping `card` in
    #: one of its own; the kiosk writes it to `<sid>/kiosk/words.jsonl`. Given to a lane only.
    words: object = None
    #: **A lane's: the kiosk's anchored wall clock** (`welfare.SessionClock`), which `wall_now`
    #: reads in place of one of the session's own, so every lane's welfare instants and every word's
    #: are on one clock. Given to a lane only.
    anchored: object = None
    #: **A lane's: the kiosk's trial counter** (the design's §5.7: trial numbers unique across the
    #: kiosk session, from one counter), asked once as each trial starts for its `trial_number`,
    #: which its `TRIAL_NUMBER` escape, its start row and its line carry. Given to a lane only.
    next_index: Callable[[], int] | None = None
    #: **Called in each frame of each trial, after the mark check** (the trial's one per-frame hook,
    #: `run_trial`'s `each_frame`), with the frame's number; `None` for nothing. A kiosk's, which
    #: raises a prebuilt `run.Interrupted` to end the trial on that frame (the kiosk plan's Call
    #: 3). Read as each run starts. **Hot path**: it must not block, log or allocate.
    each_frame_also: Callable[[int], None] | None = None
    #: **Findings the layout checks add at a set of values** (`_layouts`), `(task, values) ->
    #: list` of `Finding`s, or `None` for none: a kiosk lane's, the dot a finger rests on judged
    #: against the kiosk's finger width (`preflight.finger_judged`; the Task 13b review's M2), so a
    #: change to a setting mid-run -- the dot's size, its place -- that leaves the dot no wider than
    #: a finger is warned as any layout warning is (`_laid_out`), never refused. Between trials
    #: only. **It must not raise**: what raises in `_layouts` refuses the change, so a hook that
    #: can only warn turns its own fault into a warning (the Task 13b re-review's R1).
    layout_also: "Callable[[Task, dict], list] | None" = None
    #: **A lane's: who its next trial is bound to** (the kiosk plan's Task 10; the PI's welfare
    #: approval of 2026-12-06, item 10): `{"identity_source": ..., "asserted_by": ...}`, set by the
    #: kiosk before each pass (`kiosk.Kiosk.turn`) and written on that trial's line (`trials.jsonl`),
    #: with `trial_in_animal`, the animal's own count the trial takes unless it ends
    #: `animal_changed` (the kiosk plan's Task 14), and `lab_day`, the lab day it starts on (Task
    #: 15). `None` for a session that is no lane, whose lines carry none of the keys.
    trial_identity: dict | None = None
    #: **A lane's: the gap its next trial owes** (`record.Gap`; the kiosk plan's Task 14, the design
    #: §5.7), set by the kiosk before a pass (`kiosk.Kiosk.turn`) and written into `trials.jsonl` as
    #: that pass's trial starts, then cleared; `None` for none.
    trial_gap: object = None
    #: **A kiosk lane's run and block numbers on the card** (XC-685; the kiosk plan's Task 14):
    #: `(level, own) -> number`, `level` `"run"` or `"block"` and `own` the lane's own number, set by
    #: the kiosk as it builds the lane (`kiosk.Kiosk._lane`), which numbers every lane's from one
    #: counter each and maps the two in its session log; `None` for a session that is no lane, whose
    #: escapes carry its own numbers. Its record keeps its own either way.
    wire_number: object = None
    #: **A kiosk lane's: told of each end word just after it goes out on the card** (the kiosk wire
    #: answers' Q1b, 2026-12-13): `(level, own, word)`, `level` `"run"` or `"block"`, `own` the lane's
    #: own number of the run or block it ends, `word` `RUN_END_MARKER` or `BLOCK_END`; set by the kiosk
    #: as it builds the lane (`kiosk.Kiosk._wire_ended`), which writes an `ended` row naming the
    #: word's place in its word log, since an end word carries no number and two lanes' ends
    #: interleave on the shared wire. `None` for a session that is no lane. Never in a trial's frames:
    #: every end word goes out at a boundary.
    wire_ended: object = None
    #: **A kiosk lane's: the keeper of its record's files** (`record.SessionRecord.keeper`,
    #: `kiosk._LaneFiles`; the kiosk plan's Task 15b, the PI, 2026-12-09: "Keep going, rebuild
    #: later"), set by the kiosk as it builds the lane, before the lane opens or resumes: every row
    #: of its record and of its welfare notes is handed to it, which writes it or, the file refusing
    #: it, carries it on the kiosk's session log, so a refused write never reaches the trial loop and
    #: the lane goes on. `None` for a session that is no lane: a refused write raises, and a rig's
    #: trial loop aborts its run on it, as it always has.
    keeper: object = None
    #: **What the session's gaze source says of itself** (`eye.SourceFacts`; the eye-calibration
    #: block's Task 8), which makes it a session with gaze: its eye maps (`eyemaps`), its files
    #: (`eye_maps.jsonl`, `eyes_used.jsonl`, `eye_calibration.yaml`) and each trial's
    #: `mapping_version`. `None` reads the worlds' own (`simulate.agent`'s `facts`), and with none
    #: the session has no gaze to map: a demo's mouse, a hazard animal, an eye without optics.
    eye_facts: "SourceFacts | None" = None
    #: **A kiosk lane's: the calibrated volume of one dose**, `() -> float | None`, set by the
    #: kiosk as it builds the lane (`kiosk.Kiosk._ml_per_dose`), so each trial's size table is in
    #: whole doses (`ml_per_dose`; the reward structure's Call 3). `None` for a session that is no
    #: lane: a chair rig's tables are in mL until the Rust engine.
    dose_volume: object = None
    welfare: Welfare = field(init=False)
    rig: Rig = field(init=False)
    #: **The trial's size table** (`sizes.Table`; the reward structure's items 3-6), built at each
    #: trial's boundary after what was staged applies and before the trial starts, and given to
    #: the rig (`Rig.table`); a kiosk's charge reads its lane's here. `None` before a run's first.
    table: object = field(init=False, default=None, repr=False)
    #: **The rule's pick for that trial** (`rewardrules.Pick`), the entry under the task's default
    #: size; `None` before a run's first.
    pick: object = field(init=False, default=None, repr=False)
    #: **The run's token bank** (`tokens.Bank`; the token design's §5; the reward structure plan's
    #: Task 15): one per run of a task declaring tokens, at zero as it starts, ended with it, and
    #: given to the rig (`Rig.bank`), whose `Token`s change it on their frames. `None` before a run
    #: of such a task; the last run's between runs: ended, or **held** for a person's pay-out
    #: (`tokens.Bank.hold`, `_pay_out`; the PI, 2026-12-20) until the next run starts or the session
    #: ends (`_lose_held`).
    bank: object = field(init=False, default=None, repr=False)
    #: **Hand tokens a person gave between runs, waiting for the next run** (the token design's §9;
    #: the plan's Task 17; `_hand_tokens`): each `(by, count)`, in the order given, applied as the
    #: next run of a task declaring tokens starts (`_tokens_from_waiting`), else dropped, said.
    _tokens_waiting: list = field(init=False, default_factory=list, repr=False)
    #: **The run's completed trials an every-N exchange counts** (`_exchange_after`; the plan's
    #: Task 16), carried on by a run that goes on (`resume.bank_carried`).
    _tokens_completed: int = field(init=False, default=0, repr=False)
    #: **A kiosk lane's boundary exchange that waits** (the final review's I-7 and M-10): its reason
    #: (`exchange.due`'s), where a boundary that was due could not pour it -- its trial ended
    #: `animal_changed` or `left`, or the pump's queue had no room for it -- so nothing was spent;
    #: paid at the lane's next boundary that can pour it, the tokens its animal's until then, and lost
    #: with the rest at the run's end (`lost_at_end`) if none comes. `None`: none waits.
    _exchange_owed: "str | None" = field(init=False, default=None, repr=False)
    #: **The row of tokens' stimuli, kept while its look and most stand** (`_token_show`; the plan's
    #: Task 18): `((look, most), rows)`, or `None` before the first.
    _token_rows: object = field(init=False, default=None, repr=False)
    #: **Whether the Rust trial engine runs this session's trials** (the reward structure's §10;
    #: the controller's ruling F5): false on every session of the Python loop, where a reward's
    #: pulses or a delay above 0 set by a person are refused naming the engine's pacer
    #: (`sizes.check_setting`), as the load refuses them (`check.check_task`). Stage E's engine
    #: session sets it; a test sets it to reach the 10-second warning.
    engine: bool = field(init=False, default=False)
    #: **The reward settings a person set for the run's task** (`declarations.is_reward_setting`;
    #: the reward structure's item 7), by name, each at the value last applied (`_apply_staged`):
    #: over the declaration's own, what each trial's size table and its rule's pick read
    #: (`reward_settings`). **Its task's, across the session's runs of it** (the PI's ruling R-D,
    #: 2026-12-21, revising REW-11's "the session's"): `_rewarded_by`'s entry for the task's content
    #: hash, so a later run of the same task starts from them and a different task from its own;
    #: never a run's starting value (`trials` refuses one there); restored by a resume (`resume`).
    _rewarded: dict = field(init=False, default_factory=dict, repr=False)
    #: **Each task's reward settings, by its content hash** (`content_hash`, as `versions.task` names
    #: it on a run's start row; the PI's ruling R-D): `_rewarded` is the run's task's entry.
    _rewarded_by: dict = field(init=False, default_factory=dict, repr=False)
    #: **The first trial a person's change to a task's own amount applied to** (`reward:<size>:ml`;
    #: the design's §9), by its number as its line numbers it, or `None` while none has: from it
    #: on the session no longer runs the task's exact amounts. **Never cleared in the session**,
    #: the amount set back included (§9's call); restored by a resume.
    task_amounts_changed_from: int | None = field(init=False, default=None)
    #: **The sizes the session's runs have used, and the last run's** (the reward structure's §11,
    #: item 8; `sizes_used`), each name to the reward declaration of the latest run that used it,
    #: in the order that run declared them: every size its first table holds (`sizes.Table.sizes`),
    #: kept as the run starts. What a hand reward may name.
    _sizes_runs: dict = field(init=False, default_factory=dict, repr=False)
    _sizes_last: dict = field(init=False, default_factory=dict, repr=False)
    #: The run's streak and schedule counts (`rewardrules.Tally`), counted as each trial ends,
    #: and the run time of the last paid trial a timed schedule picked (`Moment`).
    _paid_count: object = field(init=False, default=None, repr=False)
    _last_timed_pick_s: float | None = field(init=False, default=None, repr=False)
    #: **Whose chances the rules draw, and where their clock starts** (`rewardrules.Carried`; the
    #: plan's Task 13): the run's own seed and number with its clock at 0, or, for a run that goes
    #: on from one its process stopped in, that run's seed and number (the first of the chain's)
    #: and the run clock its last line left; the clock a timed schedule reads is this plus the
    #: seconds of trials this run has run (`_rules_clock`).
    _rules_seed: int = field(init=False, default=0, repr=False)
    _rules_run: int = field(init=False, default=0, repr=False)
    _rules_from_s: float = field(init=False, default=0.0, repr=False)
    #: **The pour wait's own** (`_await_pour`): `welfare.deliveries` as the pump was last found to
    #: have finished, so a boundary after nothing was commanded asks the pump nothing; and how long
    #: the next trial's start has waited for the pour so far, its line's `pour_wait_s`.
    _poured_deliveries: int = field(init=False, default=0, repr=False)
    _pour_waited: float = field(init=False, default=0.0, repr=False)
    #: **The pause the pump made** (`_pump_unfinished`): its `paused_at`, so a hand reward knows the
    #: session is paused because the pump has not finished pouring (`_pump_pouring`; the PI's ruling
    #: R-A, 2026-12-21); `None` before any. A later pause has another `paused_at`.
    _pump_paused_at: float | None = field(init=False, default=None, repr=False)
    allocation: Allocation = field(init=False)
    #: Why the session ended. Empty until it has.
    stopped_because: str = field(init=False, default="")
    #: Console commands refused rather than applied: `(name, by, why)`, `by` an
    #: `Actor`, or `None` when nobody readable sent it (b2b spec §6). See
    #: `_command` -- a person mistyping a parameter name is not a fault of the rig,
    #: and the session records the refusal and runs on rather than ending over it.
    #: **Capped at `link.REFUSAL_HISTORY`, newest kept**, for the same reason
    #: `ZmqLink.refused` is: the peer driving its growth is not the operator.
    refusals: list = field(init=False, default_factory=list)
    #: **What each refusal answers** (telemetry schema 23; the console interface design's goal 4):
    #: `(cid, value)` for each of `refusals`, in its order and capped with it (`_refuse`) -- the
    #: command id the page made for the press refused and the value a `set` asked for, each `None`
    #: where there is none (`_answering_for`). Kept beside `refusals`, never in it, so every reader
    #: of `(name, by, why)` reads it as it was.
    answers: list = field(init=False, default_factory=list)
    #: How many refusals fell off the far end of `refusals`. Rolled into
    #: `link.Telemetry.refusals_dropped`, so a cap can never read as a quiet session.
    refusals_dropped: int = field(init=False, default=0)
    #: **The box command being judged** (`_answering_for`, `_answered`; schema 23): `(cid, value)`,
    #: which a refusal made while it is judged answers (`_refuse`), else `None`.
    _answering: tuple | None = field(init=False, default=None, repr=False)
    #: **The warnings judging it gave** (`_laid_out`, `_beyond_range`), each `code: detail`, which
    #: what it stages carries (`Staged.warnings`); `None` outside a box command's judging.
    _warned_now: list | None = field(init=False, default=None, repr=False)
    blocks_run: list = field(init=False, default_factory=list)
    #: Which of the session's runs is in progress, or was last: 0 for the first. `None`
    #: before any has started (P4d-2b spec §6.3), never 0.
    run_index: int | None = field(init=False, default=None)
    #: The pre-flight of the run about to start, as a `link.Preflight`, or `None` (P4d-2b
    #: spec §6.3). Set by `wlx taskd`, which takes it; cleared when a run starts.
    preflight: object = field(init=False, default=None)
    #: A far mark a console owes an answer on, as a `link.Question`, or `None` -- for a
    #: service session, the return's *confirm or re-type* (P4d-2b spec §6.2). Set by
    #: `wlx taskd`; cleared when a run starts.
    question: object = field(init=False, default=None)
    #: The task files `wlx taskd` offers this session's runs, for a console's form.
    offered_tasks: tuple = field(init=False, default=())
    #: **Their declared names and titles** (the paradigms build's Task 7, its plan's Ruling 3):
    #: `(file, name, title)` for each, read by `wlx taskd` once per housekeeping pass.
    offered_titles: tuple = field(init=False, default=())
    _elapsed: float = field(init=False, default=0.0, repr=False)
    #: **The trial clock as the run and its open block began** (engine build C2b): their time limits
    #: are read against `_elapsed`, the time trials ran -- frames at the frame period and each
    #: ITI -- which a pause does not move (the PI, 2026-10-19, "Pauses don't count").
    _run_from: float = field(init=False, default=0.0, repr=False)
    _block_from: float = field(init=False, default=0.0, repr=False)
    #: The plan the run in progress plays, or the last one's (`_plan`).
    _played: Plan | None = field(init=False, default=None, repr=False)
    #: Values accepted and not yet applied: `(name, was, now, by, bounded)`, `by` an
    #: `Actor` -- see `staged`. A hand-back and a live range wait beside them (`_pending`).
    _staged: list = field(init=False, default_factory=list, repr=False)
    #: **Hand-backs and live ranges offered and not yet applied** (`Pending`; engine build C3),
    #: applied with `_staged` at the next boundary in the order offered (`_offered`), and dropped,
    #: each said, as a service session's run ends (`_after_service_run`).
    _pending: list = field(init=False, default_factory=list, repr=False)
    #: **Which revert each value staged belongs to** (engine build C3's spec §8; `_revert`): the
    #: place in `_staged` of each value a revert staged through `set`, to its act; a value staged
    #: on its own is an act of its own and is not here. A revert's hand-backs and ranges carry
    #: theirs (`Pending.act`). Cleared with `_staged`, as they apply (`_apply_staged`) or as a
    #: service session's run ends (`_after_service_run`).
    _acts: dict[int, int] = field(init=False, default_factory=dict, repr=False)
    #: **What each value staged answers** (telemetry schema 23; `_answered`): the place in
    #: `_staged` of each value a box command staged, to `(cid, warnings)`, the command id its page
    #: made and the warnings judging it gave. A hand-back, a range and a draw carry theirs
    #: (`Pending.cid`, `Pending.warnings`). Cleared with `_acts`.
    _answers: dict[int, tuple] = field(init=False, default_factory=dict, repr=False)
    #: **The change in force on each setting** (telemetry schema 23; `link.ParamRow.applied`): each
    #: setting a change of the run in progress applied to (`_apply_staged`), to `(trial, by,
    #: warnings)` -- the index of the first trial it applied to, who made it and the warnings it
    #: carried -- the last to apply. Empty as each run starts.
    _applied: dict[str, tuple] = field(init=False, default_factory=dict, repr=False)
    #: **The trial each act's command id took effect at** (the console interface plan's Task 4;
    #: `_withdraw`): each `cid` of a change of the run in progress that applied (`_apply_staged`), to
    #: the index of its first trial, as `_applied`'s, the newest `IN_FORCE_KEPT`. Empty as each run
    #: starts.
    _in_force_cids: dict[str, int] = field(init=False, default_factory=dict, repr=False)
    #: **The command ids of the acts a withdrawal took back** (`withdrawals`; `_withdrawn`; the
    #: console interface rework's whole-build review, I1), oldest first, the newest
    #: `link.REFUSAL_HISTORY` -- the depth a refusal of a withdrawal is kept to, so the page reads
    #: either answer as long. Empty as each run starts and as a service's run ends
    #: (`_after_service_run`), so between runs.
    _withdrawn_cids: list[str] = field(init=False, default_factory=list, repr=False)
    #: Each revert offered and not yet applied, by its act, to the change id it goes back to (its
    #: rows' `moment`; 0 for the run's start). Cleared with `_acts`.
    _act_moments: dict[int, int] = field(init=False, default_factory=dict, repr=False)
    #: **The drafts waiting to be judged** (`_asked`; the setting drawings plan's Call 4): each
    #: asker's newest `link.Judge`, by asker, oldest asked first, at most `JUDGE_ASKERS`.
    _asks: dict[str, _link.Judge] = field(init=False, default_factory=dict, repr=False)
    #: **The answers every frame carries** (`_publish`; `link.Telemetry.judged`): each asker's
    #: latest `link.Judged`, by asker, oldest answered first, at most `JUDGE_ASKERS`.
    _judgments: dict[str, _link.Judged] = field(init=False, default_factory=dict, repr=False)
    #: **The run's description for the setting drawings** (`drawings.describe` of the run's task
    #: with this session's viewports, allocation and geometry; the setting drawings plan's Task 6),
    #: made at the first `_publish` after a run starts (`_describe_due`), between trials, never in
    #: one, and on every frame from then (`link.Telemetry.drawings`). `None` before any run, and
    #: for a task whose description raised, which the changes feed says once (`_describe`).
    drawings: dict | None = field(init=False, default=None, repr=False)
    #: Whether the next `_publish` makes the description: set as a run starts (`run`), cleared by
    #: the publish that makes it.
    _describe_due: bool = field(init=False, default=False, repr=False)
    #: The last description made, `(task, viewports, description)`, kept by the task's identity
    #: and the viewports, so the same task under the same viewports is never described twice.
    _described: tuple | None = field(init=False, default=None, repr=False)
    #: The task files whose description raised and was said on the changes feed: each once.
    _undescribed: set = field(init=False, default_factory=set, repr=False)
    #: The last act `_revert` numbered, counted for the session: an act is only ever told apart
    #: from another offered with it.
    _act: int = field(init=False, default=0, repr=False)
    #: **The moments a revert can go back to in the run in progress** (`Moment`; engine build C3's
    #: spec §8): the run's start, then one kept after each act that moved a task setting or a
    #: range (`_apply_staged`), in the order applied. As each run starts, its start alone. **Never
    #: capped**, so a revert reaches any change of the run; the console's list of them is the
    #: capped one, keeping the run's start (`moments`, telemetry schema 19).
    _moments: list = field(init=False, default_factory=list, repr=False)
    #: The session's last change id as the run in progress started (`_change`): the run's own
    #: change ids are those above it, the only ones a revert goes back to (`_revert`).
    _change_at_start: int = field(init=False, default=0, repr=False)
    _sequence: int = field(init=False, default=0, repr=False)
    #: **The last change id the session gave** (XC-288 §3.4; engine build C3's spec §8): one for
    #: each act in the change log -- a person's value, a clear, a switch -- from 1, never 0. Kept
    #: for the session beside `_sequence`, which a run's reset leaves alone, and restored by
    #: `resume` from the largest in the log, so no id names two acts.
    _change: int = field(init=False, default=0, repr=False)
    #: **Where each trial sits in the session at every level** (session-levels spec
    #: §3): its ten position numbers, `trial_number` (XC-155) among them, and the
    #: outcome counts the strip shows at the session, task and block levels. Kept for
    #: the session beside `_sequence`, which a run's reset leaves alone (the b3a-1 plan,
    #: decision 2): a number counted across runs, or per task across runs, would
    #: restart with each run otherwise. **Taken as a trial starts**, so a trial that
    #: faults keeps its numbers -- it is in the recording -- and the next trial never
    #: reuses them.
    _levels: Levels = field(init=False, default_factory=Levels, repr=False)
    _record: SessionRecord | None = field(init=False, default=None, repr=False)
    #: The run in progress or the last one, or `None` before any.
    _run: RunSpec | None = field(init=False, default=None, repr=False)
    #: `RUN_START` and `RUN_END`, looked up once as the session is built (P4d-2b spec
    #: §6.3), `None` each where the allocation has none.
    _run_codes: tuple = field(init=False, default=(None, None), repr=False)
    #: `""` until a run starts, then `running`; `await_return` moves it
    #: to `awaiting_return` and `closed` (P4d-2a). Published as `Telemetry.phase`.
    phase: str = field(init=False, default="")
    #: The kind of `stopped_because`: `completed`, `operator`, `limit` or `fault`.
    #: `operator` is a console's `Stop` or Ctrl-C at `wlx run`'s terminal.
    stop_kind: str | None = field(init=False, default=None)
    #: The last `link.RECENT_OUTCOMES` outcomes as the strings `trials.jsonl` records
    #: (`hang` for a trial with no outcome), oldest first (P4d-2b spec §4.1). Appended
    #: beside `record.trial`, from the one string both are given.
    _recent: deque = field(
        init=False,
        default_factory=lambda: deque(maxlen=_link.RECENT_OUTCOMES),
        repr=False,
    )
    #: The loop's own state, kept so a frame can still be built after it returns.
    _tally: Tally | None = field(init=False, default=None, repr=False)
    #: **The scheduled stop `_ends` last saw, and the trials ended `animal_changed` in its run as it
    #: first saw it** (the kiosk plan's Task 9): what a trial-count stop counts those from.
    _stop_seen: tuple = field(init=False, default=(None, 0), repr=False)
    _scheduler: Scheduler | None = field(init=False, default=None, repr=False)
    #: **The settings whose card offers the drawn side though not in seconds** (`_drawn_settings`),
    #: with the task they were read from, read again only when the run's task is another.
    _drawn_names: tuple | None = field(init=False, default=None, repr=False)
    _index: int = field(init=False, default=0, repr=False)
    #: The session's anchored wall clock, created with it: what `wall_now` reads when
    #: no `wall_clock` is injected. A `welfare.SessionClock`, and in the reviewed file
    #: rather than here since the P4d-2a final review (I5): it decides the interval.
    _anchored: SessionClock = field(init=False, repr=False)
    #: The session's own clock, apart from out-of-cage (P4d-2a spec §10 item 3).
    #: `None` until `open()`, a wall instant afterwards. **Bounds nothing** -- no
    #: `welfare` method reads either this or `ended_wall_at` -- and exists only to
    #: be shown and recorded, per the PI's own words on the ruling. See `open()`.
    opened_wall_at: float | None = field(init=False, default=None)
    #: The instant a stranded session was resumed in this process (XC-026), `None`
    #: for one opened here. The in-session clock restarts at it (plan ruling 4).
    resumed_at: float | None = field(init=False, default=None)
    #: `None` until `end()`, a wall instant afterwards. See `end()`.
    ended_wall_at: float | None = field(init=False, default=None)
    #: When a console paused the session, on the session's anchored clock, or `None`
    #: while trials run (P4d-2b spec §5.1). Set at the boundary the `Pause` was
    #: drained at, cleared by `Resume`; a session stopped while paused keeps it, as
    #: the truth of how it ended -- until, for a service session, its run is over:
    #: between runs nothing is paused (`_after_service_run`; the b3a-1 final review,
    #: Minor 3). Published as `Telemetry.paused_at`.
    paused_at: float | None = field(init=False, default=None)
    #: **Whether the pause is the rig's own** (`SYSTEM_DISPLAY`; build E's Task 9): set by the
    #: automatic pause when the display died, cleared by a resume -- the rig's own, when the display
    #: is back in the session's mode -- and **by a person's pause during it, which makes the pause
    #: the person's** (Review Focus 2), so it never resumes by itself.
    system_paused: bool = field(init=False, default=False)
    #: The consoles' changes feed: the last `link.CONTROL_HISTORY` control events as
    #: `(kind, by, at, said)`, oldest first, `by` an `Actor`, or `None` for a mark's
    #: stamp -- see `controls`.
    _controls: deque = field(
        init=False,
        default_factory=lambda: deque(maxlen=_link.CONTROL_HISTORY),
        repr=False,
    )
    #: How many control events fell off the far end of `_controls`. Rolled into
    #: `Telemetry.controls_dropped`, so a cap can never read as a quiet session.
    controls_dropped: int = field(init=False, default=0)
    #: The scheduled stop, held here so a closed page cannot lose it (P4d-2b spec
    #: §5.1): `(kind, target, by, said)` with `by` an `Actor`, or `None`. `target` is an
    #: instant on the session's anchored clock (`clock`), a trial count (`trials`) or mL
    #: this session (`fluid`); `said` is its words, used by the feed, the strip and the
    #: stop reason alike. One at a time: a new schedule replaces it.
    scheduled_stop: tuple | None = field(init=False, default=None)
    #: `OPERATOR_MARK`'s code, looked up once when `run()` starts so the frame never
    #: searches the allocation; `None` when the allocation has none (P4d-2b b2a).
    _mark_code: int | None = field(init=False, default=None, repr=False)
    #: The four token codes by name (`_token_code`), set as the allocation loads.
    _token_codes: dict = field(init=False, default_factory=dict, repr=False)
    #: Marks stamped in a frame and not yet written: `(mark, frame, at, paused)`. The
    #: frame only appends; `_settle_stamps` writes them at the boundary after.
    _stamps: list = field(init=False, default_factory=list, repr=False)
    #: Every mark this session stamped, by its signal's number: `(number, trial,
    #: frame, at)`, what a note arriving later is joined to.
    _stamped: dict = field(init=False, default_factory=dict, repr=False)
    #: **The calibration key's presses to write** (`link.BY_HAND`; the eye-calibration block's
    #: Task 7): `(frame, at, how)`, `how` a key of `PRESS_SAID`, written by `_settle_stamps` as marks
    #: are. A frame only appends, and only on a press.
    _presses: list = field(init=False, default_factory=list, repr=False)
    #: Whether the trial now in its frames waits on the key (`_play`), so a press is its to take.
    _by_hand_open: bool = field(init=False, default=False, repr=False)
    #: A press arrived in this trial's frames and the loop has not read it (`_by_hand`).
    _pressed: bool = field(init=False, default=False, repr=False)
    #: The loop read the last press in a state that does not wait on the key: it paid nothing
    #: (`_by_hand`; the Task 7 review's I1).
    _unwaited: bool = field(init=False, default=False, repr=False)
    #: **Signals still waiting from before this trial's dot** (`PRESSES_READ_OFF`): the last frame
    #: one was read on, 0 as the trial opens with more than a boundary reads off, `None` with none.
    #: A frame reads one, so the first frame that finds none ends it (`_stale`).
    _backlog: "int | None" = field(init=False, default=None, repr=False)
    #: The last press this trial took in, `(frame, at)`, until the trial ends says how it went.
    _press_at: object = field(init=False, default=None, repr=False)
    #: Every warning accepted this session, by `Entry.key`: `(entry, by, at)`, in the order
    #: accepted (engine spec §19.3). Restored from `warnings.jsonl` by `resume`.
    _warnings: dict = field(init=False, default_factory=dict, repr=False)
    #: **The display's mode as the run in progress, or the last, began on it** (`display.Mode`),
    #: `None` before any run: what telemetry says of the display (`display_state`).
    _display_mode: object = field(init=False, default=None, repr=False)
    #: **Where the display's reports are read into, between trials** (`shm.ReportBuffer`), made as
    #: each run starts, holding the display's whole ring (`shm.ring_len_for` its refresh).
    _reports: object = field(init=False, default=None, repr=False)
    #: **The refreshes the display showed late** (`shm.LATE`) in the last trial and in the session,
    #: and those whose reports the ring wrote over before the boundary read them (a trial longer than
    #: the ring), so a lost count never reads as none late (telemetry schema 25; `display_state`).
    _late_last_trial: int = field(init=False, default=0, repr=False)
    _late_session: int = field(init=False, default=0, repr=False)
    _unread_last_trial: int = field(init=False, default=0, repr=False)
    _unread_session: int = field(init=False, default=0, repr=False)
    #: **The frames the display never took** (`display.Client.missed`: not taken `CATCH_UP` ticks
    #: past the first, so the trial went on without them), in the last trial and in the session, and
    #: the client's count at the last read (build E's whole-build review, I1).
    _missed_last_trial: int = field(init=False, default=0, repr=False)
    _missed_session: int = field(init=False, default=0, repr=False)
    _missed_seen: int = field(init=False, default=0, repr=False)
    #: The display's restarts the changes feed has said (`display.Client.restarts`; the review's M3).
    _restarts_seen: int = field(init=False, default=0, repr=False)
    #: **The session's eye maps** (`eyemaps.EyeMaps`; the eye-calibration block's Task 8), for its
    #: life, from its first run with gaze; `None` in a session without gaze.
    eyemaps: "_eyemaps.EyeMaps | None" = field(init=False, default=None)
    #: The calibration block's own settings (`calblock.Settings`), a person's `EyeCommand` `set`'s.
    _eye_settings: calblock.Settings = field(init=False, default_factory=calblock.Settings,
                                             repr=False)
    #: **The eyes the trial in play uses** (`eyes.Eyes`), made between trials for the rule in force:
    #: a task's `EyeMaps.rule`, a block's every eye with a map.
    _eyes: "Eyes | None" = field(init=False, default=None, repr=False)
    #: The calibration block running, or `None` (`_calibrate`).
    _block: "_Block | None" = field(init=False, default=None, repr=False)
    #: Whether a block has put a map in force this session, and the dots it set aside as out of the
    #: tracker's reach, which a rerun does not ask again today.
    _calibrated: bool = field(init=False, default=False, repr=False)
    _set_aside: dict = field(init=False, default_factory=dict, repr=False)
    #: Why no earlier map could start this session, where one was passed over (`eyemaps.past`).
    _eye_unlike: str = field(init=False, default="", repr=False)
    #: **The eye tracker this session is told to** (`xgaze.Tracker`; the service's, set as the session
    #: opens), `None` where none is named, in a demo, at a cage and in a kiosk's lane; and whether
    #: the run in progress reads the eyes.
    tracker: "_xgaze.Tracker | None" = field(init=False, default=None, repr=False)
    _tracker_reads: bool = field(init=False, default=False, repr=False)
    #: **How many of each eye's samples were used with their pulse in doubt**, left and right, numbers that
    #: only rise (`xgazelive.LiveSource.doubted`; the service's), `None` for a gaze source with no such
    #: mark; what they were as the trial began; and the eyes in doubt in the last trial, for its line.
    eye_doubts: "Callable[[], tuple[int, int]] | None" = field(init=False, default=None, repr=False)
    _doubts_from: tuple[int, int] = field(init=False, default=(0, 0), repr=False)
    _doubted: tuple[str, ...] = field(init=False, default=(), repr=False)
    #: Whether the run in progress reads gaze and was last warned that no eye is in use
    #: (`_no_eye_warned`), so it is said once each time it comes about.
    _no_eye: bool = field(init=False, default=False, repr=False)
    #: **A rerun of the dots asked for in the middle of a task** (`link.EyeCommand` `rerun`; the
    #: design's §9), to be stepped aside into at the next boundary inside the task's open block: who
    #: asked, and the calibration task's file and the task loaded from it; `None` with none asked.
    _aside_due: "tuple | None" = field(init=False, default=None, repr=False)
    #: **A rerun over, its new map awaiting a person's `use_new` or `keep_old`** (`_Rerun`), until
    #: the choice, the next rerun or the next block; `None` with none.
    _rerun: "_Rerun | None" = field(init=False, default=None, repr=False)
    #: The file of the calibration block the session last ran, which a rerun plays; `None` before
    #: one.
    _calibration_task: "str | None" = field(init=False, default=None, repr=False)
    #: The values that block's trials last played with, a person's changes in it among them, which a
    #: rerun starts from; empty before one.
    _calibration_values: dict = field(init=False, default_factory=dict, repr=False)
    #: Whether the run in progress reads gaze (`_gaze_facts`): only then can its dots be run again.
    _gazing: bool = field(init=False, default=False, repr=False)
    #: **The commands that move the task's run, sent while its dots are run again** (`_command`,
    #: `_AFTER_THE_DOTS`), held to be carried out in order as they end.
    _after_dots: list = field(init=False, default_factory=list, repr=False)
    #: **Drift, on the tasks' own central fixations** (`drift.Drift`; the eye-calibration block's
    #: design §8), with its settings (`link.EyeCommand`'s `set`), and the map version its list was
    #: taken on, so a new version starts it over (`_drifting`).
    drift: _drift.Drift = field(init=False, default_factory=_drift.Drift, repr=False)
    _drift_version: int = field(init=False, default=0, repr=False)
    #: The slots a watched trial's samples are kept in (`drift.Frames`), made for the longest trial
    #: at the first; the trial in play's map and the eyes the tasks used, `None` for a trial not
    #: watched; and whether the running task's trials give a central fixation (`drift.central`).
    _drift_frames: "_drift.Frames | None" = field(init=False, default=None, repr=False)
    _drift_watched: "tuple | None" = field(init=False, default=None, repr=False)
    _drift_measured: bool = field(init=False, default=False, repr=False)
    #: The anchored instant the trial in play's `TRIAL_START` went out, which `eyes_used.jsonl`
    #: times its frames from; and whether its hold was taken by the calibration key.
    _trial_started_at: float = field(init=False, default=0.0, repr=False)
    _taken_by_hand: bool = field(init=False, default=False, repr=False)
    #: **Where the eyes are now, for the console's live view** (`link.GazeNow`; the eye-calibration
    #: block's Task 12): the trial in play's gaze world (`gaze.Tracked`), `None` between trials and
    #: for a trial that reads no gaze; the names of its states that wait on a hold; the first frame
    #: the next is due on, and how many frames apart they go (`link.GAZE_EVERY_S`); and the seven
    #: numbers and the packet each is copied into, **made once**, so a frame builds nothing to send
    #: one (`_gaze_now`).
    _gaze_world: "Tracked | None" = field(init=False, default=None, repr=False)
    _gaze_holds: frozenset = field(init=False, default=frozenset(), repr=False)
    _gaze_due: int = field(init=False, default=0, repr=False)
    _gaze_every: int = field(init=False, default=1, repr=False)
    _gaze_seen: list = field(init=False, default_factory=lambda: [math.nan] * 7, repr=False)
    _gaze_packet: _link.GazePacket = field(init=False, default_factory=_link.GazePacket,
                                           repr=False)
    #: **The corrections the drift strip's log shows** (`link.EyeLogRow`; the design's §8 and §10),
    #: newest last, the last `link.EYE_LOG_ROWS`; every one is in `eye_maps.jsonl`. And when the
    #: map in force was made by the block or a rerun, `None` before.
    _eye_log: deque = field(init=False, default_factory=lambda: deque(maxlen=_link.EYE_LOG_ROWS),
                            repr=False)
    _calibrated_at: "float | None" = field(init=False, default=None, repr=False)
    #: **The last trial's display failed** (`display.Paced.failed`): the next boundary pauses the
    #: session as the rig (`SYSTEM_DISPLAY`), whether or not the display is back by then.
    _display_failed: bool = field(init=False, default=False, repr=False)
    #: The refresh, in mHz, of a display back in another mode that the changes feed has said while
    #: this pause lasts, so each pass of the paused loop does not say it again.
    _other_mode_said: object = field(init=False, default=None, repr=False)
    #: **The word log** (lab-time spec §3.1, XC-391): `self.card` as `__post_init__` wrapped it,
    #: a `codelog.Timed` that logs every word the card sends with its instant on `wall_now`, and
    #: is written to `xcon/words.jsonl` at boundaries only (`_lab_time`, `run()`'s `finally`,
    #: `end`). An alias, so a test that later replaces `self.card` cannot unhook the writes.
    _words: object = field(init=False, default=None, repr=False)
    #: **This process's number** in the logs (spec §3.2): 0 from `open`; from `resume`, one past
    #: the largest on file (`hostclock.next_process`); `None` before either, and nothing is written
    #: while it is.
    _process: int | None = field(init=False, default=None, repr=False)
    #: A write of the log failed and the changes feed has said so; cleared by the next write that
    #: succeeds, so each outage is said once (`_flush_words`).
    _words_unwritten: bool = field(init=False, default=False, repr=False)
    #: **The instant of this process's last clock row** (spec §3.3, §3.5), on the anchored clock:
    #: its `open`, then each `pair`. A pair is due at the first boundary `hostclock.PAIR_EVERY_S`
    #: after it (`_lab_time`). A row that could not be written counts from when it was tried.
    _last_clock_row_at: float | None = field(init=False, default=None, repr=False)
    #: A write of `clock.jsonl` failed and the changes feed has said so; cleared by the next
    #: that succeeds (`_clock_row`), so each outage is said once.
    _clock_unwritten: bool = field(init=False, default=False, repr=False)
    #: **This process's `open` row while its reading is awaited** (`hostclock.Opening`; XC-930): None
    #: before `open` or `resume`, and once a boundary has settled it (`_settle_open`).
    _opening: hostclock.Opening | None = field(init=False, default=None, repr=False)
    #: Held while a clock row is written, so `wlx run`'s waiter thread (`await_return`) never
    #: writes a pair beside the main thread's `close`, nor after it. A pair never waits on it.
    _clock_lock: threading.Lock = field(
        init=False, default_factory=threading.Lock, repr=False, compare=False
    )

    def __post_init__(self) -> None:
        kind_named(self.spec.session_kind)
        if self.display is None:
            # The no-op display at the session's own frame period (build E's Task 6): every frame
            # on time, nothing drawn, nothing resolved.
            self.display = _display.NoOp.at_period(self.spec.frame_period)
        self._lane_parts()
        # A lane's wall is the kiosk's one clock (the kiosk plan's Call 1); every other session's,
        # its own, made with it.
        self._anchored = SessionClock() if self.anchored is None else self.anchored
        if self.spec.subject != self.spec.bounds.subject:
            # A dose error with a plausible-looking session behind it: every trial
            # row would say one subject while every limit came from another, and
            # nothing downstream compares the two.
            raise Exceeded(
                f"this session is for subject {self.spec.subject!r} and its bounded "
                f"config is for {self.spec.bounds.subject!r}; ceilings belong to an "
                f"animal, not to a rig"
            )
        self.allocation = _load_allocation(
            Path(self.spec.allocation) if self.spec.allocation else None
        )
        self._run_codes = (self._code("RUN_START"), self._code("RUN_END"))
        # Looked up once, here, since the allocation never changes: a mark stamped
        # before the first run -- a service session between runs -- is strobed too.
        self._mark_code = self._code("OPERATOR_MARK")
        # **The four token codes** (`codes.TOKEN_EVENTS`; the plan's Task 18), looked up by name
        # once, each `None` where the allocation gives none (`_token_code`).
        self._token_codes = {name: self._code(name) for name in (
            "TOKEN_GAINED", "TOKEN_LOST", "TOKEN_EXCHANGED", "HAND_TOKEN")}
        self.welfare = Welfare(
            bounds=self.spec.bounds,
            pump=self.pump,
            already_today=self.spec.already_delivered_today,
            deployment=self.spec.deployment,
            warn_within=self.spec.warn_within,
        )
        # **The word log, wrapped before `Rig` is built on the card** (lab-time spec §3.1): every
        # word the session sends, the task's marks in a trial's frames included, goes through
        # this one `codelog.Timed`. Its arrays are sized from the longest trial (XC-288 §3) and
        # allocated here, once; `Rig` itself is not wrapped and does not change. **A lane strobes
        # through the kiosk's** (the kiosk plan's Call 1), the one log of the kiosk's one card.
        self.card = self._words = codelog.Timed(
            self.card,
            clock=self.wall_now,
            capacity=longest_trial_frames(self.spec.frame_period) + 256,
        ) if self.words is None else self.words
        # `wall_now`, the one clock every welfare instant is read on (P4d-2a spec §10,
        # Ruling 8): `self._anchored`, the session's `SessionClock`, unless a test
        # injected `wall_clock`. Not `self._anchored.now` itself, which would skip an
        # injected wall, and a bound method, so a wall injected after construction is
        # the one read.
        self.rig = Rig(card=self.card, welfare=self.welfare, wall_clock=self.wall_now)

    def _lane_parts(self) -> None:
        """**A lane is its animal's, and is given the kiosk's word log, clock and trial counter**
        (the kiosk plan's Call 1), all three, at its construction: a lane with a word log of its
        own would strobe words no file ever holds, since a lane writes none, and one numbering its
        own trials would number trials another lane numbers too. **And they are given to a lane
        only**, so every other session is built as it always was. Refused with `ValueError`."""
        lane = self.spec.lane
        parts = {"words": self.words, "anchored": self.anchored, "next_index": self.next_index}
        if lane is None:
            given = [name for name, part in parts.items() if part is not None]
            if given:
                raise ValueError(
                    f"{', '.join(given)} {'is' if len(given) == 1 else 'are'} given only to a lane "
                    f"of a kiosk session (SessionSpec.lane): a session that is no lane keeps its "
                    f"own word log, clock and trial numbers")
            return
        if not isinstance(lane, str) or not is_id(lane):
            raise ValueError(
                f"lane {lane!r} is not an animal ID (1 to 8 lowercase letters or digits): a lane "
                f"is its animal's, and its folder is named by it")
        if lane != self.spec.subject:
            raise ValueError(
                f"lane {lane!r} is for animal {lane!r}, and this session is for subject "
                f"{self.spec.subject!r}: a lane is its animal's session")
        missing = [name for name, part in parts.items() if part is None]
        if missing:
            raise ValueError(
                f"a lane is given the kiosk's word log (words), anchored clock (anchored) and "
                f"trial counter (next_index); this one has no {', '.join(missing)}")

    # --- the clock --------------------------------------------------------

    @property
    def directory(self) -> Path:
        """Where this session's files go. The record's directory, so anything a
        session derives at close lands beside the record it derives from. **A lane's is
        under its animal's folder** in the kiosk session's (the design's §5.7):
        `<session_id>/<lane>/xcon/`."""
        if self.spec.lane is not None:
            return Path(self.spec.root) / self.spec.session_id / self.spec.lane / XCON_DIRNAME
        return Path(self.spec.root) / self.spec.session_id / XCON_DIRNAME

    def _open_record(self) -> SessionRecord:
        """The session's record, its folder made (`directory`): `SessionRecord.open`'s
        `<session_id>/xcon/`, or a lane's own under its animal's folder."""
        if self.spec.lane is None:
            return SessionRecord.open(self.spec.root, self.spec.session_id, self.spec.subject)
        try:
            self.directory.mkdir(parents=True, exist_ok=True)
        except OSError:
            # **A lane's folder that cannot be made is its keeper's to carry** (the kiosk plan's Task
            # 15b): each row is then refused by its file and carried on the session log.
            if self.keeper is None:
                raise
        return SessionRecord(directory=self.directory, subject=self.spec.subject,
                             keeper=self.keeper)

    def now(self) -> float:
        if self.clock is not None:
            return self.clock()
        return self._elapsed

    def wall_now(self) -> float:
        """The wall clock, in POSIX seconds -- a different base from `now()`.

        **The one clock every welfare call is given** (P4d-2a spec §10), during the
        loop and after it alike: there is no mapping between bases to switch on
        `phase`, because nothing welfare reads is on the frame clock. An injected
        `wall_clock` is used as it is. See `wall_clock`.

        **Otherwise it is the session's `welfare.SessionClock`**, created with the
        session: `time.time()` as it read then, carried forward on a steady clock
        (Ruling 8, Task 7 fix round 1). A host clock stepped mid-session, by NTP or by
        a person, cannot move the interval, and since the P4d-2a final review (I1)
        **neither can the host going to sleep**: the steady clock counts a suspend
        on Linux and macOS, where `time.monotonic()`, which this read until then,
        does not. So out-of-cage is departure to return in steady seconds, the time
        asleep included, however the host clock moves in between.
        `welfare.steady_seconds` has the sources for each platform and the fallback
        elsewhere; `welfare.SessionClock` has the cost of anchoring, and why `wlx run`
        reads the return's `now` from here. Both live in the reviewed file because
        this reading decides the interval (I5).
        """
        if self.wall_clock is not None:
            return self.wall_clock()
        return self._anchored.now()

    def duration_warning(self, wall_now: float) -> str | None:
        """What an operator must be told about the time left out of the cage.

        `approaching_limit`'s sentence, as during the loop. **After the loop, past the
        limit, `must_stop`'s** (P4d-2a spec §4): there is no loop left to stop, and
        the warning is what tells someone the animal is still out. **Between runs too**
        (P4d-2b spec §6.1): no loop is running to stop, so past the limit the warning
        is `must_stop`'s, and a new run is refused (`preflight.out_of_cage`).

        **At `wall_now`, the caller's reading, not one of its own** (Task 7 fix round
        1): `link.Telemetry.of` reads the wall once per frame and hands the same
        instant to this and to both durations, so a frame's warning and the clocks
        printed beside it describe one moment rather than two.

        **`None` once the return is recorded, whatever `phase` says** (P4d-2a final
        review I2): the animal is home, and no sentence about bringing it back, or
        about it still being out, is true of it. Asked of `welfare` rather than of
        `phase`, because a return recorded on the terminal's thread lands before
        `await_return` moves `phase` to `closed`, and the frame published in between
        used to carry `must_stop`'s "recorded as back in its cage" as a warning.
        """
        if self.welfare.returned_wall_at is not None:
            return None
        warning = self.welfare.approaching_limit(wall_now)
        if warning is None and self.phase in ("awaiting_return", "between_runs"):
            warning = self.welfare.must_stop(wall_now)
        return warning

    # --- out of cage, and restraint ---------------------------------------

    def _note(
        self, kind: str, at: float, by: Actor | None, how: str, reason: str = ""
    ) -> None:
        """One mark row in `welfare_notes.jsonl` (P4d-2a spec §3).

        Written by the mark methods themselves, so every caller leaves the same row
        and none can reach the mark around it. **Two callers in production since P4d-2b
        spec §6.0** (amending P4d-2a spec §10, where `wlx run` was the one), each the
        wl-works ELN's stand-in until it records both ends of the interval: `wlx run`
        (its terminal prompts, and the process itself for `session opened`/`session
        ended`/`return not recorded`) and `wlx taskd` (its page's `OpenSession` and
        `EndSession`, through `marks.py`, and the service itself for the same three
        rows). The wl-works ELN's marks will reach this box through the lab-host
        protocol, not `link.py`. `was` and `now` are both the mark's instant: nothing
        was amended, so there is one value to record. **`by` is `None` for the process's
        own three rows** (b2b spec §6, Ruling 4): nobody typed them, and a blank box name
        is a terminal confirmation given without `--as`.

        **Called only after `welfare` has accepted the mark, never before**, so a mark
        that never happened cannot be logged as having happened. That ordering has a
        cost: if this write itself fails -- disk full, permission -- the exception is
        `record.welfare_note`'s own, not `Exceeded`, and it propagates unchanged. It is
        never caught and retried here or by any caller in this module, because a retry
        would call `welfare.left_cage`/`welfare.returned_to_cage` a second time and be
        refused by that mark's own sentence ("already recorded as back in its cage"),
        leaving memory certain and the file still empty with no path back to matching
        them. A failed write is therefore spec §3's "killed outright" case in
        disguise -- the missing row downstream is the signal, exactly as it is when
        nothing runs at all.
        """
        if self.keeper is not None:
            # **A kiosk lane's note goes through its keeper** (the kiosk plan's Task 15b), as its
            # record's rows do: written, or carried on the kiosk's session log.
            directory = self.directory
            self.keeper.row(
                WELFARE_NOTES,
                welfare_note_line(kind=kind, subject=self.spec.subject, was=at, now=at,
                                  reason=reason, by=by, how=how, recorded_at=self.wall_now()),
                lambda _name, line: append_note(directory, line))
            return
        welfare_note(
            self.directory,
            kind=kind,
            subject=self.spec.subject,
            was=at,
            now=at,
            reason=reason,
            by=by,
            how=how,
            recorded_at=self.wall_now(),
        )

    # --- the in-session clock -----------------------------------------------

    def open(self, how: str = "terminal") -> None:
        """Start the session's own clock: the session opened to the session ended,
        on the wall, apart from out-of-cage (P4d-2a spec §10 item 3).

        **It is the PI's own second clock, asked for beside out-of-cage**: "there
        should also be a in-session clock that is tracked seperately." Ruled "only
        shown and recorded" -- **it bounds nothing**, so no `welfare` method takes
        `opened_wall_at` or reads it anywhere. Written to `welfare_notes.jsonl`
        beside `departure` and `returned` because that file already holds the
        session's clock marks, not because this row bounds anything the way they do.

        **It is where the session's record opens** (P4d-2b spec §6.3), and it can run,
        as it does for `wlx run`, before the departure is even asked about:
        `welfare_note` creates `self.directory` itself, so the notes need no record.

        **A second call raises.** A session's own clock has one start; calling this
        twice would leave two `session opened` rows on record for one session and
        `in_session_seconds` would have no way to say which `opened_wall_at` it
        meant.

        `run()` calls this itself when nothing already has, so a direct API user
        gets the clock too, without needing to know to ask for it. `wlx run` calls
        it explicitly, right after building the `Session` and before the departure
        is marked, so `session opened` is the first row a run ever writes.
        """
        if self.opened_wall_at is not None:
            raise RuntimeError(
                "session.open() called twice: a session's own clock starts once, "
                "and a second start would leave two 'session opened' rows for one "
                "session with no way to say which opened_wall_at is meant"
            )
        self.opened_wall_at = self.wall_now()
        self._note("session opened", self.opened_wall_at, None, how)
        # The record lives for the session (P4d-2b spec §6.3): its folder and what is
        # fixed for the session, written as it opens.
        self._record = self._open_record()
        self._record.configure(self._fixed_config())
        self._software_warned(self.opened_wall_at)
        # **Process 0 of the word log** (lab-time spec §3.2): a session opened afresh has a new
        # folder. Any word strobed before this is written under it, at the next boundary. **A
        # lane has none** (the kiosk plan's Call 1): its words and clock rows are the kiosk's to
        # write, so with no process number it writes neither (`_flush_words`, `_pair`,
        # `_clock_row`).
        self._process = 0 if self.spec.lane is None else None
        # **Its `open` row** (spec §3.3), after the note and the record's open. Its reading is taken
        # on a thread of its own (`hostclock.Opening`), so no Stop or reward waits on a program.
        self._clock_row("open", opened=self.opened_wall_at)
        if self.service:
            self.phase = "between_runs"

    def resume(self, restoration, *, by: Actor, how: str) -> None:
        """Reopen a stranded session from its record (XC-026 spec §3): its departure, its
        fluid so far, its numbers and the bounded values it last ran with. It comes back
        between runs, its record appended to and `config.json` left as written at open.

        The departure is restored, never re-taken (`Welfare.restore_departure`; the PI:
        "Take it silently"). The in-session clock restarts here (plan ruling 4). A
        head-fixed session is marked fixed again, since a run needs it (spec §8a item 2);
        its restraint time counts from here, an undercount of a clock that bounds
        nothing. **`wlx taskd`'s alone**: the terminal does not resume (spec §9).

        **A session whose runs were ended comes back waiting for its return** (the final
        review's I1; the PI, 2026-10-01: "Bring it back waiting"): End session was pressed
        before its process stopped, so no run starts again, and its head, released then by
        `end_runs`, is not marked fixed again. Its return closes it as any other's does.

        **A damaged `warnings.jsonl` row is left out** (`resume.read`; the PI, 2026-10-11,
        XC-352's C11): its warning is asked again at the session's next run, if it runs again,
        and why is said on the changes feed, as a
        `warning`, and in the `session resumed` row, which also names the calibration the
        session now runs on (the warnings-over-refusals review's I2) and, through the
        stereoscope, its half-IPD (Task 7's review, I1).

        **A kiosk lane is resumed too** (the kiosk plan's Task 12; the design §5.6, "Restarts"),
        from its own record (`resume.read`'s `lane`), as its animal next arrives after the kiosk
        restarted: its fluid, numbers and bounded values as above, and no departure, since its
        animal never left its cage (`restoration.departure` is `None` for a lane, and only for
        one)."""
        if not self.service:
            raise RuntimeError("only a wlx taskd session is resumed (XC-026 spec §9)")
        if self.opened_wall_at is not None:
            raise RuntimeError("a session is opened or resumed once")
        lane = self.spec.lane
        if (restoration.departure is None) != (lane is not None):
            raise RuntimeError(
                "a stranded session is resumed with the departure its record holds, and a kiosk "
                "lane, whose animal never leaves its cage, with none")
        # **This process's number** (lab-time spec §3.2), one past the largest in the folder's
        # clock and word logs, read before anything of this process is written there. It never
        # refuses: a line it cannot read is skipped, and said on the feed below.
        process, skipped = hostclock.next_process(self.directory)
        if lane is None:
            self.welfare.restore_departure(restoration.departure)
        self.welfare.restore_fluid(restoration.commanded, restoration.last_reward_at)
        for name, value in restoration.bounded.items():
            self.spec.bounds.set(name, value, by=by)
        # **The reward settings a person set, and the mark of a task amount changed** (the reward
        # structure's item 13: restored here, off the list), as the change log left them
        # (`resume.read`); each is checked again as the next trial's size table is built.
        self._rewarded_by = {key: dict(held)
                             for key, held in getattr(restoration, "rewarded_by", {}).items()}
        last_start = getattr(getattr(restoration, "last_run", None), "start", None) or {}
        last_task = (last_start.get("versions") or {}).get("task")
        self._rewarded = self._rewarded_by.setdefault(
            last_task, dict(getattr(restoration, "rewarded", {})))
        self.task_amounts_changed_from = getattr(restoration, "task_amounts_changed_from", None)
        self._levels = restoration.levels
        # What it had accepted (engine spec §19.3), so nothing accepted is asked again. Named
        # apart from `by`, who resumed it, which the `session resumed` row below records.
        for code, detail, accepted_in, accepted_by, accepted_at in restoration.accepted:
            entry = Entry(code, detail, accepted_in)
            self._warnings[entry.key] = (entry, accepted_by, accepted_at)
        self.run_index = restoration.run_index
        self._sequence = restoration.sequence
        # Its last run as its record left it (the pop-out search build's Task 6), which the next
        # run goes on from where that run stopped with its process (`_going_on`).
        self._last_run = getattr(restoration, "last_run", None)
        # **The sizes its last run used, for the hand reward between runs** (`sizes_used`; the final
        # review's M-6, closing XC-803): its task loaded again from the path its start row names,
        # taken only where its content is the one that row recorded; otherwise none, as before,
        # and the button's own size is still given.
        self._sizes_last = self._sizes_of(self._last_run)
        self._sizes_runs = dict(self._sizes_last)
        # **Tokens its last run held for a pay-out, held again** (XC-823; the plan's Task 18): what
        # its end row held, less any pay-out since, with the exchange entries the row recorded, so a
        # person can still pay them out, or they are lost, recorded, as the next run starts or the
        # session closes (`_lose_held`) -- never dropped unrecorded by the restart.
        held = None if self.spec.lane is not None else _resume.held_after(self._last_run)
        if held is not None:
            self.bank = _tokens.HeldAfterRestart(held.balance)
            self.table = self.rig.table = _held_table(held)
        else:
            # **A run killed with tokens in its bank** (the final review's I-1): no end row holds
            # them, so they are held again from its record (`resume.held_killed`), on a lane too --
            # carried by a run that goes on from it, else lost, recorded, as the next run starts or
            # the session closes (`_lose_held`); never dropped unrecorded. Its record holds no
            # exchange entries for them, so a pay-out of them is refused, said (XC-870).
            killed = _resume.held_killed(self._last_run)
            if killed is not None:
                self.bank = _tokens.HeldAfterRestart(killed.balance, killed=True)
        # And the change log's ids (engine build C3's spec §8), so its next act takes a new one.
        self._change = restoration.change
        # How its last run ended (the final review's M1), so `end_runs` never says "before
        # any run" of a session that ran one before its process stopped.
        self.stopped_because, self.stop_kind = restoration.stopped_because, restoration.stop_kind
        now = self.wall_now()
        self.opened_wall_at = self.resumed_at = now
        # The calibration it now runs on (the warnings-over-refusals review's I2): config.json
        # keeps the one it opened on.
        on = "none" if self.spec.calibration is None else self.spec.calibration.id
        # And, through the stereoscope, the half-IPD (Task 7's review, I1).
        if self.spec.geometry.view == "stereoscope":
            on += (f"; it runs on a half-IPD of {self.spec.geometry.half_ipd_cm:g} cm ("
                   + ("from the animal's settings" if self.spec.subject_settings else "nominal")
                   + ")")
        self._note(
            "session resumed", now, by, how,
            reason=f"after its process stopped; its record was last written at "
                   f"{_local(restoration.last_written_at)}; it runs on calibration {on}"
                   + "".join(f"; {why}" for why in restoration.damaged)
                   + _tokens_resumed(restoration) + _held_said(held),
        )
        for why in restoration.damaged:
            self._feed("warning", by, now, why)
        # Numbered before the resume's first strobe, so `SESSION_RESUMED` is this process's word
        # `n` 0; its `open` row joins it to the note above (`opened`, spec §3.3).
        self._process = process if self.spec.lane is None else None
        self._clock_row("open", opened=now)
        for why in skipped:
            self._feed("warning", None, now, f"lab time: {why}")
        self._record = self._open_record()
        self._software_warned(now)
        # **A kiosk lane strobes no `SESSION_RESUMED` of its own** (the kiosk plan's Task 12): the
        # kiosk strobes one on the shared card as it resumes (`kiosk.Kiosk.resume`), and a lane is
        # rebuilt later, as its animal next arrives, when a word naming no animal would say nothing.
        code = None if lane is not None else self._code("SESSION_RESUMED")
        if code is not None:
            self.card.emit(code)
        if restoration.ended:
            self.phase = "awaiting_return"
        else:
            if self.spec.deployment is Deployment.RIG_FIXED:
                self.head_fixed(now)
            self.phase = "between_runs"

    def _software_warned(self, at: float) -> None:
        """One warning on the feed where which wl-xcon this is cannot be known (`software`; XC-340); a
        kiosk's is its own, said once for all its lanes."""
        why = _software.warning()
        if why is not None and self.spec.lane is None:
            self._feed("warning", None, at, why)

    def _fixed_config(self) -> dict:
        """What `config.json` holds (P4d-2b spec §6.3): what is fixed for the whole
        session. The setup as numbers, as direct-view spec §3 asked -- the distance
        degrees were computed on is what a question months later needs."""
        geometry = self.spec.geometry
        return {
            "session_id": self.spec.session_id,
            "subject": self.spec.subject,
            "service": self.service,
            "deployment": self.spec.deployment.value,
            "session_kind": self.spec.session_kind,
            "calibration": None if self.spec.calibration is None else {
                "id": self.spec.calibration.id,
                "standard": self.spec.calibration.standard,
                "measured_on": self.spec.calibration.measured_on,
                # How its cone colors became light (engine build A2): the observer, what
                # converted, which luminance isoluminance held, and what a DKL number means.
                "cones": cone_record(self.spec.calibration),
            },
            "bounds": bounds_record(self.spec.bounds),
            "already_delivered_today": self.spec.already_delivered_today,
            # Which wl-xcon opened it (XC-340); each run's start row says which ran it.
            "software": _software.taken().as_record(),
            "versions": {
                "bounds": self.spec.bounds_config,
                "rig": self.spec.rig_config,
                "subject_settings": self.spec.subject_settings,
            },
            "setup": {
                "view": geometry.view,
                "half_ipd_cm": geometry.half_ipd_cm,
                # Whether that half-IPD is the nominal one, read from no settings file (XC-352's
                # C6): `None` in direct view, which has none.
                "half_ipd_nominal": (None if geometry.view == "direct"
                                     else not self.spec.subject_settings),
                "viewing_distance_cm": geometry.viewing_distance_cm,
                "half_field_deg": [geometry.half_field_h_deg, geometry.half_field_v_deg],
                "mask_deg": geometry.mask_deg,
                "housings": [dataclasses.asdict(h) for h in geometry.housings],
                # What a disparity d means in this record (the PI, 2026-10-19; STE-07).
                "disparity_convention": DISPARITY_CONVENTION,
            },
            # **A demo's, and no other session's** (demo mode §3.7): what it is, its mouse and
            # whether its housings are the stand-ins, so a record is never read as a real one.
            **({} if self.spec.demo is None else {"demo": self.spec.demo.as_record()}),
            # **A kiosk lane's assignment as it stood** (the design's §5.7), and no other
            # session's: the key `assignment.carried` reads a lane's last record by.
            **({} if self.spec.assignment is None
               else {ASSIGNMENT_KEY: self.spec.assignment}),
            # **What the session folder's `session_manifest.yaml` says** (XC-356), kept here so the
            # file can be made again from the record alone (`handoff.write_manifest`).
            **({} if self.spec.expected_systems is None
               else {handoff.DECLARED: self._manifest()}),
        }

    def _manifest(self) -> dict:
        """The session as the data pipeline is told of it, at its open. The calibration is the
        measured one's id, or none on the sRGB standard, which nobody measured. **A kiosk lane's**
        names its folder, `animal_folder`, and starts when its kiosk opened (XC-678; wl-xpreproc's
        kiosk intake §5.1)."""
        calibration = self.spec.calibration
        measured = calibration is not None and not calibration.standard and calibration.id
        started = self.spec.kiosk_opened_at
        return handoff.manifest(
            session_id=self.spec.session_id, subject=animal_id(self.spec.subject),
            rig=self.spec.rig_name,
            started_at=self.opened_wall_at if started is None else started,
            expected_systems=self.spec.expected_systems,
            stimulus_calibration_id=measured or None, animal_folder=self.spec.lane)

    def end(self, how: str = "terminal") -> None:
        """Stop the session's own clock. See `open()` for what it is and why.

        **Refuses before `open()`**: there is no clock running to stop, and ending
        one that was never started would put an `ended_wall_at` before an
        `opened_wall_at` nobody has, in `in_session_seconds`'s subtraction (this
        method's own inverse mistake). **Refuses a second call** for the same
        reason `open()` does: one ending, one instant, one row.

        For `wlx run`, called once from `cli.main`'s outer `finally` (Task 9 fix
        round 1), which wraps everything from `open()` on: after the return is
        settled or recorded as not recorded when the run got that far, and after
        a refused or interrupted departure when it did not. Whichever way the
        run left, the session's own clock closes with it.
        """
        if self.opened_wall_at is None:
            raise RuntimeError(
                "session.end() called before session.open(): there is no "
                "in-session clock running to stop"
            )
        if self.ended_wall_at is not None:
            raise RuntimeError(
                "session.end() called twice: a session's own clock ends once, "
                "and a second end would leave two 'session ended' rows for one "
                "session with no way to say which ended_wall_at is meant"
            )
        self.ended_wall_at = self.wall_now()
        self._note("session ended", self.ended_wall_at, None, how)
        # The session's last words (lab-time spec §3.1), whatever followed the last boundary.
        self._flush_words()
        # **Then its `close` row, the process's last** (spec §3.3), after the note, so a chronyc
        # that hangs holds up no welfare row. No pair follows it: `ended_wall_at` is set above.
        self._clock_row("close")
        if self._record is not None:
            self._record.close()
            self._record = None

    # --- out of cage, and restraint ---------------------------------------

    def left_cage(
        self,
        at: float,
        confirmed: bool = False,
        by: Actor | None = None,
        how: str = "terminal",
    ) -> None:
        """The action that starts the clock bounding this session.

        **Two callers, both through `marks.depart`** (P4d-2b spec §6.0, amending P4d-2a
        spec §10): `wlx run`'s own terminal (`cli.main`) and `wlx taskd`'s page
        (`service.Service._open`), the wl-works ELN's two stand-ins until it owns the
        interval. The page's departure is decided by the terminal's own rules
        (`marks.page_departure`), never by a console.

        **`at` is a wall-clock instant, in POSIX seconds** (PI, 2026-09-20): a clock
        time is what an operator reads. This hands `welfare.left_cage` the wall
        reading beside it, and `welfare` keeps the departure as the wall instant it
        is (P4d-2a spec §10). It also handed over `now()`, the frame clock, until
        then, for a mapping between the two bases that `welfare` no longer makes; a
        caller doing its own arithmetic between them was how a plain zero once made
        out-of-cage time equal chair time.

        **Deliberately not event-coded** (PI, 2026-09-20, closing S8 open item 8):
        the marks are operator-entered rather than measured, so a hardware timestamp
        would add precision to a number that never had it, and our own log and the
        session directory already carry them. The consequence he accepted is that a
        restart re-asks a person for the departure time.

        **It writes the `departure` row itself** (P4d-2a spec §3), once `welfare` has
        accepted the mark, so a refused departure leaves no row.
        """
        self.welfare.left_cage(at, wall_now=self.wall_now(), confirmed=confirmed)
        self._note("departure", at, by, how)

    def departure_needs_confirmation(self, at: float) -> str | None:
        """What a person must be shown before `left_cage(at)` is called, or `None`.

        **Asked before the mark, never after** (PI, 2026-09-20): `welfare.left_cage`
        refuses a second mark, so an amendment has nowhere to go once the first one
        has landed. It moves nothing, which is what makes asking first safe.

        Here for the reason `left_cage` is: `wall_now()` is this object's seam onto
        the wall clock, and a caller reading `time.time()` for itself would read the
        host clock rather than the session's anchored wall (Ruling 8) -- the two part
        by any adjustment of the host clock since the session was created.
        """
        return self.welfare.departure_needs_confirmation(at, wall_now=self.wall_now())

    def return_needs_confirmation(self, at: float) -> str | None:
        """What a person must be shown before `returned_to_cage(at)`, or `None`.

        Asked through `marks.take_return` by `wlx run`'s terminal return prompt and by
        `wlx taskd`'s page (`EndSession`), the wl-works ELN's two stand-ins (P4d-2b spec
        §6.0, amending P4d-2a spec §10, where the terminal was the one). `wall_now()` is
        this object's seam onto the wall, for the reason
        `departure_needs_confirmation` gives.
        """
        return self.welfare.return_needs_confirmation(at, wall_now=self.wall_now())

    def amend_mark(
        self, what: str, original: float, amended: float, reason: str, by: Actor
    ) -> None:
        """The action that goes with the confirmations above, called through
        `marks.decide_departure` from `wlx run`'s terminal (`cli._settle_departure`) and
        from `wlx taskd`'s page (`marks.page_departure`) -- the two stand-ins `left_cage`
        names.

        Records the amendment and refuses a blank reason or actor; the caller then
        takes the amended value with `left_cage` or `returned_to_cage`, which apply
        every refusal the original would have met. The durable row is the caller's to
        write (`record.welfare_note`) -- see `welfare.amend_mark` for why it is not
        written from inside the welfare-critical file.
        """
        self.welfare.amend_mark(
            what, original=original, amended=amended, reason=reason, by=by
        )

    def returned_to_cage(
        self,
        at: float,
        confirmed: bool = False,
        by: Actor | None = None,
        how: str = "terminal",
    ) -> None:
        """The animal is home. **`at` is a wall-clock instant** (PI, 2026-09-20).

        **Not called by `run()`**, because it is not true when the loop ends: the
        session finishes, then the animal is released, unchaired and walked back,
        and every one of those seconds is inside the limit -- **and since ruling 4
        they are counted**, because the mark is read from the wall rather than from
        the frame clock that stopped with the loop. `welfare` refuses this while the
        animal is still recorded as head-fixed, so it cannot be used to freeze the
        clock mid-session -- release the head, or send a `Stop`.

        **No lock around this any more** (P4d-2a spec §10, Task 8). It ran under
        `_mark_lock` while a console could offer the return from the trial loop's own
        thread and race the terminal for it. **What makes the lock unneeded is one
        caller per process, on one thread, one attempt at a time**, and that still
        holds now the page takes the return again (P4d-2b spec §6.0): in `wlx run`,
        the terminal (`cli._settle_return`, on the main thread; `await_return`, on the
        other, never calls this); in `wlx taskd`, the service's loop
        (`service.Service._end`, one command at a time, on the thread that serves --
        the b3a-1 review's Ruling 2). Both go through `marks.take_return`, and they are
        never in one process, so neither can race the other. `_mark_lock` stays
        removed; a change that takes the return from a second thread in either process
        brings the race, and the lock, back.
        """
        wall_now = self.wall_now()
        # Asked before the mark, deliberately, so there is an answer to decide
        # afterwards whether a `return confirmed` row is owed; `welfare` asks the
        # same question again inside `returned_to_cage`, to refuse an unconfirmed
        # far return.
        far = self.welfare.return_needs_confirmation(at, wall_now)
        self.welfare.returned_to_cage(at, wall_now=wall_now, confirmed=confirmed)
        self._note("returned", at, by, how)
        if far is not None:
            self._note("return confirmed", at, by, how)

    def return_not_recorded(self, why: str, how: str = "wlx run") -> None:
        """Say in the record why the interval was left open (P4d-2a spec §3).

        A process killed outright cannot write this, and then the missing `returned`
        row is the signal; every other way of ending without a return says why.
        """
        self._note("return not recorded", self.wall_now(), None, how, reason=why)

    def head_fixed(self, at: float) -> None:
        """The action S8 §5.2 requires before a `RIG_FIXED` session starts, taken by the
        process and never asked for -- not a console's: by `wlx run` from `cli.main`
        itself, and by `wlx taskd` as it opens a session (`service.Service._open`).

        Event-coded at both ends, because restraint has no hardware line: the codes
        *are* its durable record, and an offline reader recovers chair time from the
        sync box's capture of them rather than from anything of ours that a crash
        took with it. Chair time stopped bounding the session on 2026-09-19; that is
        why it is still recorded.

        **`welfare.head_fixed` refuses the other two deployment kinds** (PI,
        2026-09-20), which is what keeps `4128`/`4129` out of a stream that has no
        head-fixation to record -- the refusal is there rather than here so the one
        rule has one home.

        **`at` is a wall instant, in POSIX seconds** (P4d-2a spec §10), the base the
        out-of-cage marks are in, so chair time and out-of-cage time are two
        intervals on one clock. `wall_now()` is the reading for a mark taken as it
        happens.
        """
        self.welfare.head_fixed(at)
        self.card.emit(self.allocation.code_for("HEAD_FIXED"))

    def head_released(self, at: float) -> None:
        """The closing restraint mark; `at` is a wall instant, as `head_fixed`'s is."""
        self.welfare.head_released(at)
        self.card.emit(self.allocation.code_for("HEAD_RELEASED"))

    # --- the live parameter path ------------------------------------------

    def set(self, name: str, value: float, by: Actor) -> None:
        """The one validated write path, whatever the origin (S8 §3.3).

        **Validated now, applied at the next trial boundary -- every name alike**
        (PI, 2026-09-19). A value is refused at the moment it is offered, so the
        console hears about it while a person is still looking; nothing is assigned
        here, so no trial is ever re-priced under way.

        Two vocabularies, deliberately: a **welfare-bounded** name is checked by
        `bounds.validate` against its ceiling, and an ordinary one against the task's
        own `Param` declaration -- outside its range, by the load-time checks run again
        with the range widened to it, refused only for what breaks the run and otherwise
        accepted with its warnings (`_beyond_range`; the PI, 2026-10-11, XC-352's D2).
        Reward volume is in the first, which is why the console can adjust it and cannot
        exceed it; the first's branch is unchanged by D2. Both then go on `_staged` and
        both are applied by `_apply_staged()` at the top of the pass *after* the one
        that drained them (S8 §3.2: a parameter that changed under a running trial
        makes that trial's record a description of neither value).
        `test_a_queued_commands_staged_value_is_visible_before_it_applies` and
        `test_a_welfare_bounded_change_applies_at_the_next_boundary_like_any_other`
        pin the two halves: trial 0 runs under the old value either way.

        **A welfare-bounded name used to be different, and that is what this fixed.**
        `bounds.set` was called here, as the command was drained, so the new volume
        was live for the trial that ran later in that same pass -- `run()` drains,
        publishes, and only then calls `run_trial` -- while `link.Staged` reported it
        `staged` and the `PARAM_CHANGED` strobe and `parameter_changes.jsonl` row
        landed a pass later still. The ceiling held throughout, so it was never
        over-delivery; it was **fluid attribution off by one trial**, and anyone
        reconciling commanded fluid against that file offline assigned one trial's
        delivery to the wrong value. Deferring costs an operator who has just lowered
        a volume one more trial at the old one, which the PI weighed and chose.
        `bounds.validate` carries the welfare-side account of the same change.

        **`was` is the value before this ITI, not before this row.** Two sets of one
        name in a single drain both record the same `was`, because neither has been
        applied when the second is staged -- so the rows read `0.15 -> 0.30` and
        `0.15 -> 0.20` and the second wins (S9a §8's last-write-wins, both actors
        recorded). A reader must take the last row's `now` for the interval and must
        not chain or sum them; a bounded name is the one where doing so would
        mis-attribute fluid, which is the thing this method was changed to stop.

        **Welfare-critical, the whole method** (`docs/design/architecture.md`, the b2a
        final review): its two type guards are M8 at the session (PI item 4), and
        sending a ceiling's name to `bounds.validate` is what keeps a reward size set
        from the page under its approved ceiling (PI item 3).

        **A reward setting is the third vocabulary** (the reward structure's item 7, approved by
        the PI 2026-12-19; `declarations.is_reward_setting`): a size's multiple, amount, form,
        groups, gap or delay, or a rule's N, K, T or list. Its type guard takes a number or a
        word, and `sizes.check_setting` its own rule -- a task's own amount past the animal's
        maximum refused while the person is looking, and, until the Rust engine (`engine`),
        pulses and a delay above 0 -- then it is staged as a bounded change is, and applied at
        the next boundary (`_apply_staged`, off the list by item 13). A warning it is taken with
        (a multiple that caps its size, a delay past 10 s) is said (`_reward_warned`). **A token
        setting** (`reward:tokens:*`; the reward structure plan's Task 16, the controller's ruling
        F38) is checked against the task's tokens and its `Token`s (`_tokens_declared`): a gain,
        a loss or the every-N count whole from 1, a `Token`'s count whole and of its own sign.
        """
        if is_reward_setting(name):
            if isinstance(value, bool) or not isinstance(value, (int, float, str)):
                raise Exceeded(
                    f"{name!r} is a reward setting and takes a number or a word; {value!r} is "
                    f"not one, so it is refused and the previous value stands"
                )
            warned = _sizes.check_setting(
                self._rewards(), self.spec.bounds, name, value,
                settings=self.reward_settings(), ml_per_dose=self.ml_per_dose(),
                engine=self.engine, **self._tokens_declared(),
            )
            self._staged.append((name, self._reward_value(name), value, by, False))
            self._reward_warned(name, warned, by)
            return

        if name in self.spec.bounds.ceilings:
            # M8 (P4d-2b b2a): a ceiling takes a number. A word reached
            # `bounds._finite` and raised `TypeError` out of this method, which
            # `run()`'s fault handler turned into the end of the session; `True`
            # was accepted as 1.0. Refused here, before `bounds` is asked, with the
            # sentence a console shows.
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise Exceeded(
                    f"{name!r} is a welfare ceiling and takes a number; {value!r} is "
                    f"not one, so it is refused and the previous value stands"
                )
            # Checked here, assigned by `_apply_staged()` -- `bounds.validate` moves
            # nothing. An ordinary parameter's checks below are the same shape.
            self.spec.bounds.validate(name, value)
            self._staged.append(
                (name, self.spec.bounds.value(name), value, by, True)
            )
            return

        declared = self._params().get(name)
        if declared is None:
            raise Exceeded(
                f"{name!r} is not a parameter this task declares, so it is refused "
                f"rather than created; a typo accepted here runs the old value while "
                f"the console shows the new one"
            )
        if not declared.live:
            raise Exceeded(f"{name!r} is declared not live-editable by this task")
        if declared.choices:
            if value not in declared.choices:
                raise Exceeded(f"{name!r} may only be one of {declared.choices}")
        else:
            # M8 (P4d-2b b2a): a numeric parameter takes a number, and a word used
            # to reach `_finite` below and raise `TypeError` instead of this
            # sentence. `bool` is refused although Python counts it as an `int`.
            # A categorical parameter skips the numeric checks: its value is one of
            # its choices, which may be words, and `_finite` raised on those too.
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise Exceeded(
                    f"{name!r} takes a number ({declared.unit}); {value!r} is not "
                    f"one, so it is refused and the previous value stands"
                )
            # **The same hole as the welfare path, on the task's own declaration.**
            # The range check below is two ordered comparisons, and `nan` is
            # `False` against both -- so a declared range accepts a value no range
            # contains. This is not a welfare-critical file and a `nan` fixation
            # window is a broken trial rather than a hurt animal, but it is the
            # identical defect and it enters from the identical place: a console
            # over the wire, or `--set` on a command line. `bounds._finite` is the
            # same guard the ceilings use.
            _finite(f"{name!r}", value)
            low, high = declared.low, declared.high
            if (low is not None and value < low) or (high is not None and value > high):
                # Outside its declared range (the PI, 2026-10-11, XC-352's D2): the load-time
                # checks run again with the range widened to it, refusing only what breaks the
                # run and otherwise accepting its warnings (`_beyond_range`).
                self._beyond_range(name, value, by)
        self._staged.append((name, self.spec.values.get(name), value, by, False))

    def _beyond_range(self, name: str, value: float, by: Actor) -> None:
        """**Since the console settings plan's Task 4 every declared bound is a hard limit** (the
        PI, 2026-11-16, "Hard limits only where impossible"): a value past one is refused here
        first, `past-limit`, saying the limit's reason, and nothing it would warn of is accepted;
        what follows below, the widened checks of XC-352's D2, runs only behind that refusal
        (XC-516).

        **A live value outside its setting's declared range** (the PI, 2026-10-11, XC-352's D2:
        "re-run the load-time checks with the range widened to the new value; accept with a
        warning that the task was not designed for it if nothing breaks; refuse only what would
        break the run (off screen, windows colliding, colors unmakeable), saying what"). The run's
        task, checked again with each range widened to the values outside it -- the session's,
        those offered ahead of this one (`_ahead`: staged, or handed back) and this one
        (`check.beyond_range`) -- in the session's setup, calibration and deployment. **And with
        each condition of the run's plan and each draw in force**
        (engine build C3's spec §11: "Live, `Session._beyond_range` learns conditions and draws"):
        a trial holds its condition's values and its draws over the session's, so each set of
        values outside their ranges a trial can hold with this one is checked too, once
        (`_outside_sets`), each finding it adds naming where it is met. **Refused**, as `Exceeded`
        saying what breaks, when a finding refuses this session's kind; otherwise its warnings are
        accepted by `by` (`warnings.jsonl`, once each) and said on the changes feed, and `set`
        stages the value. **Nothing but `Exceeded` leaves here** (`_command` catches it alone): a
        check that raises, a finding no warning can be made of, or a warning that cannot be
        written, refuses the value. A write that fails part way leaves the warnings written before
        it accepted (`accept`), in `warnings.jsonl` though the value was refused: each says what
        was asked, and is not asked again this session. Run between trials, as the command is
        drained, never in a frame. Not welfare-critical: `set` calls it only for a task's own
        setting, never a ceiling.

        **Its judging is `_beyond_findings`, pure, and its refusals `_beyond_refused`** (the setting
        drawings plan's Task 1), which the judge of a draft asks too (`_judge`); what is left here
        is the acceptance, a real change's alone."""
        found = self._beyond_findings(name, value)
        why = _beyond_refused(name, value, found, self.spec.session_kind)
        if why is not None:
            raise Exceeded(why)
        try:
            entries = of_findings(found)
            new = [entry for entry in entries if entry.key not in self._warnings]
            self.accept(entries, by=by, how="set", run=self.run_index)
        except Exception as broken:  # noqa: BLE001 -- see the docstring
            raise Exceeded(
                f"{name!r} at {value:g} is outside its declared range, and its warning could not "
                f"be recorded ({type(broken).__name__}: {broken}), so it is refused and the "
                f"previous value stands"
            ) from broken
        self._carry(entries)
        at = self.wall_now()
        for entry in new:
            self._feed("warning", by, at, f"{entry.code}: {entry.detail}")

    def _beyond_findings(self, name: str, value: float, *, ahead: tuple | None = None) -> list:
        """**What the load-time checks find, with the range widened to `name` at `value`**
        (`_beyond_range`'s judging; the setting drawings plan's Task 1): `check.beyond_range` over
        each set of values outside their ranges a trial can hold with it (`_outside_sets`), each
        finding once, naming where it is met. **Pure**: it accepts, writes and feeds nothing, so the
        judge of a draft asks it as a real change does (`_judge`). Over what every change offered
        leaves (`_ahead`), or `ahead`, that tuple as `_ahead` gives it, where the judge has a draft's
        values ahead of this one that are not staged. **Nothing but `Exceeded` leaves here**: a
        check that raises refuses the value, saying so. Between trials, never in a frame."""
        ahead = self._ahead() if ahead is None else ahead
        values = {**ahead[0], name: value}
        try:
            seen: list = []
            found: list = []
            for these, places in self._outside_sets(name, values, ahead=ahead):
                for finding in beyond_range(self._task, these, self.allocation,
                                            geometry=self.spec.geometry,
                                            calibration=self.spec.calibration,
                                            deployment=self.spec.deployment):
                    if finding in seen:
                        continue
                    seen.append(finding)
                    found.append(finding if not places else dataclasses.replace(
                        finding, detail=f"{finding.detail} (on the trials of {'; '.join(places)})"))
        except Exception as broken:  # noqa: BLE001 -- see the docstring
            raise Exceeded(
                f"{name!r} at {value:g} is outside its declared range, and the load-time checks "
                f"could not be run again with the range widened ({type(broken).__name__}: "
                f"{broken}), so it is refused and the previous value stands"
            ) from broken
        return found

    def _outside_sets(self, name: str, values: dict, *,
                      ahead: tuple | None = None) -> list[tuple[dict, list[str]]]:
        """**Each distinct set of values outside their ranges a trial of the run can hold, with
        `name` at its value in `values`** (`_beyond_range`; engine build C3's spec §11 and call 27),
        with the places it is met. First `values`, the session's own, with none. Then, for each
        condition of each block of the run's plan (`_played`), its values over them -- but where a
        person holds the setting (`name`, and those held once what is offered applies: `_ahead`),
        whose value stands; a condition's own range is no number, so it is never outside a range
        itself -- and that with each extreme of each draw in force there (`variation.extremes`, as
        a run's start widens it): the block's own or the task's (`variation.in_force`), or the
        condition's own range, each as a live range changed it, applied or offered (`_ahead`), but
        one a person holds. A place reads "block 'b', condition 'c'", and for a draw's extreme ",
        <the draw> at <its extreme>". **Once per
        distinct set** (the outline review's M-11): `check.beyond_range`'s result depends only on
        the values outside their ranges, so a set met in several places is listed once, naming
        each, and one the session's own values already hold names none. Before a run has a plan,
        the session's own alone. Over `_ahead`, or `ahead` as `_beyond_findings` is handed it."""
        declared = self._declared
        _, ahead, ranges, formed = self._ahead() if ahead is None else ahead
        # **A person's draw beats the conditions and the draws, as a held value does**, and is
        # judged at its extremes (the console settings design's §3): its setting takes its first
        # extreme in every set, and each set again at its other.
        formed = {n: form for n, form in formed.items() if n != name}
        held = {name, *ahead, *formed}
        turned = variation.directions(self._task) if formed else frozenset()
        ends = {n: variation.extremes(form, declared.get(n), direction=n in turned)
                for n, form in formed.items()}
        values = {**values, **{n: at[0] for n, at in ends.items() if at}}

        def outside(these: dict) -> frozenset:
            return frozenset((n, v) for n, v in these.items()
                             if n in declared and _outside(declared[n], v))

        def person_drawn(these: dict, where: str) -> list[tuple[dict, str]]:
            prefix = f"{where}, " if where else ""
            return [({**these, n: end}, f"{prefix}a person's draw of {n!r} at {end:g}")
                    for n, at in ends.items() for end in at[1:]]

        own = outside(values)
        sets: dict[frozenset, tuple[dict, list[str]]] = {own: (values, [])}
        for these, place in person_drawn(values, ""):
            which = outside(these)
            if which != own:
                sets.setdefault(which, (these, []))[1].append(place)
        if self._played is None:
            return list(sets.values())
        turned = variation.directions(self._task)
        for block in self._played.blocks:
            draws = variation.in_force(self._task, block)
            for condition in block.conditions:
                given = {**values, **{n: v for n, v in condition.values.items() if n not in held}}
                where = f"block {block.name!r}, condition {condition.name!r}"
                met = [(given, where)]
                for n, (drawn, key) in {**draws, **variation.own_ranges(condition)}.items():
                    if n in held:
                        continue
                    changed = ranges.get(key)
                    drawn = drawn if changed is None else changed
                    met += [({**given, n: end}, f"{where}, {_draw_said(key)} at {end:g}")
                            for end in variation.extremes(drawn, declared.get(n),
                                                          direction=n in turned)]
                met += [extra for these, place in list(met) for extra in person_drawn(these, place)]
                for these, place in met:
                    which = outside(these)
                    if which != own:
                        sets.setdefault(which, (these, []))[1].append(place)
        return list(sets.values())

    def _possible(self, changed: dict | None = None, *, handed: frozenset = frozenset(),
                  ranges: dict | None = None, forms: dict | None = None,
                  shaping: str | None = None) -> str | None:
        """**Whether the run would still hold only trials an animal can get right after a change**
        (engine build C3's spec §9: live, "each change as offered (a value, range, hand-back or
        revert) against every condition of the run's blocks and the draws in force, refused at
        once, naming the conditions it would make impossible"): `check.impossible` over every block
        of the run's plan (`_played`), with the change over what the run will hold once all offered
        ahead of it applies (`_ahead`) -- its values with those staged over them (a ceiling's left
        out) and each setting handed back at the run's own, the names a person holds beating
        conditions and draws, and the draws changed live, applied or offered. The change:
        - `changed`, values a person would hold, `{name: value}`;
        - `handed`, names handed back, each to the run's own value (`_run_values`; absent where
          the run has none) and no longer held;
        - `ranges`, draws changed, keyed as `variation.in_force` keys them, a `Distribution`
          replacing the one in force and `None` restoring the one declared;
        - `forms`, a person's draws given, by name (`_form`; the console settings build), each no
          longer held as a value, judged by what it can give over the conditions and the draws
          as a held value beats them (`check.impossible`'s `forms`). A value a person gives, or a
          hand-back, ends a setting's draw.

        **And the trials that keep a `same` value** (the controller's ruling of 2026-10-30 on the
        engine C3 plan's fuzz, seed 810, under the PI's Q10): a repeat takes the value its original
        drew for a setting declared `same`, whatever range is in force since (`_kept`), so each
        trial waiting to be shown again is judged with the values it keeps (`_kept_trials`); and
        while trials run, the next trial is drawn before what is offered applies, from the draws
        applied now, and a repeat of it would keep those, so the change is judged with each `same`
        draw it changes as applied now too. Paused, the session applies what is offered before it
        draws again, so it is not. A finding met twice is said once; one met only in such a trial
        says how to proceed -- clear the waiting trial, switch drumming off or pause, then make the
        change (the C3 plan's science review, M-3).

        **And the full task, where the training switch will be at it** (`shaping`, else what all
        offered leaves, `_shaping_ahead`; the console settings design's §8): its block as it plays
        (`_full_judged`), beside the plan's, which the run goes back to.

        **And each special kind whose percentage the change leaves above 0** (`check.impossible`'s
        `specials="set"`; TSK-69 revised by the pop-out revision's Task 4): a kind at 0 is drawn on
        no trial, so it blocks nothing, and raising its percentage is judged when it is set.

        Called once per change (`_impossible`, `_hand_back`, `_range`, `_shaping`, and `_revert`
        for the whole of a revert at once): `check.impossible` judges each distinct combination
        once.
        Returns the reason a change is refused -- the conditions it would make impossible, as
        `"block: condition"`, then for each the values and the fix -- or `None`. **It never raises**
        (the C3 plan's call 26, "the live refusal fails closed"): a check that raises, or no run's
        plan to judge, is the reason, saying the check could not run, so the change is refused,
        never the session. Run between trials, never in a frame."""
        try:
            values, held, drawn, formed = self._ahead()
            for name in handed:
                held.discard(name)
                formed.pop(name, None)
                if name in self._run_values:
                    values[name] = self._run_values[name]
                else:
                    values.pop(name, None)
            for name, value in (changed or {}).items():
                values[name] = value
                held.add(name)
                formed.pop(name, None)
            for name, form in (forms or {}).items():
                formed[name] = form
                held.discard(name)
            drawn.update(ranges or {})
            kept = self._kept_trials()
            blocks = [*self._played.blocks, *kept]
            found = impossible(self._task, self._played.blocks, values, held=frozenset(held),
                               ranges=drawn, forms=formed, specials="set")
            if (self._shaping_ahead() if shaping is None else shaping) == "full":
                made = self._full_judged()
                if made is not None:
                    block, base = made
                    found += [finding for finding in impossible(
                        self._task, [block],
                        {**values, **{n: v for n, v in base.items() if n not in held}},
                        held=frozenset(held), ranges=drawn, forms=formed, specials="set")
                        if not _among(finding, found)]
            waiting = impossible(self._task, kept, values, held=frozenset(held), ranges=drawn,
                                 forms=formed, specials="set")
            if self.paused_at is None:
                # The next trial is drawn before what is offered applies, from the draws applied
                # now, and a repeat of it keeps its `same` values under the change: judged so too.
                applied = {key: draw for key, (draw, _) in self._ranges.items()}
                before = {key: applied.get(key) for key, draw in drawn.items()
                          if draw != applied.get(key)
                          and (draw if draw is not None else applied[key]).repeat == SAME}
                if before:
                    waiting += impossible(self._task, blocks, values, held=frozenset(held),
                                          ranges={**drawn, **before}, forms=formed,
                                          specials="set")
            waiting = [finding for at, finding in enumerate(waiting)
                       if finding not in found and finding not in waiting[:at]]
            if not found and not waiting:
                return None
            named = ", ".join(dict.fromkeys(subject for finding in found + waiting
                                            for subject in finding.subjects))
            said = "; ".join(finding.detail for finding in found + waiting)
            if waiting:
                # How to proceed (the C3 plan's science review, M-3).
                said += ("; a trial waiting to be shown again, or the next one drawn before the "
                         "change applies, keeps the value it drew for a setting declared same: "
                         "clear the waiting trial, switch drumming off or pause, then make the "
                         "change")
            return (f"it would leave trials no animal can get right, in {named} ({IMPOSSIBLE}): "
                    f"{said}")
        except Exception as broken:  # noqa: BLE001 -- see the docstring
            return (f"the check for trials no animal can get right could not be run "
                    f"({type(broken).__name__}: {broken})")

    def _impossible(self, name: str, value: object, by: Actor | None = None) -> None:
        """**The live refusal of a value no animal can get right with** (engine build C3's spec §9;
        the PI, 2026-10-30, Q10, "Refuse in file and live"). `_command`'s one line ahead of `set`
        calls it with the value a console offers (the C3 spec's §14 item 2, approved for the
        design, "Approve all four", 2026-10-30), and it raises `Exceeded` with `_possible`'s
        reason, which the listed `except` line turns into a refusal on the feed, as it does
        `set`'s. `set` is then never reached: nothing is staged, and a value outside its range
        refused here writes no warning (`_beyond_range`; the outline review's I-1).

        **It leaves to `set` all that `set` refuses**, so each is refused by `set`'s own sentence,
        as it always was: a ceiling's name, never judged here, so a reward size never passes
        through this check, even where a task declares a setting of its name; a name the task does
        not declare, or declares not live-editable; a choice the setting does not offer; and for a
        setting of numbers, a value that is no finite number. **Nothing but `Exceeded` leaves
        here, but what `set` raises on the same value**: it asks what `set` asks first, in the same
        order, so an int too large for a float, handed to `set` in this process, raises
        `OverflowError` here as it does in `set`, and ends the session as a fault, as it did
        before this line. A check that raises refuses the value (`_possible`). Run between trials,
        as the command is drained, never in a frame. Not welfare-critical: the line calling it
        is.

        **And the layout at what it leaves** (`_laid_out`; the console settings design's §4), a value
        inside its declared range: one off the field is refused here, and the warnings it newly
        gives are accepted by `by`, who sent it, and said on the feed. A value past a bound is
        left to `set`, which refuses it (`past-limit`), so it writes no warning here.

        **And a whole setting given a fraction** (`Param.whole`; the console interface design's goal
        6; telemetry schema 23), refused here ahead of its bounds, never in `set`."""
        declared = self._value_faults(name, value)
        if declared is None:
            return
        why = self._possible({name: value})
        said = _shown(value, declared.choices) if declared.choices else f"{value:g}"
        if why is not None:
            raise Exceeded(f"{name!r} at {said} is refused, and the previous value stands: {why}")
        if declared.choices or not _outside(declared, value):
            try:
                self._laid_out({name: value}, by=by)
            except Exceeded as refused:
                raise Exceeded(f"{name!r} at {said} is refused, and the previous value stands: "
                               f"{refused}") from refused

    def _value_faults(self, name: str, value: object) -> Param | None:
        """**What `_impossible` refuses of a value on its own**, before the run is judged with it
        (`_possible`, `_laid_out`): a whole setting given a fraction, a pool naming no pairing, a
        luminance the panel cannot show, each `Exceeded` with its sentence. Returns the setting's
        declaration to judge it further, or `None` where it is left to `set`, unjudged -- a
        ceiling's name, a name the task does not declare or not live, a choice it does not offer,
        and for a setting of numbers a value that is no finite number -- so `set` refuses each by
        its own sentence. What an apply of several asks of each of its values, judging the run once
        with all of them (`_apply_many`). Between trials, never in a frame."""
        if name in self.spec.bounds.ceilings:
            return None
        declared = self._params().get(name)
        if declared is None or not declared.live:
            return None
        if declared.choices:
            if value not in declared.choices:
                return None
        elif (isinstance(value, bool) or not isinstance(value, (int, float))
              or not math.isfinite(value)):
            return None
        elif declared.whole and not float(value).is_integer():
            # **A whole setting given a fraction** (`Param.whole`; the console interface design's
            # goal 6, the PI: "for necessary whole numbers ... there should not be a decimal
            # option"; its plan's Review Focus 5: by paste or a hand-made POST), refused here, as
            # the design's non-goal places it, never in `set`. Ahead of its bounds: 4.5 objects is
            # no count at all, whatever its range.
            raise Exceeded(
                f"{name!r} at {value:g} is refused, and the previous value stands: {name} is a "
                f"whole number of {declared.unit}, and {value:g} is not one")
        pool = self._task.pool if self._task is not None else None
        if pool is not None and name == pool.setting and pool.unpooled(value) is not None:
            # **A pool naming no pairing** (`task.Pool`; the pop-out search build's Task 5; the
            # plan's Review Focus 5: "an empty pool is refused with a sentence before the next
            # trial"), as the load and a run's start refuse it (`check.unpooled`).
            raise Exceeded(f"{name!r} at {value:g} is refused, and the previous pool stands: "
                           f"{pool.unpooled(value)}")
        if self._task is not None:
            # **A luminance the panel cannot show the color set at, not even its apex** (XC-494;
            # the PI's "warnings over refusals": the load only warns of it), refused as the value
            # it is, naming the panel's reachable top (`check.unshowable`).
            dark = unshowable(self._task, {name: value}, self.spec.calibration)
            if dark:
                raise Exceeded(f"{name!r} at {value:g} is refused, and the previous value stands: "
                               f"{dark[0][1]}")
        return declared

    def _laid_out(self, changed: dict | None = None, *, handed: frozenset = frozenset(),
                  ranges: dict | None = None, forms: dict | None = None, shaping=None,
                  by: Actor | None) -> None:
        """**The layout at what the run will hold after a change** (the console settings design's
        §4: "warnings come from the layout actually set, recomputed whenever a value changes"; the
        plan's Review Focus 3), composed as `_possible` composes it -- what all offered ahead of it
        leaves (`_ahead`), with `changed` values a person holds, `handed` names handed back,
        `ranges` draws changed by key and `forms` a person's draws -- and judged by the layout
        checks (`check.laid_out`) for each block and condition of the run's plan and each draw's,
        staircase's and person's draw's two ends (`_layouts`). **Compared with the layout at the
        values in force** (`_laid`, made once for each boundary that applies a change): **a new
        finding that refuses this session's kind** -- a stimulus off the field -- **is `Exceeded`**,
        naming it, so the change is refused with the sentence and nothing staged; **each new
        warning is accepted by `by`** (`accept(..., how="set")`, `warnings.jsonl`, once each) and
        said on the changes feed. New is a finding met at no value in force, about something new
        (`check._among`): a raised set size that crowds the array is new, lowering it again is not.

        Called from `_impossible` (a value, ahead of `set`), `_range`, `_form`, `_hand_back` and
        `_revert`, each after `_possible` passes, so a change refused as impossible writes no
        layout warning; the console settings plan's Tasks 7 and 10 call it too. **`shaping`, the
        training switch's position** (`_shaping`; the console settings design's §8), else what all
        offered leaves (`_shaping_ahead`): at `"full"` the full task's block is laid out beside the
        plan's (`_full_judged`). **Nothing but `Exceeded` leaves here**: a check that raises, or a warning that
        cannot be written, refuses the change. Between trials, never in a frame. Not
        welfare-critical: no reward size is a task setting, so none is laid out.

        **Its composition and comparison are `_layout_change`, pure** (the setting drawings plan's
        Task 1), which the judge of a draft asks too (`_judge`); what is left here is the refusal
        and the acceptance, a real change's alone."""
        if self._task is None:
            return
        change = self._layout_change(changed, handed=handed, ranges=ranges, forms=forms,
                                     shaping=shaping)
        if change.refusing:
            raise Exceeded(_layout_refused(change.refusing))
        new = list(change.new)
        if not new:
            return
        try:
            entries = of_findings(new)
            fresh = [entry for entry in entries if entry.key not in self._warnings]
            self.accept(entries, by=by, how="set", run=self.run_index)
        except Exception as broken:  # noqa: BLE001 -- see the docstring
            raise Exceeded(f"the layout's warning could not be recorded "
                           f"({type(broken).__name__}: {broken})") from broken
        self._carry(entries)
        at = self.wall_now()
        for entry in fresh:
            self._feed("warning", by, at, f"{entry.code}: {entry.detail}")

    def _layout_change(self, changed: dict | None = None, *, handed: frozenset = frozenset(),
                       ranges: dict | None = None, forms: dict | None = None,
                       shaping=None) -> LayoutChange:
        """**What a change does to the layout, judged and written nowhere** (`_laid_out`'s
        composition and comparison; the setting drawings plan's Task 1): the layout at what the run
        will hold after it, composed as `_laid_out` says, compared with the layout at the values in
        force (`_laid`, which this fills where it is unmade, as a real change does). `new`, each
        finding met at no value in force about something new, as `_laid_out` judges it; `refusing`,
        those of them refusing this session's kind; and **`cleared`, each finding in force whose
        cause the change takes away**: no finding of the change's layout has its code and one of its
        subjects (one about nothing: its code). A finding's words carry its numbers, so its words
        alone would say a set size lowered from 12 to 4 on a ring where 4 still crowd the array
        clears the 12's sentence; it clears nothing, since the array still crowds ("Would clear" is
        read as "this warning goes away"; the controller's ruling of 2026-11-24). **Pure**: it
        accepts, writes and feeds nothing, so the judge of a draft asks it as a real change does.
        Nothing for a session with no task yet. **Nothing but `Exceeded` leaves here**: a check that
        raises is `Exceeded` saying the layout could not be judged. Between trials, never in a
        frame."""
        if self._task is None:
            return LayoutChange((), (), ())
        try:
            self._in_force_laid()
            values, held, drawn, formed = self._ahead()
            for name in handed:
                held.discard(name)
                formed.pop(name, None)
                if name in self._run_values:
                    values[name] = self._run_values[name]
                else:
                    values.pop(name, None)
            for name, value in (changed or {}).items():
                values[name] = value
                held.add(name)
                formed.pop(name, None)
            for name, form in (forms or {}).items():
                formed[name] = form
                held.discard(name)
            drawn.update(ranges or {})
            found = self._layouts(values, held, drawn, formed,
                                  shaping=self._shaping_ahead() if shaping is None else shaping)
            known = {(finding.code, subject) for finding in self._laid
                     for subject in finding.subjects}
            new = [finding for finding in found if not _among(finding, self._laid)
                   and (not finding.subjects
                        or any((finding.code, subject) not in known
                               for subject in finding.subjects))]
            met = {(finding.code, subject) for finding in found for subject in finding.subjects}
            unsubjected = {finding.code for finding in found if not finding.subjects}
            cleared = [finding for finding in self._laid
                       if (finding.code not in unsubjected if not finding.subjects
                           else not any((finding.code, subject) in met
                                        for subject in finding.subjects))]
        except Exceeded:
            raise
        except Exception as broken:  # noqa: BLE001 -- see the docstring
            raise Exceeded(f"the layout it leaves could not be judged ({type(broken).__name__}: "
                           f"{broken})") from broken
        refusing = [finding for finding in new if finding.refuses(self.spec.session_kind)]
        return LayoutChange(tuple(new), tuple(cleared), tuple(refusing))

    def _in_force_laid(self) -> list:
        """**The layout at the values in force** (`_laid`), made where it is unmade: the session's
        values, those a person holds, the ranges and draws changed and the training switch's
        position (`_layouts`). `_layout_change` compares a change with it; the run's first
        boundary makes it (`_publish`), so a draft's judge does not. What a check raises leaves
        here, `_laid` unmade. Between trials, never in a frame."""
        if self._laid is None:
            self._laid = self._layouts(
                dict(self.spec.values), set(self._edited),
                {key: draw for key, (draw, _) in self._ranges.items()}, dict(self._forms),
                shaping=self._shaped)
        return self._laid

    def _carry(self, entries: list) -> None:
        """**The warnings a box command's change will carry** (`Staged.warnings`; telemetry schema
        23): each accepted entry's `code: detail`, gathered while a box command is judged
        (`_warned_now`, `_answering_for`), each once; nothing outside one."""
        if self._warned_now is None:
            return
        for entry in entries:
            said = f"{entry.code}: {entry.detail}"
            if said not in self._warned_now:
                self._warned_now.append(said)

    def _layouts(self, values: dict, held: set, drawn: dict, formed: dict,
                 shaping: str = "on") -> list:
        """**The layout's findings over what a run holds** (`_laid_out`): `values` with, for each
        block and condition of the run's plan (`_played`; the session's own values alone before a
        run has one), its condition's values over them but where a person holds the setting or
        draws it (`held`, `formed`), and each setting a draw gives judged over its two ends
        (`variation.extremes`, a `(least, most)` span the checks reason over whole,
        `check.at_values`): the block's own draw or the task's, or the condition's own range, each
        as `drawn` changed it (`None` restoring the one declared); the block's staircase's levels
        (`check._staircase_levels`); and a person's draw (`formed`), which beats them all. **With
        `shaping` `"full"`, the full task's block too** (`_full_judged`), its pool's value over
        the values. **With `held`, a look a person holds on the pool's colors** is judged against
        each ticked pairing (`check._held_one_color`, `pairing-one-color`). **Once per
        distinct set of values**; a finding met in several places is listed once, naming the
        first. Before a run has a plan, the session's own values alone, naming none. Timings are
        counted in this session's frames (`SessionSpec.frame_period`; XC-505's warning). **And two
        objects whose looks the pool swaps** (`check.pool_swaps`, `pool-swaps-at-two-objects`;
        XC-475, the PI's "Check the actual settings, warn"), over the same blocks at what the run
        will hold, each staircase read at those values, so a change that brings it about is warned
        as any layout warning is (`_laid_out`) and goes through."""
        task, declared = self._task, self._declared
        turned = variation.directions(task)

        def span(form, name: str):
            ends = variation.extremes(form, declared.get(name), direction=name in turned)
            return None if not ends else (min(ends), max(ends)) if len(ends) > 1 else ends[0]

        base = dict(values)
        # **A size scaled by eccentricity** is judged at each object's own size (`check.laid_out`,
        # its `fixed` the value the setting holds beneath the scaling; the console settings
        # design's §5).
        fixed = {name: values.get(name) for name, form in formed.items()
                 if isinstance(form, Scaled)}
        for name, form in formed.items():
            at = form if isinstance(form, Scaled) else span(form, name)
            if at is not None:
                base[name] = at
        # The session's own values alone before a run has a plan; a run's trials each hold their
        # block's and condition's, so the places are those.
        places: list[tuple[dict, str]] = [(base, "")] if self._played is None else []
        judged = [(block, {}) for block in (self._played.blocks if self._played is not None
                                            else ())]
        if shaping == "full":
            made = self._full_judged()
            if made is not None:
                judged.append(made)
        for block, own in judged:
            draws = variation.in_force(task, block)
            staircase = block.staircase
            for condition in block.conditions:
                given = {**base, **{n: v for n, v in own.items() if n not in held},
                         **{n: v for n, v in condition.values.items()
                            if n not in held and n not in formed}}
                for name, (draw, key) in {**draws, **variation.own_ranges(condition)}.items():
                    if name in held or name in formed:
                        continue
                    changed = drawn.get(key)
                    at = span(draw if changed is None else changed, name)
                    if at is not None:
                        given[name] = at
                if (staircase is not None and staircase.setting not in held
                        and staircase.setting not in formed):
                    levels = [level for level in _staircase_levels(staircase, declared)
                              if isinstance(level, (int, float)) and not isinstance(level, bool)
                              and math.isfinite(level)]
                    if levels:
                        given[staircase.setting] = (min(levels), max(levels))
                places.append((given, f"block {block.name!r}, condition {condition.name!r}"))
        asked: dict = {}
        found: list = []
        for these, where in places:
            key = tuple(sorted((name, repr(value)) for name, value in these.items()))
            if key in asked:
                continue
            asked[key] = True
            for finding in laid_out(task, these, allocation=self.allocation,
                                    geometry=self.spec.geometry,
                                    calibration=self.spec.calibration,
                                    deployment=self.spec.deployment, fixed=fixed,
                                    held=frozenset(held),
                                    frame_period=self.spec.frame_period,
                                    fixation_codes=self.spec.lane is None):
                if any(_among(finding, [one]) for one, _ in found):
                    continue
                found.append((finding, where))
            for finding in (() if self.layout_also is None else self.layout_also(task, these)):
                if any(_among(finding, [one]) for one, _ in found):
                    continue
                found.append((finding, where))
        # **Two objects whose looks the pool swaps** (XC-475; the PI, 2026-12-03, "Check the
        # actual settings, warn"): over the blocks judged above -- the plain run's one before a run
        # has a plan -- at what the run will hold, each block's staircase read there, never over
        # its settings' declared ranges (`check.pool_swaps`). Each finding names its own block.
        plain = [] if self._played is not None else [
            (Block("session", [Condition("session", {}, target=1)]), {})]
        for block, own in plain + judged:
            for finding in pool_swaps(task, [block],
                                      {**values, **{n: v for n, v in own.items() if n not in held}},
                                      held=frozenset(held), ranges=drawn, forms=formed,
                                      specials="set"):
                if not any(_among(finding, [one]) for one, _ in found):
                    found.append((finding, ""))
        return [finding if not where else dataclasses.replace(
                    finding, detail=f"{finding.detail} (on the trials of {where})")
                for finding, where in found]

    def _offered(self) -> list:
        """**Every change offered and not yet applied, in the order offered**: each value staged
        (`_staged`'s `(name, was, now, by, bounded)`, as `set` stages it) and each hand-back and
        live range pending (`_pending`), each pending act after the values staged before it was
        offered (`Pending.after`) and ahead of those staged after it. What `_apply_staged` applies
        and `_after_service_run` drops, and what a change offered now is judged over (`_ahead`)."""
        return [offer for offer, _ in self._offered_acts()]

    def _offered_acts(self) -> list[tuple[object, int | None]]:
        """**`_offered`'s changes, each with the act it belongs to** (engine build C3's spec §8):
        a revert's (`_revert`) -- for a value it staged, from `_acts` by the value's place in
        `_staged`; for a hand-back or a range it offered, its `Pending.act` -- or `None` for a
        change offered on its own, an act of its own. A revert offers all its changes at once,
        its hand-backs and ranges ahead of its values, so they stand together here. What
        `_apply_staged` gives change ids by, and `_after_service_run` says a dropped revert by."""
        offered: list = []
        waiting = list(self._pending)
        for at, row in enumerate(self._staged):
            offered += [(pending, pending.act) for pending in waiting if pending.after <= at]
            waiting = [pending for pending in waiting if pending.after > at]
            offered.append((row, self._acts.get(at)))
        return offered + [(pending, pending.act) for pending in waiting]

    def _ahead(self) -> tuple[dict, set, dict, dict]:
        """**What the run will hold once every change offered applies** (`_offered`, in its
        order), which a change offered now is judged over (`_possible`, `_beyond_range`,
        `_outside_sets`), so one offered after another in the same drain meets it: its values
        (`spec.values`) with each staged over them (a ceiling's left out: no task setting holds
        it) and each setting handed back at the run's own (`_run_values`, absent where the run has
        none); the names a person will hold (`_edited` and those staged, less those handed back);
        and the draws changed live, by key (`variation.in_force`'s), each to its distribution, or
        to `None` where a pending range restores the one declared (`_ranges`, their change ids
        left out); and **the settings a person's draw will give**, by name, each to its draw
        (`_forms`; the console settings build): a form offered gives it and ends its hold, a value
        or a hand-back ends its draw. Between trials, never in a frame."""
        values = dict(self.spec.values)
        held = set(self._edited)
        ranges: dict = {key: draw for key, (draw, _) in self._ranges.items()}
        forms: dict = dict(self._forms)
        for act in self._offered():
            if not isinstance(act, Pending):
                name, _, now, _, bounded = act
                # A reward setting, like a ceiling, is no task setting a person holds (REW-11).
                if not bounded and not is_reward_setting(name):
                    values[name] = now
                    held.add(name)
                    forms.pop(name, None)
            elif act.kind == "hand_back":
                held.discard(act.name)
                forms.pop(act.name, None)
                if act.name in self._run_values:
                    values[act.name] = self._run_values[act.name]
                else:
                    values.pop(act.name, None)
            elif act.kind == "form":
                held.discard(act.name)
                forms[act.name] = act.form
                if act.name in self._run_values:
                    values[act.name] = self._run_values[act.name]
                else:
                    values.pop(act.name, None)
            elif act.kind == "shaping":
                # The training switch moves no value (`_shaping_ahead` reads it).
                continue
            else:
                ranges[act.key] = act.draw
        return values, held, ranges, forms

    def _kept_trials(self) -> list[Block]:
        """**Each trial waiting to be shown again, with the `same` values it keeps**
        (`Scheduler.waiting_conditions`, `_kept`), as `_possible` judges it (the controller's
        ruling of 2026-10-30 on the engine C3 plan's fuzz, seed 810, under the PI's Q10): a
        repeat, a drum's try or a trial again at once takes the value its original drew for each
        setting declared `same` (`_draw`), whatever range is in force since, so a change judged
        against the draws in force alone could leave it with no answer an animal can give. Each as
        a block of the open block's type holding the trial's condition with those values given,
        which `check.impossible` judges as it judges a condition's -- a value a person holds
        beating them -- and names by the condition; one that keeps none is judged as its
        condition is. `[]` where none waits, or before a run."""
        scheduler = self._scheduler
        if scheduler is None:
            return []
        block = scheduler.block
        conditions = {condition.name: condition for condition in block.conditions}
        found: list = []
        for number, name in sorted(scheduler.waiting_conditions.items()):
            condition = conditions[name]
            draws = {**variation.in_force(self._task, block), **variation.own_ranges(condition)}
            kept = {setting: value for setting, (value, _, _) in self._kept.get(number, {}).items()
                    if setting in draws and draws[setting][0].repeat == SAME}
            found.append(dataclasses.replace(block, factorial=None, conditions=[
                dataclasses.replace(condition, values={**condition.values, **kept})]))
        return found

    @property
    def task(self) -> str | None:
        """The task of the run in progress or the last run, or `None` before any (P4d-2b
        spec §6.3). The run a `SessionSpec` describes counts before it starts."""
        if self._run is not None:
            return self._run.task
        return self.spec.task or None

    @property
    def performance(self) -> _link.Performance:
        """The strip's four levels (session-levels spec §5): the session's, and while a
        run goes its task's, its own and its open block's, read from `_levels` and the
        run's tally."""
        levels = self._levels
        session = _counts(levels.session_tally)
        if self.phase != "running" or levels.task is None:
            return _link.Performance(session, None, None, None, None, None, None, None, None)
        open_block = levels.block_tally is not None
        return _link.Performance(
            session=session,
            task=_counts(levels.task_tallies[levels.task]),
            run=_counts(self._tally),
            block=_counts(levels.block_tally) if open_block else None,
            task_name=levels.task,
            runs_of_task=levels.task_runs[levels.task],
            run_in_session=levels.runs,
            block_in_session=levels.blocks if open_block else None,
            block_type=self._scheduler.block.name if open_block else None,
        )

    @property
    def staged(self) -> tuple:
        """Every change accepted and not yet applied, in the order offered (`_offered_acts`):
        `(name, was, now, by, bounded, kind, overrides, hands_back, to, cid, warnings)`, the exact
        shape `link.Telemetry.of` reads
        to build its `Staged` rows (telemetry schema 19; engine build C3's spec §6). **`cid` and
        `warnings`** (schema 23): the command id the page made for the press that staged it, and
        the warnings judging it gave (`_answered`), `None` and none for a change sent without one.

        - **A value staged** (`_staged`, as `set` stages it): its `was` and `now`; `kind` `set`, or
          `revert` where a revert staged it (`_acts`).
        - **`hands_back`**: true for every hand-back offered, a button's or a revert's, which
          `kind` alone cannot say of a revert's (telemetry schema 19, fix round 1). Beside it, `to`,
          where it goes (`Pending.to`: `conditions`, `draw` or `run`), empty for any other row.
        - **A hand-back offered** (`_pending`): the person's value, then the run's own where the
          run takes the setting back, else `None`, the open block's conditions or its draw giving
          it again; `kind` `hand_back`, or `revert`.
        - **A live range offered** (`_pending`): the draw before and after it, in the rig's words
          (`variation.words`), a range offered ahead of it on the same draw counted; `kind`
          `range`, or `revert`. No direction's range is ever offered (XC-445), so none is said
          from 0 to 360 here.
        - **A person's draw offered** (`_pending`, kind `form`; the console settings build): what
          gave the setting before it -- a draw of a person's offered or applied ahead of it, else
          the value a person holds or the run's, else none where a draw or the conditions gave it
          -- and the new draw, each a draw in the rig's words; `kind` `form`, or `revert`. It
          overrides the conditions a value would. A hand-back of a setting a person's draw gives
          says that draw as its `was`.
        - **`overrides`**, what a value will override from the next trial, named **before it
          applies** (TSK-19; the C3 spec §6: "today only the applied line on the feed does"):
          every condition of the run's plan that sets or draws the setting (`_overrides`); none
          for a ceiling (a reward size, though a task setting and a condition share its name) or
          a hand-back, which override no condition, and none before a run, when no plan is
          played. **For a person's range**, the blocks of the run's plan it reaches
          (`_reaches`; the C3 plan's science review, M-2); none for a revert's, which puts back a
          range the run held.

        **"Not yet applied" is true of every row, bounded or not** (PI, 2026-09-19).
        It was true of only the ordinary ones until then: a bounded row's value had
        already been moved on the ceiling by `set()` and was live for the trial that
        ran later in the same pass, while this property's name said otherwise on
        every attached console. `bounded` now says which *vocabulary* the name
        belongs to -- a welfare ceiling or the task's own `Param` -- and no longer
        says anything about when it lands.

        The public face of `_staged` and `_pending`. `link.py` reaches `Session` only through its
        declared surface, never a private attribute -- this is what makes that true
        rather than merely stated.
        """
        ranges = {key: draw for key, (draw, _) in self._ranges.items()}
        forms = dict(self._forms)
        rows = []
        # What each row answers (telemetry schema 23), one for each, in order: a value staged's
        # by its place in `_staged` (`_answers`), an offer's its own (`Pending.cid`).
        answered: list = []
        place = 0
        for offer, act in self._offered_acts():
            if not isinstance(offer, Pending):
                answered.append(self._answers.get(place, (None, ())))
                place += 1
            else:
                answered.append((offer.cid, offer.warnings))
            if not isinstance(offer, Pending):
                name, was, now, by, bounded = offer
                forms.pop(name, None)
                rows.append((name, was, now, by, bounded, "set" if act is None else "revert",
                             () if bounded else self._overrides(name), False, ""))
                continue
            kind = offer.kind if act is None else "revert"
            if offer.kind == "shaping":
                # The training switch (the console settings design's §8): its two positions.
                rows.append(("shaping", offer.was, offer.now, offer.by, False, kind, (), False, ""))
                continue
            unit = self._declared[offer.name].unit if offer.name in self._declared else ""
            if offer.kind == "hand_back":
                ended = forms.pop(offer.name, None)
                was = offer.was if ended is None else variation.words(ended, unit)
                rows.append((offer.name, was, offer.now, offer.by, False, kind, (), True,
                             offer.to))
                continue
            if offer.kind == "form":
                before = forms.get(offer.name)
                forms[offer.name] = offer.form
                was = (variation.words(before, unit) if before is not None
                       else None if isinstance(offer.was, dict) else offer.was)
                rows.append((offer.name, was, variation.words(offer.form, unit), offer.by, False,
                             kind, () if act is not None else self._overrides(offer.name), False,
                             ""))
                continue
            declared, unit = self._declared_draw(offer.key), self._declared[offer.name].unit
            before = ranges.get(offer.key)
            ranges[offer.key] = offer.draw
            rows.append((
                offer.name, variation.words(declared if before is None else before, unit),
                variation.words(declared if offer.draw is None else offer.draw, unit),
                offer.by, False, kind, () if act is not None else self._reaches(offer.key),
                False, ""))
        return tuple(row + answer for row, answer in zip(rows, answered, strict=True))

    @property
    def recent_outcomes(self) -> tuple:
        """The last `link.RECENT_OUTCOMES` outcome strings, oldest first -- the public
        face of `_recent`, for the reason `staged` is public."""
        return tuple(self._recent)

    @property
    def controls(self) -> tuple:
        """The recent control events a console's changes feed lists, as `(kind, by,
        at, said)`, oldest first (P4d-2b spec §5.1), each of a kind `link.Control` lists --
        `stop`, `pause`, `resume`, `mark`, `note`, `set` (a staged setting applied), a hand-back,
        a live range or a revert's change applied (engine build C3), and the rest. `at` is the
        session's anchored clock; `said` is the sentence a console shows after the kind. The
        public face of `_controls`, for the reason `staged` is public; the session record keeps
        every one."""
        return tuple(self._controls)

    @property
    def parameters(self) -> tuple:
        """Every settable value a console shows, as `(name, unit, low, high, value, bounded,
        choices, source, conditions, draw, numbers, switch, shape, profile, why, gives, color)` --
        `color` a color setting's card (`_color_card`; telemetry schema 22), then `section` (`task.section_of`; a ceiling's is `CEILINGS`) and `changed` (differs from the task's start) -- the shape `link.Telemetry.of`
        builds its `ParamRow`s from (P4d-2b spec §3: "the parameter row is generated from it"),
        **then what its box needs** (telemetry schema 23): `whole`, `step` (`task.step_of`; a
        ceiling's its unit's), `start`, `label`, `help`, `group` (its group's title, `None`),
        `percent`, `members` (the pool's setting's pairings, `pool_members`, else `None`), and
        `applied` and `warned`, the change in force on it (`_in_force`).
        `choices` is the setting's own, empty for a ceiling: they say whether a pair it holds is a
        position (schema 18, XC-401's fix round, M2; `review.declares_position`).

        **Where each value comes from** (telemetry schema 19; engine build C3's spec §6: "each
        setting's card says where its value comes from (task, run, conditions, a draw and its
        range, or a person) and which conditions set or draw it"), read while a run goes, as its
        open block plays: `source` (`_source`); `conditions`, every condition of the run's plan
        that sets or draws it (`_overrides`); `draw`, the open block's draw of it, its own or the
        task's (`variation.in_force`) -- none where every condition of the block draws it from
        its own range, which wins (`_own_range`) -- a range changed live in force (`_ranges`), in
        the rig's words (`variation.words`, a direction's from 0 to 360), said while a person holds
        it too, since a hand-back gives it back to that draw; and `numbers`, that draw's numbers a
        person may change live (`variation.numbers`), `None` for a setting declared not live and for
        one placing a direction (`variation.directions`), whose ranges `_range` refuses. **The
        timing switch** (telemetry schema 22; the console settings design's §3): `switch`,
        `"drawn"` on a live setting in seconds, whose card is fixed or drawn (`_form`), else
        `None`; and `shape`, the shape in force for its drawn side (`variation.shaped`) -- a
        person's draw (`_forms`, `by` `"person"`), else the open block's draw of it as `draw` is
        read, a range changed live included (`by` its key's scope, `"block"` or `"task"`) -- `None`
        where neither gives it, and for a direction. Between runs, and before the first, none of
        them, as for a ceiling: `None`, `()`, `None`, `None`, `None`, `None`. Read between trials,
        never in a frame.

        The task's own `Param` declarations first, in declaration order, each with
        its value in `spec.values` (`None` when nobody set it); then every welfare
        ceiling a console could stage through `set`, bounded, over `[0, maximum]` --
        a ceiling's value is a magnitude (`bounds._magnitude`), so zero is its floor.

        **Not the out-of-cage ceiling.** It is the limit the session's clock runs
        against, published as that (`Telemetry.out_of_cage_limit_s`); a parameter
        card for it would set the duration limit beside a fixation hold as though it
        were a task setting.
        """
        running = self.phase == "running"
        in_force: dict = {}
        turned: frozenset = frozenset()
        sizes: frozenset = frozenset()
        if running:
            in_force = variation.in_force(self._task, self._scheduler.block)
            turned = variation.directions(self._task)
            sizes = size_settings(self._task)
        # Each setting's group, by title (`task.Group`; telemetry schema 23), and the task's pool,
        # whose setting's row lists its pairings (`pool_members`).
        params = self._params()
        task = self._task
        boxes = {name: group.name for group in (task.groups if task is not None else ())
                 for name in group.settings}
        pool = task.pool if task is not None else None
        declared = []
        for p in params.values():
            source, conditions, draw, numbers, switch, shape = None, (), None, None, None, None
            profile, shown, gives = None, None, None
            if running:
                source, conditions = self._source(p.name, in_force), self._overrides(p.name)
                switch = ("drawn" if self._drawable(p)
                          else "scaled" if self._scalable(p, sizes) else None)
                gives = self._gives(p.name)
                if p.name in in_force and not self._own_range(p.name):
                    drawn, key = in_force[p.name]
                    drawn = self._ranges.get(key, (drawn,))[0]
                    draw = variation.words(drawn, p.unit, direction=p.name in turned)
                    if p.live and p.name not in turned:
                        numbers = variation.numbers(drawn)
                        shape = variation.shaped(drawn, p)
                        shape = None if shape is None else {**shape, "by": key[0]}
                        shown = drawn
                if p.name in self._forms:
                    shape = variation.shaped(self._forms[p.name], p)
                    shape = None if shape is None else {**shape, "by": "person"}
                    shown = self._forms[p.name]
            if shape is not None and not isinstance(shown, Scaled):
                profile = variation.profile(shown, p).as_dict()
            # Why each limit it declares stands (the console settings design's §4: "each card says
            # why"), the same between runs as in one.
            why = (None if p.choices or (p.low is None and p.high is None)
                   else {"low": limit_reason(p, "low"), "high": limit_reason(p, "high")})
            # Where it sits and whether it differs from the task's start (the design's §7): a
            # person holds it or gave its form, a range a person gave is in force, or the run was
            # given its value (`_source`), over the task's own.
            changed = source in ("person", "form", "range", "run")
            value = self._card_value(p.name, source)
            declared.append((p.name, p.unit, p.low, p.high, value, False,
                             p.choices, source, conditions, draw, numbers, switch, shape, profile,
                             why, gives, self._color_card(p, source), section_of(p), changed,
                             p.whole, step_of(p), p.start, p.label, p.help, boxes.get(p.name),
                             p.percent,
                             pool_members(pool, value) if pool is not None
                             and p.name == pool.setting else None,
                             *self._in_force(p.name, running)))
        ceilings = tuple(
            (name, ceiling.unit, 0.0, ceiling.maximum, ceiling.value, True, (), None, (), None,
             None, None, None, None, None, None, None, CEILINGS, False,
             False, UNIT_STEPS.get(ceiling.unit, OTHER_STEP), None, "", "", None, False, None,
             *self._in_force(name, running))
            for name, ceiling in self.spec.bounds.ceilings.items()
            if name != OUT_OF_CAGE
        )
        return tuple(declared) + self._reward_rows(running) + ceilings

    def _reward_rows(self, running: bool) -> tuple:
        """**The run's task's reward settings, as `parameters` rows** (`link.REWARD_SETTINGS`; the
        reward structure's item 7, and the PI's 2026-11-07 rule that every number a task gives
        is a console setting): one for each setting its own reward declaration gives
        (`sizes.defaults`), in the declaration's order, at the value in force (`reward_settings`),
        not bounded, `changed` where a person set it, its start the declaration's. A form offers
        its two words; a count is whole. None for a task declaring no rewards, whose sizes are
        the animal's ceilings, below, and before any run. Read between trials, never in a frame."""
        task = self._task
        if task is None or task.rewards is None:
            return ()
        held = self.reward_settings()
        rows = []
        for name, start in _sizes.defaults(task.rewards, **self._tokens_declared()).items():
            field_ = name.split(":")[-1] if name.count(":") in (2, 3) else "trials"
            unit = {"multiple": "×", "ml": "mL", "gap_s": "s", "delay_s": "s",
                    "every_s": "s"}.get(field_, "")
            whole = field_ in _REWARD_COUNTS
            if name.startswith(_sizes.TOKENS_PREFIX):
                # **A token setting** (the plan's Task 16): a whole count of tokens, or of trials
                # for the every-N exchange.
                unit, whole = "trials" if name == _sizes.EVERY else "tokens", True
            value = held.get(name, start)
            person = name in self._rewarded
            rows.append((
                name, unit, None, None, value, False,
                _sizes.FORMS if field_ == "form" else (),
                ("person" if person else "task") if running else None, (), None, None, None,
                None, None, None, None, None, _link.REWARD_SETTINGS, person, whole,
                1.0 if whole else UNIT_STEPS.get(unit, OTHER_STEP), start, "", "", None, False,
                None, *self._in_force(name, running)))
        return tuple(rows)

    def _in_force(self, name: str, running: bool) -> tuple:
        """**The change in force on `name`, for its row** (`link.ParamRow.applied` and `warned`;
        telemetry schema 23): an `Applied` -- the trial the last change of the run in progress to
        apply to it took effect at, and who made it, as a person reads an actor -- and the warnings
        it carried; `None` and none where no change has applied to it, and between runs."""
        if not running or name not in self._applied:
            return None, ()
        trial, by, warned = self._applied[name]
        return _link.Applied(trial=trial, by=str(by)), tuple(warned)

    def _card_value(self, name: str, source: str | None) -> object:
        """**The value a card shows**: the run's (`spec.values`), but **where the training switch
        gives it** (the console settings design's §8: "each frozen value shows on its card") the
        full task's value, or its staircase's hardest level (`FULL`), and the frozen staircase's
        level (`FROZEN`)."""
        if source == FULL:
            full = self._played.full
            if name in full.values:
                return full.values[name]
            return self._hardest(self._scheduler.block.staircase)
        if source == FROZEN and self._steps(name):
            row = self.staircase
            if row is not None:
                return row[1][row[2]]
        return self.spec.values.get(name)

    def _color_card(self, declared: Param, source: str | None) -> dict | None:
        """**A color setting's card** (`link.ParamRow.color`; the console settings design's §6: a set,
        then its hues as swatches, then two levels): `None` unless every choice of `declared` shows
        a color-set light (`task.color_choices`). Each set its choices show, by name, with its apex,
        its luminance, its `design` (`photometry.ColorSet.design`, or null) and each hue
        the choices offer, its chromaticity as the set writes it and its swatch on the sRGB
        standard at the set's own luminance (`photometry.srgb_hex`; `None` where the standard
        cannot show it), `approximate` always: the rig's measured panel decides what is drawn.
        `set` and `hue`, the run's value's (`spec.values`), `None` where the pool draws it
        (`source` `"pool"`) or the value is none of them. **Its two levels**, read on the light of
        the run's value, else of the first choice: each `{"setting", "value", "cd_m2"}` -- the
        saturation's setting where it is one, the luminance's the light's `fraction` setting where
        that is one, else its `luminance` setting (which moves every light of the set that reads
        it, `set_wide` true); `None` where the task file writes a number, the value then that number for the
        saturation and the cd/m² for the luminance; `cd_m2` the light's macaque luminance,
        `fraction` × its set's luminance, at the values in force. Between trials, never in a
        frame."""
        choices = color_choices(declared)
        if choices is None:
            return None
        values = self.spec.values
        sets: dict = {}
        for (named, hue), choice in choices.items():
            colorset = set_light(choice).colorset
            entry = sets.setdefault(named, {
                "apex": list(colorset.apex), "luminance_cd_m2": colorset.luminance_cd_m2,
                "design": None if colorset.design is None else dict(colorset.design),
                "hues": {}})
            try:
                swatch = srgb_hex(colorset_xyz(ColorSetLight(colorset, hue), SRGB))
            except ValueError:
                swatch = None
            entry["hues"][hue] = {"xy": list(colorset.colors[hue]), "srgb": swatch}
        now = values.get(declared.name)
        key = None if source == "pool" else next(
            (key for key, choice in choices.items() if choice == now), None)
        light = set_light(choices[key] if key is not None else next(iter(choices.values())))

        def bound(part: object) -> object:
            return values.get(part.name) if isinstance(part, P) else part

        try:
            cd_m2 = float(bound(light.fraction)) * dataclasses.replace(
                light, luminance=bound(light.luminance)).at()
        except (TypeError, ValueError):
            cd_m2 = None
        by = next((part.name for part in (light.fraction, light.luminance) if isinstance(part, P)),
                  None)
        return {
            "sets": sets,
            "set": None if key is None else key[0],
            "hue": None if key is None else key[1],
            "approximate": True,
            "saturation": {
                "setting": light.saturation.name if isinstance(light.saturation, P) else None,
                "value": bound(light.saturation), "cd_m2": cd_m2},
            # `set_wide`: its setting is the set's luminance, which moves every light of the set
            # that reads it, not this light's fraction (the builder's call: the card says so).
            "luminance": {"setting": by, "value": cd_m2 if by is None else values.get(by),
                          "cd_m2": cd_m2,
                          "set_wide": by is not None and not isinstance(light.fraction, P)},
        }

    def _scalable(self, declared: Param, sizes: frozenset) -> bool:
        """**Whether a person may scale `declared` by eccentricity from its card** (the console
        settings design's §5): a live setting a look draws its `size` by (`task.size_settings`,
        `sizes`), of numbers, never a ceiling's name -- the *fixed* | *scaled* switch its card
        offers (`parameters`), and what `_scale` asks first."""
        return (declared.live and declared.name in sizes and not declared.choices
                and declared.name not in self.spec.bounds.ceilings)

    def _gives(self, name: str) -> str | None:
        """**What `name` gives each object, in degrees, at its own place** (`link.ParamRow.gives`;
        the console settings design's §5: "the card shows the radius in degrees it gives at each
        object's eccentricity"), at the values in force (`spec.values`, each size a person scales
        scaled): for a size a person scales (`_forms`), each object's size (`task.size_at`), as
        `2.4° at 8° out`; for an object window's ratio (`ObjectWindows.scale`), each object's
        window radius (`ObjectWindows.radius_at`), as `radius 1.5° at 8° out`. One phrase for each
        distinct eccentricity and amount, three at most, then "and N more"; ", every object" where
        an array's objects all have the one. `None` for every other setting, a fixed size's among
        them, and where nothing can be placed. Between trials, never in a frame."""
        values = {**self.spec.values,
                  **{n: form for n, form in self._forms.items() if isinstance(form, Scaled)}}
        found: list[tuple[str, tuple[float, float], float]] = []
        word = ""
        if isinstance(self._forms.get(name), Scaled):
            for structure in self._task.structures.values():
                for label, place in sized_places(structure, values, name):
                    found.append((label, place, size_at(self._forms[name], place)))
        else:
            word = "radius "
            for structure in self._task.structures.values():
                shown = {action.stimulus.name: action.stimulus
                         for _, action in actions_of(structure) if isinstance(action, Show)}
                for declared in structure.windows:
                    if not (isinstance(declared, ObjectWindows) and isinstance(declared.scale, P)
                            and declared.scale.name == name and declared.of in shown):
                        continue
                    stimulus = shown[declared.of]
                    try:
                        array = stimulus.looks
                        array = values[array.name] if isinstance(array, P) else array
                        places = array.positions(values, position_of(stimulus.at, values))
                        found += [(f"array {declared.of!r}", place,
                                   declared.radius_at(array, index, place, values))
                                  for index, place in enumerate(places)]
                    except (KeyError, TypeError, ValueError, IndexError, ArithmeticError,
                            AttributeError):
                        continue
        if not found:
            return None
        said: list[str] = []
        for _, place, amount in found:
            out = size_at(Scaled(1.0), place)
            phrase = f"{word}{round(amount, 3):g}° at {round(out, 3):g}° out"
            if phrase not in said:
                said.append(phrase)
        if len(said) == 1 and len(found) > 1 and all(label.startswith("array ")
                                                     for label, _, _ in found):
            return f"{said[0]}, every object"
        shown_said = ", ".join(said[:3])
        return shown_said if len(said) <= 3 else f"{shown_said} and {len(said) - 3} more"

    def _drawable(self, declared: Param) -> bool:
        """**Whether a person may draw `declared` from its card** (the console settings design's
        §3; the PI, 2026-11-16: "every timing setting", whatever the task file declares): a live
        setting of numbers, never a ceiling's name, **in seconds, drawn by the task** -- its
        own draws (`Task.draws`) or a block's of any of its plans (`Block.draws`; the drawings'
        try-out revision, Ruling 4) -- **or a ring's turn** (`task.turn_settings`, an array's
        `phase`), whatever the task gives it, so "Array layouts" holds a list of turns a person
        sets whether the task draws it or fixes it -- the switch its card offers (`parameters`),
        and what `_form` asks first."""
        if not (declared.live and not declared.choices
                and declared.name not in self.spec.bounds.ceilings):
            return False
        return declared.unit == "s" or declared.name in self._drawn_settings()

    def _drawn_settings(self) -> frozenset:
        """**The settings the run's task draws or turns a ring by** (`_drawable`): each its own
        draws name (`Task.draws`), each a block of any of its plans draws (`Block.draws`, a
        distribution; one a block gives to its conditions, `BY_CONDITIONS`, is not drawn by it),
        and each an array's turn names (`task.turn_settings`). Read from the task as loaded, once
        a task (`_drawn_names`), between trials, never in a frame."""
        task = self._task
        if task is None:
            return frozenset()
        if self._drawn_names is not None and self._drawn_names[0] is task:
            return self._drawn_names[1]
        found = {name for name, drawn in task.draws.items() if isinstance(drawn, Distribution)}
        for plan in task.plans.values():
            for block in plan.blocks:
                if isinstance(block.draws, dict):
                    found.update(name for name, drawn in block.draws.items()
                                 if isinstance(drawn, Distribution))
        names = frozenset(found | turn_settings(task))
        self._drawn_names = (task, names)
        return names

    def _replaced_repeat(self, declared: Param) -> str:
        """**What a person's draw of `declared` takes on a repeat** (the drawings' try-out revision,
        Ruling 4; the PI's "Follow same/fresh"): **a timing setting's is fresh**, whatever its task
        declares (the controller's call: "the wait is new"); any other's is the repeat of the draw
        it replaces -- the open block's in force (`variation.in_force`), else the task's own.
        Where none draws it, **a ring's turn is kept** (`same`): a repeat shows the trial's layout
        again, as a fixed turn does, as the pop-out's own draw of it did before the PI's answer 1
        of 2026-11-28 fixed its start (asked of the PI, the revision's questions); any other
        fresh. Between trials, never in a frame."""
        if declared.unit == "s" or self._task is None:
            return FRESH
        drawn = None
        if self._scheduler is not None and self._scheduler.block is not None:
            drawn = variation.in_force(self._task, self._scheduler.block).get(
                declared.name, (None, None))[0]
        if drawn is None:
            drawn = self._task.draws.get(declared.name)
        if isinstance(drawn, Distribution):
            return drawn.repeat
        return SAME if declared.name in turn_settings(self._task) else FRESH

    def _source(self, name: str, in_force: dict) -> str | None:
        """**Where `name`'s value comes from in the open block** (telemetry schema 19; engine build
        C3's spec §6), read from the layer a trial's values take last (engine spec §17.1), which
        wins, down: `"person"` where a person holds it (`_edited`); `"conditions"` where a
        condition of the open block draws it from its own range, which `_draw` lets win over the
        block's and the task's draw (`_own_range`), every condition of the block doing so;
        `"draw"` where the open block
        draws it (`in_force`, its `variation.in_force`), as written, or `"range"` where that
        draw's range was changed live (`_ranges`; the C3 plan's science review, I-4);
        `"conditions"` where a condition of the
        open block sets it, a value or its own range; `"run"` where the run was given it
        (`_given`); `"task"` where only the task's start gives it (`_run_values`); else `None`. A
        hand-back's `to` reads the open block the same way (`_to`). **`"staircase"` where the open
        block's staircase steps it** (`STAIRCASE`; `task.Staircase`; the pop-out search build,
        2026-11-07), under a person's value and over every other source, as the trial loop takes
        it. **`"form"` where a person's draw gives it** (`_forms`; the console settings build),
        under a person's value, which ends it, and over every other source, as `_draw` takes
        it. **The training switch** (the console settings design's §8): `"full"` where the full
        task gives it (`_full_gives`), under a person's value and draw; `"frozen"` for the
        staircase's setting and the pool's while training is frozen, each at what it stopped
        at."""
        if name in self._edited:
            return "person"
        if name in self._forms:
            return "form"
        if self._full_gives(name):
            return FULL
        if self._steps(name):
            return FROZEN if self._scheduler.frozen else STAIRCASE
        if self._pools(name):
            return POOL
        pool = self._task.pool
        if self._scheduler.frozen and pool is not None and name == pool.setting:
            return FROZEN
        if self._own_range(name):
            return "conditions"
        if name in in_force:
            return "range" if in_force[name][1] in self._ranges else "draw"
        if any(name in condition.values for condition in self._scheduler.block.conditions):
            return "conditions"
        if name in self._given:
            return "run"
        if name in self._run_values:
            return "task"
        return None

    def _overrides(self, name: str) -> tuple[str, ...]:
        """**The conditions a person's value of `name` overrides**: every condition of the run's
        plan (`_played`, its factorials expanded) that sets it or draws it from its own range, by
        name, each once, in the plan's order (engine spec §14.7; TSK-19, "a live edit to a value a
        condition sets wins"; engine build C3's spec §6). What a card names (`parameters`), what a
        staged change names before it applies (`staged`), and what the changes feed's line says
        as it applies (`_apply_staged`). Empty before any run, and where no condition gives it."""
        if self._played is None:
            return ()
        return tuple(dict.fromkeys(
            condition.name for block in self._played.blocks for condition in block.conditions
            if name in condition.values))

    @property
    def moments(self) -> tuple:
        """**The moments of the run in progress a revert can go back to**, as `(change, at, said,
        changes)`, newest first -- the shape `link.Telemetry.of` builds its `MomentRow`s from
        (telemetry schema 19; engine build C3's spec §8; the outline review's M-15): from
        `_moments`, at most `link.CONTROL_HISTORY`, since a frame is re-encoded at every boundary,
        and **the run's start always kept**, last, so a revert to it is offered however many acts
        came after. The session keeps every moment, so a revert sent by its change id reaches one
        not listed here.
        None between runs, when no revert reaches back. **Each with what a revert to it would
        change** (`_preview`; the C3 plan's science review, M-1). The public face of `_moments`,
        for the reason `staged` is public."""
        if self.phase != "running":
            return ()
        start, *since = self._moments
        kept = since[::-1][:_link.CONTROL_HISTORY - 1]
        ahead = self._ahead()
        return tuple((moment.change, moment.at, moment.said, self._preview(moment, *ahead))
                     for moment in (*kept, start))

    def _reaches(self, key: tuple) -> tuple[str, ...]:
        """**The blocks of the run's plan a range of the draw `key` reaches** (the C3 plan's
        science review, M-2: "the staged row names the blocks it reaches, as it names the
        conditions a value overrides"), by name, each once, in the plan's order: each that draws
        its setting from that draw (`variation.in_force`), so the task's draw reaches every block
        with no draw of its own of the setting, and a block's own draw that block alone. Read
        between trials; a range is offered only while a run goes (`_range`)."""
        name = key[-1]
        return tuple(dict.fromkeys(
            block.name for block in self._played.blocks
            if variation.in_force(self._task, block).get(name, (None, None))[1] == key))

    def _undone(self, then: Moment, values: dict, held: set, ranges: dict,
                forms: dict) -> tuple[dict, list, dict, dict]:
        """**What going back to the moment `then` changes**, from what the run will hold once all
        offered applies (`_ahead`'s `values`, `held`, `ranges` and `forms`): each setting a person
        held then, at another value now or not held now, with its value then; each setting held
        now, or drawn by a person now, and neither then, sorted, handed back; each draw changed
        live then or since, by key, sorted, to its range then (`None`, the declared one); and each
        setting a person's draw gave then and another or none gives now, by name, sorted, to that
        draw (the console settings build). `_revert` applies it, and each moment previews it
        (`_preview`), so the two cannot disagree (the C3 plan's science review, M-1)."""
        restored = {name: value for name, value in then.held.items()
                    if name not in held or values.get(name) != value}
        handed = sorted((held | forms.keys()) - then.held.keys() - then.forms.keys())
        drawn = {key: then.ranges.get(key) for key in sorted({*ranges, *then.ranges})
                 if ranges.get(key) != then.ranges.get(key)}
        formed = {name: then.forms[name] for name in sorted(then.forms)
                  if forms.get(name) != then.forms[name]}
        return restored, handed, drawn, formed

    def _preview(self, then: Moment, values: dict, held: set, ranges: dict,
                 forms: dict) -> tuple[str, ...]:
        """**What a revert to `then` would change, in the changes feed's words** (`MomentRow`'s
        `changes`; the C3 plan's science review, M-1: "a one-step preview listing each setting and
        the value it will take"), in the order the revert offers them (`_revert`): each setting
        handed back, each draw put back to its range then (`_draw_said`, "as declared" for the
        written one), then each value set back, by name. Empty where it would change nothing,
        which a revert refuses."""
        restored, handed, drawn, formed = self._undone(then, values, held, ranges, forms)
        said = [f"{name} handed back" for name in handed]
        if then.shaping != self._shaping_ahead():
            # The training switch then (`Moment.shaping`), first, as the revert offers it.
            said.insert(0, f"training → {_SWITCH_SAID[then.shaping]}")
        for key, draw in drawn.items():
            declared = self._declared.get(key[-1])
            unit = "" if declared is None else declared.unit
            said.append(f"{_draw_said(key)} → "
                        f"{'as declared' if draw is None else variation.words(draw, unit)}")
        for name, form in formed.items():
            declared = self._declared.get(name)
            said.append(f"{name} → drawn: "
                        f"{variation.words(form, '' if declared is None else declared.unit)}")
        for name in sorted(restored):
            said.append(f"{name} → {self._said(name, restored[name])}")
        return tuple(said)

    @property
    def suggestion(self) -> tuple | None:
        """**What the rig suggests now**, under a confirmed progression (`task.ByCriterion.confirm`;
        the pop-out search build, 2026-11-07; telemetry schema 20), as `link.Suggestion`'s fields:
        the id of its `suggested` row, which a person's answer names, its move, the stage it was
        judged in and the stage it suggests, and its bar as it reads now
        (`scheduler.Scheduler.bar`). `None` where none stands -- none made, one withdrawn or
        answered -- and between runs. The public face of `_suggested`."""
        return self._standing(self._suggested)

    @property
    def widening(self) -> tuple | None:
        """**The rig's suggestion to widen the pool now** (`task.Pool`; the pop-out search build,
        2026-11-07; telemetry schema 20's `widen`), as `suggestion` gives the stage's: its move
        `"widen"`, no stage to go to, and the bar to move up as it reads now, which it shares.
        `None` where none stands, and between runs. The public face of `_widening`."""
        return self._standing(self._widening)

    @property
    def staircase(self) -> tuple | None:
        """**The open block's staircase, for the trainer's panel** (`task.Staircase`; the pop-out
        search build's Task 7; telemetry schema 20; its design §3.5: "the staircase's level and its
        lock"), as `link.StaircaseRow`'s fields: its setting, its levels, the level it is at --
        **before the block's first trial, the one it will start at** (`_first_level`), never where
        the block before left its own -- whether a person holds the setting (`_edited`), and its
        `down` and `up`. `None` in a block with none, and between runs. Read between trials, never
        in a frame; it starts nothing (`_climbing` does, as the block's first trial is drawn)."""
        if self.phase != "running" or self._scheduler is None:
            return None
        staircase = self._scheduler.block.staircase
        if staircase is None:
            return None
        if self._scheduler.full:
            # **Held at its hardest level by the full task** (`task.FullTask`; the console settings
            # design's §8).
            try:
                staircase = staircase.at(self.spec.values,
                                         whole=staircase.setting in _whole_numbers(self._task))
            except ValueError:
                return None
            return (staircase.setting, tuple(staircase.levels), len(staircase.levels) - 1,
                    staircase.setting in self._edited or staircase.setting in self._forms,
                    staircase.down, staircase.up, staircase.hardest)
        climb = self._climb if self._climb_block == len(self._scheduler.ended) else None
        if climb is None:
            try:
                staircase = staircase.at(self.spec.values,
                                         whole=staircase.setting in _whole_numbers(self._task))
            except ValueError:
                return None
            level = self._resumed(self._scheduler.block.name, self._first_level)(staircase)
        else:
            staircase, level = climb.staircase, climb.level
        if staircase.setting in self._handed:
            # A hand-back waiting for the next trial (`_climbing`) shows where it resumes.
            nearest = staircase.nearest(self._handed[staircase.setting])
            level = level if nearest is None else nearest
        # A person's draw holds it as a value does (the console settings build).
        return (staircase.setting, tuple(staircase.levels), level,
                staircase.setting in self._edited or staircase.setting in self._forms,
                staircase.down, staircase.up, staircase.hardest)

    @property
    def bars(self) -> tuple | None:
        """**The open stage's last answers and its bar to move up, for the trainer's panel**
        (`scheduler.Scheduler.answers`; the pop-out search build's Task 7; telemetry schema 20; its
        design §3.4 and §3.5), as `link.Bars`' fields, under a confirmed progression
        (`task.ByCriterion.confirm`). `None` for any other run, and between runs."""
        if self.phase != "running" or self._scheduler is None:
            return None
        answers = self._scheduler.answers
        return None if answers is None else tuple(answers)

    @property
    def pooled(self) -> tuple | None:
        """**The task's pool of pairings now, for the trainer's panel** (`task.Pool`; the pop-out
        search build's Task 7; telemetry schema 20), as `link.Pooled`'s fields: the setting that
        holds it, each pairing in words in the pool's declared order (`Pool.named`), the n-th worth
        2 ** n, and the setting's value now. `None` for a task with no pool, and between runs."""
        pool = self._task.pool if self._task is not None else None
        if pool is None or self.phase != "running":
            return None
        return (pool.setting, tuple(pool.named(at) for at in range(len(pool.choices))),
                self.spec.values.get(pool.setting))

    def _standing(self, offered: "_Suggested | None") -> tuple | None:
        """A suggestion standing as `link.Suggestion`'s fields, its bar read now, or `None`."""
        if offered is None or self.phase != "running" or self._scheduler is None:
            return None
        correct, of, hardest = (offered.carried if offered.carried is not None
                                else self._scheduler.bar(offered.move))
        return (offered.change, offered.move, offered.block, offered.to, correct, of, hardest)

    @property
    def eased(self) -> tuple:
        """**The settings a person's live change kept the latest trial out of moving up by**,
        sorted -- the shape `link.Telemetry.of` carries as `eased` (telemetry schema 19; the
        C3 plan's engineering review, I-2, and its science review, I-4): the loop's latest verdict
        (`_eased`), where its block has a rule that moves the animal on (`Scheduler.moves_up`), so
        a console says it for as long as it lasts, beside the changes feed's warning said once a
        block. Empty where nothing is kept out, and between runs. The public face of
        `_eased_now`."""
        return self._eased_now if self.phase == "running" else ()

    def _control(
        self,
        kind: str,
        by: Actor | None,
        feed: str,
        index: int,
        at: float | None = None,
        event_code: int | None = None,
        **detail: object,
    ) -> float:
        """One control event: onto the changes feed, saying `feed`, and into the
        session record, at `at` on the session's anchored clock -- now, unless the
        event was stamped earlier (a mark, in its frame) -- which it returns (P4d-2b
        spec §5.1). `index` is the trial it happened in or, between trials, the trial
        about to run; `event_code` is the number this event strobed, `None` when it strobed
        nothing, written on the row (XC-321 ask 1); `detail` is the record row's own fields."""
        if at is None:
            at = self.wall_now()
        self._feed(kind, by, at, feed)
        if self._record is not None:
            self._record.control(
                kind, by, at, index, event_code=event_code, run=self.run_index, **detail
            )
        return at

    def _feed(self, kind: str, by: Actor | None, at: float, said: str) -> None:
        """One row onto the changes feed, counting what the cap pushes off -- see
        `controls_dropped`. `_control` adds the record row; an applied setting,
        which `parameter_changes.jsonl` already records, comes here alone."""
        if len(self._controls) == self._controls.maxlen:
            self.controls_dropped += 1
        self._controls.append((kind, by, at, said))

    def _code(self, name: str) -> int | None:
        """The code this session's allocation gives a framework event, or `None` when
        it gives none. `Allocation.code_for` refuses rather than inventing a number; a
        control without its code refuses in its turn (`_manual_reward`) or goes ahead
        unstrobed -- a mark, and a pause with a warning (`_pause`, since XC-352's D5) --
        rather than raising out of the loop."""
        try:
            return self.allocation.code_for(name)
        except KeyError:
            return None

    def _pause(self, by: Actor, index: int, why: str | None = None) -> None:
        """Hold the session at this boundary (P4d-2b spec §5.1): `run()` enters
        `_hold` before the next trial. Strobed now, so the recording shows where the
        gap begins.

        **Refused, with the sentence, when it would not hold a session that can
        resume**: a session already stopping -- a `Stop` drained ahead of this in the
        same pass (Review Focus 3) -- or one already paused (a double click). **An
        allocation without both `PAUSE` and `RESUME` holds it with a warning, never a
        refusal** (the PI, 2026-10-11, XC-352's D5; refused until then): the recording
        shows an unexplained gap, `controls.jsonl` says when the pause began and ended,
        and the warning, on the changes feed, is accepted into `warnings.jsonl` by who
        paused, once a session.

        **The rig pauses as `SYSTEM_DISPLAY`** when its display died (build E's Task 9), as a
        person does: `PAUSE` strobed, the row by the rig, `PAUSE_UNMARKED` accepted by it. **A
        person's pause during the rig's makes the pause the person's** (Review Focus 2; the
        controller's ruling, wl-preproc's answer of 2026-11-24, point 4): a `pause` row by the
        person, `event_code` null and nothing strobed, since the rig's `PAUSE` already marks where
        the gap began; the session no longer resumes by itself.

        **The rig pauses as `SYSTEM_PUMP`** when its pump has not finished the last reward within
        the pour wait's bound (`_await_pour`; the reward structure's §12, item 11), `why` its
        sentence on the changes feed: as a person's pause, never resumed by the rig, so only the
        display's pause sets `system_paused`."""
        if self.stopped_because:
            self._refuse(
                "pause",
                by,
                f"the session is stopping ({self.stopped_because}); a pause is not "
                f"applied",
            )
            return
        if self.paused_at is not None:
            if self.system_paused and not isinstance(by, System):
                self.system_paused = False
                self._control(
                    "pause", by,
                    f"paused at trial {index}: the pause the rig made when its display process "
                    f"died is now {by}'s, and the session no longer resumes by itself when the "
                    f"display is back",
                    index, event_code=None)
                return
            self._refuse(
                "pause",
                by,
                "the session is already paused; this pause changes nothing",
            )
            return
        codes = {name: self._code(name) for name in ("PAUSE", "RESUME")}
        missing = [name for name, code in codes.items() if code is None]
        if codes["PAUSE"] is not None:
            self.card.emit(codes["PAUSE"])
        rig = by == SYSTEM_DISPLAY
        self.system_paused = rig
        self._other_mode_said = None
        self.paused_at = self._control(
            "pause", by,
            f"paused at trial {index}" + (": the display process died, and the session resumes "
                                          "by itself when it is back in the session's mode"
                                          if rig else "" if why is None else f": {why}"),
            index, event_code=codes["PAUSE"]
        )
        if missing:
            entry = Entry(PAUSE_UNMARKED, (
                f"this session's allocation has no {' or '.join(missing)} event code, so the "
                f"recording cannot show where a pause begins and ends: each pause leaves an "
                f"unexplained gap in it, and when it began and ended are in controls.jsonl"),
                SESSION_KINDS)
            self._feed("warning", by, self.paused_at, entry.detail)
            self.accept([entry], by=by, how="pause", run=self.run_index)

    def _resume(self, by: Actor, index: int) -> None:
        """End the pause: `_hold` returns and `run()` goes back to the top of its
        loop, which applies whatever was staged while paused before the next trial
        runs (spec §5.1). Strobed, so the recording shows where the gap ends.

        **Refused when a stop is already on its way**: mirroring `_pause`'s guard,
        a `Stop` drained ahead of this in the same pass ends the session at that
        boundary regardless, and a resume here would strobe `RESUME`, write a
        "resumed" row for a pause that never ended, and clear `paused_at` on a
        session `_hold`'s field contract says should keep it, as the truth of how
        it ended (Important review item 1).

        **A person's resume while the display is not back in the session's mode is refused**
        (build E's Call 7; Review Focus 2), with the sentence, whoever paused: the next trial would
        only fault. The rig's own resume (`SYSTEM_DISPLAY`) is made by the paused loop's per-pass
        `publish` once the display is back (`_display_resume`)."""
        if self.stopped_because:
            self._refuse(
                "resume",
                by,
                "the session is already stopping, so a resume changes nothing",
            )
            return
        if self.paused_at is None:
            self._refuse("resume", by, "the session is not paused; this resume changes nothing")
            return
        rig = isinstance(by, System)
        if not rig:
            down, _ = self._display_not_back()
            if down is not None:
                self._refuse("resume", by, down)
                return
        code = self._code("RESUME")
        if code is not None:
            # Strobed when the allocation has it; otherwise the pause's warning said so (D5).
            self.card.emit(code)
        held = self.wall_now() - self.paused_at
        self.paused_at = None
        self.system_paused = False
        self._other_mode_said = None
        self._control(
            "resume", by,
            f"resumed after {_clock(held)} paused" + (": the display process is back in the "
                                                      "session's mode" if rig else ""),
            index, event_code=code, paused_s=held,
        )

    def _display_not_back(self) -> tuple[str | None, int | None]:
        """**Whether the display is back in the session's mode** (build E's Task 9; Task 7's concern
        3): `(None, None)` when it is alive and refreshing at the rate the run began on (within
        `warnlist.REFRESH_WITHIN`, as a mode mismatch is judged); else why not, as a sentence, with
        the refresh (mHz) of a display back in another mode, `None` for one not back at all. A
        display back is asked its mode afresh: a restarted one is a new region with its own mode
        section, attached and given the layout again as it is asked (`display.Display`). Asked
        between trials and in the paused loop, never in a frame."""
        client = self.display
        down = (DISPLAY_NOT_BACK if self.system_paused
                else "the display process is not back; resume once it is")
        if not client.alive():
            return down, None
        try:
            now = client.mode()
        except (_shm.RegionRefused, _shm.Unsupported, _display.Unwired):
            return down, None
        was = self._display_mode
        if was is None or abs(now.refresh_mhz - was.refresh_mhz) <= REFRESH_WITHIN * was.refresh_mhz:
            return None, None
        return (_other_rate(now.refresh_mhz, was.refresh_mhz, "this run's", "the rate it began on")
                + ", so the session stays paused rather than resume at another rate: stop it, or "
                  f"bring the display back at {was.refresh_mhz / 1000:g} Hz"), now.refresh_mhz

    def _display_restarted(self, index: int) -> None:
        """**A display that restarted between trials, said on the changes feed** (build E's
        whole-build review, M3), at the boundary that read its reports: the client found another
        region at its path and attached it, giving it the layout again; what the old one held unread
        is counted in the reports lost (`display_state`'s `unread_*`). Never in a frame."""
        restarts = self.display.restarts
        if restarts != self._restarts_seen:
            self._restarts_seen = restarts
            self._feed("display", None, self.wall_now(),
                       f"trial {index}: the display process is a new one since the last "
                       f"boundary (it restarted); the rig attached its region and gave it the "
                       f"screen again, and the reports the old one held unread are counted lost")

    #: `Service.lamp_left`, for the page while this session is open.
    lamp_left = ""

    @property
    def tracker_frame(self) -> "_link.TrackerFrame | None":
        """The eye tracker, for the console (`link.TrackerFrame`; schema 34). Read at a boundary."""
        return None if self.tracker is None else _link.TrackerFrame(**self.tracker.frame())

    def tracker_said(self) -> None:
        """What the eye tracker's client has to say, onto the changes feed."""
        for kind, by, said in self.tracker.heard():
            self._feed(kind, by, self.wall_now(), said)

    def _tracker_ready(self, index: int) -> bool:
        """**Whether the trial about to start may, for the eye tracker** (its part 7.4), asked last at
        a boundary, once the last trial is wholly over -- scored, written, its reward ordered and
        poured -- and only where nothing holds the session already. `False` takes another pass of the
        boundary, so a stop, a pause, the limits and every command are asked meanwhile. **An eye that
        cannot be trusted pauses the session here**, as the rig, with a warning; a person resumes it,
        and it is asked again. No time-out of ours lets a trial go."""
        maps = self.eyemaps
        eyes = _xgaze.EYES
        if self._block is None and maps is not None:
            rule = self._eye_rule()
            eyes = tuple(eye for eye, used in zip(eyes, (rule.left, rule.right)) if used)
        until = time.monotonic() + TRACKER_SETTLE_S
        while True:
            said, why = self.tracker.before_trial(self._tracker_reads, eyes,
                                                  (self.run_index, index))
            left = until - time.monotonic()
            if said != _xgaze.WAIT or left <= 0:
                break
            self.tracker.wait(left)
        self.tracker_said()
        if said == _xgaze.PAUSE:
            why = f"waiting for the eye tracker: {why}"
            self._pause(SYSTEM_EYES, index, why=why)
            self._feed("warning", SYSTEM_EYES, self.wall_now(), why)
        return said != _xgaze.WAIT

    def _display_resume(self, index: int) -> None:
        """**The rig's own resume** (build E's Call 6), asked once a pass of the paused loop from its
        `publish`, so the welfare-listed `_hold` keeps its code: on a pause the rig made, a session
        not stopping, and the display alive in the session's mode, `_resume(SYSTEM_DISPLAY)`; back
        in another mode it stays paused, the changes feed saying so, both rates named, once for each
        mode it comes back in.

        **On a pass where the display is back and the out-of-cage limit (or a scheduled stop) falls
        due too**, this resume is written and strobed first, and `_hold`'s `_ends` then ends the
        session on the same pass: the record holds `resume` (and `RESUME`) straight before the end,
        no trial between (build E's whole-build review, M4; nothing reaches the animal between them,
        and the welfare summary's item 8 says so)."""
        if not self.system_paused or self.paused_at is None or self.stopped_because:
            return
        down, other = self._display_not_back()
        if down is None:
            self._resume(SYSTEM_DISPLAY, index)
        elif other is not None and other != self._other_mode_said:
            self._other_mode_said = other
            self._feed("display", SYSTEM_DISPLAY, self.wall_now(), f"trial {index}: {down}")

    def _gaze_now(self, frame: int) -> None:
        """**Where the eyes are now, sent to the console** (`link.GazeNow`; the eye-calibration
        block's design §10, "live eye marks", and its Task 12), from the trial's per-frame hook, at
        most once every `_gaze_every` frames (`link.GAZE_EVERY_S`): each eye's position and the one
        in use through the map in force, the eyes in use, and how long a hold has gone on
        (`gaze.Tracked.seen_into`), **copied into the numbers and the packet made once**
        (`_gaze_seen`, `link.GazePacket`) and offered with the link's own never-waiting send
        (`publish_gaze`). **In a frame**: it builds nothing, writes nothing, and never raises for
        a console; nothing in the record or the trial reads it."""
        world = self._gaze_world
        if world is None or frame < self._gaze_due:
            return
        self._gaze_due = frame + self._gaze_every
        seen = self._gaze_seen
        used = world.seen_into(frame, self._gaze_holds, seen)
        self.link.publish_gaze(self._gaze_packet.fill(
            seen[0], seen[1], seen[2], seen[3], seen[4], seen[5], _link.GAZE_CODES[used],
            seen[6], self.wall_now()))

    def _stamp(self, mark: int, frame: int | None) -> None:
        """**An operator's mark, in the frame it reached the rig** (P4d-2b spec
        §5.0, §5.1): `OPERATOR_MARK` strobed now, and the stamp -- the mark's
        number, the frame (`None` between trials and while paused), the session's
        anchored clock -- kept for `_settle_stamps` to write at the boundary after.

        **Called from inside a frame**, but only when a signal arrived: the per-frame
        check that finds none is `link.mark_signal` alone. What this does on a mark
        is bounded -- one strobe, one clock read, one append -- and is the whole of
        the mark's work in the frame; nothing here writes a file. A mark is never
        refused, since it has already been pressed: without an `OPERATOR_MARK` code
        it is stamped unstrobed, and `_settle_stamps` says so.

        **The calibration key is told from a mark here** (`link.BY_HAND`, a signal no mark's
        number can be; the eye-calibration block's Task 7): it is no mark, strobes nothing and is
        never stamped, but taken as a press (`_press`). The paused loop hands one here as it hands
        a mark (`_hold`), unchanged."""
        if mark == _link.BY_HAND:
            self._press(frame)
            return
        if frame is not None and self._backlog is not None:
            # A mark among the signals from before the dot: the next is still one of them.
            self._stale(frame)
        if self._mark_code is not None:
            self.card.emit(self._mark_code)
        self._stamps.append((mark, frame, self.wall_now(), self.paused_at is not None))

    def _press(self, frame: int | None) -> None:
        """**A press of the calibration key** (`link.BY_HAND`; the design's §3), from `_stamp`: in
        the frames of a trial that waits on it (`_by_hand_open`), it waits for the loop to read it
        (`_by_hand`) and take the hold; a second before the first is read pays nothing. Anywhere
        else -- between trials, paused, outside a run, or in a trial of a task with no `ByHand` --
        it pays nothing. **In a frame, bounded**: one clock read and at most one append; what it
        did is written at the next boundary (`_settle_stamps`), never here."""
        at = self.wall_now()
        if frame is None:
            self._presses.append((frame, at, "outside" if self.phase != "running" else
                                  "paused" if self.paused_at is not None else "between"))
        elif not self._by_hand_open:
            self._presses.append((frame, at, "no_key"))
        elif self._stale(frame):
            self._presses.append((frame, at, "before"))
        elif self._pressed:
            self._presses.append((frame, at, "again"))
        else:
            if self._press_at is not None:
                self._presses.append((*self._press_at, self._press_went()))
            self._pressed = True
            self._unwaited = False
            self._press_at = (frame, at)

    def _stale(self, frame: int) -> bool:
        """**Whether the signal read on `frame` waited from before this trial's dot** (`_backlog`):
        one of an unbroken run of them, one a frame, from the trial's first. A press made while they
        are read is taken for one of them and pays nothing: the person presses again. Two
        comparisons, and only on a signal."""
        last = self._backlog
        if last is None:
            return False
        self._backlog = frame if frame == last + 1 else None
        return self._backlog is not None

    def _by_hand(self, waits: bool) -> bool:
        """**`run_trial`'s `by_hand`**: whether a press waits, taken once (`task.ByHand`). Asked
        every frame; `waits` is whether the state the trial is in waits on the key. A press is taken
        either way, and in a state that does not wait it pays nothing and is said so
        (`not_waiting`), never carried into a later state that does (the Task 7 review's I1).
        Builds nothing."""
        if not self._pressed:
            return False
        self._pressed = False
        if not waits:
            self._unwaited = True
            return False
        return True

    def _press_went(self) -> str:
        """How the last press taken in went, once no more of it can change: unread if the loop never
        read it, paid nothing if read where the trial did not wait on it, else accepted."""
        return "unread" if self._pressed else "not_waiting" if self._unwaited else "accepted"

    def _press_ended(self) -> None:
        """The trial's frames are over: its last press taken in was accepted if the loop read it in
        a state that waits on the key, paid nothing if it read it elsewhere, else unread; and none
        waits for the next trial."""
        # Whether the key took the trial's hold, which the calibration block judges it by.
        self._taken_by_hand = False
        if self._press_at is not None:
            went = self._press_went()
            self._taken_by_hand = went == "accepted"
            self._presses.append((*self._press_at, went))
        self._by_hand_open = self._pressed = self._unwaited = False
        self._press_at = self._backlog = None

    def _settle_stamps(self, index: int) -> None:
        """Write the stamps a frame or a boundary kept (`_stamp`): one `mark` row
        each, numbered in the order this session stamped them, onto the changes feed
        and into the record, and remembered for the note that follows (`_mark_note`).
        `index` is the trial they were stamped in, or the one about to run."""
        for mark, frame, at, paused in self._stamps:
            number = len(self._stamped) + 1
            if frame is not None:
                said = f"mark {number} stamped in trial {index}, frame {frame}"
            elif self.phase != "running":
                said = f"mark {number} stamped with no run in progress"
            elif paused:
                said = f"mark {number} stamped while paused, before trial {index}"
            else:
                said = f"mark {number} stamped between trials, before trial {index}"
            strobed = self._mark_code is not None
            if not strobed:
                said += (
                    "; not strobed: this session's allocation has no OPERATOR_MARK "
                    "event code"
                )
            self._control(
                "mark", None, said, index, at=at,
                event_code=self._mark_code if strobed else None,
                mark=mark, number=number, frame=frame, strobed=strobed,
            )
            self._stamped[mark] = (number, index, frame, at)
        self._stamps.clear()
        # **And the calibration key's presses** (`_press`): one `by_hand` row each, saying whether
        # it was taken, never a mark row.
        for frame, at, how in self._presses:
            self._control("by_hand", None, PRESS_SAID[how].format(index=index, frame=frame),
                          index, at=at, frame=frame, accepted=how == "accepted", how=how)
        self._presses.clear()

    def _check_marks(self, index: int) -> None:
        """The mark check at a trial boundary (spec §5.1: it "runs between trials and
        while paused too"): a mark waiting here is stamped with no frame and written
        at once, since nothing here is inside a frame."""
        mark = self.link.mark_signal()
        if mark:
            self._stamp(mark, None)
            self._settle_stamps(index)

    def _mark_note(self, command, index: int) -> None:
        """A `Mark` command: the note half of a mark, joined to its stamp by the
        signal's number (spec §5.1). One `note` row carrying the three instants --
        pressed (the browser's clock), received (`wlx serve`'s), stamped (the
        session's anchored clock, with its frame) -- **and the gaps between them**,
        each across two clocks and recorded as they read, never hidden and never
        corrected. A note for a mark this session never stamped -- a signal that
        did not arrive, or one from before this session -- is recorded as such."""
        joined = self._stamped.get(command.mark)
        number, trial, frame, stamped_at = joined if joined else (None, None, None, None)
        quoted = f'"{command.note}"' if command.note else "no note"
        said = (
            f"a note for mark {command.mark}, which this session never stamped: {quoted}"
            if number is None
            else f"mark {number}: {quoted}"
        )
        self._control(
            "note",
            command.by,
            said,
            index,
            mark=command.mark,
            number=number,
            note=command.note,
            pressed_at=command.pressed_at,
            received_at=command.received_at,
            stamped_at=stamped_at,
            stamped_in_trial=trial,
            frame=frame,
            received_after_pressed_s=_gap(command.received_at, command.pressed_at),
            stamped_after_received_s=_gap(stamped_at, command.received_at),
        )

    def _schedule(self, command, index: int) -> None:
        """Hold a scheduled stop (P4d-2b spec §5.1), replacing any before it.

        `link.check_schedule` is asked again here -- the wire asked it of a command
        that crossed it -- so a schedule that reached the session another way meets
        the same rule. The target is fixed now: a clock time's next occurrence on
        the session's anchored clock, a trial count from the trials run so far, or
        mL this session.

        **An "after X mL" schedule the session has already reached is refused**
        (Task 7 fix round 1), rather than stored and found due on the very next
        check: trials and a clock time both name something ahead of now -- trials
        count forward from the trial about to run, and a past clock time rolls to
        tomorrow -- so neither needs this guard, but a fluid figure can already be
        behind the console's own reading. `Stop` is what ends a session now.

        **Welfare-critical** (`docs/design/architecture.md`, the b2a final review): the
        target fixed here is what `_ends` compares against, so a wrong one ends a
        session early or late with every check in `_ends` passing."""
        why = _link.check_schedule(command.kind, command.value)
        if why is not None:
            self._refuse("schedule", command.by, f"{why}, so it is refused")
            return
        if self.stopped_because:
            self._refuse(
                "schedule",
                command.by,
                f"the session is stopping ({self.stopped_because}); a schedule is not "
                f"applied",
            )
            return
        if command.kind == "fluid":
            total = self.welfare.session_total()
            if total >= float(command.value) - FLUID_TOLERANCE_ML:
                self._refuse(
                    "schedule",
                    command.by,
                    f"this session has already commanded {total:.2f} mL; a stop "
                    f"after {command.value:g} mL would end it at once, so it is "
                    f"refused -- use Stop to end it now",
                )
                return
        if command.kind == "clock":
            wall = self.wall_now()
            target = _next_occurrence(command.value, wall)
            said = f"at {command.value}"
            if time.localtime(target)[:3] != time.localtime(wall)[:3]:
                said += f" on {time.strftime('%Y-%m-%d', time.localtime(target))}"
        elif command.kind == "trials":
            target = float(index + command.value)
            said = f"after trial {index + command.value}"
        else:
            target = float(command.value)
            said = f"after {command.value:g} mL this session"
        replaced = self.scheduled_stop
        self.scheduled_stop = (command.kind, target, command.by, said)
        self._control(
            "schedule",
            command.by,
            f"scheduled stop {said}" + (f", replacing {replaced[3]}" if replaced else ""),
            index,
            stop=command.kind,
            target=target,
            said=said,
            replaced=replaced[3] if replaced else None,
        )

    def _cancel(self, by: Actor, index: int) -> None:
        """Remove the scheduled stop (spec §5.1), or say there is none."""
        if self.scheduled_stop is None:
            self._refuse("cancel", by, "there is no scheduled stop to cancel; nothing changed")
            return
        said = self.scheduled_stop[3]
        self.scheduled_stop = None
        self._control(
            "cancel", by, f"cancelled the scheduled stop {said}", index, cancelled=said
        )

    def _clear(self, command, index: int) -> None:
        """**Clear one trial of a condition's debt, or the rest of it** (`link.ClearOwed`; the PI,
        2026-10-11: "manually advance beyond or clear a specific trial in the count"), between
        trials or while paused: the open block's scheduler forgives it (`Scheduler.clear`), the
        run's end row records the shortfall with who cleared it, and `controls.jsonl` the control,
        how many it cleared and what the condition still owes; since engine build C3 the change
        log too, what it owed before and after (`_logged`; XC-363). **Refused with the
        sentence**, and nothing changed, where the block owes the condition nothing or has no such
        condition. A clear starts the condition's failed tries in a row over (the PI, 2026-10-18).
        **The wire's rule again**, so a command that reached the session another way meets it: a
        `rest` that is not true or false is refused with its sentence, as `_schedule` does."""
        if not isinstance(command.rest, bool):
            self._refuse(
                "clear", command.by,
                f"a 'clear' command's rest is true or false, and {command.rest!r} is neither, so "
                f"it is refused",
            )
            return
        scheduler = self._scheduler
        # What the condition owed before the clear, read before it (`was` of the change row). A
        # name the block lacks is one `clear` refuses with its sentence, and nothing here raises.
        owed_before = (scheduler.owed(command.condition)
                       if command.condition in [c.name for c in scheduler.block.conditions]
                       else None)
        said = scheduler.clear(command.condition, by=command.by, rest=command.rest)
        if said is not None:
            self._refuse("clear", command.by, said)
            return
        cleared, owed = scheduler.shortfalls[-1].trials, scheduler.owed(command.condition)
        what = (
            f"the rest, {cleared} trial{'' if cleared == 1 else 's'}," if command.rest
            else "one trial"
        )
        at = self._control(
            "clear", command.by,
            f"cleared {what} of {command.condition} in block {scheduler.block.name}; it owes "
            f"{owed}",
            index, condition=command.condition, block=scheduler.block.name, rest=command.rest,
            cleared=cleared, owed=owed,
        )
        # `was` is what it owed before, read above: not what it owes now plus what was cleared,
        # since a designed block's waiting trial is not among its owed places (priming owes none).
        self._logged("clear", "owed", owed_before, owed, command.by, at,
                     condition=command.condition, block=scheduler.block.name, rest=command.rest,
                     cleared=cleared)

    def _drum(self, command, index: int) -> None:
        """**Switch drumming** (`link.Drum`; the PI, 2026-10-11: "switched on per block or run by
        the trainer", and recorded): the scheduler drums from the next trial (`Scheduler.drum`),
        `controls.jsonl` records the switch with who made it, and every trial row says whether
        drumming was on as it was drawn. Since engine build C3 the change log records it too
        (`_logged`; XC-363), its reason build C4's (TRN-04). **The wire's rule again**, so a
        command that reached the session another way meets it: a `scope` that is none of
        `DRUM_SCOPES` is refused with its sentence. `was` is what
        drumming read for the block the switch is for before it (`Scheduler.drumming_switched`),
        which is the next block's when the switch is carried to it."""
        if command.scope not in DRUM_SCOPES:
            self._refuse(
                "drum", command.by,
                f"drumming is switched {', '.join(DRUM_SCOPES[:-1])} or {DRUM_SCOPES[-1]}, and "
                f"{command.scope!r} is none of them, so it is refused",
            )
            return
        scheduler = self._scheduler
        was = scheduler.drumming_switched
        # The block it is for: this one, or the next when this one's end rule is already met.
        block = scheduler.drum(command.scope)
        at = self._control(
            "drum", command.by, f"drumming {command.scope} in block {block}",
            index, scope=command.scope, block=block, was=was, now=scheduler.drumming,
        )
        self._logged("drum", "drumming", was, scheduler.drumming, command.by, at,
                     scope=command.scope, block=block)

    def _train(self, command, index: int) -> None:
        """**Switch a training setting** (`link.Training`; the PI, 2026-10-18): the training aid
        *clear*, off by default, or the setting "first answers only" for a percentage rule under
        drumming, on or off for the rest of the run (`Scheduler.train`); `controls.jsonl` records
        it with who switched it, and since engine build C3 the change log too (`_logged`; XC-363).
        In every kind of session ("Allow it, with a warning": a training
        aid is meant for training sessions and works in the others, the console warning while one
        is on and every trial's row marking it). **A switch to the value already set is refused**,
        with its sentence, as a pause of a paused session is."""
        if command.setting not in TRAINING:
            self._refuse(
                "training", command.by,
                f"a training setting is {' or '.join(TRAINING)}, and {command.setting!r} is "
                f"neither, so it is refused",
            )
            return
        if not isinstance(command.on, bool):
            self._refuse(
                "training", command.by,
                f"a 'training' command's on is true or false, and {command.on!r} is neither, so "
                f"it is refused",
            )
            return
        scheduler = self._scheduler
        name = "first answers only" if command.setting == "first_answers" else command.setting
        was = scheduler.clearing if command.setting == "clear" else scheduler.first_answers
        if was == command.on:
            # As a pause of a paused session is: nothing changes, so nothing is recorded.
            state = "on" if command.on else "off"
            self._refuse("training", command.by, f"{name} is already {state}, so nothing changed")
            return
        scheduler.train(command.setting, command.on)
        at = self._control(
            "training", command.by,
            f"{name} {'on' if command.on else 'off'} for the rest of the run",
            index, setting=command.setting, was=was, now=command.on,
        )
        self._logged("training", command.setting, was, command.on, command.by, at,
                     setting=command.setting)

    def _shapeable(self) -> bool:
        """**Whether the run in progress has training to switch** (the console settings design's
        §8): a training progression (`task.ByCriterion`), a staircase in any of its plan's blocks,
        or the task's pool of pairings. A run with none of them has no switch (`_shaping`,
        `shaping`)."""
        plan, task = self._played, self._task
        if plan is None or task is None:
            return False
        return (isinstance(plan.order, ByCriterion) or task.pool is not None
                or any(block.staircase is not None for block in plan.blocks))

    def _shaping_ahead(self) -> str:
        """**The training switch once every change offered applies** (`_pending`, in its order):
        the last switch offered, else the one in force (`_shaped`). What a switch offered now is
        judged over, and what a revert goes back from."""
        now = self._shaped
        for act in self._pending:
            if act.kind == "shaping":
                now = act.now
        return now

    def _hardest(self, staircase: Staircase) -> object:
        """**A staircase's hardest level as the run's values make it now** (`task.Staircase.at`):
        its last, which a full task holds it at (`task.FullTask`); `None` where a setting it reads
        has no number."""
        try:
            now = staircase.at(self.spec.values,
                               whole=staircase.setting in _whole_numbers(self._task))
        except ValueError:
            return None
        return now.levels[-1]

    def _full_judged(self) -> "tuple[Block, dict] | None":
        """**The run's full task as a block the checks can judge** (`task.FullTask`; `_possible`,
        `_layouts`): its block with its `values` over every condition's own -- where a condition's
        own value would sit -- and its staircase held at its hardest level (`_hardest`), as a
        condition's value, unless its values give that setting; a setting the block or the task
        draws that they give marked given by the conditions (`task.BY_CONDITIONS`); and, apart,
        the pool's setting's value, which no condition gives (`task.Pool`). `None` for a plan
        declaring none. Between trials, never in a frame."""
        plan = self._played
        full = None if plan is None else plan.full
        block = None if full is None else next(
            (block for block in plan.blocks if block.name == full.block), None)
        if block is None:
            return None
        pool = self._task.pool
        given = {name: value for name, value in full.values.items()
                 if pool is None or name != pool.setting}
        base = {name: value for name, value in full.values.items()
                if pool is not None and name == pool.setting}
        staircase = block.staircase
        if staircase is not None and staircase.setting not in given:
            hardest = self._hardest(staircase)
            if hardest is not None:
                given[staircase.setting] = hardest
        drawn = variation.in_force(self._task, block)
        draws = {**block.draws, **{name: BY_CONDITIONS for name in given if name in drawn}}
        return dataclasses.replace(
            block, staircase=None, draws=draws, factorial=None,
            conditions=[dataclasses.replace(condition, values={**condition.values, **given})
                        for condition in block.conditions]), base

    def _shaping(self, command, index: int) -> None:
        """**The training switch** (`link.Shaping`; the console settings design's §8; the PI,
        2026-11-16: "both, a freeze training option and a full task option"), offered between
        trials or while paused and staged to the next boundary (`Pending`, kind `"shaping"`), where
        it applies (`_apply_shaping`), recorded as a `shaping` change row and revertible
        (`Moment.shaping`, `_revert`). **Refused, with the sentence and nothing staged**: a
        position that is none of `task.SHAPING`; a run with no training progression, no staircase
        and no pool, which has no training to switch (`_shapeable`); the position already set, or
        already offered; the full task for a plan declaring none (`Plan.full`); a full task that
        would leave trials no animal can get right (`_possible`); and one whose layout refuses it
        (`_laid_out`), its new layout warnings otherwise accepted by who sent it. `index`, the
        trial about to run, is every branch's.

        **It never raises** (the C3 plan's call 20): it runs beside the pause, outside `_command`'s
        listed `try`, so a check that raises refuses the switch, saying it could not be checked,
        and the session runs on. It passes through no `set` and moves no reward size, no session
        duration and no fluid: a full task's values are task settings (`check`'s `bad-full-task`
        refuses a bounded one at load). Between trials, never in a frame."""
        position = command.position
        try:
            if position not in SHAPING:
                raise Exceeded(f"a training switch is {', '.join(SHAPING)}, and {position!r} is "
                               f"none of them")
            if not self._shapeable():
                raise Exceeded("this run has no training progression, no staircase and no pool, "
                               "so there is no training to switch")
            ahead = self._shaping_ahead()
            if position == ahead:
                staged = " once what is staged applies" if ahead != self._shaped else ""
                raise Exceeded(f"training is already {_SWITCH_SAID[ahead]}{staged}, so nothing "
                               f"changed")
            if position == "full" and self._played.full is None:
                raise Exceeded("this run's plan declares no full task (its Plan.full), so there "
                               "is none to play")
            why = self._possible(shaping=position)
            if why is not None:
                raise Exceeded(why)
            self._laid_out(shaping=position, by=command.by)
            self._pending.append(Pending("shaping", "shaping", was=ahead, now=position,
                                         by=command.by, after=len(self._staged)))
        except Exceeded as refused:
            self._refuse("shaping", command.by,
                         f"the training switch is not moved to {position!r}: {refused}")
        except Exception as broken:  # noqa: BLE001 -- see the docstring
            self._refuse("shaping", command.by, (
                f"the training switch could not be checked ({type(broken).__name__}: {broken}), "
                f"so it is refused and the session runs on"))

    def _apply_shaping(self, act: Pending, trial_number: int, index: int,
                       moment: int | None) -> None:
        """**The training switch applied at the boundary** (`_apply_staged`, whose change id it is
        given; the console settings design's §8), between trials:

        - **frozen**: the scheduler holds the stage (`Scheduler.freeze`), and a suggestion standing
          is withdrawn as `_lapse` withdraws one; no staircase steps from the next trial (`run`),
          and **the stage's clock stops**: its time limit counts no frozen trial's time
          (`Scheduler.clock_held`; the PI, 2026-11-18, "Stop the clock");
        - **full**: the stage left keeps its staircase's level (`_leave`) and the time it has spent
          (`_stage_spent`), a suggestion standing lapses, and the run enters its plan's full
          task's block as a block of its own (`Scheduler.play_full`), closing the open one in the
          stream (`BLOCK_END`) as a move does;
        - **on again from the full task**: the stage left reopens as a block of its own, its
          staircase at the level it was left at (`_rejoin`, `_resumed`; the PI's "Pick up where it
          left"), **and its count, its windows and its time left as they were** (the PI,
          2026-11-18, "Pick up where it was"; `Scheduler.play_full`): the full task's trials and
          its time are the stage's in nothing.

        Then its `shaping` change row, **strobing nothing, with no `sequence`** (XC-513's group 4),
        `name` `"shaping"`, `was` and `now` positions and `meaning` null -- a revert's naming the
        moment it goes back to (`moment`) -- and its line on the changes feed."""
        scheduler = self._scheduler
        was, now = self._shaped, act.now
        opened = None
        if was == "full":
            scheduler.play_full(None, act.by)
            self._rejoin = scheduler.block.name
            opened = f"; block {scheduler.block.name} reopens where it was left"
        if now == "full":
            # **The stage's time as the full task finds it** (the PI, 2026-11-18, "Pick up where it
            # was"): the full task's time is not the stage's, so the stage reopens with the time
            # it had left (frozen time already out of it, `Scheduler.clock_held`).
            self._stage_spent = self._elapsed - self._block_from
            self._leave()
            self._lapse()
            full = self._played.full
            at = next(place for place, block in enumerate(scheduler.blocks)
                      if block.name == full.block)
            scheduler.play_full(at, act.by)
            opened = f"; the run plays its full task, block {scheduler.block.name}"
        if opened is not None:
            if self._levels.end_block():
                self._end_word(BLOCK_END)
            self.blocks_run.append(scheduler.block.name)
            self._block_from = self._elapsed - (self._stage_spent if was == "full" else 0.0)
        scheduler.freeze(now == "frozen")
        if now == "frozen":
            self._lapse(FROZE)
        self._shaped = now
        at = self.wall_now()
        if self._record is not None:
            self._record.change(
                change=self._change, kind="shaping", name="shaping", was=was, now=now, by=act.by,
                at=at, trial_number=trial_number, run=self.run_index, meaning=None,
                event_code=None, **({} if moment is None else {"moment": moment}),
            )
        back = "" if moment is None else f", reverting to {_back_to(moment)}"
        self._feed("shaping", act.by, at,
                   f"{self._pending_said(act)}{back}, from trial {index}{opened or ''}")

    @property
    def shaping(self) -> str:
        """**The training switch, for a console** (telemetry schema 22; the console settings
        design's §8): `"on"`, `"frozen"` or `"full"` while a run with training to switch goes
        (`_shapeable`), else `""`, a run with no switch, and between runs. Read between trials."""
        if self.phase != "running" or not self._shapeable():
            return ""
        return self._shaped

    @property
    def full_task(self) -> bool:
        """**Whether the run's plan declares a full task** (`task.Plan.full`; telemetry schema 22),
        which the switch's *full task* plays; `False` between runs."""
        return (self.phase == "running" and self._played is not None
                and self._played.full is not None)

    @property
    def display_state(self) -> "_link.DisplayRow | None":
        """**What telemetry says of the display** (schema 25; build E's Task 6; the design's §5.2
        item 4): the refresh, format and whether it is the development window, from its mode as the
        run began on it; the refreshes it showed late in the last trial and in the session, and the
        reports lost before the boundary read them, the frames it never took (`missed_*`, the
        whole-build review's I1); and whether it is alive now. `None` before any run. Read between
        trials, at each boundary's frame."""
        mode = self._display_mode
        if mode is None:
            return None
        return _link.DisplayRow(
            refresh_mhz=mode.refresh_mhz, format=mode.format, development=mode.development,
            late_last_trial=self._late_last_trial, late_session=self._late_session,
            unread_last_trial=self._unread_last_trial, unread_session=self._unread_session,
            missed_last_trial=self._missed_last_trial, missed_session=self._missed_session,
            alive=bool(self.display.alive()))

    def _display_read(self, counting: bool) -> None:
        """**The display's reports since the last read, at a trial's boundary** (never in a
        frame): read into the buffer made as the run began; when `counting` (the trial just ended),
        the refreshes it showed late, never an idle one, and the reports the ring lost before this
        read, and the frames it never took (`Client.missed`), as the last trial's and added to the
        session's; otherwise (before a trial) read and let go, so the trial's count is its own."""
        missed = self.display.missed
        if counting:
            self._missed_last_trial = missed - self._missed_seen
            self._missed_session += self._missed_last_trial
        self._missed_seen = missed
        into = self._reports
        late = lost = 0
        while True:
            rows = self.display.reports(into)
            if counting:
                flags = into.flags[:rows]
                late += int((((flags & _shm.LATE) != 0) & ((flags & _shm.IDLE) == 0)).sum())
                lost += into.lost
            if rows < into.capacity:
                break
        if counting:
            self._late_last_trial, self._unread_last_trial = late, lost
            self._late_session += late
            self._unread_session += lost

    @property
    def withdrawals(self) -> tuple:
        """**The acts of the run in progress a withdrawal took back, by command id** (`link.Telemetry
        .withdrawals`; the console interface rework's whole-build review, I1), oldest first, the
        newest `link.REFUSAL_HISTORY`: the rig's word that each was withdrawn, which the page waits
        for before it says so. Empty between runs. Read between trials."""
        return tuple(self._withdrawn_cids)

    @property
    def groups(self) -> tuple:
        """**The task's groups, for a console** (`task.Group`; `link.GroupRow`; telemetry schema
        23; the console interface rework's Task 7): each as `(name, settings, sentence, section)`
        -- its title, its settings in the order it declares them, its sentence or `None` where it
        declares none, and the section its first setting sits in (`task.section_of`), which every
        one of them shares (`check`'s `bad-group`). The task's declaration, so between runs too; `()`
        before a task is loaded. Read between trials."""
        params = self._params()
        task = self._task
        if task is None:
            return ()
        return tuple(
            (group.name, group.settings, group.sentence or None,
             section_of(params[group.settings[0]]) if group.settings[0] in params else OTHER)
            for group in task.groups)

    def _move(self, command, index: int, step: str) -> None:
        """**A person moves the run on to its next block, or back one** (`link.NextBlock`,
        `link.BackBlock`; engine build C2b; the PI, 2026-10-19, "'Next' and 'back one'": "Both
        directions by hand, each recorded with who"), between trials or while paused: the scheduler
        moves (`Scheduler.move`), the open block closes in the stream (`BLOCK_END`, where it ran a
        trial) as an advance's does, its time starts afresh, and `controls.jsonl` records who moved
        it from which block to which, and a drummed trial waiting that the move dropped (the plan's
        science review, M5), the run's end row how the block ended. **The row names no event
        code** (the engineering review, C1): wl-preproc times the n-th row naming a code by the
        n-th time that code was strobed, and every block that ends on its own strobes `BLOCK_END`
        with no row, so a move's row is timed by its own instant. **Refused with the sentence**,
        nothing changed, where there is no such block: a plain run is one block, and the first or
        last block of a plan has none before or after it.

        **A confirmation** (the pop-out search build, 2026-11-07; the PI, "Rig suggests, trainer
        confirms"): a move naming the rig's suggestion it answers (`command.suggestion`) is
        refused with the sentence, nothing moved, unless that suggestion stands and is this move
        (`_unanswerable`) -- one withdrawn as its bar dropped before the answer arrived among them
        (the plan's Review Focus 2) -- and its row names it (`suggestion`), as wl-preproc accepted.
        A move naming none is a move by hand, as before, and a suggestion standing lapses with
        it (`_lapse`)."""
        scheduler = self._scheduler
        if self._run is not None and self._run.plan is None and not self._run.blocks:
            self._refuse(command.KIND, command.by, (
                "a plain run is one block, so there is no block to move to; a run of one of the "
                "task's plans moves between its blocks"))
            return
        if scheduler.full:
            # **The full task has no moves** (the console settings design's §8): the stage it left
            # reopens as training is switched on again.
            self._refuse(command.KIND, command.by, (
                f"the run plays its full task, block {scheduler.block.name}, which has no moves; "
                f"switch training on, and the stage it left reopens"))
            return
        answered = command.suggestion
        if answered is not None:
            said = self._unanswerable(
                command.KIND, answered, MOVE_UP if step == NEXT else MOVE_BACK,
                f"nothing moved, and the run stays in block {scheduler.block.name}")
            if said is not None:
                self._refuse(command.KIND, command.by, said)
                return
        was, dropped = scheduler.block.name, scheduler.drum_waiting
        # **The widening offered beside a move up the trainer takes** (the PI, 2026-11-07,
        # "Re-offer the other at once"), with the bar it stands on, before the move empties it.
        beside = (self._widening if answered is not None and step == NEXT else None)
        bar = None if beside is None else scheduler.bar(MOVE_WIDEN)
        said = scheduler.move(step, command.by)
        if said is not None:
            self._refuse(command.KIND, command.by, said)
            return
        self._leave()
        if answered is not None:
            self._suggested.fate = CONFIRMED
            self._suggested = None
        self._lapse()
        if self._levels.end_block():
            self._end_word(BLOCK_END)
        self.blocks_run.append(scheduler.block.name)
        self._block_from = self._elapsed
        what = "next block" if step == NEXT else "back one"
        self._control(
            command.KIND, command.by,
            f"{what}: from block {was} to block {scheduler.block.name}"
            + ("" if answered is None else f", confirming the rig's suggestion {answered}")
            + ("" if dropped is None else f"; the drummed trial of {dropped} waiting was dropped"),
            index, block=was, to=scheduler.block.name, dropped=dropped,
            **({} if answered is None else {"suggestion": answered}),
        )
        if beside is not None:
            self._remake_widening(beside, bar)

    def _decline(self, command, index: int) -> None:
        """**A person holds instead of making the move the rig suggests** (`link.Decline`, the
        console's *Hold*; the pop-out search build, 2026-11-07; the PI, "Rig suggests, trainer
        confirms"), between trials or while paused: the run stays where it is, the change log
        records a `declined` row with who held and the suggestion it answers (as wl-preproc
        accepted), and the rig suggests that move again only once a fresh window of answers
        meets its bar (`scheduler.Scheduler.decline`; an engineering call: a hold is not asked
        again on the answers it was given on; the PI, the same day, "After 50 new tries").
        **Refused with the sentence**, nothing recorded, unless that suggestion stands
        (`_unanswerable`). Touches no reward, bounded setting, clock or pump.

        **One hold holds the whole prompt** (the pop-out search build's Task 5; the design's
        §3.4: "when one window of trials meets both bars, one prompt offers both, the stage
        first"): a move up and a widening of the pool stand on one window (`Scheduler.widening`),
        so a hold naming either holds both, a `declined` row each, the stage's first, each naming
        the suggestion it answers -- the stage's naming the block, the widening's the pool's
        setting at its value."""
        said = self._unanswerable(command.KIND, command.suggestion, None,
                                  "there is nothing to hold")
        if said is not None:
            self._refuse(command.KIND, command.by, said)
            return
        named, held = self._suggestions[command.suggestion], self._scheduler.block.name
        # One prompt is a move up and a widening on one window: never a move back, and never a
        # widening carried from the stage left (`_remake_widening`), which stands on its own bar
        # (the re-review, I-3).
        prompt = [named] + [other for other in (self._suggested, self._widening)
                            if other is not None and other is not named
                            and MOVE_BACK not in (other.move, named.move)
                            and other.carried is None and named.carried is None]
        at = self.wall_now()
        for offered in sorted(prompt, key=lambda offered: offered.change):
            offered.fate = DECLINED
            if offered is self._suggested:
                self._suggested = None
            if offered is self._widening:
                self._widening = None
            self._scheduler.decline(offered.move)
            self._feed("decline", command.by, at,
                       f"held in block {held}: the rig's suggestion {offered.change}, "
                       f"{self._offer_said(offered, stage=False)}, declined; it is suggested again "
                       f"once a fresh window of answers meets its bar")
            if offered.move == MOVE_WIDEN:
                pool = self._task.pool.setting
                value = self.spec.values.get(pool)
                self._logged("declined", pool, value, value, command.by, at,
                             suggestion=offered.change)
            else:
                self._logged("declined", "block", held, held, command.by, at,
                             suggestion=offered.change)

    @staticmethod
    def _offer_said(offered: "_Suggested", *, stage: bool = True) -> str:
        """What a suggestion offers, in words: `to move up from Alone to Crowd` (`to move up to
        Crowd` without its `stage`), or `to widen the pool in Alone` (`to widen the pool`)."""
        if offered.move == MOVE_WIDEN:
            return "to widen the pool" + (f" in {offered.block}" if stage else "")
        return (f"to move {offered.move}" + (f" from {offered.block}" if stage else "")
                + f" to {offered.to}")

    def _unanswerable(self, kind: str, answered: object, move: str | None,
                      tail: str) -> str | None:
        """**Why an answer to the rig's suggestion `answered` is refused**, ending in `tail`, or
        `None` where it may be given (the pop-out search build; the plan's Review Focus 2): it
        names a suggestion by its id, a whole number from 1 (the wire's rule again, so a command
        that reached the session another way meets it); one the rig made in this run; one still
        standing -- not withdrawn as its bar stopped holding, nor already declined or confirmed,
        nor lapsed as the run left its stage; and, for a move (`move`), that move."""
        if isinstance(answered, bool) or not isinstance(answered, int) or answered < 1:
            return (f"a {kind!r} command names the rig's suggestion by its id, a whole number "
                    f"from 1, and {_link._quoted(answered)} is not one; {tail}")
        offered = self._suggestions.get(answered)
        if offered is None:
            return f"the rig made no suggestion {answered} in this run; {tail}"
        which = self._offer_said(offered)
        if offered.fate == WITHDRAWN:
            return (f"the rig's suggestion {answered}, {which}, was withdrawn when its bar no longer "
                    f"held, missed by more than its margin, before this answer arrived; {tail}")
        if offered.fate == LAPSED:
            return (f"the rig's suggestion {answered}, {which}, lapsed when the run left block "
                    f"{offered.block}; {tail}")
        if offered.fate == REMADE:
            return (f"the rig's suggestion {answered}, {which}, was made again as suggestion "
                    f"{offered.remade_as} when the trainer took the other half of its prompt; "
                    f"answer that one; {tail}")
        if offered.fate is not None:
            return f"the rig's suggestion {answered}, {which}, was already {offered.fate}; {tail}"
        if move is not None and offered.move != move:
            return f"the rig's suggestion {answered} is {which}, not {move}; {tail}"
        return None

    def _suggest(self) -> None:
        """**What the rig suggests, kept in step with its bar** (`scheduler.Scheduler.suggestion`;
        the pop-out search build, 2026-11-07; the PI, "Rig suggests, trainer confirms"), between
        trials, after each trial is recorded, never in a frame. **A suggestion whose bar is missed
        by more than the plan's margin withdraws itself** (the plan's Review Focus 2; the PI,
        2026-11-08, "Stay up until 3 below"; `Scheduler.holds`): the changes feed says so with
        the numbers, and an answer arriving after is refused (`_unanswerable`); no row records
        a withdrawal (wl-preproc was told of no such kind), the trial lines holding what withdrew
        it. **A new one** is a `suggested` change row, from no one, naming the move, the stage it
        was judged in and the one it suggests, the bar's numbers and whether every trial of its
        window was at the stage's hardest step (always, to move up, whose window holds only
        those), strobing nothing (as wl-preproc accepted), and a line on the changes feed; a
        person answers it by its row's id (`Session.suggestion`). One stands at a time, made once
        however long its bar stays met.

        **Then the pool's widening** (`_suggest_widening`; the pop-out search build's Task 5): one
        window meeting both bars, one prompt offers both, the stage's first (the design's §3.4).

        **Nothing while training is frozen or the full task plays** (the console settings design's
        §8: "no suggestions"; `Scheduler.freeze`, `play_full`): the switch withdrew any standing
        (`_apply_shaping`)."""
        if self._scheduler.frozen or self._scheduler.full:
            return
        self._suggest_stage()
        self._suggest_widening()

    def _suggest_stage(self) -> None:
        """`_suggest`'s move between stages (`scheduler.Scheduler.suggestion`)."""
        scheduler = self._scheduler
        now = scheduler.suggestion
        standing = self._suggested
        # **A suggestion stands until its bar is missed by more than the margin** (the PI,
        # 2026-11-08, "Stay up until 3 below"; `Scheduler.holds`), and a move back gives way to a
        # move up met, which counts first, as it always has.
        if standing is not None and (not scheduler.holds(standing.move) or (
                standing.move == MOVE_BACK and now is not None and now.move == MOVE_UP)):
            standing.fate, self._suggested = WITHDRAWN, None
            correct, of, hardest = scheduler.bar(standing.move)
            margin = scheduler._margin()
            by = f", by more than its margin of {margin}" if margin else ""
            if standing.move == MOVE_UP:
                why = (f"{correct} of the last {of} answers at its hardest step right, under its "
                       f"{scheduler.criterion_now[0]:.0%}{by}")
            else:
                why = (f"{correct} of the last {of} first answers right, no longer under its "
                       f"{scheduler.fall_back_now[0]:.0%}{by}")
            self._feed("suggestion", None, self.wall_now(),
                       f"the rig's suggestion {standing.change}, to move {standing.move} from "
                       f"{standing.block} to {standing.to}, is withdrawn: {why}")
        if now is None or self._suggested is not None:
            return
        at = self.wall_now()
        self._logged("suggested", "block", now.block, now.to, None, at, move=now.move,
                     block=now.block, bar={"correct": now.correct, "of": now.of},
                     at_hardest=now.at_hardest)
        self._suggested = _Suggested(self._change, now.move, now.block, now.to)
        self._suggestions[self._change] = self._suggested
        if now.move == MOVE_UP:
            bar = f"{now.correct} of the last {now.of} answers at its hardest step right"
            answer = "next block"
        else:
            bar = (f"{now.correct} of the last {now.of} first answers right, under its "
                   f"{scheduler.fall_back_now[0]:.0%}")
            answer = "back one"
        self._feed("suggestion", None, at,
                   f"the rig suggests moving {now.move} from {now.block} to {now.to}: {bar}; "
                   f"confirm with {answer}, or hold")

    def _lapse(self, fate: str = LAPSED) -> None:
        """**A suggestion standing lapses as the run leaves its stage otherwise** -- a person's
        move naming none, or the stage's time (the pop-out search build): an answer naming it is
        refused, saying so (`_unanswerable`). Nothing is said or recorded: the move's own line
        and row say where the run went. **So does a widening of the pool offered in that stage**
        (the pop-out search build's Task 5): the pool carries into the next stage, where the bar
        is judged afresh. **`fate` `FROZE`** as training is frozen (`_apply_shaping`)."""
        for offered in (self._suggested, self._widening):
            if offered is not None:
                offered.fate = fate
        self._suggested = self._widening = None

    def _remake_widening(self, beside: "_Suggested", bar: tuple) -> None:
        """**The widening offered beside a move up the trainer took, offered again at once** (the
        PI, 2026-11-07, on the build's review, I8: "Re-offer the other at once": "After the trainer
        takes one, the other comes straight back if its bar still holds"), between trials, in the
        stage moved to, where the pool carried over: a new suggestion, its own `suggested` row
        naming the one it makes again (`remakes`), **judged on the window that met it** -- the bar
        it stood on in the stage left (`_Suggested.carried`), which no answer in the new stage
        withdraws; it stands until the trainer widens the pool, holds it (the decline rule as
        ever) or the run leaves the stage, or the pool holds every pairing. The one it makes again
        is answered (`REMADE`)."""
        pool = self._task.pool if self._task is not None else None
        if pool is None:
            return
        value = self.spec.values.get(pool.setting)
        pooled = pool.pairings(value) if pool.unpooled(value) is None else pool.choices
        if len(pooled) >= len(pool.choices):
            return
        correct, of, hardest = bar
        at = self.wall_now()
        stage = self._scheduler.block.name
        self._logged("suggested", pool.setting, value, None, None, at, move=MOVE_WIDEN,
                     block=stage, bar={"correct": correct, "of": of}, at_hardest=hardest,
                     remakes=beside.change)
        made = _Suggested(self._change, MOVE_WIDEN, stage, None, carried=(correct, of, hardest))
        beside.fate, beside.remade_as = REMADE, made.change
        self._widening = made
        self._suggestions[made.change] = made
        self._feed("suggestion", None, at,
                   f"the rig suggests widening the pool in {stage} again, as suggestion "
                   f"{made.change} (its suggestion {beside.change} beside the move up): {correct} "
                   f"of the last {of} answers at {beside.block}'s hardest step right, the window "
                   f"that met it; widen it with a value of {pool.setting} holding more, or hold")

    def _remake_move(self, stage: "_Suggested") -> None:
        """**The move up offered beside a widening the trainer took, offered again at once** (the
        PI, 2026-11-07, "Re-offer the other at once"; `_repooled`), between trials: a new
        suggestion, its own `suggested` row naming the one it makes again (`remakes`), judged on
        the window that met it, which the widening did not empty (`Scheduler.afresh`'s
        `keep_up`), and kept in step with it from then on, as any (`_suggest_stage`). The one it
        makes again is answered (`REMADE`). **Its bar holds where the margin says** (the
        re-review 2, I-1; `Scheduler.holds`), as a standing suggestion is judged: `_repooled` calls
        this only where it does, so the window kept and the `remakes` row go together, and a
        crash-resume replays what the run kept."""
        scheduler = self._scheduler
        correct, of, hardest = scheduler.bar(MOVE_UP)
        at = self.wall_now()
        self._logged("suggested", "block", stage.block, stage.to, None, at, move=MOVE_UP,
                     block=stage.block, bar={"correct": correct, "of": of},
                     at_hardest=hardest, remakes=stage.change)
        made = _Suggested(self._change, MOVE_UP, stage.block, stage.to)
        stage.fate, stage.remade_as = REMADE, made.change
        self._suggested = made
        self._suggestions[made.change] = made
        self._feed("suggestion", None, at,
                   f"the rig suggests moving up from {stage.block} to {stage.to} again, as "
                   f"suggestion {made.change} (its suggestion {stage.change} beside the "
                   f"widening): {correct} of the last {of} answers at its hardest step right; "
                   f"confirm with next block, or hold")

    def _suggest_widening(self) -> None:
        """**The rig's suggestion to widen the pool, kept in step with its bar** (`task.Pool`;
        `scheduler.Scheduler.widening`; the pop-out search build, 2026-11-07, its design §3.2 and
        §3.4; the PI, "Start with fewer, add more", "Same rule: rig suggests"), between trials,
        after the stage's (`_suggest`), never in a frame: **the bar to move up, judged over every
        pairing pooled**, met while the pool has a pairing left to add. A new one is a `suggested`
        change row of `move` `"widen"`, from no one, naming the pool's setting, its value as
        `was` and no `now` -- it names no pairings: the trainer picks them ("Trainer picks at the
        prompt") -- the stage it was judged in, the bar's numbers and `at_hardest`, strobing
        nothing (as wl-preproc accepted), and a line on the changes feed. **The trainer widens
        with a `set` of the pool's setting** (`_repooled` confirms it as the value applies), or
        holds (`_decline`). A widening whose bar is missed by more than the margin withdraws
        itself, as the stage's does. One stands at a time."""
        pool = self._task.pool if self._task is not None else None
        if pool is None:
            return
        scheduler = self._scheduler
        value = self.spec.values.get(pool.setting)
        pooled = pool.pairings(value) if pool.unpooled(value) is None else pool.choices
        now = scheduler.widening if len(pooled) < len(pool.choices) else None
        standing = self._widening
        if (standing is not None and standing.carried is not None
                and len(pooled) < len(pool.choices)):
            # Made again beside a move up the trainer took: judged on the window that met it.
            return
        if standing is not None and not (len(pooled) < len(pool.choices)
                                         and scheduler.holds(MOVE_WIDEN)):
            # Withdrawn once its bar is missed by more than the margin (`Scheduler.holds`), or the
            # pool has no pairing left to add.
            standing.fate, self._widening = WITHDRAWN, None
            correct, of, _ = scheduler.bar(MOVE_WIDEN)
            margin = scheduler._margin()
            by = f", by more than its margin of {margin}" if margin else ""
            self._feed("suggestion", None, self.wall_now(),
                       f"the rig's suggestion {standing.change}, to widen the pool in "
                       f"{standing.block}, is withdrawn: {correct} of the last {of} answers at its "
                       f"hardest step right, under its {scheduler.criterion_now[0]:.0%}{by}")
        if now is None or self._widening is not None:
            return
        at = self.wall_now()
        self._logged("suggested", pool.setting, value, None, None, at, move=now.move,
                     block=now.block, bar={"correct": now.correct, "of": now.of},
                     at_hardest=now.at_hardest)
        self._widening = _Suggested(self._change, now.move, now.block, None)
        self._suggestions[self._change] = self._widening
        held = f"{len(pooled)} pairing{'' if len(pooled) == 1 else 's'} of {len(pool.choices)}"
        self._feed("suggestion", None, at,
                   f"the rig suggests widening the pool in {now.block}: {now.correct} of the last "
                   f"{now.of} answers at its hardest step right, over the {held} it holds; widen "
                   f"it with a value of {pool.setting} holding more, or hold")

    def _confirms(self) -> dict:
        """**The widening the pool's value confirms, as the change row applying it names it**
        (XC-491; wl-preproc's answer of 2026-11-14), between trials: `{"suggestion": <the
        widening's change id>}` where a widening stands and the pool's value now, applied at this
        boundary, adds a pairing to its value at the last (`_pool_adds`, the rule `_repooled`
        confirms it by as the boundary's changes are seen) -- the field a confirming `next_block`
        or `back_block` row carries -- whatever applied it, a `set`, a `hand_back` or a `revert`.
        `{}` with no widening standing, and on a pool change that adds nothing, which withdraws
        the widening and names nothing. Asked by `_apply_staged` of the last row of its pass that
        moves the pool's value, once that value is in `spec.values`, so no later row moves it
        before `_repooled` reads it."""
        pool = self._task.pool if self._task is not None else None
        if pool is None or self._widening is None:
            return {}
        added = _pool_adds(pool, self._pool_was, self.spec.values.get(pool.setting))
        return {"suggestion": self._widening.change} if added else {}

    def _repooled(self) -> None:
        """**The pool changed** (`task.Pool`; the pop-out search build's Task 5), seen at the
        boundary its new value applies at (`_apply_staged`), between trials, never in a frame,
        however it changed: a person's `set` -- the trainer's widening -- a hand-back or a revert.
        **Both bars start afresh** (`scheduler.Scheduler.afresh`): they judge the pairings pooled
        now (the design's §3.4). **The staircase stays where it is** ("a widening leaves the
        staircase where it is"). **The prompt standing is answered**: a widening offered is
        confirmed where the pool gained a pairing, else withdrawn, and a move offered is
        withdrawn, its bar started afresh; under a confirmed progression the changes feed says
        so in one line, beside the `set` row the change log has with who. **The change row that
        applied the new value names the widening it confirms** (`"suggestion"`; XC-491,
        wl-preproc's answer of 2026-11-14; `_confirms`), judged by the same rule as here
        (`_pool_adds`). The run's first look at its pool says nothing; nor does a value naming
        no pool, which the trial loop's backstop ends the run on before its next trial
        (`check.unpooled`)."""
        pool = self._task.pool if self._task is not None else None
        if pool is None:
            return
        now = self.spec.values.get(pool.setting)
        was, self._pool_was = self._pool_was, now
        # The rule the row applying `now` named the widening by (`_pool_adds`, `_confirms`).
        added = _pool_adds(pool, was, now)
        if added is None:
            return
        scheduler = self._scheduler
        said = []
        widening, stage = self._widening, self._suggested
        # **The trainer took the widening while a move up stood beside it** (the PI, 2026-11-07,
        # "Re-offer the other at once": "Taking the widening does not first empty the move-up
        # window"): the move up keeps its window and is offered again at once (`_remake_move`).
        again = (added and widening is not None and stage is not None
                 and stage.move == MOVE_UP and scheduler.holds(MOVE_UP))
        scheduler.afresh(keep_up=again)
        if widening is not None:
            widening.fate = CONFIRMED if added else WITHDRAWN
            said.append(f"the rig's suggestion {widening.change}, to widen the pool, is "
                        f"{widening.fate}")
        if stage is not None and not again:
            stage.fate = WITHDRAWN
            said.append(f"the rig's suggestion {stage.change}, {self._offer_said(stage)}, is "
                        f"withdrawn")
        self._widening = self._suggested = None
        if scheduler.confirming:
            self._feed("suggestion", None, self.wall_now(),
                       f"the pool changed in {scheduler.block.name}, so the bars start afresh on "
                       f"the pairings pooled now"
                       + (", but the window to move up, which the move up beside the widening "
                          "stands on" if again else "")
                       + "".join(f"; {each}" for each in said))
        if again:
            self._remake_move(stage)

    def _hand_back(self, command, index: int) -> None:
        """**A person hands a setting back** (`link.HandBack`; engine build C3's spec §6; the PI,
        2026-10-30, Q7a, "Yes, a 'hand back' button": "from the next trial the conditions' values
        apply again, trials no longer marked; recorded as a change"), offered between trials or
        while paused and applied at the next boundary among the values staged (`Pending`,
        `_apply_staged`): the person's hold ends (`_edited`), and the setting goes back to the
        run's own value (`_run_values`, the task's start under the run's; the C3 plan's call 23),
        over which the open block's conditions or its draw give it again. Its row says what takes
        it back (`_to`): `"draw"` where a draw of it is in force, `"conditions"` where a condition
        gives it, else `"run"`, with the run's value as `now` -- read as it applies, in the block
        its next trial plays (the C3 plan's engineering review, M-1). Typing the old value back
        still does not hand it back; this does. `index`, the trial about to run, is every branch's.

        **A setting a person's draw gives is handed back the same way** (`_forms`; the console
        settings build): its draw ends, and its row's `was` is that draw, every field.

        **Refused, with the sentence and nothing changed**: a ceiling's name -- a reward size is
        never held as a task setting, so a hand-back never reaches one -- a name the task does not
        declare, one no person holds nor draws once what is offered applies (`_ahead`), and one
        whose hand-back would leave trials no animal can get right (`_possible`; the C3 spec §9),
        or whose run value is past a declared bound, a hard limit since the console settings
        plan's Task 4 (`_beyond_range`: `past-limit`; the C3 plan's engineering review, I-3), or
        whose layout refuses it, its new layout warnings otherwise accepted (`_laid_out`).
        **It never raises** (the C3 plan's call 20; its review, I-1): it runs beside the pause,
        outside `_command`'s listed `try`, so a check that raises refuses the hand-back, saying it
        could not be checked, and the session runs on. **It does not pass through `set`**: it
        carries no new value, only the run's own, as the run started (judged then for trials no
        animal can get right, and in a `wlx taskd` session checked by its pre-flight); the C3
        plan's Appendix A, item 5, approved by the PI, 2026-10-31. Run between trials, never in a
        frame. Not welfare-critical: the branch handing to it is `_command`'s."""
        name = command.name
        try:
            if name in self.spec.bounds.ceilings:
                raise Exceeded("it is a welfare ceiling, never a task setting a person holds")
            if is_reward_setting(name):
                # REW-11 extended (the reward structure's §6): it applies as a person sets it.
                raise Exceeded(f"it is {REWARD_SETTING_SAID} and never hands back (REW-11)")
            if name not in self._declared:
                raise Exceeded("it is not a setting this task declares")
            values, held, _, formed = self._ahead()
            if name not in held and name not in formed:
                raise Exceeded("no person holds it in this run, so there is nothing to hand back")
            to = self._to(name)
            why = self._possible(handed=frozenset({name}))
            if why is not None:
                raise Exceeded(why)
            restored = self._run_values.get(name)
            if restored is not None and _outside(self._declared[name], restored):
                # The run's own value, outside its declared range, meets the ranges widened since
                # and the values held now, as a typed value would (the C3 plan's engineering
                # review, I-3): it was checked widened only as the run started.
                self._beyond_range(name, restored, command.by)
            # And the layout it leaves (`_laid_out`; the console settings design's §4).
            self._laid_out(handed=frozenset({name}), by=command.by)
            ended = formed.get(name)
            self._pending.append(Pending(
                "hand_back", name,
                was=values.get(name) if ended is None else variation.recorded(
                    ended, self._declared[name]),
                now=self._run_values.get(name) if to == "run" else None, by=command.by,
                after=len(self._staged), to=to, form=ended,
            ))
        except Exceeded as refused:
            why = f"{name!r} is not handed back: {refused}"
            self._ceiling_refused(name, None, command.by, why, index)
            self._refuse(name, command.by, why)
        except Exception as broken:  # noqa: BLE001 -- see the docstring
            self._refuse(name, command.by, (
                f"the hand-back of {name!r} could not be checked ({type(broken).__name__}: "
                f"{broken}), so it is refused and the session runs on"))

    def _range(self, command, index: int) -> None:
        """**A person changes the numbers of a drawn range live** (`link.SetRange`; engine build
        C3's spec §6; the PI, 2026-10-30, Q7b, "Yes, range changes live": "recorded as a change;
        trials stay drawn, not overridden; the record says which range each trial was drawn
        from"), offered between trials or while paused and applied at the next boundary among the
        values staged (`Pending`, `_apply_staged`): the draw the open block uses -- its own, else
        the task's (`variation.in_force`) -- takes the numbers given, laid over those in force, a
        range applied or offered before included (`variation.with_numbers`, the kind kept), for
        the rest of the run wherever that draw applies (the C3 plan's call 22). Its trials are
        drawn from it and name its change (`_draw`). `index`, the trial about to run, is every
        branch's.

        **Refused, with the sentence and nothing changed**, in this order:
        - a ceiling's name (a reward size is never drawn), and a name the task does not declare;
        - a setting the open block does not draw by its own draw or the task's -- and, said as
          such, a condition's own range (the PI, 2026-10-30, "Not in C3": set one value over it,
          or hand it back);
        - a setting declared not live-editable (as `set` refuses a value of it), and one placing a
          direction (`variation.directions`), declared in the task's terms and shown from 0 to 360
          (XC-445);
        - a weighted set or a prepared list (XC-443), and a number its kind does not change live
          (`variation.LIVE_NUMBERS`);
        - numbers that cannot be drawn (`check.undrawable`), and for a whole setting an end that is
          no whole number (`_whole_ends`; the console interface plan's Task 4), each judged alone
          (`_range_new`, which an apply of several asks too);
        - numbers that would leave trials no animal can get right (`_possible`; the C3 spec §9), or
          whose extreme is past a declared bound, a hard limit since the console settings plan's
          Task 4 (`_beyond_range`: `past-limit`);
        - numbers whose layout refuses them, a stimulus off the field at one of the draw's ends,
          the new layout warnings otherwise accepted by who sent it and said (`_laid_out`). §9 is
          asked first, so a range it refuses writes no warning.

        **It never raises** (the C3 plan's call 20; its review, I-1): it runs beside the pause,
        outside `_command`'s listed `try`, so a check that raises refuses the range, saying it
        could not be checked, and the session runs on. **It does not pass through `set`**: a range
        is a draw's numbers, never one value, each a finite number decoded by `link._setting` on
        the wire; the C3 plan's Appendix A, item 5, approved by the PI, 2026-10-31. Run between
        trials, never in a frame. Not welfare-critical: the branch handing to it is
        `_command`'s."""
        name = command.name
        try:
            declared, key, drawn, new = self._range_new(command)
            why = self._possible(ranges={key: new})
            if why is not None:
                raise Exceeded(why)
            for end in variation.extremes(new, declared):
                if _outside(declared, end):
                    self._beyond_range(name, end, command.by)
            # And the layout it leaves, judged at both its ends (`_laid_out`; the console settings
            # design's §4).
            self._laid_out(ranges={key: new}, by=command.by)
            self._pending.append(Pending(
                "range", name, was=variation.recorded(drawn, declared),
                now=variation.recorded(new, declared), by=command.by, after=len(self._staged),
                key=key, draw=new,
            ))
        except Exceeded as refused:
            why = f"the range of {name!r} is not changed: {refused}"
            self._ceiling_refused(name, dict(command.numbers), command.by, why, index)
            self._refuse(name, command.by, why)
        except Exception as broken:  # noqa: BLE001 -- see the docstring
            self._refuse(name, command.by, (
                f"the range of {name!r} could not be checked ({type(broken).__name__}: "
                f"{broken}), so it is refused and the session runs on"))

    def _range_new(self, command) -> tuple:
        """**What `_range` refuses of a range on its own**, before the run is judged with it, and the
        draw it would put in force: `(declared, key, drawn, new)`, the setting's declaration, its
        draw's key (`variation.in_force`'s), the draw in force over all offered ahead of it and the
        new one. `Exceeded` with its sentence, in `_range`'s order through numbers that cannot be
        drawn (`check.undrawable`), and **for a whole setting an end that is no whole number**
        (`Param.whole`; the console interface plan's Task 4, the controller's ruling: a range's
        ends judged whole, as a value is; whether its draw gives whole values between them is not
        this build's). What an apply of several asks of each of its ranges (`_apply_many`). Between
        trials, never in a frame."""
        name = command.name
        if name in self.spec.bounds.ceilings:
            raise Exceeded("it is a welfare ceiling, which is never drawn")
        if is_reward_setting(name):
            # REW-11 extended (the reward structure's §6): neither a range nor a person's draw.
            raise Exceeded(f"it is {REWARD_SETTING_SAID}, which is never drawn (REW-11)")
        declared = self._declared.get(name)
        if declared is None:
            raise Exceeded("it is not a setting this task declares")
        block = self._scheduler.block
        in_force = variation.in_force(self._task, block)
        if name not in in_force:
            own = [condition.name for condition in block.conditions
                   if name in variation.own_ranges(condition)]
            if own:
                raise Exceeded(
                    f"in block {block.name!r} it is drawn from condition {own[0]!r}'s own "
                    f"range, and a condition's own range is not changed live in engine build "
                    f"C3 (the PI, 2026-10-30, \"Not in C3\"): set one value over it, or hand "
                    f"it back; editing it is a condition edit, the rig-edit build's")
            raise Exceeded(f"block {block.name!r} does not draw it, by its own draw or the "
                           f"task's")
        if not declared.live:
            raise Exceeded("it is declared not live-editable by this task")
        if name in variation.directions(self._task):
            raise Exceeded(
                "it places a direction, whose range is not changed live in engine build C3 "
                "(XC-445): the task declares it in its own terms, and the console shows it "
                "from 0 to 360")
        drawn, key = in_force[name]
        _, _, ranges, _ = self._ahead()
        if ranges.get(key) is not None:
            drawn = ranges[key]
        kind = type(drawn).__name__
        fields = variation.LIVE_NUMBERS.get(type(drawn))
        if fields is None:
            raise Exceeded(
                f"it is drawn from a {kind}, which is not changed live in engine build C3 "
                f"(XC-443): only a Uniform's, a TruncatedNormal's and a NonAging's numbers "
                f"are")
        unknown = [number for number in command.numbers if number not in fields]
        if unknown:
            raise Exceeded(f"{', '.join(map(repr, unknown))} is no number of a {kind} changed "
                           f"live; its live numbers are {', '.join(fields)}")
        new = variation.with_numbers(drawn, dict(command.numbers))
        cannot = undrawable(new, declared)
        if cannot is not None:
            raise Exceeded(f"{variation.words(new, declared.unit)} cannot be drawn: {cannot}")
        self._whole_ends(declared, new)
        return declared, key, drawn, new

    def _whole_ends(self, declared: Param, draw) -> None:
        """**A whole setting's draw refused where an end is no whole number** (`Param.whole`; the
        console interface plan's Task 4, the controller's ruling: a range's and a form's ends are
        judged whole, as a value is in `_value_faults`): `Exceeded` naming the end. Its ends only
        (`variation.extremes`): whether the draw gives whole values between them is not this
        build's (filed for the build's Task 10)."""
        if not declared.whole:
            return
        for end in variation.extremes(draw, declared):
            if not float(end).is_integer():
                raise Exceeded(f"{declared.name} is a whole number of {declared.unit}, and "
                               f"{variation.words(draw, declared.unit)} reaches {end:g}, which is "
                               f"not one")

    def _form(self, command, index: int) -> None:
        """**A person switches a timing setting to drawn on its card** (`link.SetForm`; the console
        settings design's §3; the PI, 2026-11-16: every timing setting "fixed or drawn", "staged
        until the next trial, like any change"), offered between trials or while paused and applied
        at the next boundary among the values staged (`Pending`, `_apply_staged`): from then on
        each trial draws the setting from the person's draw (`_forms`, `_draw`), over the block's
        conditions, its draw and its staircase, as a held value is, until a value typed on the
        card, a hand-back or a revert ends it. **A timing setting's is drawn fresh on a repeat**
        (`FRESH`; the controller's call on the PI's "Follow same/fresh": "the wait is new"), **any
        other's as the draw it replaces** (`_replaced_repeat`; the drawings' try-out revision,
        Ruling 4), and **a non-aging draw derives its decay from its two ends**
        (`NonAging.between`; TSK-15's revision). **A setting the task draws is drawn from its card
        too** (`_drawable`), "Array layouts" a list of turns a person sets.
        `index`, the trial about to run, is every branch's.

        **Refused, with the sentence and nothing staged**, in this order:
        - a ceiling's name (a reward size is never drawn), a name the task does not declare, and a
          setting declared not live-editable;
        - a shape that is none of `task.SHAPES` and not a size's scaling, which `_scale` judges
          (the console settings design's §5);
        - a setting that is neither a timing setting nor one the task draws (`_drawable`: in
          seconds or drawn, of numbers), and non-aging, a wait's shape, outside seconds;
        - numbers its shape does not take, and a shortest not below its longest
          (`variation.formed`);
        - a draw that cannot be drawn (`check.undrawable`), or that gives one value only, which is
          the card's fixed side (a list of a setting not in seconds excepted: one turn, or the
          same turn twice, is the box's own words), and for a whole setting one an end of which
          is no whole number
          (`_whole_ends`; the console interface plan's Task 4) -- each judged alone (`_form_new`,
          which an apply of several asks too);
        - a draw that would leave trials no animal can get right, judged at what it can give
          (`_possible`'s `forms`; the C3 spec §9);
        - a draw whose extreme is past a declared bound, a hard limit since the console settings
          plan's Task 4 (`_beyond_range`, at each extreme: `past-limit`, saying its reason);
        - a draw whose layout refuses it, a stimulus off the field at one of its ends, its new
          layout warnings otherwise accepted by who sent it (`_laid_out`). §9 is asked first, so
          a draw it refuses writes no warning.

        **It never raises** (the C3 plan's call 20): it runs beside the pause, outside `_command`'s
        listed `try`, so a check that raises refuses the draw, saying it could not be checked, and
        the session runs on. **It does not pass through `set`**: a draw is no value, and each of
        its numbers was decoded by `link._setting` on the wire, as a range's are. Run between
        trials, never in a frame. Not welfare-critical: the branch handing to it is `_command`'s,
        and no reward size is ever drawn."""
        name = command.name
        try:
            declared, form = self._form_new(command)
            why = self._possible(forms={name: form})
            if why is not None:
                raise Exceeded(why)
            if not isinstance(form, Scaled):
                # A direction is judged on the circle (`variation.extremes`), as the console says
                # it, from 0 to 360, against the arc its task declares.
                for end in variation.extremes(
                        form, declared, direction=name in variation.directions(self._task)):
                    if _outside(declared, end):
                        self._beyond_range(name, end, command.by)
            # And the layout it leaves, judged at both its ends (`_laid_out`; the console settings
            # design's §4).
            self._laid_out(forms={name: form}, by=command.by)
            self._pending.append(self._form_offered(name, declared, form, command.by))
        except Exceeded as refused:
            how = "scaled" if command.shape == "scaled" else "drawn"
            why = f"{name!r} is not {how} as asked: {refused}"
            self._ceiling_refused(name, dict(command.numbers), command.by, why, index)
            self._refuse(name, command.by, why)
        except Exception as broken:  # noqa: BLE001 -- see the docstring
            self._refuse(name, command.by, (
                f"the draw of {name!r} could not be checked ({type(broken).__name__}: "
                f"{broken}), so it is refused and the session runs on"))

    def _form_new(self, command) -> tuple:
        """**What `_form` refuses of a person's draw on its own**, before the run is judged with it,
        and the draw: `(declared, form)`, the setting's declaration and the distribution, or a
        size's `task.Scaled` (`_scale`). `Exceeded` with its sentence, in `_form`'s order through a
        draw that gives one value only, and **for a whole setting an end that is no whole number**
        (`_whole_ends`; the console interface plan's Task 4). What an apply of several asks of each
        of its draws (`_apply_many`). Between trials, never in a frame."""
        name = command.name
        if name in self.spec.bounds.ceilings:
            raise Exceeded("it is a welfare ceiling, which is never drawn")
        if is_reward_setting(name):
            # REW-11 extended (the reward structure's §6): neither a range nor a person's draw.
            raise Exceeded(f"it is {REWARD_SETTING_SAID}, which is never drawn (REW-11)")
        declared = self._declared.get(name)
        if declared is None:
            raise Exceeded("it is not a setting this task declares")
        if not declared.live:
            raise Exceeded("it is declared not live-editable by this task")
        if command.shape == "scaled":
            return declared, self._scale(command, declared)
        if command.shape not in SHAPES:
            raise Exceeded(f"{command.shape!r} is not a shape a setting is drawn in: one of "
                           f"{', '.join(SHAPES)}")
        if not self._drawable(declared):
            unit = declared.unit or "no unit"
            raise Exceeded(f"it is in {unit}; a card offers a draw only for a timing setting, a "
                           f"setting the task draws, or a ring's turn")
        timing = declared.unit == "s"
        if command.shape == "non_aging" and not timing:
            raise Exceeded(f"non-aging is a wait's shape; draw {name} as uniform, normal, a "
                           f"list or a weighted list")
        try:
            form = variation.formed(command.shape, dict(command.numbers),
                                    tuple(command.values), tuple(command.weights),
                                    repeat=self._replaced_repeat(declared))
        except ValueError as wrong:
            raise Exceeded(str(wrong)) from wrong
        direction = name in variation.directions(self._task)
        said = variation.words(form, declared.unit, direction=direction)
        cannot = undrawable(form, declared)
        if cannot is not None:
            raise Exceeded(f"{said} cannot be drawn: {cannot}")
        # A list a setting the task draws is given is the box's own words, one turn or the same
        # turn twice among them (the drawings' try-out revision, Review Focus 3); a timing
        # setting's draw of one value is its card's fixed side, as ever.
        if (timing or command.shape != "list") and len(
                variation.extremes(form, declared, direction=direction)) < 2:
            raise Exceeded(f"{said} gives one value only; make the card fixed at that value "
                           f"instead")
        self._whole_ends(declared, form)
        return declared, form

    def _form_offered(self, name: str, declared: Param, form, by: Actor) -> Pending:
        """**A person's draw, offered** (`_form`, `_apply_many`): its `Pending`, whose `was` is what
        gives the setting before it over all offered ahead of it (`_ahead`) -- a person's draw, a
        value a person holds, else the run's, or none where a draw or the conditions give it."""
        values, held, _, formed = self._ahead()
        before = formed.get(name)
        # A direction's draw is written from 0 to 360, as a declared one's is (engine build C3's
        # call 11).
        direction = name in variation.directions(self._task)
        if before is not None:
            was = variation.recorded(before, declared, direction=direction)
        elif name in held:
            was = values.get(name)
        else:
            was = None if self._given_by(name, self._scheduler.block) else values.get(name)
        return Pending("form", name, was=was,
                       now=variation.recorded(form, declared, direction=direction), by=by,
                       after=len(self._staged), form=form)

    def _scale(self, command, declared: Param) -> Scaled:
        """**A person switches a size setting to scaled by eccentricity on its card** (`link.SetForm`
        shape `"scaled"`; the console settings design's §5; the PI, 2026-11-16, "Size = factor x
        eccentricity", 0.3 dva per dva as in his arrays [@westerberg2020priming]; STE-31): from the
        next trial each look whose `size` is the setting is drawn at `factor` times its own
        eccentricity (`task.Scaled`, `task.size_at`), each object at its own, until a value typed
        on the card, a hand-back or a revert ends it; staged and applied as any form is (`_form`,
        whose refusals ahead of it it shares). **Refused with the sentence, nothing staged**: a
        setting that no look draws by its `size` (`task.size_settings`) or that has choices; numbers
        other than one `factor`, or values or weights; a factor that is no number above 0, since a
        size is a positive width; trials left impossible (`_possible`: two looks scaled alike are
        alike); and the layout it leaves (`_laid_out`), a size past its bound at some object refused
        (`past-limit`), a stimulus at the center not drawn or one drawn smaller than its fixed
        value warned (`scaled-small`), each accepted by who sent it. Raises `Exceeded` for `_form`
        to refuse, else returns the scaling, which `_form` judges and offers as any draw
        (`_form_new`); between trials, never in a frame."""
        name = command.name
        if name not in size_settings(self._task) or declared.choices:
            raise Exceeded(
                f"a scaling by eccentricity is a size's, and {name!r} is no setting a look draws "
                f"its size by; a size is scaled, a timing setting drawn in one of "
                + ", ".join(SHAPES))
        numbers = dict(command.numbers)
        if set(numbers) != {"factor"} or command.values or command.weights:
            sent = ", ".join(sorted(numbers)) or "none"
            raise Exceeded(f"a scaling takes one number, its factor, and was sent {sent}")
        factor = numbers["factor"]
        if not (isinstance(factor, (int, float)) and not isinstance(factor, bool)
                and math.isfinite(factor) and factor > 0):
            raise Exceeded(f"its factor, {factor!r}, is no number above 0: a size is a positive "
                           f"width, so it scales by a factor above 0")
        return Scaled(float(factor))

    def _to(self, name: str) -> str:
        """**What takes `name` back in the open block once a person's hold of it ends** (the C3
        plan's call 23; its review, M-16): `"conditions"` first where every condition of the block
        draws it from its own range (`_own_range`), which wins over any draw of it in the trial
        loop; else `"draw"` where a draw of it is in force there (`variation.in_force`),
        `"conditions"` where a condition gives it, else `"run"`, the run's own value. Said as a
        hand-back is offered (`_hand_back`), and read again as it applies, in the block its next
        trial plays (`_apply_pending`; the C3 plan's engineering review, M-1); each one a revert
        makes too (`_revert`).

        **`"draw"` first where the block's staircase steps it** (`task.Staircase`; the pop-out
        search build, 2026-11-07), which wins over a draw and the conditions in the trial loop: a
        staircase gives its setting each trial as a draw does, its `now` null, and `"draw"` is the
        word wl-preproc was told for a hand-back's `to` (`docs/pending-wl-preproc-amendments.md`,
        the change log's table) and the wire carries (`link._destination`), each trial's line
        naming the staircase (`STAIRCASE`)."""
        block = self._scheduler.block
        if self._full_gives(name):
            # The full task's value sits where a condition's own would (`task.FullTask`).
            return "conditions"
        return ("draw" if self._steps(name) or self._pools(name)
                else "conditions" if self._own_range(name)
                else "draw" if name in variation.in_force(self._task, block)
                else "conditions" if any(name in condition.values
                                         for condition in block.conditions)
                else "run")

    def _own_range(self, name: str) -> bool:
        """Whether every condition of the open block draws `name` from its own range, which then
        wins over the block's and the task's draw of it in the trial loop (`_draw`; Q1b), so a
        card, a hand-back's `to` and `_source` read it first. Plans refuse a setting both drawn
        and given a range of a condition's own (`check`); blocks given in code do not, and one
        that mixes conditions with and without their own range plays the latter's trials from the
        block's or the task's draw, which the card keeps showing (fix round 1 of the C3 plan's
        Task 18; Task 17's re-review). None for a block with no conditions."""
        conditions = self._scheduler.block.conditions
        return bool(conditions) and all(name in variation.own_ranges(condition)
                                        for condition in conditions)

    def _playing(self):
        """**The block the next trial plays**: the one that follows the open block where it ends at
        this boundary by its rule (`Scheduler.following`), else the open one. A value applied as a
        block ends is judged, worded and recorded by the block its row's `trial_number` plays
        (the brief of Task 19; its review, Minor 1). **An end by the block's time limit is decided
        here too** (`_elapsed - _block_from >= time_limit_s`, which no pause moves), **asked and
        not set** (`Scheduler.following_if_expired`): the loop decides the end a few lines on, and
        setting it here moved a drum switch drained at the boundary into the next block and read a
        sequence-balanced block's `owed` as 0. **The known case left out**:
        a person's `next_block` drained in the same drain as a value at the boundary moves the
        plan after the row is applied, so that row is judged by the block that was open."""
        scheduler = self._scheduler
        held = scheduler.block.time_limit_s
        timed = (held is not None and not scheduler.expired
                 and self._elapsed - self._block_from >= held)
        return scheduler.following_if_expired(timed) or scheduler.block

    def _given_by(self, name: str, block) -> str | None:
        """What gives `name` in `block` while no person holds it: `"conditions"` where every
        condition draws it from its own range (`_own_range`'s rule) or any gives it a value,
        `"draw"` where a draw of it is in force (`variation.in_force`), else None.

        **The rule for a change row's `was`** (XC-288 §3.4; the controller's rulings of 2026-10-30
        on the engine C3 plan's path test): a record must not claim a value no trial held. Where
        this gives a name, a value a person or a revert gives it writes `was` null, and the
        meaning's `went` and `step` null -- no single value was held before it: the run's own value
        `set` reads lies under the draw or the conditions, and what the animal saw is each trial
        line's `params` and `drawn`. Where it gives None (a setting a person holds, one nothing
        gives, a reward size) the row keeps `was` and the way it went. Judged in the block the
        row's trial plays (`_playing`); for a `set` row by the state before the pass, when its
        `was` was read. **`"staircase"` first where the block's staircase steps it**
        (`task.Staircase`; the pop-out search build, 2026-11-07), which gives each trial its own
        level and wins over a draw and the conditions. **`"form"` where a person's draw gives it**
        (`_forms`; the console settings build), a draw a person gave, no single value held."""
        if name in self._edited:
            return None
        if name in self._forms:
            return "form"
        if self._full_gives(name):
            # Where a condition's own value would sit (`task.FullTask`).
            return "full task"
        if self._steps(name, block):
            return STAIRCASE
        if self._pools(name):
            return POOL
        conditions = block.conditions
        if conditions and all(name in variation.own_ranges(c) for c in conditions):
            return "conditions"
        if name in variation.in_force(self._task, block):
            return "draw"
        if any(name in condition.values for condition in conditions):
            return "conditions"
        return None

    def _revert(self, command, index: int) -> None:
        """**A person takes the run back to an earlier moment** (`link.Revert`; engine build C3's
        spec §8; the PI, 2026-10-07, TSK-43, "Yes, with revert": "any earlier state restored in
        one action, itself recorded"), offered between trials or while paused and applied at the
        next boundary as one act (`_apply_staged`): one change id for all its rows, of kind
        `revert`, each naming the moment. `command.change` names it: 0, the run's start, or a
        change id of the run in progress, which goes back to the latest moment kept at or before
        it (`_moments`), so a clear's or a switch's goes back to what was in force then (the C3
        plan's call 24). It goes back from what the run will hold once all offered ahead of it
        applies (`_ahead`), so that it reaches the moment exactly:
        - each setting a person held then, at another value now or not held now, is set to its
          value then **through `set`, unchanged** (the C3 spec's welfare item 3), and held again;
        - each setting held now and not then is handed back to what gives it in the open block
          (`_to`), as the *hand back* button does;
        - each draw changed live then or since goes back to its range then, or to the one the
          task declares, as a live range is put in force.

        **Never a bounded setting**: a reward size is no task setting a person holds and no draw,
        so no moment holds one, and a revert neither sets nor hands back one (engine spec §17.6).
        Counts and training aids are not reverted. `index`, the trial about to run, is every
        branch's.

        **Refused whole, with the sentence, none of it applying**: a `change` that is no whole
        number from 0 (the wire's rule again, as `_clear` meets its own); one made before the run
        started; one not made yet; a moment the run already holds, leaving nothing to revert; a
        revert that would leave trials no animal can get right (`_possible`, judging all of it at
        once, before any value is set, so a revert refused for it writes no warning); one whose
        layout refuses it, judged whole at what it leaves (`_laid_out`, its new layout warnings
        otherwise accepted); and one any of whose values `set` refuses. What it staged and offered is cut back to what was there
        before it (`_staged`, `_pending`; `_acts` is written only once all of it is accepted), and
        no change row is written. A warning `set` accepted (`_beyond_range`) for one of its values
        ahead of the refused one stays accepted, by that function's rule. **Its hand-backs and
        ranges are offered ahead of its values**, which are set in the order of their names, so
        `set` judges each value over the settings handed back and the ranges put back, not over
        what the revert is about to undo.

        **It never raises** (the C3 plan's call 20; its review, I-1): it runs beside the pause,
        outside `_command`'s listed `try`, so a check that raises refuses the revert, saying it
        could not be checked, and the session runs on. Its hand-backs and ranges do not pass
        through `set`, as the buttons' do not (the C3 plan's Appendix A, item 5, approved by the PI,
        2026-10-31): a hand-back puts back the run's own value, and a range puts back one in
        force before, accepted when it was offered, or the declared one. Run between trials, never
        in a frame. Not welfare-critical: the branch handing to it is `_command`'s."""
        change = command.change
        if isinstance(change, bool) or not isinstance(change, int) or change < 0:
            self._refuse(command.KIND, command.by, (
                f"a 'revert' command's change is a whole number from 0, and {change!r} is not "
                f"one, so it is refused"))
            return
        where = _back_to(change)
        staged, pending = len(self._staged), len(self._pending)
        try:
            if 0 < change <= self._change_at_start:
                raise Exceeded(
                    f"change {change} was made before run {self.run_index + 1} started, and a "
                    f"revert goes back within the run in progress, to one of its changes or to "
                    f"its start (0)")
            if change > self._change:
                raise Exceeded(f"no change {change} has been made yet")
            then = next(moment for moment in reversed(self._moments) if moment.change <= change)
            values, held, ranges, forms = self._ahead()
            restored, handed, drawn, formed = self._undone(then, values, held, ranges, forms)
            # **And the training switch then** (`Moment.shaping`; the console settings design's
            # §8: "revertible"), where it differs from what all offered leaves.
            switched_from = self._shaping_ahead()
            switched = None if then.shaping == switched_from else then.shaping
            if not (restored or handed or drawn or formed or switched):
                raise Exceeded(
                    "the run holds now what it held then, so there is nothing to revert")
            why = self._possible(restored, handed=frozenset(handed), ranges=drawn, forms=formed,
                                 shaping=then.shaping)
            if why is not None:
                raise Exceeded(why)
            # And the layout it leaves, the whole revert at once (`_laid_out`; the console settings
            # design's §4).
            self._laid_out(restored, handed=frozenset(handed), ranges=drawn, forms=formed,
                           shaping=then.shaping, by=command.by)
            self._act += 1
            act = self._act
            if switched is not None:
                # First of the revert's changes, so the block its hand-backs read is the one the
                # switch leaves open (`_to`, read as each applies).
                self._pending.append(Pending("shaping", "shaping", was=switched_from,
                                             now=switched, by=command.by, after=staged, act=act))
            for name in handed:
                to = self._to(name)
                ended = forms.get(name)
                self._pending.append(Pending(
                    "hand_back", name,
                    was=values.get(name) if ended is None else variation.recorded(
                        ended, self._declared.get(name)),
                    # `now` is read as it applies today (`_apply_pending`); `Session.staged`
                    # reads this one, for the console's list of what is staged.
                    now=self._run_values.get(name) if to == "run" else None, by=command.by,
                    after=staged, to=to, act=act, form=ended,
                ))
            for name, form in formed.items():
                # A person's draw then, put back as one is offered (`_form`), judged above with
                # the rest of the revert.
                declared, before = self._declared.get(name), forms.get(name)
                self._pending.append(Pending(
                    "form", name, by=command.by, after=staged, act=act, form=form,
                    was=(variation.recorded(before, declared) if before is not None
                         else values.get(name) if name in held else None),
                    now=variation.recorded(form, declared),
                ))
            for key, draw in drawn.items():
                declared, before = self._declared.get(key[-1]), ranges.get(key)
                self._pending.append(Pending(
                    "range", key[-1], by=command.by, after=staged, key=key, draw=draw, act=act,
                    was=variation.recorded(
                        self._declared_draw(key) if before is None else before, declared),
                    now=variation.recorded(
                        self._declared_draw(key) if draw is None else draw, declared),
                ))
            for name in sorted(restored):
                self.set(name, restored[name], by=command.by)
            self._acts.update(dict.fromkeys(range(staged, len(self._staged)), act))
            self._act_moments[act] = change
        except Exceeded as refused:
            del self._staged[staged:]
            del self._pending[pending:]
            self._refuse(command.KIND, command.by,
                         f"the revert to {where} is refused, and none of it applies: {refused}")
        except Exception as broken:  # noqa: BLE001 -- see the docstring
            del self._staged[staged:]
            del self._pending[pending:]
            self._refuse(command.KIND, command.by, (
                f"the revert to {where} could not be checked ({type(broken).__name__}: "
                f"{broken}), so it is refused, none of it applies, and the session runs on"))

    def _color(self, command, index: int) -> None:
        """**A color setting's hue picked by its set on its card** (`link.SetColor`; the console
        settings design's §6): mapped to the one choice the setting declares whose color-set light
        is that set's hue (`task.color_choices`), then judged and staged **through `_impossible`
        and `set`, unchanged, as the choice it names** -- as `_revert` sets a value -- so it is
        validated, staged until the next trial and recorded as any value set is, its source a
        person's from then. **Refused with the sentence, nothing staged**: a setting with no such
        card (an undeclared name, or one whose choices show no color-set light each), a set or a
        hue none of its choices names, and whatever `_impossible` or `set` refuses (`Exceeded`).
        **It never raises**: it runs outside `_command`'s listed `try`, so a check that raises
        refuses the pick, saying it could not be checked, and the session runs on. `index`, the
        trial about to run. Not welfare-critical: no ceiling has choices, so no reward size is
        picked here, and `set` judges the value as ever."""
        name, by = command.name, command.by
        try:
            choice = self._color_choice(command)
            self._impossible(name, choice, by=by)
            self.set(name, choice, by=by)
        except Exceeded as refused:
            self._refuse(name, by, str(refused))
        except Exception as broken:  # noqa: BLE001 -- see the docstring
            self._refuse(name, by, (
                f"the pick of {command.colorset}'s {command.color} for {name!r} could not be "
                f"checked ({type(broken).__name__}: {broken}), so it is refused and the session "
                f"runs on"))

    def _color_choice(self, command) -> object:
        """**The one choice a color's pick names** (`_color`, `_apply_many`): the choice setting
        `command.name` declares whose color-set light is `command.color` of `command.colorset`
        (`task.color_choices`), or `Exceeded` with its sentence, for a setting with no such card or
        a set and hue none of its choices names. Between trials, never in a frame."""
        name = command.name
        declared = self._params().get(name)
        choices = None if declared is None else color_choices(declared)
        if choices is None:
            raise Exceeded(
                f"{name!r} is no color setting this task declares, whose every choice shows a "
                f"color set's light, so no hue is picked for it")
        choice = choices.get((command.colorset, command.color))
        if choice is None:
            offered = ", ".join(f"{colorset}'s {hue}" for colorset, hue in choices)
            raise Exceeded(
                f"{name!r} offers no choice in {command.colorset}'s {command.color}, so the "
                f"pick is refused and the previous value stands; it offers {offered}")
        return choice

    def _choice(self, command, index: int) -> None:
        """**One of a setting's declared choices picked on its box by its words** (`link.SetChoice`;
        the pop-out revision's design §2, a look's shape "a setting on the console"; its plan's Task
        5b): mapped to the one choice the setting declares whose words those are
        (`link.choice_words`, the words its row's `choices` give), then judged and staged **through
        `_impossible` and `set`, unchanged, as the choice it names** -- as `_color` does -- so it is
        validated, staged until the next trial and recorded as any value set is, its source a
        person's from then. **Refused with the sentence, nothing staged**: a reward size, which
        has no choices (and its refusal goes into the session record too, `_ceiling_refused`, as a
        hand-back's and a range's do); a setting the task does not declare or whose box cannot pick
        by words; words naming none of its choices, which are named; and whatever `_impossible` or
        `set` refuses (`Exceeded`). **It never raises**: it runs outside `_command`'s listed `try`,
        so a check that raises refuses the pick, saying it could not be checked, and the session
        runs on. `index`, the trial about to run. Not welfare-critical: no ceiling has choices, so
        no reward size is picked here, and `set` judges the value as ever."""
        name, by = command.name, command.by
        try:
            choice = self._chosen(command)
            self._impossible(name, choice, by=by)
            self.set(name, choice, by=by)
        except Exceeded as refused:
            self._refuse(name, by, str(refused))
            self._ceiling_refused(name, command.choice, by, str(refused), index)
        except Exception as broken:  # noqa: BLE001 -- see the docstring
            self._refuse(name, by, (
                f"the pick of {_link.cut(command.choice, _link.TEXT_LIMIT)!r} for {name!r} could "
                f"not be checked ({type(broken).__name__}: {broken}), so it is refused and the "
                f"session runs on"))

    def _chosen(self, command) -> object:
        """**The one choice a pick by words names** (`_choice`, `_apply_many`): the choice setting
        `command.name` declares whose words are `command.choice` (`link.choice_words`), or
        `Exceeded` with its sentence -- for a reward size, which has no choices; a setting the task
        does not declare, or whose box cannot pick by words; and words naming none of its choices,
        the sentence naming each it offers. Between trials, never in a frame."""
        name = command.name
        if name in self.spec.bounds.ceilings:
            raise Exceeded(
                f"{name!r} is a reward size, a welfare ceiling, which has no choices, so no choice "
                f"is picked for it; it is set alone, by its own box")
        declared = self._params().get(name)
        words = None if declared is None else _link.choice_words(declared.choices)
        if words is None:
            raise Exceeded(
                f"{name!r} is no setting this task declares whose box picks among its choices by "
                f"their words, so no choice is picked for it")
        if command.choice not in words:
            offered = "; ".join(repr(word) for word in words)
            raise Exceeded(
                f"{name!r} offers no choice {_link.cut(command.choice, _link.TEXT_LIMIT)!r}, so the "
                f"pick is refused and the previous value stands; it offers {offered}")
        return words[command.choice]

    def _declared_draw(self, key: tuple) -> Distribution:
        """The draw `key` names as the task declares it (`variation.in_force`'s keys): the task's,
        or a block's own, of the run's plan. What a range changed live is judged against
        (`_range_went`; the trials drawn from it, `_eased`), and what a revert puts back where it
        removes one, its row writing it (`_revert`)."""
        if key[0] == "task":
            return self._task.draws[key[1]]
        return next(block for block in self._played.blocks if block.name == key[1]).draws[key[2]]

    def _range_went(self, act: Pending) -> str | None:
        """**Which way a range changed live went**, as its row's `meaning` says it, judged as a
        whole against the range the task writes (`_declared_draw`; the PI, 2026-10-31, on the
        engine C3 plan's Appendix B, item 18, "Judge the range as a whole (Recommended)": "The
        change's row in the change log says which way it went"): `"easier"` where it counts as
        easier than the written range (`variation.easier_range`: a number placing its values moved
        the easier way, a mixed change among them), `"harder"` where it moved only the harder way,
        `None` where it is the written range again -- by its numbers or a revert to the declaration
        -- where which way cannot be read, or for a name no setting of the task. A meaning relative
        to another setting reads that setting's value in the run's values as the row applies, as
        `_meaning` does."""
        found = None if self._task is None else resolved(self._task).get(act.name)
        if found is None:
            return None
        meaning = found[0]
        written = self._declared_draw(act.key)
        drawn = written if act.draw is None else act.draw
        declared = self._declared.get(act.name)
        relative = meaning.relative_to
        reference = self.spec.values.get(relative) if isinstance(relative, str) else None
        if variation.easier_range(meaning, drawn, written, declared, reference):
            return EASIER
        if variation.easier_range(meaning, written, drawn, declared, reference):
            return HARDER
        return None

    def _ends(self, index: int) -> bool:
        """Whether the session must end at this boundary, with its reason and kind
        set. **One place for it**, asked between trials and on every pass of the
        paused loop alike (P4d-2b spec §5.1: "ending the session on it exactly as
        between trials"), so neither can be enforced on one path and not the other.

        **The out-of-cage limit first**, `welfare.must_stop`, read on the wall as
        ever (P4d-2a spec §10): a session at its limit ends as `limit` even when a
        schedule fell due at the same check. **Then the scheduled stop**, which ends
        the session like the stop button -- `stop_kind` `operator`, the reason
        *scheduled stop (...) set by NAME* -- when its clock time has come on the
        session's anchored clock, the target trial count has been reached, or
        `welfare`'s session fluid has reached it. `welfare` is read, never asked to
        decide.

        **A kiosk lane's stops are its own** (the kiosk plan's Task 9; the PI's welfare
        approval of 2026-12-06, item 5): each lane is a `Session`, so its clock, trial
        count and fluid are its animal's, and cage-side `must_stop` holds no duration
        bound. **A trial ended `animal_changed` is no trial toward a trial count**, which
        counts for neither animal (the PI); one ended `left` is the animal's own and
        counts. Those since the stop was set are taken off: `_ends` sees a new stop in the
        pass that set it, before any trial, and keeps how many its run had ended so
        (`_stop_seen`). A rig's trial never ends so, and its count is as it was."""
        wall = self.wall_now()
        stop = self.welfare.must_stop(wall)
        if stop:
            self.stopped_because = stop
            self.stop_kind = "limit"
            return True
        if self.scheduled_stop is None:
            return False
        kind, target, by, said = self.scheduled_stop
        changed = 0 if self._tally is None else self._tally.outcomes[Outcome.ANIMAL_CHANGED]
        if self._stop_seen[0] is not self.scheduled_stop:
            self._stop_seen = (self.scheduled_stop, changed)
        due = (
            wall >= target
            if kind == "clock"
            else index - (changed - self._stop_seen[1]) >= target
            if kind == "trials"
            else self.welfare.session_total() >= target - FLUID_TOLERANCE_ML
        )
        if not due:
            return False
        self.stopped_because = f"scheduled stop ({said}) set by {by}"
        self.stop_kind = "operator"
        # Spent: the stop reason says it now, and a console no longer offers to
        # cancel a stop that has happened.
        self.scheduled_stop = None
        self._control(
            "scheduled_stop", by, self.stopped_because, index, stop=kind, target=target
        )
        return True

    def _hold(self, index: int, publish) -> None:
        """**Paused** (P4d-2b spec §5.1): no trial runs and the task rewards nothing,
        while once per housekeeping pass the loop drains commands -- resume, stop,
        marks, schedules, settings, and a person's manual reward -- publishes a frame,
        and asks `_ends` whether the session must end -- the out-of-cage limit first,
        then a scheduled stop -- ending it as between trials. The out-of-cage clock
        runs on the wall throughout, since nothing here stops it.

        **The task rewards nothing because it cannot**: its reward is a trial's action
        (`run.Effects.reward`), and no trial runs here. **A person may**, one
        correct-trial reward per press (PI, 2026-09-28): the commands drained here are
        the only ones a held session hears, so only they reach `_command` with
        `held=True`, which is what `_manual_reward` gives a reward for. `_ends`, asked
        later in this same pass, then ends the session if that reward reached a
        scheduled "stop after X mL" -- without waiting for a resume, and with the
        out-of-cage limit asked first, as always.

        **Nothing is drawn**, because a stimulus is shown only by a trial: the display
        the task's trials draw on shows its background with nothing on it (spec §5.0).
        The display process now pauses and resumes the session itself: a pause the
        rig made when its display died is resumed through this loop's per-pass
        `publish` once the display is back, and a person's pause is never resumed by
        it.

        Returns when the session resumes, or with `stopped_because` set when it must
        end; `run()` reads which."""
        while self.paused_at is not None:
            # The wait is also the paused loop's mark check: `idle` returns the
            # moment a mark arrives, and it is stamped then.
            mark = self.link.idle(PAUSE_HOUSEKEEPING_S)
            if mark:
                self._stamp(mark, None)
                self._settle_stamps(index)
            for command in self.link.drain():
                self._command(command, index, held=True)
            publish()
            if self.stopped_because:
                return
            if self._ends(index):
                publish()
                return

    def _await_pour(self, index: int) -> None:
        """**No trial starts until the pump has finished pouring** (the reward structure's §12; the
        PI's item 11, 2026-12-19): the last trial's rewards and any given since -- a hand reward at
        this boundary among them, from the rig's `paid`, which holds both until the next trial
        starts (the controller's ruling F12). Asked last before the trial: after the drain, the
        commands and `_ends`, before the pause check, so a pause it makes is held by `_hold`.

        **A thin call site, off the welfare list** (the plan's Call 6): the hold, its bound and the
        pause past it are `pour.hold`'s and `pour.owed_bound_s`'s, listed whole at the build's merge
        (the controller's ruling F11). Past the bound the session is paused by the rig
        (`SYSTEM_PUMP`) with item 11's sentence, on the changes feed and the warnings list, and a
        person resumes it; the wait is asked again then. The seconds waited are the next line's
        `pour_wait_s`.

        **Asked of nobody when nothing was commanded** since the pump was last found finished
        (`welfare.deliveries`), so a session with no pump (`welfare.Absent`, which refuses to say)
        runs its unrewarded trials as before; **nor while paused**, whose hold comes first and whose
        resume comes back here; **nor in a kiosk's lane**, whose kiosk holds the trial at its own
        boundary for its one pump (`kiosk.Kiosk._room`). Between trials, never in a frame."""
        if (self.spec.lane is not None or self.paused_at is not None
                or self.welfare.deliveries == self._poured_deliveries):
            return
        waited = _pour.hold(
            self.welfare.pump, self.pour_clock,
            _pour.owed_bound_s((entry for entry, _ in getattr(self.rig, "paid", ())),
                               self.welfare.pump),
            self.pour_idle, lambda said: self._pump_unfinished(said, index))
        if waited is not None:
            self._poured_deliveries = self.welfare.deliveries
            self._pour_waited += waited

    def _pump_unfinished(self, said: str, index: int) -> None:
        """**The pause past the pour wait's bound** (`pour.hold`'s `pause`): the session paused by
        the rig's pump, `PAUSE` strobed, and item 11's sentence said and accepted on the warnings
        list by it, in every kind (`warnlist.POUR_UNFINISHED`)."""
        self._pause(SYSTEM_PUMP, index, why=said)
        self._pump_paused_at = self.paused_at
        at = self.wall_now()
        self._feed("warning", SYSTEM_PUMP, at, said)
        self.accept([Entry(POUR_UNFINISHED, said, SESSION_KINDS)], by=SYSTEM_PUMP, how="pump",
                    run=self.run_index)

    def _manual_reward(self, by: Actor, index: int, held: bool, size: str | None = None) -> None:
        """**A manual reward** (PI, 2026-09-28: "I want to be able to give manual rewards
        during pause"; 2026-09-29: "whenever the console is up, the manual reward should
        work", P4d-2b spec §6.0). Asked how much one press gives: "Same as a correct
        trial" -- one delivery of the bounded config's `MANUAL_REWARD_ENTRY`, at the value
        it holds now, **through the path a task's reward takes**: `welfare.Rig.reward`,
        then `Welfare.deliver`, which charges it before the valve opens and counts it in
        `commanded`, `deliveries` and `last_delivery_wall_at`. So it is on the fluid
        total and the time since the last reward. `MANUAL_REWARD` is strobed first, as a
        task strobes `REWARD_COMMANDED` before its `Reward`, and one `reward` row goes to
        the record, with the mL given and where it was given (`where`), at the instant the
        reward was commanded, and a feed row saying the same.

        **When: any time the session is open, except while the pump is still pouring** (the PI's
        ruling R-A, 2026-12-21, "Any time, except pump still pouring"; it replaces the b3a-2 plan's
        decision 4, which gave one during a run only while held paused, and closes XC-808):

        - **During a run, at the boundary its press is drained at**, paused or not, held or not,
          and after a stop is decided -- a `Stop` ahead of it in the drain, or a scheduled stop
          reached -- as before the run ends. A press made while a trial runs is drained at that
          trial's end, as every command is, and given there, before the next trial and before the
          wait for the pour (`_await_pour`), which then waits for it too. **Never in a frame**: the
          trial loop's frames drain nothing (the hand reward *in* the frame it reaches the rig is
          XC-157's). Each press is one reward; two in one drain are two, each charged and capped.
        - **Refused while the session is paused because the pump has not finished pouring** (the
          pause the pour wait makes past its bound, `_pump_unfinished`, `SYSTEM_PUMP`) **and the pump
          still says it owes a pour** (`pour.finished`), with a sentence and nothing given: another
          dose is never queued to a pump that has not drained. Once the pump has caught up a press
          is given, the session still paused until a person resumes it.
        - **Outside a run, in a `wlx taskd` session between runs or awaiting its animal's
          return** (`OUTSIDE_A_RUN`, b3a-2): given, with no pause to hold, since no trial
          runs and no task rewards.
        - **Anywhere else, refused**: a `wlx run` session after its run, whose return is
          taken at its terminal on another thread (XC-184), and a session that has
          closed. With no session open, `service.Service._route` refuses it (XC-158).

        **The daily limits cap it as always**: its amount is held to its size's maximum
        (`sizes.now`, `Bounds.cap`) and checked again by `Welfare.deliver` before the pump. A
        scheduled "stop after X mL" no longer refuses it: that stop ends the run, and a person's
        reward after the decision to stop is given (R-A), its mL in the session's total.

        Refused everywhere when the bounded config has no `MANUAL_REWARD_ENTRY`, which
        **no other entry replaces**, and when the allocation has no `MANUAL_REWARD` code,
        since the recording could not show it.

        **A pump fault is not caught**, as `welfare.Rig` catches none for a task's reward:
        during a run the session ends on it as a fault, with the reward charged; outside
        one it goes on to `wlx taskd`, which ends on it, records the return as not
        recorded, and leaves the animal stranded for its next start.

        **`held`** (`_command`'s pass-through, from `_hold`) is no longer read: since R-A a press is
        given paused or not.

        **Which size** (the reward structure's §11, item 8; the PI, 2026-12-19: "the usual size by
        default, any named size the session uses one tap away"): `size` `None`, the button, gives
        `MANUAL_REWARD_ENTRY` from the animal's limits, as above; a name gives that size, which must
        be one the session uses (`sizes_used`) -- else it is refused, nothing given -- at its amount
        now as its run's declaration pays it (`sizes.now`, why `hand`): an animal's size its value, a
        task's its own amount, a linked size its base times its multiple, each held to its
        maximum. Its row names it, with its kind (`size_kind`), the amount asked and whether it was
        capped. Every other refusal is unchanged.

        **A kiosk lane gives none** (the kiosk plan's Task 9; the PI's welfare review of
        2026-12-06, item 6, as he changed it): a kiosk's manual reward names no animal --
        it is given at the spout and charged to the animal seen drinking it, or recorded
        unattributed (`kiosk.Kiosk.manual_reward`) -- so one reaching a lane's session by
        any path is refused first, in every phase, nothing given. A rig's is as it was.

        Welfare-critical (`docs/design/architecture.md`): it delivers fluid."""
        if self.spec.lane is not None:
            self._refuse(
                "reward",
                by,
                "a manual reward in a kiosk names no animal: it is given at the spout and "
                "charged to the animal seen at the spout drinking it, or recorded "
                "unattributed when the camera sees none or cannot tell which (the PI, "
                "2026-12-06), never by an animal's lane; no reward was given",
            )
            return
        if self.phase == "running":
            if (self.paused_at is not None and self.paused_at == self._pump_paused_at
                    and not _pour.finished(self.welfare.pump)):
                self._refuse(
                    "reward",
                    by,
                    "the pump is still pouring the last reward, and the session is paused until "
                    "it finishes; no reward was given -- press again when it finishes",
                )
                return
            where = (f"given as the run stops, before trial {index}" if self.stopped_because
                     else f"given while paused before trial {index}" if self.paused_at is not None
                     else f"given between trials, before trial {index}")
        elif self.service and self.phase in OUTSIDE_A_RUN:
            where = (
                "given between runs"
                if self.phase == "between_runs"
                else "given while the animal's return is awaited"
            )
        else:
            self._refuse(
                "reward",
                by,
                "the session has ended, and outside a run a manual reward is given only in "
                "a wlx taskd session, between runs or while its animal's return is awaited "
                "-- one after a wlx run session's run waits on XC-184; no reward was given",
            )
            return
        if MANUAL_REWARD_ENTRY not in self.spec.bounds.ceilings:
            self._refuse(
                "reward",
                by,
                f"this subject's bounded config has no {MANUAL_REWARD_ENTRY!r} entry, so "
                f"a manual reward has no size, and it is never taken from another "
                f"entry; no reward was given",
            )
            return
        code = self._code("MANUAL_REWARD")
        if code is None:
            self._refuse(
                "reward",
                by,
                "this session's allocation has no MANUAL_REWARD event code, so the "
                "recording could not show the reward; no reward was given",
            )
            return
        if size is None:
            name, declared, settings = MANUAL_REWARD_ENTRY, ANIMAL_DEFAULT, {}
        elif size in self.sizes_used:
            name, declared, settings = size, self.sizes_used[size], self.reward_settings()
        else:
            self._refuse(
                "reward",
                by,
                f"{size!r} is no size this session uses (it uses "
                f"{', '.join(sorted(self.sizes_used)) or 'none yet'}), and a hand reward gives "
                f"only one of those; no reward was given",
            )
            return
        # **Paid from a table of its one size** (the reward structure's §11 and item 4; the
        # controller's ruling F1): the size at its amount now, capped (`sizes.now`), never the
        # trial's table, whose default size may hold a rule's pick.
        # **A size whose amount cannot be built now is refused, nothing given** (the final review's
        # M-1): a setting or a limit changed since the list was shown, which `sizes.now` refuses
        # (`Exceeded`, `ValueError`), said to the person who pressed, never a fault of the session.
        try:
            entry = _sizes.now(name, declared, settings, self.spec.bounds,
                               ml_per_dose=self.ml_per_dose(), why="hand")
        except (Exceeded, ValueError) as unbuilt:
            self._refuse("reward", by, f"{name!r} cannot be paid now ({unbuilt}); no reward was "
                                       f"given")
            return
        ml = entry.ml
        self.card.emit(code)
        self.rig.reward(name, _sizes.Table(named={name: entry}))
        self._control(
            "reward",
            by,
            f"{ml:g} mL of {name}, {where}",
            index,
            at=self.welfare.last_delivery_wall_at,
            event_code=code,
            ml=ml,
            entry=name,
            where=where,
            size_kind=entry.kind,
            uncapped_ml=entry.uncapped_ml,
            capped=entry.capped,
        )

    def _hand_tokens(self, command: _link.HandTokens, index: int) -> None:
        """**A person gives or takes tokens** (the token economy design's §9, item T4; the reward
        structure plan's Task 17; the PI, 2026-12-19: "give or take from the console, recorded with
        who, shown on screen"). Off the welfare list: a token moves no fluid.

        - **During a run, at this boundary** (the design's call: "applied at the next trial
          boundary, as a setting is"): the drain that hands it here is the boundary's -- or, paused,
          the held loop's, at a boundary too -- and the bank's change is made before the next trial
          begins (`tokens.Bank.begin_trial`), so it is no line's (`_apply_hand`). Refused, nothing
          changed, when the run is stopping, or its task declares no tokens.
        - **Between runs of a `wlx taskd` session, it waits for the next run** (the design's §9),
          said on the feed, applied as that run starts (`_tokens_from_waiting`).
        - **Anywhere else, refused**: awaiting the animal's return there is no next run, nor in a
          kiosk's lane, whose animal's run takes none by hand."""
        by, count = command.by, command.count
        if self.spec.lane is not None:
            self._refuse(command.KIND, by, "a kiosk lane's tokens are its animal's own run's, and a "
                         "hand token is never given to a lane; no token was given or taken")
            return
        if self.phase == "running":
            bank = self.bank
            if self.stopped_because:
                self._refuse(command.KIND, by, f"the run is stopping ({self.stopped_because}); no "
                             f"token was given or taken")
            elif bank is None or bank.held:
                self._refuse(command.KIND, by, f"run {self.run_index + 1}'s task declares no "
                             f"tokens, so no token was given or taken")
            else:
                self._apply_hand(by, count, index)
            return
        if self.service and self.phase == "between_runs":
            self._tokens_waiting.append((by, count))
            waiting = sum(given for _, given in self._tokens_waiting)
            self._feed(command.KIND, by, self.wall_now(),
                       f"{_tokens_said(count)} by {by} waits for the next run, which takes it as "
                       f"it starts ({waiting:+d} waiting)")
            return
        self._refuse(command.KIND, by, "the session's runs have ended, so there is no next run "
                     "for a hand token to wait for; no token was given or taken")

    def _apply_hand(self, by: Actor, count: int, index: int) -> None:
        """**A hand token into the open run's bank, at a boundary** (`_hand_tokens`,
        `_tokens_from_waiting`): the bank's change with who (`hand_give` or `hand_take`; a take below
        zero follows the task's debt rule, a give past the maximum balance stops there, the rest a
        `refused` row), then a `controls.jsonl` row of kind `tokens` -- who, when, the count taken
        and the count asked, the balance after, and the trial it applies before (`trial_number`, which
        a resume reads, `resume.bank_carried`; the controller's ruling F25) -- and the feed's row.
        **`HAND_TOKEN` is strobed with it** (the plan's Task 18), at the boundary it applies, the row
        carrying its code, so the recording times the row by its strobe."""
        bank = self.bank
        taken = bank.change(count, None, _HAND, by=by)
        code = self._token_code("HAND_TOKEN")
        self.card.emit(code)
        number = self._levels.trials + 1
        said = (f"{_tokens_said(taken if taken else count, zero=not taken)} by {by} before trial "
                f"{number}; balance {bank.balance}")
        if taken != count:
            why = (f"the maximum balance is {bank.max_balance}" if count > 0
                   else "the task allows no debt")
            said += f" ({abs(count - taken)} refused: {why})"
        self._control(_link.HandTokens.KIND, by, said, index, event_code=code, trial_number=number,
                      count=taken, asked=count, balance=bank.balance)

    def _tokens_from_waiting(self) -> None:
        """**The hand tokens given between runs, as the run that takes them starts** (the token
        design's §9: "Given between runs, it waits for the next run"): each by who gave it, in the
        order given, before the run's first trial (`_apply_hand`), or, for a run of a task declaring
        no tokens, dropped and said."""
        waiting, self._tokens_waiting = self._tokens_waiting, []
        for by, count in waiting:
            if self.bank is None:
                self._feed(_link.HandTokens.KIND, by, self.wall_now(),
                           f"{_tokens_said(count)} by {by} between runs was not applied: run "
                           f"{self.run_index + 1}'s task declares no tokens")
            else:
                self._apply_hand(by, count, self._index)

    def _waiting_dropped(self, why: str) -> None:
        """Hand tokens still waiting when no run will take them (`end_runs`), dropped and said."""
        waiting, self._tokens_waiting = self._tokens_waiting, []
        for by, count in waiting:
            self._feed(_link.HandTokens.KIND, by, self.wall_now(),
                       f"{_tokens_said(count)} by {by} between runs was not applied: {why}")

    def _pay_out(self, command: _link.PayOut, index: int, held: bool = False) -> None:
        """**A person pays out the tokens held** (the PI, 2026-12-20: a block ended early, by a
        person's stop or a welfare limit, never pays its end-of-block exchange automatically;
        "paying early should be explicitly clicked by the experimenter, not done auto"): the bank's
        balance exchanged as one exchange through the last trial's table (`exchange.pay_out`, which
        checks it before anything is spent and charges it through `welfare.Rig.exchange` as any
        exchange), its `payout` row written and synced before the reward is commanded
        (`_payout_row`).

        - **During a run, only while the session is paused and its pause holds** (`held`, which only
          `_hold` sets), **and never once a stop is decided** (the PI's ruling R-B, 2026-12-21: the
          phase rules the hand reward had before R-A): the `payout` row names the trial it applies
          before, so a resume starts from what it kept. The end of a run still holds the tokens for
          a pay-out after it, as below.
        - **After a run whose tokens are held** (`tokens.Bank.hold`), between runs or while the
          animal's return is awaited, in a `wlx taskd` session: the row names no trial.
        - **Refused, recorded and said, nothing spent, charged or given** (`_payout_refused`): no
          tokens held or a balance of 0 or below, no exchange entry for the balance, an amount past
          the size's maximum (the animal's limit); during a run, a session not paused, a pause not yet
          holding, a stop decided, or a fluid scheduled stop already reached; a kiosk's lane, or a
          session whose runs have closed.

        **A pump fault is not caught**, as for any reward (`_manual_reward`): the row and the charge
        are written first."""
        by, bank = command.by, self.bank
        if self.spec.lane is not None:
            self._payout_refused(by, "a kiosk lane's exchanges are its own run's; nothing was paid "
                                 "out", index)
            return
        if self.phase == "running":
            if bank is None or bank.held:
                self._payout_refused(by, f"run {self.run_index + 1}'s task declares no tokens; "
                                     f"nothing was paid out", index)
                return
            if self.stopped_because:
                self._payout_refused(by, f"the session is stopping ({self.stopped_because}); "
                                     f"nothing was paid out", index)
                return
            if self.paused_at is None:
                self._payout_refused(by, "the session is not paused, and during a run held tokens "
                                     "are paid out only while it is; nothing was paid out", index)
                return
            if not held:
                self._payout_refused(by, "the session's pause has not begun holding yet, and during "
                                     "a run held tokens are paid out only while it holds; nothing "
                                     "was paid out -- press again once the page shows the session "
                                     "paused", index)
                return
            if (self.scheduled_stop is not None and self.scheduled_stop[0] == "fluid"
                    and self.welfare.session_total()
                    >= self.scheduled_stop[1] - FLUID_TOLERANCE_ML):
                self._payout_refused(by, f"the session has reached its scheduled stop "
                                     f"{self.scheduled_stop[3]}; nothing was paid out", index)
                return
            number = self._levels.trials + 1
        elif self.service and self.phase in OUTSIDE_A_RUN:
            if bank is None:
                self._payout_refused(by, "no run of a task declaring tokens has run in this "
                                     "session, so no tokens are held; nothing was paid out", index)
                return
            if getattr(bank, "killed", False) and bank.held:
                self._payout_refused(
                    by, f"the {bank.balance} {'token' if bank.balance == 1 else 'tokens'} held "
                        f"were the bank of a run whose process was killed, and its record holds no "
                        f"exchange entries for them, so they cannot be paid out (XC-870); a run "
                        f"that goes on from it carries them, and any other run's start loses them, "
                        f"recorded; nothing was paid out", index)
                return
            number = None
        else:
            self._payout_refused(by, "the session has closed, so no tokens are held; nothing was "
                                 "paid out", index)
            return
        try:
            _exchange.pay_out(bank, self.rig, self.welfare.bounds, by,
                              written=lambda row, entry: self._payout_row(row, entry, by, number,
                                                                          index))
        except Exceeded as refused:
            self._payout_refused(by, str(refused), index)

    def _payout_row(self, row: _tokens.Row, entry: _sizes.Entry, by: Actor, number: int | None,
                    index: int) -> None:
        """**A pay-out's record, durable before its reward is commanded** (`exchange.pay_out`'s
        `written`; as `_exchange_row`'s, the controller's ruling F8): a `controls.jsonl` row of kind
        `payout` -- who, the trial it applies before (`None` after the run), the tokens spent and kept,
        the mL and doses its entry pays, its size and why -- synced, so a resume charges its mL once
        (`resume.read`, which counts every pay-out: none is on a line) and starts a run that goes on
        from what it kept (`resume.bank_carried`); and the feed's row."""
        said = (f"{row.spent} {'token' if row.spent == 1 else 'tokens'} paid out by {by} for "
                f"{entry.ml:.2f} mL of {entry.size}; {row.kept} kept")
        code = self._token_code("TOKEN_EXCHANGED")
        self.card.emit(code)
        self._control(_resume.PAYOUT_ROW, by, said, index, event_code=code, trial_number=number,
                      spent=row.spent,
                      kept=row.kept, ml=entry.ml, doses=entry.doses, size=entry.size,
                      completed=self._tokens_completed, reason=row.reason)
        if self._record is not None:
            self._record.sync(CONTROLS)

    def _payout_refused(self, by: Actor, why: str, index: int) -> None:
        """**A pay-out refused** (the PI's ruling of 2026-12-20: "if the limits refuse it, show the
        refusal and record it"): on the page's refusals (`_refuse`, which the bar shows), and a
        `controls.jsonl` row of kind `payout_refused` with who and why, on the feed too. Nothing was
        spent, charged or given."""
        self._refuse(_link.PayOut.KIND, by, why)
        bank = self.bank
        self._control("payout_refused", by, f"pay out refused: {why}", index, reason=why,
                      balance=None if bank is None else bank.balance)

    def _lose_held(self, why: str) -> None:
        """**Tokens held and never paid out are lost** (item T5, as the PI's ruling of 2026-12-20
        defers it): when the next run starts or the session closes, the held bank ends
        (`tokens.Bank.end_run`), its `lost_at_end` row with `why`, and a `controls.jsonl` row of
        kind `tokens_lost` -- the run that held them, the count (below 0) and why -- with the feed's
        row. No fluid is paid for them. Nothing where none are held."""
        bank = self.bank
        if bank is None or not bank.held:
            return
        lost = bank.end_run(why)
        if lost is not None:
            self._control(_resume.TOKENS_LOST_ROW, None,
                          f"{-lost.count} {'token' if lost.count == -1 else 'tokens'} held after run "
                          f"{self.run_index + 1} were not paid out and are lost: {why}",
                          self._index, count=lost.count, reason=why)

    def token_state(self) -> "_link.TokenState | None":
        """**The run's tokens for the console** (`link.Telemetry.tokens`; the plan's Task 17): during
        a run of a task declaring tokens its balance; outside a run in a `wlx taskd` session, after a
        run of one (or with tokens held or waiting), the tokens held and the hand tokens waiting;
        `None` otherwise, where no token control is offered."""
        bank = self.bank
        if self.phase == "running":
            if bank is None or bank.held:
                return None
            # **And the trials since its last exchange and its debt warning** (the plan's Task
            # 18), the bank's own numbers, as the console shows them beside the balance.
            return _link.TokenState(balance=bank.balance, held=0, waiting=0,
                                    since_exchange=bank.since_exchange,
                                    debt_trials=bank.debt_trials)
        if not self.service or self.spec.lane is not None or self.phase not in OUTSIDE_A_RUN:
            return None
        held = bank.balance if bank is not None and bank.held else 0
        declares = self._task is not None and self._task.tokens is not None
        if not (declares or held or self._tokens_waiting):
            return None
        return _link.TokenState(balance=None, held=max(held, 0),
                                waiting=sum(count for _, count in self._tokens_waiting))

    def _add_size(self, command: _link.AddSize) -> None:
        """**A size the run's task pays and the animal's limits lack, entered by a person** (the
        reward structure's §8, item 10; the PI, 2026-12-19, "Any signed-in person, warn high"):
        between the runs of a `wlx taskd` session, before the run that pays it starts, its row
        saved beside the animal's `bounds.py` (`sizes.ADDED`) and the size added to this session's
        limits, by `sizes.ask`, which holds every check of the item (the controller's ruling F9) and
        refuses with nothing saved; a refusal goes to the feed, naming the person. The unit is the
        one this session pays in: mL on a chair rig, doses on a kiosk lane (which has no form yet,
        the plan's Call 7). **Then the session's `config.json` holds it too** (the controller's
        ruling F10): a resume refuses a session whose limits differ from the ones `config.json`
        records, and the animal's limits now hold the size. A process killed between the row and
        `config.json` is resumed all the same, `config.json` then repaired from the row
        (`service.Service._resume`, `sizes.unrecorded`). Said on the changes feed, **and a
        `controls.jsonl` row** of kind `size` (the final review's M-7), so the session's record shows
        it. **A size added so is changed the same way** (the PI's ruling R-E, 2026-12-21): its new
        row, the bounds amended, `config.json` rewritten, its `size` row saying `changed` and what
        it was."""
        name = command.name
        if not self.service or self.phase != "between_runs" or self.spec.lane is not None:
            self._refuse(command.KIND, command.by,
                         f"a size is added between the runs of a wlx taskd session, before the run "
                         f"that pays it starts, and this session is not between runs; the size "
                         f"{name!r} is not saved")
            return
        path = Path(self.spec.bounds_config).parent / _sizes.ADDED
        per_dose = self.ml_per_dose()
        was = self.spec.bounds.ceilings.get(name)
        try:
            added = _sizes.ask(
                path, self.spec.bounds, name, command.value, command.maximum,
                unit=_sizes.ML if per_dose is None else _sizes.DOSES, by=command.by,
                at=self.wall_now(), run=0 if self.run_index is None else self.run_index + 1,
                accept_high=command.accept_high, ml_per_dose=per_dose)
        except Exceeded as refused:
            self._refuse(command.KIND, command.by, str(refused))
            return
        except _sizes.Unreadable as unread:
            self._refuse(command.KIND, command.by,
                         f"the size {name!r} is not saved: {unread}; nothing was added")
            return
        except OSError as unwritten:
            self._refuse(command.KIND, command.by,
                         f"the size {name!r} is not saved: {path} could not be written "
                         f"({unwritten}); nothing was added")
            return
        unit = added.unit
        if was is None:
            said = (f"{name} added to {self.spec.bounds.subject}'s limits for run "
                    f"{added.run + 1}: starts at {added.value:g} {unit}, maximum "
                    f"{added.maximum:g} {unit}")
        else:
            said = (f"{name} changed in {self.spec.bounds.subject}'s limits for run "
                    f"{added.run + 1}: starts at {added.value:g} {unit}, maximum "
                    f"{added.maximum:g} {unit} (was {was.value:g}, maximum {was.maximum:g})")
        said += ", above 10 mL, its warning accepted" if added.warned_high else ""
        try:
            record_added_sizes(self.directory, {name: self.spec.bounds.ceilings[name]})
        except (OSError, ValueError, KeyError, TypeError) as unwritten:
            said += (f"; but this session's config.json could not be rewritten ({unwritten}); a "
                     f"resume of it still takes the size, from its row")
        self._control("size", command.by, said, self._index, at=added.at, name=name,
                      change="added" if was is None else "changed", value=added.value,
                      maximum=added.maximum, unit=unit, warned_high=added.warned_high,
                      **({} if was is None else {"was": was.value, "was_maximum": was.maximum}))

    def _refuse(self, name: str, by: Actor | None, why: str) -> None:
        """One refusal onto the capped list -- see `refusals` -- with what it answers beside it
        (`answers`): the box command being judged (`_answering`), else none."""
        self.refusals.append((name, by, why))
        self.answers.append(self._answering or (None, None))
        if len(self.refusals) > _link.REFUSAL_HISTORY:
            self.refusals_dropped += len(self.refusals) - _link.REFUSAL_HISTORY
            del self.refusals[: -_link.REFUSAL_HISTORY]
            del self.answers[: -_link.REFUSAL_HISTORY]

    def _answering_for(self, command) -> tuple[int, int]:
        """**A box command's judging begins** (telemetry schema 23; the console interface design's
        goal 4: every outcome on the box that asked): what it answers is held (`_answering`) --
        its command id (`cid`), and a `set`'s value as a frame carries one (`link._scalar`, a word
        cut to `link.TEXT_LIMIT`) -- so a refusal made while it is judged names them (`_refuse`),
        and the warnings judging it gives are gathered (`_warned_now`). The places `_staged` and
        `_pending` stand at, which `_answered` reads. **Off the welfare list, and beside its
        lines**: `_command` calls it ahead of its listed `try` and after its listed first
        statement, so neither listed part, nor `set`, changes."""
        value = (_link._scalar(command.value) if isinstance(command, _link.SetParameter)
                 else None)
        if isinstance(value, str):
            value = _link.cut(value, _link.TEXT_LIMIT)
        self._answering = (command.cid, value)
        self._warned_now = []
        return len(self._staged), len(self._pending)

    def _answered(self, at: tuple[int, int]) -> None:
        """**A box command's judging ends** (`_answering_for`): each value it staged, and each
        hand-back, range or draw it offered, carries its command id and the warnings judging it
        gave (`_answers`, `Pending.cid`); then nothing is being judged. Never raises."""
        staged, pending = at
        cid = self._answering[0] if self._answering is not None else None
        warnings = tuple(self._warned_now or ())
        for place in range(staged, len(self._staged)):
            self._answers[place] = (cid, warnings)
        self._pending[pending:] = [dataclasses.replace(offer, cid=cid, warnings=warnings)
                                   for offer in self._pending[pending:]]
        self._answering, self._warned_now = None, None

    def _split(self, at: tuple[int, int], names: list) -> None:
        """**An apply of several's warnings, each on the rows it names** (`_about`; the console
        interface plan's Task 4, the controller's ruling): after `_answered` gave every row the act
        staged all the warnings judging it gave, each keeps those naming its setting and those naming
        none of the act's (`names`). Never raises."""
        staged, pending = at
        for place in range(staged, len(self._staged)):
            cid, warnings = self._answers.get(place, (None, ()))
            self._answers[place] = (cid, _about(self._staged[place][0], warnings, names))
        self._pending[pending:] = [
            dataclasses.replace(offer, warnings=_about(offer.name, offer.warnings, names))
            for offer in self._pending[pending:]]

    def _took_effect(self, cid: str | None, index: int) -> None:
        """**An act's command id, kept as its change applies** (`_in_force_cids`; `_apply_staged`):
        from trial `index`, the newest `IN_FORCE_KEPT` kept. Nothing for a change sent with none."""
        if cid is None:
            return
        self._in_force_cids.pop(cid, None)
        self._in_force_cids[cid] = index
        while len(self._in_force_cids) > IN_FORCE_KEPT:
            del self._in_force_cids[next(iter(self._in_force_cids))]

    def _apply_many(self, command, index: int) -> None:
        """**Several changes applied together** (`link.ApplyMany`; the console interface design's goal
        2, the PI, 2026-11-19, "Apply per box, plus Apply all"): a group box's Apply or an Apply all,
        one act, **judged together, staged together, refused whole**, as `_revert` judges its
        changes, and applied at the next boundary in one pass, each change a row of its own act as
        today (`_apply_staged`; XC-529's ask: Apply all adds no shape). `index`, the trial about to
        run, is every branch's.

        In this order, each refusal refusing the whole:
        - **each change on its own**, in the order sent: a setting sent twice; **a reward size**, a
          welfare ceiling's name, never applied with others (`REWARD_SENT_ALONE`; XC-527), its
          refusal written to the session record too, as a ceiling's always is (`_ceiling_refused`);
          then what each refuses alone -- a value's (`_value_faults`: a whole setting's fraction
          among them), a color's pick (`_color_choice`), a choice's pick by its words
          (`_chosen`), a range's (`_range_new`) and a draw's
          (`_form_new`), a whole setting's fractional end among them;
        - **each value through `set`, unchanged**, in the order sent, so each is judged by `set`'s
          own rules over what is offered ahead of it, a value past a declared bound refused
          (`past-limit`); then each range's and draw's ends past a bound (`_beyond_range`);
        - **then the run with all of it at once** (`_possible`, over every value it staged and every
          range and draw it offers, so a change that only works with another goes with it), and the
          layout it leaves, judged whole (`_laid_out`), its new warnings accepted by who sent it.

        **Refused, with a sentence for each change and nothing staged** (`_refuse_together`): the
        change that refused it with its own reason, as its box alone would hear it, the others
        "refused with" it; or, where the whole is refused, each with the reason. What it staged is
        cut back to what was there before it. A warning a change accepted ahead of the refusal stays
        accepted, as a revert's does. What it accepts carries its page's command id and the warnings
        that name its setting (`_answered`, `_split`), and a `Withdraw` naming that id takes all of
        it back while it waits.

        **It never raises**: it runs beside the pause, outside `_command`'s listed `try`, so a check
        that raises refuses the whole, saying it could not be checked, and the session runs on.
        **It passes no reward size anywhere**, refusing one first, and each value goes through `set`
        unchanged. Between trials, never in a frame. Not welfare-critical: the branch handing to it
        is `_command`'s."""
        changes, by = tuple(command.changes), command.by
        # Each change's name read here, ahead of the `try`, as it always was (`_composed` reads them
        # again inside it).
        [change.name for change in changes]
        staged, pending = len(self._staged), len(self._pending)
        culprit = None
        try:
            try:
                composed = self._composed(changes)
            except ComposeRefused as refused:
                culprit = refused.place
                raise
            values, ranges, forms, offers = (composed.values, composed.ranges, composed.forms,
                                             composed.offers)
            for place, change in enumerate(changes):
                if change.name in values:
                    culprit = place
                    self.set(change.name, values[change.name], by=by)
            for place, kind, name, declared, _, _, new in offers:
                culprit = place
                if kind == "form" and isinstance(new, Scaled):
                    continue
                for end in variation.extremes(new, declared):
                    if _outside(declared, end):
                        try:
                            self._beyond_range(name, end, by)
                        except Exceeded as refused:
                            said = (f"the range of {name!r} is not changed" if kind == "range"
                                    else f"{name!r} is not drawn as asked")
                            raise Exceeded(f"{said}: {refused}") from refused
            culprit = None
            why = self._possible(ranges=ranges, forms=forms)
            if why is not None:
                raise Exceeded(why)
            self._laid_out(ranges=ranges, forms=forms, by=by)
            for _, kind, name, declared, key, drawn, new in offers:
                if kind == "range":
                    self._pending.append(Pending(
                        "range", name, was=variation.recorded(drawn, declared),
                        now=variation.recorded(new, declared), by=by, after=len(self._staged),
                        key=key, draw=new))
                else:
                    self._pending.append(self._form_offered(name, declared, new, by))
        except Exceeded as refused:
            del self._staged[staged:]
            del self._pending[pending:]
            self._refuse_together(changes, culprit, str(refused), by, index)
        except Exception as broken:  # noqa: BLE001 -- see the docstring
            del self._staged[staged:]
            del self._pending[pending:]
            self._refuse_together(changes, None, (
                f"it could not be checked ({type(broken).__name__}: {broken}), so it is refused "
                f"and the session runs on"), by, index)

    def _composed(self, changes: tuple) -> Composed:
        """**Each change of an apply of several judged on its own, in the order sent**
        (`_apply_many`'s first pass; the setting drawings plan's Task 1, which the judge of a draft
        asks too, `_judge`): a change of a kind sent only on its own; a setting sent twice; **a
        reward size**, a welfare ceiling's name, never applied with others (`REWARD_SENT_ALONE`;
        XC-527); then what each refuses alone -- a value's (`_value_faults`), a color's pick
        (`_color_choice`), a choice's pick by its words (`_chosen`), a range's (`_range_new`) and
        a draw's (`_form_new`). Returns what they ask for (`Composed`). **The first refusal is
        `ComposeRefused`**, its sentence the box's and its `place` the change's; any other
        exception leaves as raised. It stages, writes and feeds nothing, and passes no reward size
        anywhere. Between trials, never in a frame."""
        names = [change.name for change in changes]
        values, ranges, forms, offers = {}, {}, {}, []
        for place, change in enumerate(changes):
            try:
                name = change.name
                if not isinstance(change, (_link.SetParameter, _link.SetRange, _link.SetForm,
                                           _link.SetColor, _link.SetChoice)):
                    raise Exceeded(f"a {change.KIND!r} is sent on its own, never in an apply of "
                                   f"several")
                if name in names[:place]:
                    raise Exceeded(f"{name!r} is sent twice in one apply, so which of the two "
                                   f"stands cannot be said")
                if name in self.spec.bounds.ceilings:
                    raise Exceeded(f"{name!r} {REWARD_SENT_ALONE}")
                if is_reward_setting(name):
                    raise Exceeded(f"{name!r} {REWARD_SETTING_ALONE}")
                if isinstance(change, _link.SetParameter):
                    self._value_faults(name, change.value)
                    values[name] = change.value
                elif isinstance(change, _link.SetColor):
                    values[name] = self._color_choice(change)
                    self._value_faults(name, values[name])
                elif isinstance(change, _link.SetChoice):
                    values[name] = self._chosen(change)
                    self._value_faults(name, values[name])
                elif isinstance(change, _link.SetRange):
                    try:
                        declared, key, drawn, new = self._range_new(change)
                    except Exceeded as refused:
                        raise Exceeded(f"the range of {name!r} is not changed: {refused}") from refused
                    ranges[key] = new
                    offers.append((place, "range", name, declared, key, drawn, new))
                else:
                    how = "scaled" if change.shape == "scaled" else "drawn"
                    try:
                        declared, form = self._form_new(change)
                    except Exceeded as refused:
                        raise Exceeded(f"{name!r} is not {how} as asked: {refused}") from refused
                    forms[name] = form
                    offers.append((place, "form", name, declared, None, None, form))
            except Exceeded as refused:
                raise ComposeRefused(str(refused), place) from refused
        return Composed(values, ranges, forms, tuple(offers))

    def _judge(self, ask) -> _link.Judged:
        """**An unsent draft checked as a real change would be, writing nothing** (`link.Judge`; the
        setting drawings design's §5.5; its plan's Calls 4 and 5). At the boundary before trial
        `_index`, `at_trial`:
        - **no run in progress**, or one whose loop has ended (`stopped_because`): `no-run`;
        - **trials running, not paused, and `JUDGE_WHILE_RUNNING` false**: `paused-only`, or
          `estimate-only` where `JUDGE_WHILE_PAUSED` is false too; **paused, and
          `JUDGE_WHILE_PAUSED` false**: `estimate-only`;
        - **otherwise judged**, in `_apply_many`'s order and words (`_judged`), the first refusal
          ending it, `refused` its sentence as the change's box would hear it: `new`, the warnings
          applying it would newly give, and `cleared`, those in force its layout would clear, each
          `code: detail`.

        **Never through `Session.set`, never through `bounds`**: a reward size among the changes is
        refused at once, with `REWARD_SENT_ALONE`'s words, before anything else is asked of the
        draft, so no ceiling is ever judged. **It never raises**: a check that raises gives
        `refused` "the draft could not be judged (...)". It stages, records, feeds and accepts
        nothing (filling the `_laid` memo is allowed: a real change computes it). Between trials,
        never in a frame. Not welfare-critical: it calls no listed item but `_finite`, called
        unchanged."""
        at = self._index

        def answer(state: str, new=(), cleared=(), refused: str | None = None) -> _link.Judged:
            return _link.Judged(asker=ask.asker, seq=ask.seq, at_trial=at, state=state,
                                new=tuple(new), cleared=tuple(cleared), refused=refused)

        if self.phase != "running" or self.stopped_because:
            return answer("no-run")
        if self.paused_at is None and not self.JUDGE_WHILE_RUNNING:
            return answer("paused-only" if self.JUDGE_WHILE_PAUSED else "estimate-only")
        if self.paused_at is not None and not self.JUDGE_WHILE_PAUSED:
            return answer("estimate-only")
        try:
            new, cleared, refused = self._judged(tuple(ask.changes))
        except Exception as broken:  # noqa: BLE001 -- see the docstring
            return answer("judged", refused=(f"the draft could not be judged "
                                             f"({type(broken).__name__}: {broken})"))
        return answer("judged", new, cleared, refused)

    def _judged(self, changes: tuple) -> tuple[list, list, str | None]:
        """**`_judge`'s checks, in `_apply_many`'s order and words**: `(new, cleared, refused)`.
        A reward size first (`REWARD_SENT_ALONE`); then each change on its own (`_composed`); then
        each value as `set` would judge it over what the draft offers ahead of it (`_set_faults`,
        then a value outside its declared range by `_beyond_findings` and `_beyond_refused`); then
        each range's and draw's ends outside their range, over all the draft's values; then the run
        with all of it (`_possible`), and the layout it leaves (`_layout_change`). `new` holds each
        range finding not yet accepted this session (`_warnings`) and the layout's new findings,
        each once; `cleared` the layout's. Writes nothing."""
        ceiling = next((change.name for change in changes
                        if change.name in self.spec.bounds.ceilings), None)
        if ceiling is not None:
            return [], [], f"{ceiling!r} {REWARD_SENT_ALONE}"
        rewarding = next((change.name for change in changes if is_reward_setting(change.name)),
                         None)
        if rewarding is not None:
            return [], [], f"{rewarding!r} {REWARD_SETTING_ALONE}"
        try:
            composed = self._composed(changes)
        except ComposeRefused as refused:
            return [], [], str(refused)
        values, ranges, forms = composed.values, composed.ranges, composed.forms
        kind = self.spec.session_kind
        new: list[str] = []

        def note(found: list) -> None:
            for entry in of_findings(found):
                said = _said_finding(entry)
                if entry.key not in self._warnings and said not in new:
                    new.append(said)

        changed: dict = {}
        for change in changes:
            name = change.name
            if name not in values:
                continue
            value = values[name]
            try:
                declared = self._set_faults(name, value)
                low, high = declared.low, declared.high
                if not declared.choices and (
                        (low is not None and value < low) or (high is not None and value > high)):
                    found = self._beyond_findings(name, value, ahead=self._ahead_with(changed))
                    why = _beyond_refused(name, value, found, kind)
                    if why is not None:
                        return [], [], why
                    note(found)
            except Exceeded as refused:
                return [], [], str(refused)
            changed[name] = value
        full = self._ahead_with(values)
        for _, how, name, declared, _, _, drawn in composed.offers:
            if how == "form" and isinstance(drawn, Scaled):
                continue
            said = (f"the range of {name!r} is not changed" if how == "range"
                    else f"{name!r} is not drawn as asked")
            # A person's draw of a direction is judged on the circle, as `_form` judges it.
            direction = how == "form" and name in variation.directions(self._task)
            for end in variation.extremes(drawn, declared, direction=direction):
                if _outside(declared, end):
                    try:
                        found = self._beyond_findings(name, end, ahead=full)
                    except Exceeded as refused:
                        return [], [], f"{said}: {refused}"
                    why = _beyond_refused(name, end, found, kind)
                    if why is not None:
                        return [], [], f"{said}: {why}"
                    note(found)
        why = self._possible(values, ranges=ranges, forms=forms)
        if why is not None:
            return [], [], why
        try:
            layout = self._layout_change(values, ranges=ranges, forms=forms)
        except Exceeded as refused:
            return [], [], str(refused)
        if layout.refusing:
            return [], [], _layout_refused(layout.refusing)
        for finding in layout.new:
            said = _said_finding(finding)
            if said not in new:
                new.append(said)
        return new, [_said_finding(finding) for finding in layout.cleared], None

    def _ahead_with(self, values: dict) -> tuple[dict, set, dict, dict]:
        """**`_ahead` with `values` set by a person as well**, as `set` staging each would leave it
        (`_judged`): each value over the run's, held, and its draw ended. Writes nothing."""
        ahead, held, ranges, forms = self._ahead()
        for name, value in values.items():
            ahead[name] = value
            held.add(name)
            forms.pop(name, None)
        return ahead, held, ranges, forms

    def _set_faults(self, name: str, value: object) -> Param:
        """**What `Session.set` refuses of an ordinary setting's value, asked without calling it**
        (`_judged`): a name the task does not declare, or declares not live-editable; a choice it
        does not offer; for a setting of numbers, a value that is no number, or no finite one
        (`bounds._finite`, called unchanged). Each `Exceeded` with `set`'s own sentence, which
        `tests/test_taskd_judge.py` holds to `set`'s; returns the setting's declaration. **Never for
        a reward size**: `_judged` refuses one before this is reached. `set` is welfare-listed and
        unchanged; this copies its sentences, never its ceiling branch. Writes nothing."""
        declared = self._params().get(name)
        if declared is None:
            raise Exceeded(
                f"{name!r} is not a parameter this task declares, so it is refused "
                f"rather than created; a typo accepted here runs the old value while "
                f"the console shows the new one"
            )
        if not declared.live:
            raise Exceeded(f"{name!r} is declared not live-editable by this task")
        if declared.choices:
            if value not in declared.choices:
                raise Exceeded(f"{name!r} may only be one of {declared.choices}")
            return declared
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise Exceeded(
                f"{name!r} takes a number ({declared.unit}); {value!r} is not "
                f"one, so it is refused and the previous value stands"
            )
        _finite(f"{name!r}", value)
        return declared

    def _refuse_together(self, changes: tuple, culprit: int | None, why: str, by: Actor,
                         index: int) -> None:
        """**An apply of several, refused whole** (`_apply_many`; the console interface plan's Review
        Focus 2: "every box in it says refused with its own reason or 'refused with <name>'"): one
        refusal for each change, in the order sent, each naming the apply's command id and a value
        its value: the change at `culprit` with `why`, its own reason, the others "refused with" it;
        with no culprit, each with `why`, the reason the whole is refused. A reward size's refusal
        goes into the session record too (`_ceiling_refused`), whatever its place in the act. Never
        raises."""
        held = self._answering
        cid = None if held is None else held[0]
        count = len(changes)
        together = f"the {count} applied together" if count > 1 else "the apply"
        for place, change in enumerate(changes):
            name = change.name
            if culprit is None:
                said = f"{name!r} is refused with {together}, and none of them is staged: {why}"
            elif place == culprit:
                said = why if count == 1 else f"{why}; so none of {together} is staged"
            else:
                said = (f"{name!r} is refused with {changes[culprit].name!r}, applied together with "
                        f"it, and none of them is staged")
            value = (_link._scalar(change.value) if isinstance(change, _link.SetParameter)
                     else None)
            self._answering = (cid, _link.cut(value, _link.TEXT_LIMIT)
                               if isinstance(value, str) else value)
            if name in self.spec.bounds.ceilings:
                # As asked, as `_command`'s setting path, `_range` and `_form` write it -- the
                # culprit or not (the whole-build review's M2: one refused behind another change
                # is an attempt on a dose too).
                asked = (change.value if isinstance(change, _link.SetParameter) else
                         dict(change.numbers) if isinstance(change, (_link.SetRange, _link.SetForm))
                         else change.choice if isinstance(change, _link.SetChoice) else None)
                self._ceiling_refused(
                    name, asked if isinstance(asked, (int, float, str, dict)) else repr(asked),
                    by, said, index)
            self._refuse(name, by, said)
        self._answering = held

    def _withdraw(self, command, index: int) -> None:
        """**A waiting act taken back** (`link.Withdraw`; the console interface design's goal 3; the
        PI, 2026-11-19, "Yes, a withdraw button"): every change the act of command id
        `command.cid` staged and that waits for the next boundary -- a box's Apply, a group box's or
        an Apply all, one act -- is removed before it applies, and written to the change log as one
        `withdrawn` row for each setting it covered (`_withdrawn`; XC-529), all of one fresh change
        id, taken now. `index`, the trial about to run.

        **Refused, with the sentence, writing no row and taking nothing back**: an act that has
        applied, "already in force from trial N" (`_in_force_cids`; the plan's Review Focus 3); an
        id nothing waiting carries; **a reward size among it**, never withdrawn (XC-527); and where
        other changes still wait, one that leaves what remains holding trials no animal can get
        right (`_possible`), since what was offered after it was judged with it. **It never
        raises**: it runs beside the pause, outside `_command`'s listed `try`. **It passes nothing
        through `set` and moves no reward size**: it only takes back what waits. A warning a change
        withdrawn had accepted stays accepted (`warnings.jsonl`), as it was when it was accepted.
        Between trials, never in a frame. Not welfare-critical: the branch handing to it is
        `_command`'s."""
        cid, by = command.cid, command.by
        if not _link._is_cid(cid):
            # The wire requires one (`link._named_cid`); one made in this process may not have it.
            self._refuse(command.KIND, by, f"a withdrawal names the act it takes back by its cid, "
                                           f"and {cid!r} is not one, so it is refused")
            return
        saved = (list(self._staged), list(self._pending), dict(self._acts), dict(self._answers))
        try:
            taken, places, pendings, place = [], set(), [], 0
            for offer, _ in self._offered_acts():
                if isinstance(offer, Pending):
                    if offer.cid is not None and offer.cid == cid:
                        taken.append(offer)
                        pendings.append(offer)
                    continue
                if self._answers.get(place, (None, ()))[0] == cid:
                    taken.append(offer)
                    places.add(place)
                place += 1
            if not taken:
                trial = self._in_force_cids.get(cid)
                if trial is not None:
                    raise Exceeded(f"it is already in force from trial {trial}, so nothing of it "
                                   f"waits to be taken back; change the setting again to move it")
                raise Exceeded("nothing sent with it waits for the next trial, so there is "
                               "nothing to take back")
            bounded = [offer[0] for offer in taken if not isinstance(offer, Pending) and offer[4]]
            if bounded:
                raise Exceeded(f"{bounded[0]!r} is a reward size, a welfare ceiling, which is never "
                               f"withdrawn (XC-527): it applies at the next trial, and a value sent "
                               f"after it takes its place")
            self._take_back(places, pendings)
            if self._staged or self._pending:
                why = self._possible()
                if why is not None:
                    raise Exceeded(f"what still waits was judged with it, and without it {why}")
        except Exceeded as refused:
            self._staged[:], self._pending[:] = saved[0], saved[1]
            self._acts, self._answers = saved[2], saved[3]
            self._refuse(command.KIND, by, f"the change sent as {cid!r} is not withdrawn: {refused}")
            return
        except Exception as broken:  # noqa: BLE001 -- see the docstring
            self._staged[:], self._pending[:] = saved[0], saved[1]
            self._acts, self._answers = saved[2], saved[3]
            self._refuse(command.KIND, by, (
                f"the withdrawal of {cid!r} could not be checked ({type(broken).__name__}: "
                f"{broken}), so it is refused, nothing is taken back, and the session runs on"))
            return
        self._withdrawn(taken, cid, by, index)

    def _take_back(self, places: set, pendings: list) -> None:
        """**The changes a withdrawal takes back, removed from what waits** (`_withdraw`): the values
        at `places` in `_staged` and the offers `pendings` (by identity) in `_pending`, every place
        after them renumbered -- each revert's (`_acts`), each answer (`_answers`), each offer's
        `Pending.after` -- so what remains applies as it was offered."""
        moved = {}
        kept = 0
        for place in range(len(self._staged)):
            if place not in places:
                moved[place] = kept
                kept += 1
        self._staged[:] = [row for place, row in enumerate(self._staged) if place not in places]
        self._acts = {moved[place]: act for place, act in self._acts.items() if place in moved}
        self._answers = {moved[place]: said for place, said in self._answers.items()
                         if place in moved}
        self._pending[:] = [
            dataclasses.replace(offer, after=offer.after - sum(1 for p in places if p < offer.after))
            for offer in self._pending if not any(offer is taken for taken in pendings)]

    def _withdrawn(self, taken: list, cid: str, by: Actor, index: int) -> None:
        """**A withdrawal's rows, and its lines on the changes feed** (`_withdraw`; XC-529, the shape
        sent to wl-preproc on 2026-11-19 and built to as drafted until it answers): one fresh change
        id for the withdrawal, then for each change taken back, in the order offered, a `withdrawn`
        row -- `was` and `now` what the setting holds, null where no single value is held
        (`_given_by`, as every row's `was` is written), `meaning` null, `event_code` null and no
        `sequence`, since it strobes nothing; its `cid`; `withdrawn`, the row it would have been,
        `{"kind", "now"}` (a value's, a range's and a draw's `now`; a hand-back's null, read only as
        it applies); and `staged_by`, who sent it -- `trial_number` the next trial to start, the one
        it would have applied to. Each said on the feed, kind `withdrawn`."""
        self._change += 1
        at = self.wall_now()
        playing = self._playing()
        trial_number = self._levels.trials + 1
        if cid not in self._withdrawn_cids:
            self._withdrawn_cids.append(cid)
            del self._withdrawn_cids[:-_link.REFUSAL_HISTORY]
        for offer in taken:
            if isinstance(offer, Pending):
                name, kind, sent_by = offer.name, offer.kind, offer.by
                would = None if kind == "hand_back" else offer.now
                said = self._pending_said(offer)
            else:
                name, was, would, sent_by, _ = offer
                kind = "set"
                said = f"{name} {self._said(name, was)} → {self._said(name, would)}"
            held = None if self._given_by(name, playing) else self.spec.values.get(name)
            if self._record is not None:
                self._record.change(
                    change=self._change, kind="withdrawn", name=name, was=held, now=held, by=by,
                    at=at, trial_number=trial_number, run=self.run_index, meaning=None,
                    event_code=None, cid=cid, withdrawn={"kind": kind, "now": would},
                    staged_by=to_map_or_none(sent_by))
            self._feed("withdrawn", by, at,
                       f"{said} withdrawn before trial {index}: it never applied")

    def _ceiling_refused(self, name: str, asked, by: Actor | None, why: str, index: int) -> None:
        """**A hand-back or a range that named a ceiling, refused, into the session record too**
        (the PI, 2026-09-19, `record.SessionRecord.refusal`: telemetry is lossy, and an attempt on
        a dose is asked months later): the row `_command`'s setting path writes, with `asked` the
        range's numbers, or `None` for a hand-back. Nothing for any other name. Never raises."""
        if name not in self.spec.bounds.ceilings or self._record is None:
            return
        try:
            self._record.refusal(name=name, asked=asked, by=by, why=why, trial_index=index,
                                 session_seconds=self.now())
        except Exception as broken:  # noqa: BLE001 -- the refusal itself still stands
            self._refuse(name, by, f"the refusal of {name!r} could not be recorded "
                                   f"({type(broken).__name__}: {broken})")

    def _command(self, command, index: int, held: bool = False) -> None:
        """A console's request, routed to the one write path.

        `index` is the trial about to run, carried only so a recorded refusal can
        say where in the session it happened -- see `record.SessionRecord.refusal`.

        **Refusals do not end the session.** A person mistyping a parameter name is
        not a fault of the rig, and ending a session with an animal in the chair over
        a typo is a worse outcome than ignoring it. The refusal is recorded.

        **A refusal of a ceiling-bounded name also goes into the session record**
        (PI, 2026-09-19). Everything else here is telemetry, and telemetry is lossy
        by design (S9a §9) -- an attempt to set a dose above its limit left no
        durable trace unless a console happened to be attached. An ordinary
        parameter typo stays telemetry-only; `record.SessionRecord.refusal` carries
        why the two are not treated alike.

        **The list is capped, like the two beside it.** `ZmqLink.refused` and
        `Telemetry.refusals` are both bounded at `link.REFUSAL_HISTORY` with the
        discards counted, because the party driving their growth is an untrusted
        network peer rather than the operator -- one entry per `SetParameter` it
        sends, as fast as it can send them. This list is driven by exactly the same
        peer and was the third one, unbounded.

        **Nothing arriving here is accepted once the loop has ended but a manual reward
        or a mark's note in a `wlx taskd` session** (P4d-2a spec §10, Task 8; P4d-2b spec
        §6.0). A parameter staged after the last trial could never be applied, and a stop
        has nothing left to stop -- both are refused with the reason rather than silently
        kept. The page's return is `EndSession`, which `wlx taskd` takes itself
        (`service.Service._end`) and never routes here. A manual reward is handed to
        `_manual_reward` before anything else, in every phase, and it gives one while the
        animal's return is awaited.

        **`held` is true only for a command `_hold` drained** (P4d-2b b2a, amended
        2026-09-28): the session held paused at this boundary. It is passed on to a manual
        reward, which no longer reads it: since the PI's ruling R-A (2026-12-21) a hand
        reward is given at any boundary, paused or not (`_manual_reward`).
        """
        if isinstance(command, _link.ManualReward):
            # **Welfare-critical, this pass-through** (`docs/design/architecture.md`):
            # every reward goes to `_manual_reward`, which decides in every phase whether
            # it is given -- held paused in a run, or a `wlx taskd` session between runs
            # or awaiting its return -- with `held`, which only `_hold` sets. Ahead of
            # the post-loop refusal below since P4d-2b b3a-2 (spec §6.0), which it
            # followed until then. With the size the press names, `None` for the button
            # (the reward structure's item 8).
            self._manual_reward(command.by, index, held, command.size)
            return
        if isinstance(command, _link.Judge):
            # **Not a command** (the setting drawings design's §5.5; its plan's Call 3): a draft,
            # kept to be judged at this boundary's frame (`_publish`), in any phase, refused for
            # none and recorded, staged or fed nowhere. Beside the listed pass-through above, which
            # is unchanged and still first.
            self._asked(command)
            return
        if isinstance(command, _link.AddSize):
            # **A person's answer to the ask for a missing size** (the reward structure's §8, item
            # 10; the controller's ruling F9): checked and saved by `sizes.ask`, the one copy of the
            # item's checks, off the welfare list here, beside the listed pass-through above, which
            # is unchanged and still first.
            self._add_size(command)
            return
        if isinstance(command, _link.HandTokens):
            # **A person's hand tokens** (the token design's §9, item T4; the plan's Task 17), off
            # the welfare list -- a token moves no fluid -- beside the listed pass-through above,
            # which is unchanged and still first: applied at this boundary, or waiting for the next
            # run between runs, or refused for its phase (`_hand_tokens`).
            self._hand_tokens(command, index)
            return
        if isinstance(command, _link.PayOut):
            # **A person's pay-out of the tokens held** (the PI, 2026-12-20): one exchange through
            # `exchange.pay_out`, which checks and pays it (`_pay_out`).
            self._pay_out(command, index, held)
            return
        if isinstance(command, _link.Mark) and self.service and self.phase != "running":
            # A mark's note, between runs or awaiting the return: joined to its stamp
            # (`stamp`), since a mark is never refused once pressed.
            self._mark_note(command, index)
            return
        if self.phase != "running":
            # A box's command refused here answers its press too (`_answering_for`; schema 23).
            boxed = self._answering_for(command) if isinstance(command, _BOX) else None
            self._refuse(
                command.name if isinstance(command, _link.SetParameter) else command.KIND,
                command.by,
                "no run is in progress, so a command for a run is not applied; start a "
                "run first"
                if self.phase == "between_runs"
                # Task 3's review, carried to Task 7: once closed, the return is recorded,
                # and the sentence below, about waiting for it, is not true of it.
                else "the session has ended and its animal's return to its cage is "
                "recorded, so a command sent now is not applied"
                if self.phase == "closed"
                else "the session has ended and is waiting for the animal's return to its "
                "cage, which is recorded by an EndSession sent over the link (the page's "
                "record return…); a command sent now is not applied"
                if self.service
                else "the session has ended and is waiting for the animal's return to its "
                "cage, which is marked at wlx run's terminal; a command sent now is not "
                "applied",
            )
            if boxed is not None:
                self._answered(boxed)
            return
        if isinstance(command, _link.Stop):
            self.stopped_because = f"stopped by {command.by}"
            self.stop_kind = "operator"
            # P4d-2b b2a: the record says who stopped the session and when, as it
            # says who paused it; the reason alone was in telemetry and at the
            # terminal, and neither is the record.
            self._control("stop", command.by, self.stopped_because, index)
            return
        if isinstance(command, _link.Pause):
            self._pause(command.by, index)
            return
        if isinstance(command, _link.Resume):
            self._resume(command.by, index)
            return
        if isinstance(command, _link.Mark):
            self._mark_note(command, index)
            return
        if isinstance(command, _link.ScheduleStop):
            self._schedule(command, index)
            return
        if isinstance(command, _link.CancelScheduledStop):
            self._cancel(command.by, index)
            return
        if isinstance(command, _AFTER_THE_DOTS) and self._block is not None and self._block.aside:
            # **The run's place is not moved while its dots are run again** (`_step_aside`; the
            # eye-calibration block's design §9: the run's block, counts and order are kept as they
            # were): a command that moves it is held, said, and carried out as the dots end, at the
            # boundary the run steps back to, after `CALIBRATION_END` -- never refused.
            self._after_dots.append(command)
            self._feed(command.KIND, command.by, self.wall_now(),
                       f"'{command.KIND}' waits until the dots being run again are over, then "
                       f"moves the task's run")
            return
        if isinstance(command, _link.ClearOwed):
            self._clear(command, index)
            return
        if isinstance(command, _link.Drum):
            self._drum(command, index)
            return
        if isinstance(command, _link.Training):
            self._train(command, index)
            return
        if isinstance(command, _link.NextBlock):
            self._move(command, index, NEXT)
            return
        if isinstance(command, _link.BackBlock):
            self._move(command, index, BACK)
            return
        if isinstance(command, _link.Decline):
            self._decline(command, index)
            return
        # **A person's say in the eye-calibration block** (`_eye_command`; the block's plan, Call 7),
        # after the phase test above and in none of the listed lines: it passes no reward size.
        if isinstance(command, _link.EyeCommand):
            self._eye_command(command, index)
            return
        # **A box's command is judged answering its press** (`_answering_for`, `_answered`;
        # telemetry schema 23): what it stages or refuses names the command id its page made.
        if isinstance(command, _link.HandBack):
            boxed = self._answering_for(command)
            self._hand_back(command, index)
            self._answered(boxed)
            return
        if isinstance(command, _link.SetRange):
            boxed = self._answering_for(command)
            self._range(command, index)
            self._answered(boxed)
            return
        if isinstance(command, _link.Shaping):
            self._shaping(command, index)
            return
        if isinstance(command, _link.SetForm):
            boxed = self._answering_for(command)
            self._form(command, index)
            self._answered(boxed)
            return
        if isinstance(command, _link.SetColor):
            boxed = self._answering_for(command)
            self._color(command, index)
            self._answered(boxed)
            return
        # **One of a setting's declared choices picked by its words** (the pop-out revision's Task
        # 5b), beside `SetColor`'s, off the welfare list: no ceiling has choices, and the choice
        # goes through `set`, unchanged.
        if isinstance(command, _link.SetChoice):
            boxed = self._answering_for(command)
            self._choice(command, index)
            self._answered(boxed)
            return
        # **Several changes applied together, and a waiting act withdrawn** (the console interface
        # plan's Task 4), beside `SetRange`'s as `Revert`'s is, off the welfare list: neither passes a
        # reward size (`_apply_many`, `_withdraw`), and each value goes through `set`, unchanged.
        if isinstance(command, _link.ApplyMany):
            boxed = self._answering_for(command)
            self._apply_many(command, index)
            self._answered(boxed)
            self._split(boxed, [change.name for change in command.changes])
            return
        if isinstance(command, _link.Withdraw):
            boxed = self._answering_for(command)
            self._withdraw(command, index)
            self._answered(boxed)
            return
        if isinstance(command, _link.Revert):
            self._revert(command, index)
            return
        if not isinstance(command, _link.SetParameter):
            # A command this session has no branch for -- a newer console's -- is
            # refused under its kind, as `drain` refuses an unknown kind on the
            # wire, and the session runs on.
            self._refuse(
                command.KIND,
                command.by,
                f"a {command.KIND!r} command is not one this session acts on, so it "
                f"is refused",
            )
            return
        # Ahead of the listed `try`, and its end after it: what `set` stages, or the listed line
        # refuses, answers the press (`_answering_for`; telemetry schema 23), the line unchanged.
        boxed = self._answering_for(command)
        try:
            self._impossible(command.name, command.value, by=command.by)
            self.set(command.name, command.value, by=command.by)
        # **Welfare-critical, this one line** (`docs/design/architecture.md`, like
        # `cli.main`'s `confirmed=` line): it makes a malformed setting a refusal
        # rather than the end of a session, which is PI item 4.
        except (Exceeded, TypeError) as refused:
            # **M8's backstop** (P4d-2b b2a): `TypeError` too. The wire refuses a
            # malformed value before it becomes a command (`link._setting`) and
            # `set` refuses what it knows is not a number, so this catches only a
            # `TypeError` from a check neither of them makes yet. **Nothing else**: a
            # value that raises another exception still ends the session as a fault
            # -- an int too large for a float, handed to `set` in this process rather
            # than over the wire, raises `OverflowError` in `bounds._finite`, and
            # this line does not catch it.
            why = (
                str(refused)
                if isinstance(refused, Exceeded)
                else f"{command.name!r} could not be checked ({type(refused).__name__}: "
                f"{refused}), so it is refused and the session runs on"
            )
            if command.name in self.spec.bounds.ceilings and self._record is not None:
                self._record.refusal(
                    name=command.name,
                    # As asked, when it can be written as asked; `repr` otherwise,
                    # so the row is written whatever the value was.
                    asked=(
                        command.value
                        if isinstance(command.value, (int, float, str))
                        else repr(command.value)
                    ),
                    by=command.by,
                    why=why,
                    trial_index=index,
                    session_seconds=self.now(),
                )
            self._refuse(command.name, command.by, why)
        self._answered(boxed)

    def _params(self) -> dict[str, Param]:
        """The declarations of the run's task -- the union of its trial structures' (engine spec
        §3.5; engine build C1), which `set` validates against: the run in progress or the last
        one, or the task a `SessionSpec` names before its run starts. **None before any run of a
        session whose spec names no task** (`wlx taskd`'s), so a setting then is refused as
        undeclared. **Built once for each task the session takes** (`_take`), never per call:
        `publish` asks for it at every trial's boundary, through `parameters`."""
        if self._task is None and self.spec.task:
            self._take(_load_task(Path(self.spec.task)))
        return self._declared

    def _take(self, task: Task) -> None:
        """Hold `task` as the session's, with its settings by name, built here once (`_params`).
        **A kiosk's lane holds no settle before `FIXATION_ACQUIRED`** (`task.FIXATION_SETTLE`; the
        merge review of 2026-12-12, M2): it strobes no fixation, so the setting would change nothing,
        and one that would change nothing is not offered (`task.fixation_settle_setting`)."""
        self._task = task
        self._declared = {param.name: param for param in task.params
                          if self.spec.lane is None or param.name != FIXATION_SETTLE}

    def ml_per_dose(self) -> float | None:
        """**The calibrated volume of one dose each trial's size table is built at** (the reward
        structure's Call 3): a kiosk lane's calibration's (`dose_volume`), whose tables are in
        whole doses; `None` on a chair rig, whose tables are in mL until the Rust engine."""
        return None if self.dose_volume is None else self.dose_volume()

    def reward_settings(self, values: dict | None = None, task: "Task | None" = None) -> dict:
        """**The reward settings in force** (`declarations.is_reward_setting`, the plan's Call 1),
        by name, from `values` or the session's: what a trial's size table and its rule's pick
        read, over the declaration's numbers; a person's over them, **those set for `task`**, or
        for the run's task where none is given (the PI's ruling R-D, 2026-12-21: a setting carries
        to later runs of the same task only)."""
        held = self.spec.values if values is None else values
        person = (self._rewarded if task is None
                  else self._rewarded_by.get(content_hash(task), {}))
        return {**{name: value for name, value in held.items() if is_reward_setting(name)},
                **person}

    @staticmethod
    def _sizes_of(last) -> dict:
        """**The sizes a run used, from its record** (the final review's M-6): each size `last`'s
        task declares, to its declaration, as the run's start kept them (`sizes.Table.sizes`, every
        declared size under its own name); none where there is no last run, its task file cannot
        be loaded, or its content is not the one its start row names."""
        start = getattr(last, "start", None) or {}
        # The file it ran, `task` being its declared name since the paradigms build (§5.9); a row
        # written before it has no `task_file`, and its `task` is the path.
        path = start.get("task_file") or start.get("task")
        if not path:
            return {}
        try:
            task = _load_task(Path(path))
        except (Exception, SystemExit):  # noqa: BLE001 -- a task file is code; none is said
            return {}
        if (start.get("versions") or {}).get("task") != content_hash(task):
            return {}
        declared = rewards_of(task)
        return {size.name: declared for size in declared.sizes}

    @property
    def sizes_used(self) -> "MappingProxyType":
        """**The sizes a hand reward may name** (the reward structure's §11, item 8, its call): the
        sizes in the tables of the session's runs so far while a run is going, and between runs, or
        awaiting the return, those of the last run; each to the reward declaration it is paid by
        (`_manual_reward`, through `sizes.now`). Empty before any run, when only the button's
        `MANUAL_REWARD_ENTRY` is given. Read-only."""
        return MappingProxyType(self._sizes_runs if self.phase == "running" else self._sizes_last)

    def hand_sizes(self) -> tuple:
        """**The list beside *give reward*** (`link.Telemetry.hand_sizes`; the reward structure's
        §11): each size the session uses (`sizes_used`) that the button does not already give --
        every one but `MANUAL_REWARD_ENTRY` as the animal's own -- as `(name, mL now, capped)`, at
        the amount a press of it pays now (`sizes.now`, at the settings in force), while a press is
        taken: during a run, paused or not (the PI's ruling R-A, 2026-12-21), or a `wlx taskd`
        session outside a run; `()` otherwise. Built at the boundary
        a frame is published at, never in a trial. A size whose amount cannot be built now (a setting
        or a limit its build refuses) is left out, since a press of it could not be paid. Not
        welfare-critical: what a press pays is
        `_manual_reward`'s. **A kiosk lane lists none**: its hand reward is the kiosk's, unchanged."""
        if self.spec.lane is not None or not (
                self.phase == "running" or (self.service and self.phase in OUTSIDE_A_RUN)):
            return ()
        listed = []
        settings = self.reward_settings()
        for name, rewards in self.sizes_used.items():
            if name == MANUAL_REWARD_ENTRY and rewards.kind != "task":
                continue
            try:
                entry = _sizes.now(name, rewards, settings, self.welfare.bounds,
                                   ml_per_dose=self.ml_per_dose(), why="hand")
            except (Exceeded, ValueError):
                continue
            listed.append((name, entry.ml, entry.capped))
        return tuple(listed)

    def _rewards(self) -> Rewards:
        """**The reward declaration a person's reward setting is judged against** (`set`): the
        run's task's (`task.rewards_of`), the last run's between runs, and the animal's
        `reward_correct` alone before any run (`task.ANIMAL_DEFAULT`)."""
        return ANIMAL_DEFAULT if self._task is None else rewards_of(self._task)

    def _reward_value(self, name: str) -> object:
        """**A reward setting's value in force** (`set`'s `was`, a change row's): a person's, else
        the declaration's default (`sizes.defaults`), else `None` for one it declares none of."""
        held = self.reward_settings()
        if name in held:
            return held[name]
        return _sizes.defaults(self._rewards(), **self._tokens_declared()).get(name)

    def _tokens_declared(self) -> dict:
        """**The task's tokens and its `Token`s' counts by name** (`sizes.token_actions`), for a
        token setting's check and default (`sizes.check_setting`, `sizes.defaults`; the plan's Task
        16): the run's task's, the last run's between runs; none before any run."""
        task = self._task
        if task is None or task.tokens is None:
            return {}
        return {"tokens": task.tokens, "actions": _sizes.token_actions(task.structures)}

    def _reward_warned(self, name: str, warned: str | None, by: Actor | None) -> None:
        """**The warning a reward setting is taken with** (`set`; `sizes.check_setting`'s: a
        multiple that caps its size, a delay past 10 s), said on the changes feed and carried on
        the change a box command staged (`_warned_now`, `Staged.warnings`). Never refuses
        (warnings over refusals, the PI, 2026-10-11). Between trials, never in a frame. Not
        welfare-critical: what to refuse is `set`'s and `check_setting`'s."""
        if warned is None:
            return
        if self._warned_now is not None and warned not in self._warned_now:
            self._warned_now.append(warned)
        # **And on the warnings list, accepted by who set it** (the plan's Task 13), as a live
        # value outside its range is (`_beyond_range`): a delay's under its load-time code, a cap's
        # as the trial's table says it (`warnlist.of_sizes`), so the boundary that builds the table
        # does not ask it again. A write that fails is said, and the value still taken.
        code = LONG_REWARD_DELAY if name.endswith(":delay_s") else REWARD_CAPPED
        try:
            if self._record is not None:
                self.accept([Entry(code, warned, SESSION_KINDS)], by=by, how="set",
                            run=self.run_index)
        except (OSError, ValueError, RuntimeError) as unwritten:
            self._feed("warning", by, self.wall_now(),
                       f"the warning could not be recorded ({unwritten}); it is asked again when "
                       f"its table is next built")
        self._feed("warning", by, self.wall_now(), warned)

    def _departs(self, name: str) -> bool:
        """**Whether `name` is a task's own amount** (`reward:<size>:ml`; the design's §9), whose
        change departs from the task's exact amounts: its row says so (`departs_from_task`) and it
        marks the session (`task_amounts_changed_from`)."""
        return is_reward_setting(name) and name.split(":")[-1] == "ml" and name.count(":") == 2

    def _reward_applied(self, name: str, now: object, trial_number: int) -> object:
        """**A reward setting applied at the boundary** (`_apply_staged`, off the list by item 13;
        checked as it was offered, `set`): held for the session (`_rewarded`), a count a whole
        number (the wire carries 5 as 5.0, `link._setting`), and a task's own amount marking the
        session from `trial_number` on, once (`task_amounts_changed_from`). `sizes.build` checks
        each again as the trial's table is built. Returns the value applied."""
        if ((name.split(":")[-1] in _REWARD_COUNTS or name.startswith(_sizes.TOKENS_PREFIX))
                and isinstance(now, float) and now.is_integer()):
            now = int(now)
        self._rewarded[name] = now
        if self._departs(name) and self.task_amounts_changed_from is None:
            self.task_amounts_changed_from = trial_number
        return now

    def _size_table(self, task: Task, at: _rules.Moment) -> None:
        """**The trial's size table, at its boundary** (the reward structure's §6 and §10): the
        rule's pick for the trial at `at` (`rewardrules.pick`), then every size the trial can pay
        (`sizes.build`), capped and, on a kiosk lane, in whole doses, the pick's entry under the
        task's default size; given to the rig, whose `Reward`s pay from it (`Rig.table`), and kept
        for a kiosk's charge (`table`). Between trials, never in a frame; a refusal of the build
        raises before the trial opens in the stream. **And, for a run with a token bank, an exchange
        entry for every balance from 1 to the most it can hold this trial** (the token design's §6,
        item T2; the plan's Task 16): its maximum balance in force (settled by the loop just before,
        on the trial's values) or the balance now, if more."""
        rewards = rewards_of(task)
        settings = self.reward_settings()
        self.pick = _rules.pick(rewards, settings, at)
        bank, balances = self.bank, range(0)
        if bank is not None and task.tokens is not None:
            balances = range(1, max(bank.max_balance, bank.balance) + 1)
        self.table = _sizes.build(rewards, settings, self.welfare.bounds, self.pick,
                                  ml_per_dose=self.ml_per_dose(),
                                  exchange=None if task.tokens is None else task.tokens.exchange,
                                  balances=balances)
        if isinstance(self.rig, Rig):
            self.rig.table = self.table
        self._sizes_warned(rewards)

    def _sizes_warned(self, rewards: Rewards) -> None:
        """**A warning of the trial's size table not yet accepted, accepted as it appears** (the
        reward structure's §7 and §9; its plan's Task 13): a cap a person's change brought about
        between trials -- a base raised past what its linked size's maximum allows -- on the
        warnings list (`warnings.jsonl`, `warnlist.of_sizes`) and the changes feed at the boundary
        its table is built at, by nobody, as `pour unfinished` is accepted by the pump: the change
        was a ceiling's, and what it brought about is the table's. One a run's start accepted, or
        the person who set a multiple accepted as they set it (`_reward_warned`), is not asked
        again. Never refused (warnings over refusals, the PI, 2026-10-11). Between trials, never in
        a frame; nothing is written where every one is accepted."""
        if self._record is None:
            return
        entries = [entry for entry in of_sizes(self.table, rewards, self.welfare.bounds)
                   if entry.key not in self._warnings]
        if not entries:
            return
        self.accept(entries, by=None, how="boundary", run=self.run_index)
        at = self.wall_now()
        for entry in entries:
            self._feed("warning", None, at, f"{entry.code}: {entry.detail}")

    def _exchange_after(self, task: Task, counted: str, scheduler: Scheduler, plan: Plan,
                        index: int, outcome: "Outcome | None" = None) -> None:
        """**The boundary's token exchange, after a trial and before its line** (the token design's
        §6, item T3; the reward structure plan's Task 16): the trial counted toward its condition
        (`counted`, by its counting table) counts toward the every-N exchange; then, where
        `exchange.due` says the boundary exchanges -- every N completed trials, or the open block
        ending here (`_block_ending`) -- `exchange.at_boundary` pays it from the trial's table, its
        row first. A thin call site, off the welfare list: what is paid and in what order is
        `exchange`'s. Between trials, never in a frame.

        **On a kiosk lane it never spends what cannot be poured** (the final review's I-7 and M-10):
        after a trial that ended `animal_changed` or `left` -- whose animal is not at the spout --
        or with the pump's queue short of room for the entry (`kiosk._Charged.exchange_waits`, the
        trial's own reward still in it), nothing is spent, the wait is recorded (an `exchange_owed`
        row and the feed), and the exchange is paid at the lane's next boundary that can pour it.
        **And an exchange the table pays nothing for is refused, nothing spent** (the final review's
        M-8; `exchange.exchange`): said on the feed and recorded (`exchange_refused`), the run
        going on."""
        tokens = task.tokens
        if tokens is None or tokens.exchange is None:
            return
        self._index = index
        if counted == COUNTED:
            self._tokens_completed += 1
        ends_block = any(isinstance(trigger, EndOfBlock) for trigger in tokens.triggers)
        trigger = _exchange.due(tokens.triggers, self.reward_settings(), self._tokens_completed,
                                counted == COUNTED,
                                ends_block and self._block_ending(scheduler, plan))
        owed = self._exchange_owed
        reason = owed if owed is not None else trigger
        if reason is None:
            return
        if self.spec.lane is not None:
            waits = self._lane_exchange_waits(outcome)
            if waits is not None:
                if owed is None:
                    self._exchange_owed = reason
                    many = "token" if self.bank.balance == 1 else "tokens"
                    self._control(
                        "exchange_owed", None,
                        f"the token exchange ({reason}) waits: {waits}; the {self.bank.balance} "
                        f"{many} stay {self.spec.subject}'s, nothing spent", index,
                        reason=reason, why=waits, balance=self.bank.balance)
                return
        self._exchange_owed = None
        try:
            _exchange.at_boundary(self, reason)
        except Exceeded as refused:
            self._control("exchange_refused", None, f"the token exchange ({reason}) is refused: "
                          f"{refused}", index, reason=reason, why=str(refused),
                          balance=self.bank.balance)

    def _lane_exchange_waits(self, outcome: "Outcome | None") -> "str | None":
        """**Why a kiosk lane's exchange cannot be poured at this boundary**, or `None` (the final
        review's I-7 and M-10): its trial ended `animal_changed` or `left`, so the animal whose
        tokens they are is not at the spout; or the pump's queue lacks room for the entry
        (`kiosk._Charged.exchange_waits`)."""
        if outcome in (Outcome.ANIMAL_CHANGED, Outcome.LEFT):
            return f"its trial ended {outcome.value}, so {self.spec.subject} is not at the spout"
        balance = self.bank.balance
        entry = None if balance <= 0 or self.table is None else self.table.exchange.get(balance)
        waits = getattr(self.rig, "exchange_waits", None)
        return None if entry is None or waits is None else waits(entry)

    def _block_ending(self, scheduler: Scheduler, plan: Plan) -> bool:
        """**Whether the open block ends at the boundary after the trial just played**, asked before
        its line for an end-of-block exchange (the plan's Task 16): its own rule, its plan's
        fall-back or its time (`Scheduler.ends_if_expired`, nothing set), or the plan's time limit,
        as the boundary will judge them. A person's stop or move, and a welfare limit, are read at
        the boundary from what arrives there, so they pay no end-of-block exchange: a person pays the
        tokens out by a click (`_pay_out`; the PI's ruling of 2026-12-20, REW-34)."""
        held = scheduler.block.time_limit_s
        timed = held is not None and self._elapsed - self._block_from >= held
        if scheduler.ends_if_expired(timed) is not None:
            return True
        limit = plan.time_limit_s
        return (limit is not None and self._elapsed - self._run_from >= limit
                and scheduler.drum_waiting is None)

    def _exchange_row(self, row: _tokens.Row, entry: _sizes.Entry) -> None:
        """**An exchange's record, durable before its reward is commanded** (the token design's
        §10, item T1; the controller's ruling F8; `exchange.exchange`'s `written`): a `controls.jsonl`
        row of kind `exchange` -- the triggering trial's number, the tokens spent and kept, the mL
        and doses its entry pays, the run's completed trials, and why -- synced to the disk
        (`record.SessionRecord.sync`), so a process stopped before the reward finds the tokens
        spent and the mL charged once (`resume.bank_carried`, `resume.read`), and said on the
        changes feed."""
        said = (f"{row.spent} {'token' if row.spent == 1 else 'tokens'} exchanged for "
                f"{entry.ml:.2f} mL of {entry.size} ({row.reason}); {row.kept} kept")
        code = self._token_code("TOKEN_EXCHANGED")
        self.card.emit(code)
        self._control(_resume.EXCHANGE_ROW, None, said, self._index, event_code=code,
                      trial_number=self._levels.trials, spent=row.spent, kept=row.kept,
                      ml=entry.ml, doses=entry.doses, size=entry.size,
                      completed=self._tokens_completed, reason=row.reason)
        if self._record is not None:
            self._record.sync(CONTROLS)

    def _token_code(self, name: str) -> int:
        """**The code this session's allocation gives a token event** (`codes.TOKEN_EVENTS`; the plan's
        Task 18), which a task declaring tokens is never loaded without (`check`'s
        `unallocated-token-code`). One missing here is a defect, refused loudly before anything of
        the change is strobed or written, never a token change the recording cannot time."""
        code = self._token_codes[name]
        if code is None:
            raise RuntimeError(f"the allocation gives no code for {name}, which a task declaring "
                               f"tokens is refused without at load; nothing of it was strobed")
        return code

    def _token_show(self, task: Task, values: dict, bank: "_tokens.Bank") -> TokenShow:
        """**The row of tokens a trial draws, and its two codes** (the token design's §8 and §10; the
        plan's Task 18): one stimulus for each count from 0 to the most the bank can hold this trial
        -- its maximum in force, or its balance, if more -- at the look in force (`tokens.look_in_force`,
        its console settings), built once for each look and count and kept while they stand; and the
        codes of `TOKEN_GAINED` and `TOKEN_LOST`. Between trials."""
        look = _tokens.look_in_force(task.tokens, values)
        most = max(bank.max_balance, bank.balance)
        kept = self._token_rows
        if kept is None or kept[0] != (look, most):
            kept = self._token_rows = ((look, most), _tokens.row(look, most))
        return TokenShow(kept[1], bank, self._token_code("TOKEN_GAINED"),
                         self._token_code("TOKEN_LOST"))

    def _strobe_changes(self, bank: "_tokens.Bank", since: int, shown: "TokenShow | None") -> None:
        """**The codes of the bank's changes since row `since`** (the plan's Task 18): `TOKEN_GAINED`
        for each `gain` row, `TOKEN_LOST` for each `loss`, in order, none for a change refused whole
        -- as a `Token`'s on its frame (`run._emit`). At the trial's end, on its last frame."""
        if shown is None:
            return
        for row in bank.rows[since:]:
            if row.kind == _tokens.GAIN:
                self.card.emit(shown.gained)
            elif row.kind == _tokens.LOSS:
                self.card.emit(shown.lost)

    def _tokens_warned(self, bank: _tokens.Bank) -> None:
        """**The debt warning** (the token design's §7, item T7): the run's balance has ended the set
        number of trials in a row at or below zero (`tokens:debt_warn_trials`, `Bank.end_trial`), so
        an animal may be working unpaid in fluid. On the warnings list (`warnings.jsonl`, `token
        debt`, accepted at the boundary by nobody, as `pour unfinished` is by the pump) and the
        changes feed, every spell; **never a refusal** -- the run goes on. A write that fails is said,
        and the run still goes on. Between trials, never in a frame."""
        said = bank.debt_warning(self.spec.subject)
        try:
            if self._record is not None:
                self.accept([Entry(TOKEN_DEBT, said, SESSION_KINDS)], by=None, how="boundary",
                            run=self.run_index)
        except (OSError, ValueError, RuntimeError) as unwritten:
            self._feed("warning", None, self.wall_now(),
                       f"the token debt warning could not be recorded ({unwritten})")
        self._feed("warning", None, self.wall_now(), said)

    def _rules_clock(self) -> float:
        """**The run clock a timed reward schedule reads** (`rewardrules.Moment.run_seconds`, each
        line's `run_s`): the seconds of trials this run has run, frames at the frame period and
        each interval between trials, on from where the run it went on from left it
        (`_rules_from_s`; the plan's Task 13)."""
        return self._elapsed - self._run_from + self._rules_from_s

    def _apply_staged(self, index: int) -> None:
        """Applied atomically in the inter-trial interval, and all of them at once.

        Atomic because a task whose two parameters must agree -- an eccentricity and
        the window that scores it -- would otherwise run one trial with one changed
        and the other not, and that trial is a datum from an experiment nobody
        designed.

        **A bounded row is applied here too, and that is the point** (PI,
        2026-09-19). It used to be recorded here and applied a pass earlier, inside
        `set()`, so the strobe and the `parameter_changes.jsonl` row for a reward
        volume were written *after* the first trial rewarded at it. Applying and
        recording in the same pass is what puts the row immediately before the first
        trial it describes, which is what an offline reconciliation of commanded
        fluid reads it as. The two branches below differ only in where the value
        lives -- a welfare ceiling or the task's own values -- never in when.

        **Bounded values go back through `bounds.set`, which re-validates.** The
        ceiling check is cheap and belongs to `bounds`; asking it again at the moment
        of assignment costs nothing and means no path reaches a ceiling without one.

        **"Atomically" is true because that re-validation cannot fail here, not
        because this loop is transactional.** Every staged value was validated at
        offer time, `Ceiling` is frozen, and nothing reassigns `spec.bounds` while a
        session runs -- so `bounds.set` below raises on no reachable path today. **If
        anything ever lets a `Ceiling.maximum` move mid-session**, this loop would
        leave the earlier rows applied and `_staged` uncleared, and the validation
        would have to move to a pass of its own above the assignments before that
        change ships. Named so the next reader can grep it rather than believe it.

        **Each applied row goes onto the changes feed** (P4d-2b spec §5.2: the feed
        lists every setting change, with who made it), as `set`, naming `index`,
        the first trial it applies to: its staged row leaves `Telemetry.staged`
        here, and the feed is where a console still sees it.

        **Each row is an act of its own in the change log** (XC-288 §3.4; engine build C3's
        spec §8): a change id of its own, assigned here where it applies and never in `set`,
        which stays as it was; one `PARAM_CHANGED` strobe with its `sequence`; then its row,
        kind `set` (`record.SessionRecord.change`), at the instant it applied, naming the next
        trial to start as the first it applies to, with the setting's meaning (`_meaning`; none
        for a ceiling's), the value written as given, and `was` written null, with the meaning's
        `went` and `step`, where no person held the setting and the block its trial plays gave
        it, by its draw or its conditions (`_given_by`; judged, for a `set` row, by the state
        before the pass, when its `was` was read; a revert row's, live); then its line on the
        feed, at that instant, saying what gave the setting where the row writes `was` null ("its
        draw", "its conditions"), else what `set` read.
        A bounded row still goes through `bounds.set`, in the same pass as its strobe and row.

        **A hand-back, a live range and a person's draw offered are applied here too** (`_pending`;
        engine build C3's spec §6; the engine C3 plan's call 19; the console settings build), each
        in its place among the values staged, in the order offered (`_offered`), each an act of its
        own with a change id, a strobe and a row, of kind `hand_back`, `range` or `form`
        (`_apply_pending`). **None passes through `set` or `bounds`**: a hand-back carries no new
        value, and a range and a draw are no value. A value applied ends a person's draw of its
        setting.

        **A revert is one act** (`_revert`; engine build C3's spec §8; the engine C3 plan's call
        19, the applier's third step): every change it offered -- values staged through `set`,
        hand-backs and ranges (`_offered_acts`) -- takes one change id, each still with its own
        strobe, `sequence`, row and line on the feed, of kind `revert`, naming the moment it goes
        back to (`moment`). A revert's row says what the setting held just before it applied.
        **After each act that moves a task setting or a range a moment is kept** (`_keep_moment`),
        which a revert can go back to; a reward size's act moves neither, and keeps none.

        **A reward setting is applied here too** (the reward structure's item 7; item 13 leaves
        this function off the list): held for the session (`_reward_applied`), its row a bounded
        row's shape -- no meaning, `was` the value in force when it was offered -- with
        `departs_from_task: true` for a task's own amount, which marks the session from this
        trial (`task_amounts_changed_from`). It keeps no moment, so no revert reaches it, and
        the trial's size table is built from it after this pass (`_size_table`), never in a trial.
        """
        if not self._staged and not self._pending:
            return
        # Looked up once, before anything is applied or written: an allocation without it
        # raises here, not after the first value is applied and its row written (XC-321
        # ask 1; the orphan row a `wlx run` session used to leave).
        code = self.allocation.code_for("PARAM_CHANGED")
        # The next trial to start (`Levels.start_trial`), numbered as its line will be.
        trial_number = self._levels.trials + 1
        offered = self._offered_acts()
        # What gave each value's setting before this pass, in the block its trial plays: a `set`
        # row's `was` was read then (`set`), so two values of one setting in one drain both write
        # none; a revert row reads its `was` at its own place, so it is judged live (`_apply_staged`).
        playing = self._playing()
        # A reward size is no task setting a draw or a condition gives (Call 2): it keeps its `was`.
        # Nor is a reward setting (REW-11 extended).
        before = {offer[0]: None if offer[4] or is_reward_setting(offer[0])
                  else self._given_by(offer[0], playing)
                  for offer, _ in offered if not isinstance(offer, Pending)}
        # **The row that applies the pool's value at this boundary** (XC-491): the last of this
        # pass to move it -- a value set or reverted, or a hand-back, a revert's among them; a
        # range moves no value -- which names the widening that value confirms (`_confirms`).
        pool = self._task.pool if self._task is not None else None

        def moves_pool(offer) -> bool:
            if isinstance(offer, Pending):
                return offer.kind == "hand_back" and offer.name == pool.setting
            return not offer[4] and offer[0] == pool.setting

        repooling = None if pool is None else max(
            (place for place, (offer, _) in enumerate(offered) if moves_pool(offer)), default=None)
        # Each value's place in `_staged`, for what it answers (`_answers`; telemetry schema 23).
        staged_at = 0
        for place, (offer, act) in enumerate(offered):
            closes = act is None or place + 1 == len(offered) or offered[place + 1][1] != act
            moment = None if act is None else self._act_moments[act]
            if isinstance(offer, Pending) and offer.kind == "shaping":
                # **The training switch strobes nothing and takes no `sequence`** (XC-513's group
                # 4: "not strobed"), so it is applied before the strobed kinds' count moves.
                if act is None:
                    # On its own, judged again at the boundary it applies at (`_possible`,
                    # `_laid_out`), the values in force then: refused, it is dropped, said.
                    why = self._possible(shaping=offer.now)
                    try:
                        if why is not None:
                            raise Exceeded(why)
                        self._laid_out(shaping=offer.now, by=offer.by)
                    except Exceeded as refused:
                        self._refuse("shaping", offer.by, (
                            f"{self._pending_said(offer)} is not applied, and training stays "
                            f"{_SWITCH_SAID[self._shaped]}: {refused}"))
                        continue
                if act is None or place == 0 or offered[place - 1][1] != act:
                    self._change += 1
                self._apply_shaping(offer, trial_number, index, moment)
                if closes:
                    self._keep_moment(self._pending_said(offer) if moment is None
                                      else f"reverted to {_back_to(moment)}")
                continue
            self._sequence += 1
            # One change id for each act: a change offered on its own, or all of one revert's,
            # which stand together (`_offered_acts`); a moment kept as each act closes.
            if act is None or place == 0 or offered[place - 1][1] != act:
                self._change += 1
            if isinstance(offer, Pending):
                applied = self._apply_pending(offer, code, trial_number, index,
                                              repools=place == repooling)
                # In force from this trial, by whom, with the warnings it carried (schema 23).
                self._applied[offer.name] = (index, offer.by, offer.warnings)
                self._took_effect(offer.cid, index)
                if closes:
                    self._keep_moment(self._pending_said(applied) if moment is None
                                      else f"reverted to {_back_to(moment)}")
                continue
            name, was, now, by, bounded = offer
            # **A reward setting** (the reward structure's item 7): no task setting, so no meaning,
            # no moment and no condition it overrides, as a ceiling's row.
            rewarding = is_reward_setting(name)
            # In force from this trial, by whom, with the warnings it carried (schema 23).
            answered = self._answers.get(staged_at, (None, ()))
            self._applied[name] = (index, by, answered[1])
            self._took_effect(answered[0], index)
            staged_at += 1
            kind = "set" if moment is None else "revert"
            if moment is not None:
                # A revert's row says what the setting held just before it, which all offered
                # ahead of it has made by now: `set`'s `was` is the value before this
                # inter-trial interval (its docstring), not before this row.
                was = self.spec.values.get(name)
            # No single value is "before" on a setting the block this row's trial plays draws or
            # its conditions give: its row says none, and no way it went (`_given_by`); the feed
            # says what gave it.
            given = (before[name] if moment is None
                     else None if bounded else self._given_by(name, playing))
            written = None if given else was
            if bounded:
                self.spec.bounds.set(name, now, by=by)
            elif rewarding:
                now = self._reward_applied(name, now, trial_number)
            else:
                now = self._whole(name, now)
                self.spec.values[name] = now
                # A live edit, which wins over a value a condition sets for the rest of the run
                # (engine spec §14.7), and ends a person's draw of it (the console settings
                # build: the card's fixed side).
                self._edited |= {name}
                self._forms.pop(name, None)
                self._form_ids.pop(name, None)
            # Strobed before its row is written, as every other writer does: a card that
            # faults here leaves no row naming a code that never went out (XC-321 ask 1).
            self.card.emit(code)
            at = self.wall_now()
            if self._record is not None:
                self._record.change(
                    change=self._change, kind=kind, name=name, was=written, now=now, by=by,
                    at=at, trial_number=trial_number, run=self.run_index,
                    meaning=None if bounded or rewarding else self._meaning(name, written, now),
                    event_code=code, sequence=self._sequence,
                    **({} if moment is None else {"moment": moment}),
                    # A task's own amount changed departs from its exact amounts (the design's §9).
                    **({"departs_from_task": True} if self._departs(name) else {}),
                    # The widening this row's value of the pool confirms (XC-491; `_confirms`).
                    **(self._confirms() if place == repooling else {}),
                )
            # A pair as a position only for a setting whose choices declare one (XC-401's fix
            # round, M2): a ceiling's name is no setting the task declares.
            # Where the record writes no `was`, the feed says what gave the setting, not a value no
            # trial held (the controller's ruling on Task 19's review, Minor 4). A pair as a
            # position only for a setting whose choices declare one (`_said`).
            held = f"its {given}" if given else self._said(name, was, bounded)
            said = f"{name} {held} → {self._said(name, now, bounded)}"
            back = "" if moment is None else f", reverting to {_back_to(moment)}"
            self._feed(
                kind,
                by,
                at,
                f"{said}{back}, from trial {index}"
                + ("" if bounded or rewarding else _overrides_said(self._overrides(name))),
            )
            # A reward size's act moves no task setting and no range: it keeps no moment, and no
            # revert reaches it. Nor does a reward setting's (REW-11 extended).
            if closes and not bounded and not rewarding:
                self._keep_moment(said if moment is None else f"reverted to {_back_to(moment)}")
        self._staged.clear()
        self._pending.clear()
        self._acts.clear()
        self._answers.clear()
        self._act_moments.clear()
        # The values in force moved: the layout at them is made again when a change next asks.
        self._laid = None
        self._warn_reach()

    def _warn_reach(self) -> None:
        """**A margin that can reach a bar's count at the values set now** (`check.margin_reaches`;
        the re-review 2, M-7), for the run's plan, said on the changes feed as the change applies,
        between trials, once each time it starts to reach. **A window whose exit starts the answer
        reaching the objects** (`check.answer_reaches`; the re-review, I-2) was said here too, at
        the run's values as each change applied; since the console settings plan's Task 4 it is
        one of the layout's warnings, judged and accepted as the change is offered, each block,
        condition and draw's ends with it (`_laid_out`), so it is said there, once."""
        task = self._task
        if task is None:
            return
        params = {}
        for name, param in self._params().items():
            value = self.spec.values.get(name)
            if (param.choices or isinstance(value, bool)
                    or not isinstance(value, (int, float)) or not math.isfinite(value)):
                params[name] = param
            else:
                params[name] = Param(name, param.unit, low=value, high=value)
        now = set()
        plan = getattr(self, "_played", None)
        if plan is not None and self._run is not None and self._run.plan is not None:
            now |= {f"margin-reaches-bar: at the values set now, {said}"
                    for said in margin_reaches(plan, params)}
        for said in sorted(now - self._reaching):
            self._feed("warning", None, self.wall_now(), said)
        self._reaching = frozenset(now)

    def _apply_pending(self, act: Pending, code: int, trial_number: int, index: int, *,
                       repools: bool = False) -> Pending:
        """**One hand-back or live range applied** (`_apply_staged`, whose change id, `sequence`,
        code and first trial it is given; engine build C3's spec §6 and §8). A hand-back ends the
        person's hold (`_edited`), so the open block's conditions or its draw give the setting
        again and its trials are no longer marked, and puts it back to the run's own value
        (`_run_values`; absent where the run has none). A range puts its draw in force for the
        rest of the run wherever that draw applies, with this change id, which the trials drawn
        from it name (`_ranges`, `_draw`); with no draw, the one declared is in force again. Then,
        as a value's row is: one `PARAM_CHANGED` strobe, its row (`record.SessionRecord.change`)
        with the kind's own fields -- a hand-back's `to`, a range's `from` and `block` -- and its
        line on the changes feed. **A range's meaning says which way it went, judged as a whole**
        against the range the task writes (`_range_went`; the PI, 2026-10-31, on the engine C3
        plan's Appendix B, item 18), its `step` null: a range is no single value. **A hand-back's
        `to` and `now` are read as it applies** (`_to`), in the block its next trial plays, not as
        offered. **A revert's** (`Pending.act`) is written as a `revert` row naming the moment it
        goes back to, and one it hands back reads `now` null with no `to`, as the change log's
        `revert` row is told to wl-preproc. **`repools`, the last row of `_apply_staged`'s pass to
        move the pool's value, names the widening that value confirms** (`_confirms`; XC-491),
        asked once the hand-back has put the value back. **Returns the change as it applied** (a
        hand-back with the `to` and `now` it was read with), which is what the moment
        `_apply_staged` keeps says."""
        name = act.name
        moment = None if act.act is None else self._act_moments[act.act]
        if act.kind == "hand_back":
            # What takes it back, and the run's value, read now, in the block the next trial
            # plays: one offered as a block ends applies in the next (the C3 plan's engineering
            # review, M-1; a record claims no value no trial held).
            to = self._to(name)
            act = dataclasses.replace(act, to=to,
                                      now=self._run_values.get(name) if to == "run" else None)
            # **A staircase on it resumes at the level nearest the value held** (the pop-out
            # search plan's Review Focus 1), read before the run's own value replaces it -- **the
            # staircase of the stage the next trial plays in** (`_climbing`; the re-review 2,
            # I-3): applied as that trial is drawn, so a hand-back between a move and the new
            # stage's first trial resumes the same level whether or not the run paused, and its
            # replay after a crash does too, whatever the clock. A person's draw held no value,
            # and the staircase resumes where it waited (the console settings build).
            if name in self._edited:
                self._handed[name] = self.spec.values.get(name)
            self._edited -= {name}
            self._forms.pop(name, None)
            self._form_ids.pop(name, None)
            if name in self._run_values:
                self.spec.values[name] = self._run_values[name]
            else:
                self.spec.values.pop(name, None)
            detail = {"to": act.to}
        elif act.kind == "form":
            # **A person's draw put in force** (the console settings build): the person's value
            # released, the run's own back under it, and each trial from the next drawn from it,
            # naming this change (`_draw`); a list's passes start afresh.
            self._edited -= {name}
            self._forms[name] = act.form
            self._form_ids[name] = self._change
            self._listed.pop(("person", name), None)
            if name in self._run_values:
                self.spec.values[name] = self._run_values[name]
            else:
                self.spec.values.pop(name, None)
            detail = {"shape": variation.shaped(act.form)["shape"]}
        else:
            if act.draw is None:
                self._ranges.pop(act.key, None)
            else:
                self._ranges[act.key] = (act.draw, self._change)
            detail = {"from": act.key[0], "block": act.key[1] if act.key[0] == "block" else None}
        kind, now = act.kind, act.now
        if moment is not None:
            # One of a revert's rows (the C3 spec §8): naming the moment it goes back to, a
            # range's `from` and `block` kept, a form's `shape`, a setting handed back with `now`
            # null, no `to`.
            kind = "revert"
            detail = {"moment": moment, **({} if act.kind == "hand_back" else detail)}
            now = None if act.kind == "hand_back" else now
        if repools:
            # The widening the value this hand-back put back confirms (XC-491; `_confirms`).
            detail = {**detail, **self._confirms()}
        # A draw is no single value, so a change to or from one says no way it went and no step
        # (the console settings build: a form's row, a hand-back of one, a revert's of either).
        drew = act.kind == "form" or isinstance(act.was, dict) or isinstance(now, dict)
        meaning = (self._meaning(name, None, None) if drew and act.kind != "range"
                   else self._meaning(name, act.was, now))
        if act.kind == "range" and meaning is not None:
            # Which way the new range went, judged as a whole against the range the task writes
            # (the PI, 2026-10-31, on the engine C3 plan's Appendix B, item 18).
            meaning = {**meaning, "went": self._range_went(act)}
        # Strobed before its row is written, as every other writer does: a card that faults here
        # leaves no row naming a code that never went out (XC-321 ask 1).
        self.card.emit(code)
        at = self.wall_now()
        if self._record is not None:
            self._record.change(
                change=self._change, kind=kind, name=name, was=act.was, now=now,
                by=act.by, at=at, trial_number=trial_number, run=self.run_index, meaning=meaning,
                event_code=code, sequence=self._sequence, **detail,
            )
        back = "" if moment is None else f", reverting to {_back_to(moment)}"
        self._feed(kind, act.by, at, f"{self._pending_said(act)}{back}, from trial {index}")
        return act

    def _pending_said(self, act: Pending) -> str:
        """A hand-back or a live range as the changes feed says it, applied (`_apply_pending`) or
        dropped (`_after_service_run`): the setting and the person's value, handed back to what
        takes it back in the open block; or which draw takes which numbers, in the rig's words
        (`variation.words`), or "as declared" where it goes back to the declared one."""
        if act.kind == "shaping":
            return (f"training {_SWITCH_SAID.get(act.was, act.was)} → "
                    f"{_SWITCH_SAID.get(act.now, act.now)}")
        declared = self._declared.get(act.name)
        unit = "" if declared is None else declared.unit
        if act.kind == "hand_back":
            if act.to != "run":
                to = f"its {act.to}"
            elif act.now is None:
                to = "the run, which gives it no value"
            else:
                to = f"the run's {self._said(act.name, act.now)}"
            was = (self._said(act.name, act.was) if act.form is None
                   else f"drawn {variation.words(act.form, unit)}")
            return f"{act.name} {was} handed back to {to}"
        if act.kind == "form":
            # A person's draw (the console settings build): what gave the setting, then the draw.
            was = ("its draw or its conditions" if act.was is None
                   else "a person's draw" if isinstance(act.was, dict)
                   else self._said(act.name, act.was))
            how = "scaled" if isinstance(act.form, Scaled) else "drawn"
            return f"{act.name} {was} → {how}: {variation.words(act.form, unit)}"
        drawn = "as declared" if act.draw is None else variation.words(act.draw, unit)
        return f"{_draw_said(act.key)} → {drawn}"

    def _keep_moment(self, said: str) -> None:
        """**A moment a revert can go back to, kept as an act applies** (`Moment`; engine build C3's
        spec §8; `_apply_staged`): the act's change id, now, `said`, and what the live layer holds
        once it applied -- each setting a person holds, with its value (`_edited`), each draw
        changed live (`_ranges`, its change id left out), and each setting a person's draw gives,
        with the draw (`_forms`) -- each in sorted order, so a revert's
        rows come out in one order in every process. Between trials, never in a frame."""
        self._moments.append(Moment(
            self._change, self.wall_now(), said,
            {name: self.spec.values.get(name) for name in sorted(self._edited)},
            {key: self._ranges[key][0] for key in sorted(self._ranges)},
            {name: self._forms[name] for name in sorted(self._forms)},
            self._shaped,
        ))

    def _meaning(self, name: str, was: object, now: object) -> dict | None:
        """**What a change of `name` from `was` to `now` means**, as its change row writes it
        (XC-288 §3.4 and §4.1; TRN-03): the setting's resolved meaning (`declarations.resolved`),
        its `kind`, `role`, `raising` and `relative_to` as written (`"background"` for the trial's
        background), with `went`, the way this change went by that meaning, `"easier"` or
        `"harder"` (for an expected setting the expected way, never a fact), and `step`, `now`
        minus `was` in the setting's unit. **`None` for a name that is no setting of the run's
        task**, whose row writes no meaning.

        **`went`** is `variation.easier` read both ways round: easier one way is `"easier"`, the
        other way `"harder"`. **A choice, or a value that is not a number, has no order** (TRN-11:
        a task's own meaning for one "reads on changing it"), so a change goes the way its
        `raising` says, as `easier` reads a choice, where it can read one at all. Null where it
        cannot be read (relative to the background, or to a setting holding no number), for a
        setting that is not a difficulty setting, for a value set to itself, and for two numbers
        as far from what the meaning reads relative to. A meaning relative to another setting
        reads that setting's value in the run's values as this row applies. **`step`** is null
        where either value is not a number."""
        found = None if self._task is None else resolved(self._task).get(name)
        if found is None:
            return None
        meaning = found[0]
        relative = meaning.relative_to
        reference = self.spec.values.get(relative) if isinstance(relative, str) else None
        choices = bool(self._declared[name].choices)
        numbers = all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in (was, now))
        went = None
        if meaning.kind != NOT_DIFFICULTY and was != now:
            if choices or not numbers:
                if easier(meaning, now, was, reference, choices=choices) is not None:
                    went = meaning.raising
            elif easier(meaning, now, was, reference):
                went = EASIER
            elif easier(meaning, was, now, reference):
                went = HARDER
        return {
            "kind": meaning.kind,
            "role": meaning.role,
            "raising": meaning.raising,
            "relative_to": "background" if isinstance(relative, Background) else relative,
            "went": went,
            "step": now - was if numbers else None,
        }

    def _logged(self, kind: str, name: str, was: object, now: object, by: Actor | None,
                at: float, **detail: object) -> None:
        """**A clear or a switch in the change log too** (XC-363; engine build C3's spec §8): its
        control row is in `controls.jsonl` as engine build C2a writes it (`_control`), and this
        row beside it, of `kind`, with a change id of its own, `name` what it moved, the control
        row's instant, the next trial to start as the first it applies to, and no meaning, since
        it names no task setting. **No `sequence`**: it strobes nothing. Both rows until
        wl-preproc reads and times the change log's (XC-442; the C3 ask in
        `docs/pending-wl-preproc-amendments.md`)."""
        self._change += 1
        if self._record is not None:
            self._record.change(
                change=self._change, kind=kind, name=name, was=was, now=now, by=by, at=at,
                trial_number=self._levels.trials + 1, run=self.run_index, meaning=None,
                event_code=None, **detail,
            )

    # --- running ----------------------------------------------------------

    _task: Task | None = field(init=False, default=None, repr=False)
    #: The settings edited live in the run in progress (`_apply_staged`), which win over a value a
    #: condition sets for the rest of the run (engine spec §14.7; engine build C2b).
    _edited: frozenset = field(init=False, default=frozenset(), repr=False)
    #: The (stimulus name, reason) pairs the run in progress has said on the changes feed a trial's
    #: line could not resolve (`_unresolved`; XC-399): each once a run.
    _unresolved_said: frozenset = field(init=False, default=frozenset(), repr=False)
    #: The (run, block, setting) a changes feed's warning has said a live change keeps trials out
    #: of moving up in (`_kept_out`; the C3 plan's engineering review, I-2): each once a block.
    _eased_said: frozenset = field(init=False, default=frozenset(), repr=False)
    #: `_task`'s settings by name, built once as it is taken (`_take`).
    _declared: dict[str, Param] = field(init=False, default_factory=dict, repr=False)
    #: **The run's own values** (engine build C3): the task's starting values under the run's
    #: given ones, as the run in progress started, before any live edit: what a hand-back puts a
    #: setting back to, and what an eased trial is judged against where no condition gives it
    #: (`Session._hand_back`, `_eased`: the engine C3 plan's Tasks 13 and 15).
    _run_values: dict = field(init=False, default_factory=dict, repr=False)
    #: **The names the run in progress was given a value for** (its start row's `run` layer), the
    #: rest of `_run_values` the task's starts: a card says which its value comes from
    #: (`_source`; telemetry schema 19).
    _given: frozenset = field(init=False, default=frozenset(), repr=False)
    #: **The settings a person's change kept the latest trial out of moving up by**, where
    #: its block's rule moves the animal on (`eased`; the C3 plan's engineering review, I-2).
    _eased_now: tuple = field(init=False, default=(), repr=False)
    #: **The draws a person changed live in the run in progress** (engine build C3's spec §6, Q7b):
    #: each draw's key (`variation.in_force`'s) to the distribution in force and the change id that
    #: put it there. Empty as each run starts; filled only by a live range as it applies
    #: (`Session._range` offers it, `_apply_pending` applies it).
    _ranges: dict[tuple, tuple[Distribution, int]] = field(
        init=False, default_factory=dict, repr=False)
    #: **The settings a person's draw gives in the run in progress** (the console settings
    #: design's §3; the PI, 2026-11-16, "fixed or drawn"): each setting's name to the draw a
    #: person put in force from its card (`Session._form` offers it, `_apply_pending` applies it),
    #: and the id of the `form` row that put it there, which each trial drawn from it names
    #: (`_draw`). A value a person gives, a hand-back or a revert ends one. Empty as each run
    #: starts. **A size's scaling** (`task.Scaled`; the design's §5) is one too (`Session._scale`):
    #: each trial's values carry it for its setting, never drawn.
    _forms: dict = field(init=False, default_factory=dict, repr=False)
    _form_ids: dict[str, int] = field(init=False, default_factory=dict, repr=False)
    #: **What each trial of the run in progress drew, kept for a repeat of it** (engine build C3's
    #: call 13; the PI, 2026-10-30, Q3 and "Follow same/fresh"): by the trial's number in the run
    #: (`Draw.number`), each setting it drew as `(value, source, original)` -- the value in the
    #: task's own terms, where it came from as its line's `drawn` writes it, and the number of the
    #: trial whose key drew it. Kept only while a repeat, a drum's try or a trial again at once
    #: names that trial (`Scheduler.waiting`), pruned between trials (`run`); empty as each run
    #: starts. A `SAME` setting's repeat takes its value and source from here, never drawing it
    #: again, so a range changed live meanwhile does not move it (`_draw`).
    _kept: dict[int, dict[str, tuple[object, object, int]]] = field(
        init=False, default_factory=dict, repr=False)
    #: **How many fresh draws each prepared list has given in the run in progress** (engine build
    #: C3's call 7), by its draw's key: the place in its shuffled passes its next fresh draw takes
    #: (`variation.draw`'s `ordinal`). A `SAME` repeat does not advance it. Empty as each run
    #: starts.
    _listed: dict[tuple, int] = field(init=False, default_factory=dict, repr=False)
    #: **What varied in each block of the run in progress** (engine build C3's spec §10; XC-344),
    #: by the block's occurrence in the run -- `len(Scheduler.ended)` while it is open, so its
    #: place among the end row's `block_ends` -- each setting that varied in it to the ways it
    #: varied (`_vary`). Filled between trials, as each trial is drawn, so a block that ran no
    #: trial has no entry; empty as each run starts.
    _varied: dict[int, dict[str, list[dict]]] = field(
        init=False, default_factory=dict, repr=False)
    #: **Each condition's trial lines in each block of the run in progress** (the C3 plan's
    #: science review, M-4), keyed as `_varied` is: its lines, those a person's value overrode
    #: and those kept out of moving up, for the block's end row (`counts`). Empty as each run
    #: starts.
    _tallies: dict[int, dict[str, dict[str, int]]] = field(
        init=False, default_factory=dict, repr=False)
    #: **The open block's staircase as it runs** (`_Climb`; `task.Staircase`; the pop-out search
    #: build, 2026-11-07), `None` in a block with none, and **the block it belongs to**, keyed as
    #: `_varied` is: opened as each block's first trial is drawn (`_climbing`), afresh, or in a
    #: training progression at the level a stage returned to was left at (`_resumed`); dropped as
    #: the run leaves the stage (`_leave`). `None` as each run starts.
    _climb: _Climb | None = field(init=False, default=None, repr=False)
    #: **The training switch** (`task.SHAPING`; `_shaping`; the console settings design's §8):
    #: `"on"`, `"frozen"` or `"full"` in the run in progress, `"on"` as each run starts; and **the
    #: stage a return from the full task reopened**, by name, whose staircase resumes at the level
    #: it was left at as its first trial opens it, whatever the plan's order (`_resumed`), `None`
    #: once it has.
    _shaped: str = field(init=False, default="on", repr=False)
    _rejoin: str | None = field(init=False, default=None, repr=False)
    #: **The trial time the stage the full task left had spent toward its time limit**
    #: (`_apply_shaping`; the PI, 2026-11-18, "Pick up where it was"), which it has spent again as
    #: it reopens, so it has the time it had left; 0 until a full task starts.
    _stage_spent: float = field(init=False, default=0.0, repr=False)
    #: **The run's color-set lights and each set's luminances it has realized and written**, as
    #: `(set name, cd/m²)` (`_realize`; the pop-out search build's fix round): the start row's,
    #: then each a line writes first.
    _lights: list = field(init=False, default_factory=list, repr=False)
    _realized_at: frozenset = field(init=False, default=frozenset(), repr=False)
    #: The answer-window warnings standing at the run's values (`_warn_reach`), said once each.
    _reaching: frozenset = field(init=False, default=frozenset(), repr=False)
    #: **The layout's findings at the values in force** (`_laid_out`; the console settings design's
    #: §4), what a change's are compared with: kept for each boundary that applies a change, made
    #: when a change first asks after it (`None` until then, and as each run starts).
    _laid: list | None = field(init=False, default=None, repr=False)
    _climb_block: int | None = field(init=False, default=None, repr=False)
    #: **The stage the staircase in `_climb` belongs to, and each stage's staircase value as the
    #: run left it** (the PI, 2026-11-08, "Pick up where it left"; `_climbing`, `_resumed`), by
    #: stage name, for the run in progress; a resumed run's first takes them from the record
    #: (`went_on`'s `left`).
    _climb_stage: str | None = field(init=False, default=None, repr=False)
    _left: dict = field(init=False, default_factory=dict, repr=False)
    #: Each setting handed back since the last trial was drawn, with the value it was held at,
    #: for the next trial's stage's staircase (`_apply_pending`, `_climbing`).
    _handed: dict = field(init=False, default_factory=dict, repr=False)
    #: **The rig's suggestion standing** under a confirmed progression (`_Suggested`;
    #: `task.ByCriterion.confirm`; the pop-out search build, 2026-11-07), `None` where none
    #: stands, and **every suggestion it made in the run in progress**, by its row's id, each
    #: with what became of it, so a late answer is refused saying which (`_unanswerable`). Kept
    #: in step with the bar between trials (`_suggest`); empty as each run starts.
    _suggested: _Suggested | None = field(init=False, default=None, repr=False)
    _suggestions: dict[int, _Suggested] = field(init=False, default_factory=dict, repr=False)
    #: **The rig's suggestion to widen the pool standing** (`_Suggested`, `move` `"widen"`;
    #: `task.Pool`; the pop-out search build's Task 5), beside the stage's, `None` where none
    #: stands (`_suggest_widening`); **the pool's value at the run's last boundary**, which a
    #: change to it is seen against (`_repooled`), `None` before the run's first; and **each
    #: trial's pairing**, by its number, kept while a repeat of it waits, as `_kept` is
    #: (`_pairing`). Each empty as each run starts.
    _widening: _Suggested | None = field(init=False, default=None, repr=False)
    _pool_was: object = field(init=False, default=None, repr=False)
    _paired: dict[int, tuple] = field(init=False, default_factory=dict, repr=False)
    #: **Each trial's special kind**, by its number, `None` for a normal trial (`_special`; the
    #: pop-out revision's Task 3), kept while a repeat of it waits and pruned with `_paired`; empty
    #: as each run starts.
    _specials: dict[int, "Special | None"] = field(init=False, default_factory=dict, repr=False)
    #: **Each trial's places**, by its number: each target setting's index its arrays were drawn
    #: at (`_place`; the drawings' try-out revision), kept while a repeat of it waits and pruned
    #: with `_paired`; empty as each run starts.
    _placed: dict[int, dict[str, int]] = field(init=False, default_factory=dict, repr=False)
    #: **A resumed session's last run, as its record left it** (`resume.LastRun`; the pop-out
    #: search build's Task 6), which its first run may go on from (`_going_on`), `None` once that
    #: run has started and for a session never resumed.
    _last_run: object = field(init=False, default=None, repr=False)
    #: **Where a kiosk lane's first run goes on from** (the kiosk plan's Task 8; the kiosk design
    #: §5.1, "Carrying over"): its animal's last kiosk session's run under the same assignment
    #: (`assignment.carried`), set by `kiosk.Kiosk.open_lane` before the lane's run starts, which
    #: plays that assignment's plan, naming no block to start at; `None` once that run has started,
    #: and for every session that is no lane.
    carried_on: _WentOn | None = field(init=False, default=None, repr=False)

    def close_run(self, trials: Generator, why: str, kind: str, *, ends: bool = False) -> None:
        """**A run parked at a boundary, ended from outside its loop, saying why** (the kiosk plan's
        Task 12 re-review 2, I4): `why` and `kind` (`stop_kind`) set, then its generator, `trials`,
        ended, so its `finally` writes the end row with them -- never left to the collector,
        which would close it with no reason (and is refused an end row). A kiosk's lanes, at a
        Ctrl-C (`INTERRUPTED`, as a rig's run stopped with its process says) and at the kiosk
        session's end (`kiosk.Kiosk.stopped`, `Kiosk.end`). A run not parked -- ended, or never
        started -- is left as it is.

        **`ends`: its open block and the run closed on the card first** (the kiosk wire answers'
        Q1a, 2026-12-13), as a person's stop closes them: the loop is resumed with `Turn.END`, does
        nothing of the pass, and sends `BLOCK_END` if a block is open, `RUN_END` and the allocation's
        own `RUN_END`, then returns; its end row says `strobed`. A card that raises meanwhile ends the
        run as a fault, its exception going on. Without `ends` the generator is closed and nothing is
        strobed."""
        if inspect.getgeneratorstate(trials) != inspect.GEN_SUSPENDED:
            return
        self.stopped_because, self.stop_kind = why, kind
        if not ends:
            trials.close()
            return
        try:
            trials.send(Turn.END)
        except StopIteration:
            return
        trials.close()
        raise RuntimeError(f"run {self.run_index} was told to end and did not end")

    def _end_word(self, word: int) -> None:
        """**An end word on the card** (`BLOCK_END` or `RUN_END_MARKER`), at a boundary; then, on a
        kiosk lane, the kiosk told which run or block of the lane's own it ended (`wire_ended`)."""
        self.card.emit(word)
        if self.wire_ended is not None:
            levels = self._levels
            if word == BLOCK_END:
                self.wire_ended("block", levels.blocks, word)
            else:
                self.wire_ended("run", levels.runs, word)

    def _going_on(self, task: Task, plan: str | None, start_block: str | None) -> _WentOn | None:
        """**Where this run goes on from the run a resumed session's process stopped in**, or
        `None` (the pop-out search build's Task 6; the plan's Review Focus 4: "the stage, the
        staircase's level, the pool and any pending suggestion come back as they were"): the
        resumed session's first run, of the same task, by its content, and the same plan, naming
        no block to start at -- a start that names one is the trainer's own pick -- when that run
        **stopped with its process**: its record holds no end for it (killed), or Ctrl-C at `wlx
        taskd`'s terminal ended it (`INTERRUPTED`). Never one a person or its plan ended, which
        had ended, as in a session never stranded, nor a run of a task file since changed. **A
        record it cannot read back is no refusal**: the run starts at its plan's first block, as
        any run does, and its pre-flight says nothing goes on. **A kiosk lane's goes on from where
        its animal's last kiosk session left it** (`carried_on`), for a planned run naming no block."""
        if self.carried_on is not None:
            return self.carried_on if plan is not None and start_block is None else None
        last = self._last_run
        if last is None or plan is None or start_block is not None:
            return None
        if last.end is not None and last.end.get("stopped_because") != INTERRUPTED:
            return None
        if last.start.get("plan") != plan:
            return None
        if (last.start.get("versions") or {}).get("task") != content_hash(task):
            return None
        try:
            went = went_on(task, last)
        except (KeyError, TypeError, ValueError, IndexError, AttributeError):
            return None
        return went if went is not None and went.position is not None else None

    def continues(self, task: Task, plan: str | None, start_block: str | None,
                  values: dict | None = None) -> str | None:
        """**What a run started now would go on from, in words, for its pre-flight**
        (`_going_on`; the pop-out search build's Task 6), or `None`: so the trainer sees, before
        the start, the stage, the staircase, the pool and the suggestion it comes back with --
        **judged on the values the run would start with** (the re-review, M-1): the task's starts
        under `values`, the start's, and the pool the run goes on with, as `run` builds its own
        scheduler, never the stopped run's person-set values, which are not carried (XC-467)."""
        went = self._going_on(task, plan, start_block)
        if went is None:
            return None
        played = task.plans[plan]
        starting = {**{param.name: param.start for param in task.params if param.start is not None},
                    **(values or {})}
        if task.pool is not None:
            starting[task.pool.setting] = went.pool
        scheduler = Scheduler(
            blocks=[variation.expanded(block) for block in played.blocks], seed=0,
            counting=task.trial.counting,
            countings={name: structure.counting for name, structure in task.structures.items()},
            order=played.order, start=went.position, values=lambda: starting,
            params={param.name: param for param in task.params})
        standing = [offered for offered in _carried(task, went, scheduler) if offered is not None]
        return (_went_from(self._last_run, self.spec.subject)
                + _went_said(task, went, standing=standing))

    def continues_config(self, task: Task, plan: str | None, start_block: str | None) -> str | None:
        """**The config the run a run started now would go on from recorded** (`_going_on`; the
        paradigms design §5.8's call), by its name, for its pre-flight, so the page preselects it:
        `None` where the run would go on from nothing, or from a run whose start row names no config
        -- started on its task's own values, or written before the paradigms build, with no
        `task_file` -- **and for a kiosk's lane going on from its animal's last kiosk session**
        (`carried_on`), whose run is another session's and started from no config: an assignment
        names none. Shown, never applied: the run starts from the config its start names."""
        if self.carried_on is not None or self._going_on(task, plan, start_block) is None:
            return None
        recorded = self._last_run.start.get("config")
        return recorded if isinstance(recorded, str) else None

    def _climbing(self) -> _Climb | None:
        """**The open block's staircase, started as the block opens** (`task.Staircase`), between
        trials, as its trials are drawn: at its `start`, else at the level nearest the run's own
        value of its setting (`_run_values`, the task's start under the run's;
        `Staircase.nearest`), else at its easiest -- **but in a training progression a stage the
        run returns to resumes at the level its staircase was at when the run left it** (the PI,
        2026-11-08, asked in the UI: "Pick up where it left" and "Pick up there too"; TSK-57 as
        amended; `_resumed`), its count toward the next step started fresh. A stage the run has
        not visited starts as above. The block is its occurrence in the run,
        `len(Scheduler.ended)` while it is open, as `_varied`'s key is. `None` in a block with no
        staircase."""
        occurrence = len(self._scheduler.ended)
        if self._climb_block != occurrence:
            staircase = self._scheduler.block.staircase
            if self._climb is not None and self._climb_stage is not None:
                # The stage left keeps the level its staircase reached, for a return (stored at
                # the move by `_leave`; here for any way out of a block it does not see).
                self._left[self._climb_stage] = self._climb.value
            stage = self._scheduler.block.name
            self._climb_block, self._climb, self._climb_stage = occurrence, None, stage
            if staircase is not None:
                self._climb = _Climb.started(
                    staircase, self.spec.values, self._resumed(stage, self._first_level),
                    whole=staircase.setting in _whole_numbers(self._task))
            # A stage rejoined from the full task is opened now (`_resumed`).
            self._rejoin = None
        # Its counts and its step as the run's values make them now (`_Climb.restep`).
        if self._climb is not None:
            self._climb.restep(self.spec.values)
        # A hand-back since the last trial resumes the staircase of this one's stage
        # (`_apply_pending`), where it steps the setting handed back.
        handed, self._handed = self._handed, {}
        if self._climb is not None and self._climb.staircase.setting in handed:
            self._climb.resume(handed[self._climb.staircase.setting])
        return self._climb

    def _said(self, name: str, value: object, bounded: bool = False) -> str:
        """**A setting's value as the changes feed, the moments and a withdrawal say it** (the
        pop-out revision's whole-build review, M1: a shape picked read as its Python repr, a share
        as `0.00 → 100.00`): a choice that has words by its short words, as its segment says it
        (`link.choice_label`, "Ring → Square"); a whole setting's number whole ("0 → 100");
        else as `cli._shown` says it -- a ceiling's (`bounded`) always so."""
        declared = None if bounded else self._declared.get(name)
        if declared is None:
            return _shown(value, ())
        if declared.choices:
            words = _link.choice_words(declared.choices)
            for said, choice in (words or {}).items():
                if choice == value:
                    return _link.choice_label(said, tuple(words))
        elif (declared.whole and isinstance(value, (int, float)) and not isinstance(value, bool)
              and math.isfinite(value) and float(value).is_integer()):
            return str(int(value))
        return _shown(value, declared.choices)

    def _whole(self, name: str, value: object) -> object:
        """**A whole value of a setting the task reads as whole, kept whole** (the build's review,
        M8: a pool's value read `pairings: 66`, then `67.0` after a `set`): the wire carries every
        number as a float (`link._setting`), so a person's 67 arrives as 67.0; for the task's
        pool's setting and each an array reads as a whole number (`check._whole_numbers`), a float
        that is a whole number is applied as the integer it is. **And a setting declared whole**
        (`Param.whole`; the pop-out revision's whole-build review, M4: a share set from the console
        read `100.0` on its lines, `0` before), likewise. Any other value as given."""
        task = self._task
        if (task is None or isinstance(value, bool) or not isinstance(value, float)
                or not value.is_integer()):
            return value
        pool = task.pool
        declared = self._params().get(name)
        if ((pool is not None and name == pool.setting) or name in _whole_numbers(task)
                or (declared is not None and declared.whole)):
            return int(value)
        return value

    def _color_sets_at_start(self, task: Task) -> dict | None:
        """The run's start row's `color_sets` (`_color_sets`), at the run's values, each set's
        luminances it realizes noted as written (`_realized_at`)."""
        defined = _color_sets(task, self.spec.calibration, self.spec.values)
        for name, entry in (defined or {}).items():
            self._realized_at |= {(name, each["luminance_cd_m2"]) for each in entry["realized"]}
        return defined

    def _realize(self, values: dict) -> dict | None:
        """**Each color set realized at the luminances this trial draws it at**, between trials,
        before its first frame (the pop-out search build's fix round; the PI, 2026-11-07,
        "everything should be adjustable in the console"): realized once for each value, on the
        run's panel (`photometry.realized`, which keeps it), so no frame realizes one; **a value
        the run has not written yet is the trial line's `color_realized`** -- by set name, a list of
        `_color_sets`' realizations -- once a run, never again on a later line. `None` where every
        one is written. A set that cannot be realized at a value is left to the trial's own
        drawing, which says why."""
        new: dict = {}
        for name, luminances in _luminances(self._lights, values).items():
            colorset = next(light.colorset for light in self._lights
                            if light.colorset.name == name)
            for luminance in luminances:
                try:
                    shown = realized(colorset, self.spec.calibration, luminance)
                except ValueError:
                    continue
                if (name, luminance) not in self._realized_at:
                    self._realized_at.add((name, luminance))
                    new.setdefault(name, []).append(
                        _realization(shown, macaque_row(self.spec.calibration)))
        return new or None

    def _leave(self) -> None:
        """**The stage left keeps its staircase's value, as the run leaves it** (the PI, 2026-11-08,
        "Pick up where it left"; the re-review 2, I-3 and M-2): stored at the move or the advance
        itself, never lazily at the next stage's first trial, so nothing done between the move and
        that trial -- a hand-back while paused -- can reach it; and its climb is dropped, the next
        opening at that trial (`_climbing`). Between trials, never in a frame."""
        if self._climb is not None and self._climb_stage is not None:
            self._left[self._climb_stage] = self._climb.value
        self._climb, self._climb_stage = None, None

    def _resumed(self, stage: str, otherwise):
        """**Where stage `stage`'s staircase starts** (`_climbing`): in a training progression
        (`task.ByCriterion`) one the run left resumes at the level nearest the value its staircase
        was at then (`_left`; the PI, 2026-11-08, "Pick up where it left", "Pick up there too");
        else as `otherwise` gives it. A function of the staircase, as `_Climb.started` takes."""
        left = self._left.get(stage)
        if left is None or not (isinstance(getattr(self._scheduler, "order", None), ByCriterion)
                                or stage == self._rejoin):
            # **And the stage a return from the full task reopened** (`_rejoin`; the console
            # settings design's §8: "on again, the stage left reopens at its staircase's level"),
            # whatever the plan's order.
            return otherwise

        def level(staircase: Staircase) -> int:
            nearest = staircase.nearest(left)
            return otherwise(staircase) if nearest is None else nearest

        return level

    def _first_level(self, staircase: Staircase) -> int:
        """**Where a block's staircase starts** (`_climbing`): at its `start`, else at the level
        nearest the run's own value of its setting (`_run_values`, the task's start under the
        run's; `Staircase.nearest`), else at its easiest."""
        start = staircase.start
        if start is None:
            start = staircase.nearest(self._run_values.get(staircase.setting))
        return 0 if start is None else start

    def _full_gives(self, name: str) -> bool:
        """**Whether the full task playing gives `name`** (`task.FullTask`): one of its values, or
        its block's staircase's setting, held at its hardest level; never while it does not
        play."""
        if self._scheduler is None or not self._scheduler.full or self._played.full is None:
            return False
        staircase = self._scheduler.block.staircase
        return (name in self._played.full.values
                or (staircase is not None and staircase.setting == name))

    def _steps(self, name: str, block=None) -> bool:
        """Whether `block`'s staircase steps `name` (`Block.staircase`), the open block's where
        none is given: what gives the setting each trial while no person holds it, as a card
        (`_source`), a hand-back (`_to`) and a change row's `was` (`_given_by`) say it."""
        staircase = (self._scheduler.block if block is None else block).staircase
        return staircase is not None and staircase.setting == name

    def _pools(self, name: str) -> bool:
        """Whether the run's task's pool gives `name` (`task.Pool`; the pop-out search build's
        Task 5), the odd one's look or the distractors', in every block: what gives the setting
        each trial while no person holds it, as a card (`_source`), a hand-back (`_to`) and a
        change row's `was` (`_given_by`) say it."""
        pool = self._task.pool if self._task is not None else None
        return pool is not None and name in (pool.odd, pool.distractor)

    def _pairing(self, task: Task, draw: Draw, pooled: object = None) -> tuple | None:
        """**One trial's pairing** (`task.Pool`; the pop-out search build's Task 5), between
        trials, never in a frame: **one of the pairings the pool's setting holds now, each as
        likely** -- the place its run's seed, the trial's number in the run and the setting give
        (`variation.unit`), apart from the scheduler's generators, as a draw's is -- or, **on a
        repeat, the pairing of the trial it repeats** (a drum's try or a trial again at once: the
        trial again, "so the drum teaches the problem"; the PI's "Follow same/fresh"), kept while
        a repeat of it waits (`_paired`). `None` for a task with no pool. The pool names a pairing
        here: the run's start, every live change and the loop's backstop see to it
        (`check.unpooled`). **`pooled`, the full task's value of the pool's setting**, where it
        gives one (`task.FullTask`), over the run's."""
        pool = task.pool
        if pool is None:
            return None
        kept = None if draw.repeat_of is None else self._paired.get(draw.repeat_of)
        if kept is None:
            pooled = pool.pairings(self.spec.values.get(pool.setting) if pooled is None
                                   else pooled)
            share = variation.unit(self._run.seed, draw.number, pool.setting, 0)
            kept = pooled[min(int(share * len(pooled)), len(pooled) - 1)]
        self._paired[draw.number] = kept
        return kept

    def _place(self, trial: Trial, values: dict, draw: Draw) -> tuple[dict, dict]:
        """**One trial's target places** (`task.Array.place`; the drawings' try-out revision, its
        spec's Goal 2 and the PI's answers of 2026-11-28), between trials, never in a frame, at
        `values`, the trial's own -- after the staircase, a condition, the full task and a person
        have given its set size: for each array the trial's structure shows whose place needs one
        (`task.place_targets`, the first shown deciding where two read one setting), **an index
        among its own `n` objects, each as likely**, the place its run's seed, the trial's number in
        the run and the setting give (`variation.unit`), apart from the scheduler's generators, as
        a pairing's is; **on a repeat, the index the trial it repeats was drawn at** (a drum's try
        or a trial again at once, as its pairing and its layout are kept; the plan's Review Focus
        2), where it is below this trial's `n`, else drawn afresh. Kept while a repeat of it waits
        (`_placed`). Returns `(drawn, fell)`, each setting's name to its index: `drawn` for a place
        at "any", written into the setting and named `PLACE` on the line; `fell` for a chosen
        position past the ring, which falls back to "any" for this trial (never wrapped, never
        refused), its index given to the trial's screen, windows and record of where the target
        was, its line keeping the position chosen. A chosen position inside the ring is neither."""
        if self._run is None:
            return {}, {}
        kept = {} if draw.repeat_of is None else self._placed.get(draw.repeat_of, {})
        seed = self._run.seed

        def drawn(name: str, n: int) -> int:
            index = kept.get(name)
            if index is None or not 0 <= index < n:
                index = min(int(variation.unit(seed, draw.number, name, 0) * n), n - 1)
            return index

        found = place_targets(trial, values, drawn)
        self._placed[draw.number] = {name: index for name, (index, _) in found.items()}
        return ({name: index for name, (index, fell) in found.items() if not fell},
                {name: index for name, (index, fell) in found.items() if fell})

    def _special(self, task: Task, draw: Draw) -> "Special | None":
        """**One trial's special kind, or `None` for a normal trial** (`task.Special`; the pop-out
        revision design's §4; its plan's Task 3), between trials, never in a frame, beside
        `_pairing`: **on a repeat, the kind of the trial it repeats** (a drum's try, a trial owed
        or again at once: the controller's call, "a repeat of a special trial is the same kind"),
        kept while a repeat of it waits (`_specials`), whatever the shares are now; otherwise **a
        place drawn from the run's seed, the trial's number and `"special trial"`**
        (`variation.unit`), apart from the scheduler's generators and every draw's, against the
        kinds' shares in the run's values (`spec.values`), cumulated in their declared order and
        divided by 100 -- **or by their sum, where it is past 100**, each kind then drawn in
        proportion to its percentage and none normal (the controller's call; `specials-over-100`
        at load) -- a share that is no number counting 0 (`check.special_share`). **Only a trial
        of the task's default structure can be special** (the controller's call): one whose
        condition names another structure plays it as named, normal. `None` for a task declaring
        no special kind."""
        if not task.specials:
            return None
        if draw.repeat_of is not None and draw.repeat_of in self._specials:
            kept = self._specials[draw.repeat_of]
        elif draw.condition.structure not in (None, task.default):
            kept = None
        else:
            shares = [special_share(self.spec.values.get(special.share.name))
                      for special in task.specials]
            whole = max(100.0, sum(shares))
            place = variation.unit(self._run.seed, draw.number, "special trial", 0)
            kept, reached = None, 0.0
            for special, share in zip(task.specials, shares):
                reached += share / whole
                if place < reached:
                    kept = special
                    break
        self._specials[draw.number] = kept
        return kept

    def _unwritable(self, task: Task, run: RunSpec, values: dict) -> str | None:
        """**What the record would refuse of a run, said before the run starts** (REC-27; the
        appearance-record review's M2): every value the run can record, written as the record's
        writers write it (`record.unwritable`) -- its own values (`values`, the task's starting
        values under the run's), a change staged before it, which its first boundary records,
        each value a condition of its plan sets, its factorials' made among them, **each value a
        draw in force can give** -- a weighted set's or a prepared list's, the task's, a block's
        or a condition's own range (engine build C3; a value drawn from a range is a number,
        which the record always writes) -- and each choice each setting offers, which a console
        may set live. The sentence for the first the record refuses, or `None`.

        A value the record refuses otherwise faults the run at the first row that holds it: the
        start row, once the run is numbered; a change row, ending the run; or a condition's trial
        line, **after the trial ran and rewarded**, so that trial's fluid is on no line and a
        resume counts it short. `check` refuses every such value the review of REC-27 found (a
        condition's value is one of its setting's choices, and a bare setting, or a `Polar` holding
        one, among an appearance's or a position's choices is refused), so this is the backstop for
        one a later build admits. A drawn value is recorded on its trial's line like a
        condition's, so each a draw can give is tried here too. Not welfare-critical: it reads,
        and faults a run before anything of it happens. Run once, as a run starts, never in a
        trial."""
        blocks = self._plan(run, task).blocks
        offered = [(f"the run's value of {name!r}", value) for name, value in values.items()]
        offered += [(f"the change to {name!r} staged before the run", value)
                    for name, was, now, _, _ in self._staged for value in (was, now)]
        offered += [
            (f"the value condition {condition.name!r} of block {block.name!r} sets for {name!r}",
             value)
            for block in blocks
            for condition in block.conditions
            for name, value in condition.values.items()
        ]
        draws: dict[tuple, Distribution] = {}
        for block in blocks:
            draws.update({key: drawn for drawn, key in variation.in_force(task, block).values()})
            for condition in block.conditions:
                draws.update({key: drawn
                              for drawn, key in variation.own_ranges(condition).values()})
        offered += [(f"value {at} of {_draw_said(key)}", value)
                    for key, drawn in draws.items()
                    for at, value in enumerate(variation.values_of(drawn), 1)]
        offered += [(f"choice {at} of setting {param.name!r}", choice)
                    for param in task.params for at, choice in enumerate(param.choices, 1)]
        for said, value in offered:
            why = record_unwritable(value)
            if why is not None:
                return (f"the record cannot write {said}, {value!r} ({why}), and a row holding it "
                        f"would fault the run, so it does not start")
        return None

    def _eased(self, condition: Condition, values: dict, drawn: dict,
               number: int) -> tuple[str, ...]:
        """**The settings whose live change keeps this trial out of moving up**, sorted (engine
        build C3's spec §7; the PI: with the C2b merge, Q8, "Merge; fix eased trials in C3" -- a
        trial a person's change made easier does not count toward moving up, a training stage's
        pass rule or the criterion that ends a block, and does count toward moving back -- and on
        an expected setting, "No, after any change"; TRN-14). The trial's line names them
        (`eased`), and `Scheduler.record` keeps a trial with any out of moving up. Judged between
        trials, before the trial runs, never in a frame.

        **The settings a live change reaches on the trial:** each a person holds (`_edited`), and
        each drawn from a range changed live (`drawn`, the line's sources, naming the change that
        put the range in force). **A range changed live is judged as a whole**, never by the value
        the trial drew (`_range_eases`; the PI, 2026-10-31, on the engine C3 plan's Appendix B,
        item 18): every trial drawn from it is kept out while it counts as easier than the range
        the task writes, or which way it went cannot be read, until it is put back. **A value a
        person holds** is read by its declared meaning (`declarations.resolved`; TRN-03), its
        value in `values` against what the trial would otherwise have had:
        - **where the open block's staircase steps it** (`task.Staircase`; the pop-out search
          build, 2026-11-07), the level the staircase stopped at (`_climb`);
        - **where a draw gives the setting in the open block** -- its own or the task's
          (`variation.in_force`), or the condition's own range (`own_ranges`) -- the value the
          seed draws for the trial **from the range as written**, never from one changed live: on
          a `SAME` setting's repeat, for the trial whose key drew it (`_kept`'s `original`; the
          engine C3 plan's call 13), else for this one (`number`), a prepared list at the place
          its next fresh draw takes; where the trial a repeat shows again drew the value from the
          declaration, that value;
        - **else** the value the trial's condition gives;
        - **else** the run's own (`_run_values`), `None` where the run gives it none.

        An **expected** setting keeps the trial out at any value but that one, either way (the PI,
        "No, after any change"; TRN-06: "each expected setting at that value"). A **clear-cut**
        one does where its value is easier (`variation.easier`; a choice, or an appearance, read
        by its `raising`, TRN-11) **and where which way it went cannot be read** -- relative to the
        trial's background or to a setting holding no number, or against no value: an animal is
        never moved up on doubt (the engine C3 plan's Appendix B, item 2). One declared **not a
        difficulty setting** never does (`easier` reads it as moving the task neither way). A
        meaning relative to another setting reads that setting as the trial has it. A name that
        is no setting of the run's task (a value staged before the run under the task the session
        last named) nothing of the trial reads, and it keeps nothing out. A hand-back ends a
        hold, so from the next trial its setting is judged no more.

        **A person's draw** (`_forms`; the console settings build) reaches its trials too, and is
        judged as a whole, as a range is, never by the value the trial drew: against the block's
        draw of the setting where one gives it (`variation.easier_range`, a draw of another kind
        unreadable, so kept out), else at each of its extremes against the value the trial would
        otherwise have had, read as a held value's is; an expected setting's trial is kept out
        whatever the draw, and a setting that is not a difficulty setting keeps none out."""
        task, scheduler = self._task, self._scheduler
        draws = {**variation.in_force(task, scheduler.block), **variation.own_ranges(condition)}
        # `_draw` keeps under a repeat's own number the entry of the trial it repeats for each
        # setting it takes (a `same` one) or a person holds (any), with the number whose key
        # drew it; only a `same` setting's is what the repeat would have had, a `fresh` one being
        # drawn on the repeat's own number.
        mine = self._kept.get(number, {})
        meanings = resolved(task)
        reached = self._edited | {name for name, source in drawn.items()
                                  if not isinstance(source, str)}
        eased = []
        for name in sorted(name for name in reached if name in meanings):
            meaning = meanings[name][0]
            source = drawn.get(name)
            form = self._forms.get(name)
            if form is not None and source == self._form_ids.get(name):
                if self._form_eases(meaning, name, form, condition, values, draws, number):
                    eased.append(name)
                continue
            if source is not None and not isinstance(source, str) and name in draws:
                # **Drawn from a range changed live: the range judged as a whole** against the
                # range as written, never the value it drew (the PI, 2026-10-31, on the engine C3
                # plan's Appendix B, item 18, "Judge the range as a whole").
                if self._range_eases(meaning, name, *draws[name], source, values):
                    eased.append(name)
                continue
            climb = self._climb
            if climb is not None and climb.staircase.setting == name:
                if _at_hardest(climb, values):
                    # **A value held at the staircase's hardest step eases nothing** (the PI,
                    # 2026-11-07, on the build's review, I2: "Any trial played at the hardest
                    # step counts, whoever set it there"): it is the stage's hardest step, no
                    # easier than any level the staircase gives.
                    continue
                # **A value held over the open block's staircase is judged against its level**,
                # where it stopped, which the trial would otherwise have had (`_climbing`, called
                # for this trial first; the pop-out search build, 2026-11-07).
                otherwise = climb.value
            elif self._pools(name) and number in self._paired:
                # **A look held over the pool is judged against the trial's pairing** (`_pairing`,
                # drawn for this trial first; the pop-out search build's Task 5).
                otherwise = self._paired[number][0 if name == task.pool.odd else 1]
            elif name in draws:
                declaration, key = draws[name]
                entry = mine.get(name) if declaration.repeat == SAME else None
                if entry is not None and isinstance(entry[1], str):
                    otherwise = entry[0]
                else:
                    otherwise = variation.draw(
                        declaration, self._run.seed, number if entry is None else entry[2], key,
                        declared=self._declared.get(name),
                        ordinal=self._listed.get(key, 0) if isinstance(declaration, Listed) else 0)
            elif name in condition.values:
                otherwise = condition.values[name]
            else:
                otherwise = self._run_values.get(name)
            now = values.get(name)
            if meaning.kind == EXPECTED:
                if now != otherwise:
                    eased.append(name)
                continue
            relative = meaning.relative_to
            reference = values.get(relative) if isinstance(relative, str) else None
            if easier(meaning, now, otherwise, reference,
                      choices=bool(self._declared[name].choices)) is not False:
                eased.append(name)
        return tuple(eased)

    def _form_eases(self, meaning, name: str, form: Distribution, condition: Condition,
                    values: dict, draws: dict, number: int) -> bool:
        """**Whether a trial drawn from a person's draw is kept out of moving up** (`_eased`; the
        console settings build), the draw judged as a whole: never for a setting that is not a
        difficulty setting, always for an expected one ("No, after any change"); against the
        block's draw where one gives the setting (`variation.easier_range`, which reads a draw of
        another kind as doubt); else at each of its extremes against what the trial would
        otherwise have had -- the staircase's level, the condition's value, the run's own -- kept
        out where any extreme is easier or which way cannot be read (never moved up on doubt, the
        C3 plan's Appendix B item 2). Between trials, never in a frame."""
        if meaning.kind == NOT_DIFFICULTY:
            return False
        if meaning.kind == EXPECTED or isinstance(form, Scaled):
            # A size scaled by eccentricity is no single value to judge a way it went by: each
            # object has its own, so a clear-cut size's trial is kept out on that doubt.
            return True
        relative = meaning.relative_to
        reference = values.get(relative) if isinstance(relative, str) else None
        declared = self._declared.get(name)
        climb = self._climb
        if name in draws and not (climb is not None and climb.staircase.setting == name):
            declaration, key = draws[name]
            written = self._ranges.get(key, (declaration,))[0]
            return variation.easier_range(meaning, form, written, declared,
                                          reference) is not False
        if climb is not None and climb.staircase.setting == name:
            otherwise = climb.value
        elif name in condition.values:
            otherwise = condition.values[name]
        else:
            otherwise = self._run_values.get(name)
        return any(easier(meaning, end, otherwise, reference) is not False
                   for end in variation.extremes(form, declared))

    def _range_eases(self, meaning, name: str, declaration: Distribution, key: tuple,
                     change: int, values: dict) -> bool:
        """**Whether a trial drawn from a range changed live is kept out of moving up**, the range
        judged as a whole against the one the task writes (`declaration`; the PI, 2026-10-31, on
        the engine C3 plan's Appendix B, item 18, "Judge the range as a whole (Recommended)": "if
        it reaches any value easier than the written range allows ..., none of its trials count
        toward moving up until the range is put back"): an expected setting's wherever it differs
        from the one written ("No, after any change"); a clear-cut one's where it counts as
        easier, or which way cannot be read (`variation.easier_range`; never moved up on doubt,
        Appendix B item 2), a meaning relative to another setting reading that setting as the
        trial has it. **The range is the one the trial's value was drawn from**, named by the
        change that put it in force (`change`, the line's `drawn`): in force now, or kept with that
        change's moment (`_moments`) where a later act replaced it, as a `same` repeat keeps a
        value drawn before; where neither holds it, none, which no reading takes for the range
        written, so the trial is kept out. Between trials, never in a frame."""
        if self._ranges.get(key, (None, None))[1] == change:
            ranged = self._ranges[key][0]
        else:
            ranged = next((moment.ranges.get(key) for moment in self._moments
                           if moment.change == change), None)
        if meaning.kind == EXPECTED:
            # By the numbers that place the draws, as the change row's `went` reads them, so a
            # range typed back to the written numbers is put back.
            return ranged is None or not variation.same_range(
                ranged, declaration, self._declared.get(name))
        relative = meaning.relative_to
        reference = values.get(relative) if isinstance(relative, str) else None
        return variation.easier_range(meaning, ranged, declaration, self._declared.get(name),
                                      reference) is not False

    def _plan(self, run: RunSpec, task: Task) -> Plan:
        """The plan the run plays: the task's plan the run names, blocks given in code (a test's),
        or the plain run's one block.

        **Block plans and conditions come from the task programs (wl-xtasks) or are
        chosen at the rig** (XC-207; the PI, 2026-10-01, through wl-works, which sends the
        rig no day's plan): a task declares its plans in its task object (engine spec §13.1;
        engine build C2b), and the operator chooses one as the run starts. **With none chosen
        a run is the plain run**: one block of `run.trials` trials under one condition, of the
        task's default structure, every trial paying.

        **Each block with its factorial expanded** (engine build C3's call 14;
        `variation.expanded`): its hand-listed conditions, then those its factors make, so a
        made condition is drawn, counted, repeated and overridden as a hand-listed one is. The
        run's start row records the plan as declared (`plan_form`) and what each factorial made
        (`generated`)."""
        if run.plan is not None or run.blocks:
            plan = task.plans[run.plan] if run.plan is not None else Plan(blocks=list(run.blocks))
            return dataclasses.replace(
                plan, blocks=[variation.expanded(block) for block in plan.blocks])
        return Plan(blocks=[
            Block(
                name="session",
                conditions=[Condition("session", {}, target=run.trials)],
                # Every trial pays, including aborts. A flat "run N trials" means N
                # trials, not N completed ones -- the completed-trial reading is what
                # a condition target expresses, and a session that quietly ran on
                # past its declared length would be a different session. A trial that
                # reached the longest trial is one of the N (the engine C2a plan).
                counting=EVERY_TRIAL,
            )
        ])

    def _draw(self, task: Task, block: Block, condition: Condition,
              draw: Draw) -> tuple[dict, dict]:
        """**What one trial draws, and from where** (engine build C3's spec §2 and §6; its calls
        7, 10 and 13), between trials, never in a frame: each setting a draw gives in `block` --
        its own, else the task's (`variation.in_force`; the PI, 2026-10-30, Q1a, "Task default,
        block may replace") -- or `condition`'s own range gives (`own_ranges`; Q1b), **but one a
        person holds** (`_edited`), whose value replaces the draw and is not drawn (§6). Returns
        the values, in the task's own terms, and where each came from, as the trial's line writes
        it (`drawn`): the draw key's first part -- `"task"`, `"block"` or `"condition"` -- or the
        change id of the live range in force for that key (`_ranges`). Each value is drawn from
        the run's seed, the trial's number in the run and the setting (`variation.draw`), apart
        from the scheduler's generators, so adding a draw moves no condition or repeat; a normal
        is cut to its setting's declared range where it declares no cut of its own (`declared`);
        a prepared list's fresh draw takes the next place in its run's passes (`_listed`).

        **On a repeat**, ordinary, a drum's try or a trial again at once (the PI, 2026-10-30, Q3,
        "Per drawn setting, required", and "Follow same/fresh"), a setting declared `SAME` takes
        the value and the source the trial it repeats drew (`_kept`), never drawn again, so a
        range changed live meanwhile does not move it, and a prepared list's place does not
        advance; one declared `FRESH`, or one that trial did not draw (a person held it then), is
        drawn on the repeat's own number. What this trial drew is kept under its number, with the
        number whose key drew each value, for a repeat of it to find.

        **A person's draw comes first, after a person's value** (`_forms`; the console settings
        build, its design §3): each setting it gives is drawn from it, keyed `("person", name)`,
        its source the id of the `form` row that put it in force (`_form_ids`), over the block's
        draw and the condition's own range, which it is not drawn from, and **on a repeat as the
        draw it replaced is** (`_replaced_repeat`; the drawings' try-out revision, Ruling 4):
        fresh for a timing setting, whatever its task declares, and a list of turns kept, as the
        task's `SAME` draw of the layout is. The order: a person's value, a person's draw, then the staircase, the
        pool (the run loop's), a condition's own range, the block's or the task's draw, the
        conditions, the run."""
        kept = {} if draw.repeat_of is None else self._kept.get(draw.repeat_of, {})
        if draw.repeat_of is not None and draw.repeat_of not in self._kept:
            # `Scheduler.waiting` and the pruning have drifted apart: say so on the feed, since
            # the `same` settings below are then drawn fresh and the line alone would not show it.
            self._feed("warning", None, self.wall_now(), _kept_missing(draw.number, draw.repeat_of))
        taken: dict = {}
        sources: dict = {}
        mine: dict = {}
        for name, form in self._forms.items():
            if name in self._edited:
                continue
            if getattr(form, "repeat", FRESH) == SAME and name in kept:
                # A person's draw that keeps the repeat of the draw it replaced (`_replaced_repeat`;
                # the drawings' try-out revision, Ruling 4): a repeat keeps what the trial it shows
                # again drew, as under a declared `SAME`, its list's place not advanced.
                value, source, original = kept[name]
                taken[name], sources[name] = value, source
                mine[name] = (value, source, original)
                continue
            key = ("person", name)
            ordinal = 0
            if isinstance(form, Listed):
                ordinal = self._listed.get(key, 0)
                self._listed[key] = ordinal + 1
            value = variation.draw(form, self._run.seed, draw.number, key,
                                   declared=self._declared.get(name), ordinal=ordinal)
            taken[name], sources[name] = value, self._form_ids[name]
            mine[name] = (value, sources[name], draw.number)
        for name, (drawn, key) in {**variation.in_force(task, block),
                                   **variation.own_ranges(condition)}.items():
            if name in self._forms:
                continue
            if name in self._edited:
                # Held on this try: not drawn, but what the trial it repeats drew is carried on,
                # so a later try, once the person hands the setting back, still finds it (the
                # controller's ruling on Call 13: the chain's `original` stays the first try's).
                if name in kept:
                    mine[name] = kept[name]
                continue
            if drawn.repeat == SAME and name in kept:
                value, source, original = kept[name]
            else:
                drawn, source = self._ranges.get(key, (drawn, key[0]))
                ordinal = 0
                if isinstance(drawn, Listed):
                    ordinal = self._listed.get(key, 0)
                    self._listed[key] = ordinal + 1
                value = variation.draw(drawn, self._run.seed, draw.number, key,
                                       declared=self._declared.get(name), ordinal=ordinal)
                original = draw.number
            taken[name], sources[name] = value, source
            mine[name] = (value, source, original)
        self._kept[draw.number] = mine
        return taken, sources

    def _vary(self, condition: Condition, number: int, turned: frozenset,
              placed: frozenset = frozenset()) -> None:
        """**What one trial adds to what varied in its block** (engine build C3's spec §10;
        XC-344: how much a setting varies is recorded beside its values), as the trial is drawn,
        between trials, for its block's end row (`_varied`, `block_ends`' `varied`). Read from
        what the block declared and did, never from the values its trials happened to get:
        - **as the block's first trial is drawn**, each setting its conditions give different
          values or ranges of their own, `{"by": "condition"}`: compared as the load compares
          them (`declarations.canonical`), a condition giving it nothing differing from one that
          gives it something;
        - **each setting the trial drew** (`_draw`, its `_kept` entry), `{"by": "draw", "from":
          source, "distribution": draw}`: `source` as the trial's line names it (`drawn`), and the
          draw it was drawn from, the declaration, the range a person put in force (`_ranges`) or
          a person's draw (`_forms`, its source the `form` row's id), every field
          (`variation.recorded`; the engine C3 plan's call 12). One way for each the block's
          trials name, so one for each different range of their own its conditions draw from. **A value a repeat keeps from the trial it shows again adds
          nothing** (a `SAME` setting; call 13): that trial, in the same block, since no repeat
          outlives its block, named its draw already, so a range changed since never stands for
          it;
        - **each setting a person holds on it** (its line's `live`, `_edited`), `{"by":
          "person"}`;
        - **each target's place it drew** (`placed`, `_place`'s at "any"; the drawings' try-out
          revision), `{"by": "place"}`.

        A block that ran no trial has no entry, and its end writes `{}`."""
        scheduler = self._scheduler
        varied = self._varied.get(len(scheduler.ended))
        if varied is None:
            conditions = scheduler.block.conditions
            varied = self._varied[len(scheduler.ended)] = {
                name: [{"by": "condition"}]
                for name in sorted({name for each in conditions for name in each.values})
                if len({repr(canonical(each.values[name])) if name in each.values else None
                        for each in conditions}) > 1
            }
        draws = {**variation.in_force(self._task, scheduler.block),
                 **variation.own_ranges(condition)}
        for name, (_, source, original) in self._kept[number].items():
            if original != number:
                continue
            if (name in self._forms and source == self._form_ids.get(name)
                    and isinstance(self._forms[name], Scaled)):
                # A person's scaling of a size (the console settings design's §5), named by its
                # `form` row's id, as wl-preproc was told (XC-513, group 1).
                way = {"by": "scaled", "from": source, "factor": self._forms[name].factor}
            elif name in self._forms and source == self._form_ids.get(name):
                # A person's draw (the console settings build), named by its `form` row's id.
                way = {"by": "draw", "from": source, "distribution": variation.recorded(
                    self._forms[name], self._declared.get(name), direction=name in turned)}
            else:
                declaration, key = draws[name]
                way = {"by": "draw", "from": source, "distribution": variation.recorded(
                    self._ranges.get(key, (declaration,))[0], self._declared.get(name),
                    direction=name in turned)}
            ways = varied.setdefault(name, [])
            if way not in ways:
                ways.append(way)
        for name in self._edited:
            ways = varied.setdefault(name, [])
            if {"by": "person"} not in ways:
                ways.append({"by": "person"})
        for name in sorted(placed):
            ways = varied.setdefault(name, [])
            if {"by": PLACE} not in ways:
                ways.append({"by": PLACE})

    def _agent(self, run: RunSpec):
        """The default world: the simulated animal, told about each trial (`simulate.agent`). **A
        trial with gaze guards is played by the simulated eye through `gaze.Tracked`**, the rig's
        gaze world, so it is scored by the rig's eye rules (XC-456; until the pop-out search build,
        2026-11-07, every trial by the hazard `Subject`, which has no gaze); any other trial by the
        `Subject`.

        One `Subject` and one eye for the session rather than one per trial, because each one's
        generator carries the session's randomness -- a fresh one per trial would reseed to the
        same animal every time, and every trial would be identical.
        """
        subject = Subject(
            seed=run.seed,
            hazards=self.spec.hazards,
            engagement=self.spec.engagement,
            lapse=self.spec.lapse,
        )
        eye = Eye(
            accuracy=self.spec.accuracy,
            rt_median_s=self.spec.rt_median_s,
            early_rate=self.spec.early_rate,
            seed=run.seed,
            engagement=self.spec.engagement,
            false_alarm_rate=self.spec.false_alarm_rate,
        )
        return agent(subject, eye, self.spec.frame_period)

    def end_runs(self, by: Actor) -> None:
        """No further run in this session (P4d-2b spec §6.2, *End session*; the b3a-1
        plan, decision 6): it stops taking runs, its head is released, and it waits for
        its animal's return, as `wlx run`'s does after its one run.

        **The release is recorded now, before the return**, because `welfare` refuses a
        return while the head is fixed and one before the release: End session is
        pressed as the animal leaves the chair, and the return follows when it is home.
        A session that ran no run is given a stop reason saying so; one that did keeps
        its last run's, which is how its runs ended. Only a service session between runs
        may do this; `wlx taskd` stops a run in progress first."""
        if not self.service or self.phase != "between_runs":
            raise RuntimeError(
                f"end_runs() is for a service session between runs, and this one is "
                f"{self.phase or 'not open'}"
            )
        if not self.stopped_because:
            self.stopped_because = f"session ended by {by}, before any run"
            self.stop_kind = "operator"
        released = (
            self.welfare.fixed_wall_at is not None and self.welfare.released_wall_at is None
        )
        if released:
            self.head_released(self.wall_now())
        self.phase = "awaiting_return"
        # Hand tokens waiting for a next run that will not come (the plan's Task 17), dropped, said.
        self._waiting_dropped("the session ended before another run")
        self._control(
            "end", by, f"session ended by {by}: waiting for the animal's return", self._index,
            event_code=self._code("HEAD_RELEASED") if released else None,
        )

    def accept(self, entries, *, by: Actor | None, how: str, run: int | None) -> None:
        """Accept warnings for this session (engine spec §19.3): one row in `warnings.jsonl`
        for each not accepted before, with who, when, how, the run and the session's kind.
        **A warning this session's kind does not accept is refused, never accepted** -- the
        callers leave it out first; this is the last place it could slip through. **The whole
        list or none of it**: one entry refused writes nothing. **Accepted only once its row is
        written**: a write that raises leaves that warning, and every one after it, unaccepted,
        so it is asked again."""
        if self._record is None:
            raise RuntimeError(
                "warnings are accepted into an open session's record, and this session's is not open"
            )
        # Read twice below: a generator would be spent by the first pass, and nothing recorded.
        entries = list(entries)
        kind = self.spec.session_kind
        outside = [entry for entry in entries if kind not in entry.accepted_in]
        if outside:
            raise ValueError(f"a {kind} session does not accept " + sentence(outside))
        for entry in entries:
            if entry.key in self._warnings:
                continue
            at = self.wall_now()
            self._record.warning(code=entry.code, detail=entry.detail, accepted_in=entry.accepted_in,
                                 session_kind=kind, by=by, at=at, how=how, run=run)
            # Its kinds are a tuple, which `Entry` refuses otherwise (the engine B final review),
            # as a resume restores them, so a live session's `warnings` and a resumed one's are
            # equal.
            self._warnings[entry.key] = (entry, by, at)

    def accepted_keys(self) -> frozenset:
        """What this session has accepted, by `Entry.key`."""
        return frozenset(self._warnings)

    def carried(self, preflight) -> dict:
        """The unknown pre-flight items this session accepted at an earlier run, by name, with
        who accepted each -- **only while an item's sentence is the one accepted** (the engine
        B plan, call 7). `Service._start` counts them as acknowledged (engine spec §20.1)."""
        return {
            item.name: self._warnings[(item.name, item.said)][1]
            for item in preflight.items
            if item.result == "unknown" and (item.name, item.said) in self._warnings
        }

    @property
    def warnings(self) -> tuple:
        """Every warning accepted this session, in order, as `(code, detail, accepted_in, by,
        at)`: what `link.Telemetry.warnings` carries."""
        return tuple(
            (entry.code, entry.detail, entry.accepted_in, by, at)
            for entry, by, at in self._warnings.values()
        )

    def close(self, how: str) -> None:
        """The animal is home: the session's own clock ended, and its one `closed` frame
        (`await_return` does the same for `wlx run`'s). Refused until the return is
        recorded.

        **And refused unless this is a service session awaiting its return** (Task 3's
        review, carried to Task 7): a chaired session has no head to stop a return being
        taken between runs, and closing it then went from `between_runs` to `closed`
        with no `end` row saying its runs had ended. `end_runs` comes first, always; a
        `wlx run` session is closed by `await_return`, never here."""
        if not self.service or self.phase != "awaiting_return":
            kind = "a service session" if self.service else "a wlx run session"
            raise RuntimeError(
                f"close() is for a service session awaiting its animal's return, after "
                f"end_runs(), and this one is {kind}, {self.phase or 'not open'}; nothing "
                f"was closed"
            )
        if self.welfare.returned_wall_at is None:
            raise RuntimeError(
                "close() before the return is recorded: the animal is not home"
            )
        # **Tokens held, never paid out, are lost as the session closes** (`_lose_held`).
        self._lose_held("the session ended")
        self.phase = "closed"
        self.end(how=how)
        self.publish()

    def stamp(self, mark: int) -> None:
        """A mark signal that arrived with no trial loop checking for one -- a service
        session between runs, or awaiting its return -- stamped and written at once, as
        the paused loop stamps one (P4d-2b spec §5.1)."""
        self._stamp(mark, None)
        self._settle_stamps(self._index)

    def refuse(self, name: str, by: Actor | None, why: str) -> None:
        """One refusal onto this session's feed from outside its trial loop: a console
        command `wlx taskd` could not act on. See `refusals`."""
        self._refuse(name, by, why)

    def say(self, kind: str, by: Actor | None, said: str) -> None:
        """**One row onto this session's changes feed for what the service did itself** (the console
        settings build's Task 8): a new color saved as a set's proposed file (`define_color`), and a
        `warning` of how this session's panel shows the set with it (`service.Service
        ._define_color`). The feed alone: a proposal is a file for the PI to review, written under
        wl-xtasks, and nothing of this session's record. Between trials, never in a frame."""
        self._feed(kind, by, self.wall_now(), said)

    def receive(self, command) -> None:
        """A console command that reached this session outside a run (`wlx taskd`, between
        runs or awaiting the return): `_command` gives a manual reward (P4d-2b spec
        §6.0), joins a mark's note, or refuses it for its phase."""
        self._command(command, self._index)

    def publish(self) -> None:
        """One frame of this session as it stands, for a caller between its runs."""
        self._publish()

    @property
    def plan(self) -> str | None:
        """The plan the run in progress, or the last one, plays, by its name in its task; `None`
        for the plain run, or before any run (engine build C2b)."""
        return None if self._run is None else self._run.plan

    def left(self, which: str) -> float | None:
        """The seconds of trials left before the open block's time limit (`"block"`) or the run's
        (`"run"`), on the time trials ran, a pause not counting (the PI, 2026-10-19); `None` with
        no limit, or before any run (engine build C2b): what the console shows."""
        scheduler, plan = self._scheduler, self._played
        if scheduler is None or plan is None:
            return None
        if which == "block":
            limit, since = scheduler.block.time_limit_s, self._block_from
        else:
            limit, since = plan.time_limit_s, self._run_from
        return None if limit is None else max(0.0, limit - (self._elapsed - since))

    def _after_service_run(self) -> None:
        """A service session's run is over (the b3a-1 plan, decisions 1 and 2): back
        between runs, where nothing applies a staged change, a hand-back, a live range or a revert
        (`_pending`, `_acts`; engine build C3), so any left is dropped and said on the feed in the
        order offered, a revert once -- a row kept would read "applies at the next trial" of a run
        that may never come. **And nothing is paused**: a run stopped while paused
        published its last frame paused, as the truth of how it ended, and a between-runs
        frame saying "paused" would read as a run held and waiting. The feed names the
        run from 1, as a person reads it beside the page's header and pill
        (session-levels spec §6); `run_index` counts from 0, as the record's `run` does."""
        reverts: set = set()
        for offer, act in self._offered_acts():
            if act is not None:
                # A revert is said once, as the one act it is.
                if act not in reverts:
                    reverts.add(act)
                    self._feed("revert", offer.by if isinstance(offer, Pending) else offer[3],
                               self.wall_now(),
                               f"the revert to {_back_to(self._act_moments[act])} was not "
                               f"applied: run {self.run_index + 1} ended first")
                continue
            if isinstance(offer, Pending):
                self._feed(offer.kind, offer.by, self.wall_now(),
                           f"{self._pending_said(offer)} was not applied: run "
                           f"{self.run_index + 1} ended first")
                continue
            name, was, now, by, bounded = offer
            self._feed(
                "set",
                by,
                self.wall_now(),
                f"{name} {self._said(name, was, bounded)} → {self._said(name, now, bounded)} "
                f"was not applied: run "
                f"{self.run_index + 1} ended first",
            )
        self._staged.clear()
        self._pending.clear()
        self._acts.clear()
        self._answers.clear()
        self._act_moments.clear()
        # No act of a run left to withdraw, so none is listed withdrawn (`withdrawals`; the fix
        # wave's re-review, M-c).
        self._withdrawn_cids = []
        self.paused_at = None
        self.system_paused = False
        self.phase = "between_runs"

    def _asked(self, ask: _link.Judge) -> None:
        """**A draft to judge, kept for the next frame** (`_command`'s `Judge` branch; the setting
        drawings plan's Call 4): the asker's newest only, a draft it sent before and not yet judged
        replaced, and the asker moved last, so a page that keeps asking waits behind those that
        asked since and never keeps another waiting. At most `JUDGE_ASKERS` wait, the oldest asked
        dropped unanswered. Nothing is judged here: `_publish` judges, one a frame."""
        self._asks.pop(ask.asker, None)
        self._asks[ask.asker] = ask
        while len(self._asks) > JUDGE_ASKERS:
            del self._asks[next(iter(self._asks))]

    def _publish(self) -> None:
        """One frame from the state the loop last left -- the body of `run()`'s
        `publish`, kept callable after the loop so `await_return` publishes the same
        shape rather than a second one.

        **Lab time's boundary step first** (`_lab_time`; the lab-time plan's Call 2): every
        boundary comes through here -- each trial's, each pass of the paused loop (through
        `run()`'s `publish`, so the welfare-listed `_hold` is unchanged), each between-runs pass
        and each of `await_return`'s heartbeats -- and no frame of a trial does.

        **Then one draft judged** (the setting drawings plan's Call 4): the oldest-asked asker's
        waiting draft (`_asked`), if any, answered by `_judge`, which never raises, into
        `_judgments`, that asker moved last and the oldest answer dropped past `JUDGE_ASKERS`; then
        the frame carries every asker's latest answer (`Telemetry.judged`). Every frame path calls
        this -- the run loop's `publish` at each boundary, the paused loop's inside `_hold`
        (unchanged), a service's between runs and `await_return`'s -- so a draft is judged at the
        next boundary or pass after its drain's commands, never inside a trial, one a frame."""
        self._lab_time()
        if self._asks:
            asker = next(iter(self._asks))
            ask = self._asks.pop(asker)
            # A rig that may judge no draft, paused or running, answers without judging.
            answer = (self._judge(ask) if self.JUDGE_WHILE_PAUSED or self.JUDGE_WHILE_RUNNING
                      else _link.Judged(asker=ask.asker, seq=ask.seq, at_trial=self._index,
                                        state="estimate-only", new=(), cleared=(), refused=None))
            self._judgments.pop(asker, None)
            self._judgments[asker] = answer
            while len(self._judgments) > JUDGE_ASKERS:
                del self._judgments[next(iter(self._judgments))]
        if self._describe_due:
            # **The run's description, once, at its first frame** (the setting drawings plan's
            # Task 6): at the run's first boundary, before trial 0, never in a trial.
            self._describe_due = False
            self.drawings = self._describe()
            # **And the layout at the values in force** (`_in_force_laid`; XC-595, the fix wave's
            # I1): made here, at the run's first boundary, so the first draft judged in a pause or
            # between trials does not make it. A real change makes it where this could not: a
            # check that raises here leaves it unmade, and the run goes on.
            if self._task is not None:
                try:
                    self._in_force_laid()
                except Exception:  # noqa: BLE001 -- a display's aid; no fault of it stops a run
                    self._laid = None
        self.link.publish(
            _link.Telemetry.of(self, self._tally, self._scheduler, self._index,
                               judged=tuple(self._judgments.values()), drawings=self.drawings,
                               hand_sizes=self.hand_sizes(),
                               # The label the header shows (the plan's Task 13): the run's
                               # task's kind, the last run's between runs, and the trial a task's
                               # own amount was first changed from.
                               reward_sizes=self._rewards().kind,
                               task_amounts_changed_from=self.task_amounts_changed_from,
                               # The run's tokens for give, take and pay-out (the plan's Task 17).
                               tokens=self.token_state())
        )

    def _describe(self) -> dict | None:
        """**The run's description for the setting drawings** (`drawings.describe`; the setting
        drawings plan's Task 6): of the run's task, with this session's viewports
        (`SessionSpec.viewports`), allocation and geometry; the last one again where the task is the
        same object and the viewports the same (`_described`). **One that raises gives `None`**, the
        run going on with no drawing, and one `warning` on the changes feed naming the error, once
        for the task's file (`_undescribed`) -- the drawings are a display's, and no fault of
        theirs stops a run."""
        task, viewports = self._task, tuple(self.spec.viewports)
        held = self._described
        if held is not None and held[0] is task and held[1] == viewports:
            return held[2]
        try:
            made = _drawings.describe(task, viewports, allocation=self.allocation,
                                      geometry=self.spec.geometry)
        except Exception as error:  # noqa: BLE001 -- a display's fault never stops a run
            made = None
            named = "" if self._run is None else self._run.task
            if named not in self._undescribed:
                self._undescribed.add(named)
                try:
                    why = f"{type(error).__name__}: {error}"
                except Exception:  # noqa: BLE001 -- an error whose words cannot be read
                    why = type(error).__name__
                self._feed("warning", None, self.wall_now(),
                           f"drawings-not-made: the drawings beside this task's settings could "
                           f"not be made ({_printable(why)}), so none is shown; the run goes on")
        self._described = (task, viewports, made)
        return made

    def _lab_time(self) -> None:
        """Lab time's step at a boundary (lab-time spec §3.5): the words sent since the last
        boundary written to `xcon/words.jsonl`, then the `open` row's reading put in its row once it
        has come (`_settle_open`), then a clock `pair` when one is due (`_pair`).
        Nothing before `open` or `resume` gives the process its number. Never called in a
        trial's frames."""
        self._flush_words()
        self._settle_open()
        self._pair()

    def _settle_open(self) -> None:
        """**The `open` row's reading put in its row, once it has come** (`hostclock.Opening`;
        XC-930): never waiting for it, nor for `_clock_lock`, as `_pair`, and never after `end`. One
        that cannot be written leaves the row as it was first written, said once."""
        if self._opening is None or not self._clock_lock.acquire(blocking=False):
            return
        try:
            if (self.ended_wall_at is None and self._opening is not None
                    and self._opening.settle()):
                self._opening = None
        except OSError as failed:
            self._opening = None
            self._feed("warning", None, self.wall_now(),
                       f"what the clock program said as the session opened could not be written to "
                       f"the clock log ({hostclock.CLOCK}; {type(failed).__name__}: {failed}); its "
                       f"open row stands without it, and the session goes on")
        finally:
            self._clock_lock.release()

    def _pair(self) -> None:
        """**A `pair` row, when `hostclock.PAIR_EVERY_S` has passed** on the anchored clock since
        this process's last clock row (spec §3.3): never before its `open`, nor after `end`.

        **It never waits on chrony's subprocess, nor wl-clock's** (`hostclock.for_row("pair", ...)`): it
        takes the reading the background reader already holds while it is at most
        `hostclock.HELD_CHRONY_MAX_AGE_S` old, and otherwise reads the kernel, one system call (the
        whole-build review's I1; `sync.source` says which). A boundary is where a Stop and a manual reward are taken, in a run's
        paused passes and between runs (`_hold`, `_manual_reward`), and neither may wait on one
        (the plan's Global Constraints). Nor does it wait on `_clock_lock`: while `end` holds it
        for the `close`, the pair is left, and once `ended_wall_at` is set none is written."""
        if self._process is None:
            return
        if self.wall_now() - self._last_clock_row_at < hostclock.PAIR_EVERY_S:
            return
        if not self._clock_lock.acquire(blocking=False):
            return
        try:
            if self.ended_wall_at is None:
                self._write_clock_row("pair")
        finally:
            self._clock_lock.release()

    def _clock_row(self, kind: str, opened: float | None = None) -> None:
        """This process's `open` or `close` row (spec §3.3), under `_clock_lock`; none with no
        process number, a kiosk lane's (`open`)."""
        if self._process is None:
            return
        with self._clock_lock:
            self._write_clock_row(kind, opened)

    def _write_clock_row(self, kind: str, opened: float | None = None) -> None:
        """One row of `xcon/clock.jsonl` (`hostclock.write_row`), as this process's; the caller
        holds `_clock_lock`.

        **A failed write never stops a session** (the plan's Global Constraints): it is said once
        on the changes feed, as a `warning`, until a write succeeds again, and the next pair is
        due `PAIR_EVERY_S` after the try. The row itself is lost; its absence is the record."""
        try:
            if kind == "open":
                self._opening = hostclock.Opening(
                    self.directory, self._process, wall_now=self.wall_now,
                    host_time=self.host_time, opened=opened)
                self._last_clock_row_at = self._opening.at
            else:
                self._last_clock_row_at = hostclock.write_row(
                    self.directory, kind, self._process, wall_now=self.wall_now,
                    host_time=self.host_time,
                    opening=self._opening if kind == "close" else None)
        except OSError as failed:
            self._last_clock_row_at = self.wall_now()
            if not self._clock_unwritten:
                self._clock_unwritten = True
                self._feed(
                    "warning", None, self._last_clock_row_at,
                    f"the clock log ({hostclock.CLOCK}) could not be written "
                    f"({type(failed).__name__}: {failed}); its {kind} row is lost, and the "
                    f"session goes on",
                )
            return
        finally:
            if kind == "close":
                # Nothing is put in the log after its `close`, written or lost: the folder may be
                # handed over.
                self._opening = None
        self._clock_unwritten = False

    def _flush_words(self) -> None:
        """Write the word log's new rows (`codelog.Timed.flush`), as this process's.

        **A failed write never stops a session** (the plan's Global Constraints: lab time never
        refuses an animal's session). The words it took are held by the log and written first
        at the next flush that can; the failure is said once on the changes feed, as a
        `warning`, until a write succeeds again."""
        if self._process is None:
            return
        try:
            self._words.flush(self.directory, self._process)
        except OSError as failed:
            if not self._words_unwritten:
                self._words_unwritten = True
                self._feed(
                    "warning", None, self.wall_now(),
                    f"the word log ({codelog.WORDS}) could not be written "
                    f"({type(failed).__name__}: {failed}); its words are kept and written at "
                    f"the next boundary that can, and the session goes on",
                )
            return
        self._words_unwritten = False

    def run(
        self,
        run: RunSpec | None = None,
        *,
        preflight_rows: list | None = None,
        by: Actor | None = None,
        accepted=(),
    ) -> Census:
        """One run, start to end: `trials`, driven with `Turn.RUN` at every pass (the kiosk plan's
        Call 2), and its census. Everything a run does is `trials`'; see it for what each argument
        is and in what order a run checks, starts, plays and records.

        **A Ctrl-C between two passes is the loop's**: one that arrives here, after a pass gave
        back its boundary and before the next is sent, is thrown into the loop at that boundary
        (`throw`), where its handler names the operator's stop and the run's end row is written, as
        for one arriving inside the loop's own code. So is any other exception arriving here."""
        turns = self.trials(run, preflight_rows=preflight_rows, by=by, accepted=accepted)
        turn = None
        try:
            while True:
                turns.send(turn)
                turn = Turn.RUN
        except StopIteration as ended:
            return ended.value
        except BaseException as arrived:
            if turns.gi_frame is None:
                # The loop's own: it raised, and is over.
                raise
            # Arrived in this driver, the loop parked at a boundary: thrown in there, whose
            # handlers re-raise it.
            turns.throw(arrived)
            raise

    def trials(
        self,
        run: RunSpec | None = None,
        *,
        preflight_rows: list | None = None,
        by: Actor | None = None,
        accepted=(),
    ) -> Generator[int, Turn, Census]:
        """One run, **a pass at a time** (the kiosk plan's Call 2; the design's §5.2): open the
        in-session clock if nothing has, check, require the marks, then run, then record --
        **yielding at the top of each pass, before its drain**, the index of the trial that pass
        would run, and resumed with a `Turn`. It returns the run's census once `_ends`, a stop or
        the plan ends it. `run` drives it to the end; a kiosk resumes the lane of the animal at its
        screen, one pass at a time, the others parked where they yielded with everything the loop
        holds -- values, scheduler, staircase, staged edits -- untouched. **Nothing of a pass is
        done before the yield**, so a parked lane has drained nothing, applied nothing and asked
        nothing since its last trial.

        **A pass is `_boundary`, then the plan's own questions and the next trial drawn, then
        `_play`, then the trial's line.** The plan is asked and the trial drawn here; what every
        trial has, whoever chose it, is in those two.

        **`run` is `None` for the run the `SessionSpec` describes** -- `wlx run`'s one
        run, and every call written before sessions held several -- and a `RunSpec` for
        each of a `wlx taskd` session's (P4d-2b spec §6.1). `preflight_rows` are the
        pre-flight's items as `runs.jsonl` records them, with who acknowledged each
        unknown one (`preflight.rows`), and `by` who started the run; `wlx run` takes no
        pre-flight (the b3a-1 plan, decision 13) and names nobody as starting its run, and
        its start row says `null` for both. `accepted` are the warnings its start accepted
        (`Service._start`), written once both refusals pass.

        **In that order, and it is load-bearing.** A malformed task is refused before
        anything else happens, and a session whose welfare marks are missing is refused
        before its first frame, by `welfare.preflight` rather than by a second copy of
        the rule here. **What belongs to a run starts afresh only once both pass**, so a
        refused run leaves the last run's state, and its frames, as they were.
        """
        if self.opened_wall_at is None:
            self.open()
        if self.service and self.phase != "between_runs":
            raise RuntimeError(
                f"a service session runs only between runs, and this one is "
                f"{self.phase or 'not open'}: no run starts once the session has ended"
            )
        if self._record is None:
            raise RuntimeError(
                "session.run() called after session.end(): the session's record is "
                "closed with it, and a run would have nowhere to write"
            )
        implied = run is None
        if implied:
            run = RunSpec.of(self.spec)
        if self.spec.calibration is None:
            # The backstop for a caller that gives no calibration (the engine B plan, call 19);
            # since XC-352's E1 neither `wlx taskd` nor `wlx run` does.
            raise SystemExit(
                "task refused, session not started: no color calibration is loaded -- the "
                "rig's calibration record would not load -- so no run draws on this display "
                "(engine spec §7.1)"
            )
        # **With the parts its load read, each by its version** (the paradigms design §5.4, §5.9),
        # for the run's start row.
        loaded = _load_task_parts(Path(run.task))
        task = loaded.task
        # **A duplicate name** (the paradigms design §5.7): the backstop for `wlx run` and any
        # caller that took no pre-flight, which fails its task checks item on the same sentence.
        duplicates, _ = rig_findings(Path(run.task), loaded)
        if duplicates:
            raise SystemExit("task refused, session not started: "
                             + "; ".join(_printable(said) for said in duplicates))
        # **Each paradigm it declares, by its version now** (§5.9), for its start row: read once,
        # as the run starts, a paradigm the rig cannot read named with `None`.
        paradigms = paradigm_versions(Path(run.task), task)
        findings = check_task(task, self.allocation, geometry=self.spec.geometry,
                              calibration=self.spec.calibration,
                              deployment=self.spec.deployment,
                              frame_period=self.spec.frame_period)
        # **By the session's kind** (engine spec §19.2): a warning outside its kinds refuses,
        # here too, as the backstop for a caller that took no pre-flight.
        blocking = [f for f in findings if f.refuses(self.spec.session_kind)]
        if blocking:
            raise SystemExit(
                "task refused, session not started:\n"
                + "\n".join(f"  {_printable(f.code)}: {_printable(f.detail)}" for f in blocking)
            )
        # **A run's starting values never carry a reward setting** (REW-11 extended; the reward
        # structure's §6): a console's start, a kiosk assignment's values or `wlx run --set` -- a
        # preset or a value carried over -- giving one is refused before anything of the run is
        # numbered, strobed or written. A person sets it between trials (`set`); the pre-flight's
        # starting values item fails it first, as no setting the task declares.
        carried = [name for name in run.values if is_reward_setting(name)]
        if carried:
            raise SystemExit("task refused, run not started: " + "; ".join(
                f"{_printable(repr(name))} is {REWARD_SETTING_SAID}; a run's starting values never "
                f"carry one (REW-11)" for name in carried))
        if run.plan is not None and run.plan not in task.plans:
            # The backstop for a caller that took no pre-flight (engine build C2b), as above.
            raise SystemExit(
                f"task refused, session not started: the task declares no plan "
                f"{_printable(run.plan)}; its plans are "
                + (", ".join(_printable(name) for name in task.plans) or "none")
            )
        if run.start_block is not None:
            # **And the block it starts at** (the pop-out search build's Task 6): the backstop for a
            # caller that took no pre-flight, as above -- blocks given in code (a test's) by their
            # own names.
            found = None if run.plan is not None or not run.blocks else start_at(
                run.blocks, None, run.start_block)
            why = (unstarted(task, run.plan, run.start_block) if found is None
                   else f"its blocks {found}" if isinstance(found, str) else None)
            if why is not None:
                raise SystemExit(f"task refused, session not started: {_printable(why)}")
        # **A size the task pays that the animal's limits lack refuses the run before it starts**
        # (the reward structure's §8, item 10; the eye-calibration block's design §11): `wlx taskd`'s
        # pre-flight fails its `reward sizes` item first, asking a person for it, and `wlx run`
        # before its session opens; this is the backstop for any other caller, with the same
        # sentence (`preflight.reward_sizes`), before anything of the run is numbered or strobed.
        from wl_xcon import preflight as _preflight
        paid = _preflight.reward_sizes(task, self.welfare.bounds,
                                       self.spec.bounds_config or None)
        if paid.result == _preflight.FAIL:
            raise SystemExit(f"task refused, run not started: {_printable(paid.said)}")
        # **A resumed session's first run goes on from the run its process stopped in** (the
        # pop-out search build's Task 6; the plan's Review Focus 4), where it plays the same task
        # and plan (`_going_on`): at that run's stage, its staircase where its last step left it,
        # its pool, and a suggestion standing still standing. Its pool is the run's own value.
        going = self._going_on(task, run.plan, run.start_block)
        self.welfare.preflight(self.wall_now())
        # **The task's own starting values, under the run's** (P4d-2b spec §6.2:
        # "Starting values are the task's own"; S8 §3.4's task layer; the b3a-2 plan,
        # decision 1): each declared `Param.start` that the run was not given, merged below.
        # A kiosk's lane starts no settle: it strobes no fixation, and is not offered it (`_take`).
        starts = {param.name: param.start for param in task.params if param.start is not None
                  and (self.spec.lane is None or param.name != FIXATION_SETTLE)}
        # **A calibration block gives each dot's place itself** (`calblock.places`; the block's
        # Task 8), so no one types one: the dot straight ahead stands in for a start.
        if calblock.is_block(task):
            starts = {**calblock.places(task), **starts}
        given = dict(run.values)
        if going is not None and task.pool is not None:
            given[task.pool.setting] = going.pool
        # **A starting luminance the panel cannot show its color set at starts at the panel's
        # reachable top** (`check.in_reach`; the PI, 2026-11-20, from his try-out, "Start at
        # the brightest it can, warn"; his "warnings over refusals"): the value the run starts at
        # is the run's own, recorded as its start (the start row's `layers` and `resolved`, each
        # line's `params`). Its warning is the pre-flight's to ask (`Service._preflight`, accepted
        # with the run's warnings, written below) and `wlx run`'s flag's to accept. One no value
        # its setting allows shows refuses the run below.
        reached, _, unreachable = in_reach(task, {**starts, **given}, self.spec.calibration)
        given.update(reached)
        # **A place with no value refuses the run before it starts** (XC-415; the PI, 2026-10-30,
        # "Refuse to start": "A stimulus that cannot be drawn is a case where the run cannot
        # proceed"): a setting placing a window, a stimulus, an update or an array's objects, or
        # sizing a window, that the run's values and the condition playing it leave without one
        # (`check.unplaced`), in the structures the run plays (a plain run's default alone).
        # `wlx taskd`'s pre-flight refuses it first (`preflight.values`), and `wlx run` before its
        # session opens; this is the backstop for any other caller.
        plain = run.plan is None and not run.blocks
        unset = unplaced(task, {**starts, **given}, None if plain else self._plan(run, task).blocks)
        # **And a pool naming no pairing** (`check.unpooled`; the pop-out search build's Task 5):
        # its trials would have nothing to draw. **And a luminance the panel cannot show its color
        # set at, at any value its setting allows** (`check.in_reach`; XC-494): its first
        # trial could not be drawn.
        unset += unpooled(task, {**starts, **given})
        # Each named by its setting (the re-review's N4), as the pre-flight names it.
        unset += [(name, f"{name!r}: {said}") for name, said in unreachable]
        if unset:
            raise SystemExit("task refused, run not started: "
                             + "; ".join(_printable(said) for _, said in unset))
        # **Every value the run can record, tried in the record's writer before it starts**
        # (REC-27; the appearance-record review's M2): one the record refuses faults the run
        # here, before it is numbered, strobed or written -- `Service._run`'s "the run did not
        # start" -- never at a row written after a trial rewarded, whose fluid no line would hold.
        refused = self._unwritable(task, run, {**starts, **given})
        if refused is not None:
            raise TypeError(refused)
        # **No trial no animal can get right, at the run's own values** (engine build C3's spec §9;
        # the PI, 2026-10-30, Q10, "Refuse in file and live"; the outline review's I-5): the load
        # judged the task's starting values (`check._impossible_faults`), and the run's own -- a
        # console's start, `wlx run --set` -- are judged here, over every block the run plays,
        # as the backstop for a caller that took no pre-flight, refusing as the blocking findings
        # above do, before anything of the run is numbered, strobed or written. `wlx run` judges
        # the same first, before its session opens and its departure is marked (`cli.main`); this
        # is the backstop for its other callers.
        impossible_now = [f for f in impossible(task, self._plan(run, task).blocks,
                                                {**starts, **given})
                          if f.refuses(self.spec.session_kind)]
        if impossible_now:
            raise SystemExit(
                "task refused, session not started: its starting values leave trials no animal "
                "can get right:\n"
                + "\n".join(f"  {_printable(f.code)}: {_printable(f.detail)}"
                            for f in impossible_now)
            )
        # **Its sizes, built once as its first trial's table would be** (the reward structure's
        # §8 and §10; its plan's Task 6): a size with no maximum, or one past the pump's 15 doses
        # at a kiosk's calibration, refuses the run here, as the pre-flight's task checks item does
        # (`preflight.task`), the backstop for a caller that took none. Every declared size is
        # built whatever the pick, so the default's stands for it.
        declared = rewards_of(task)
        # **The settings a person set for this task, in earlier runs of it** (the PI's ruling R-D,
        # 2026-12-21): a different task starts from its own.
        opening = self.reward_settings({**starts, **given}, task=task)
        try:
            opened_with = _sizes.build(declared, opening, self.welfare.bounds,
                                       _rules.Pick(declared.default, _rules.DEFAULT),
                                       ml_per_dose=self.ml_per_dose())
        except ValueError as refused:
            raise SystemExit(
                f"task refused, session not started: {_printable(str(refused))}") from None
        # **The display the run's frames are paced on** (build E's Task 6): its mode read and, for
        # one that draws, the run's setup given it (`display.Client.begin`), after every refusal
        # above and before anything of the run is numbered, strobed or written, so a display that is
        # not there refuses the run here with its sentence, never a trial later. Its reports are
        # read into a buffer holding its whole ring, made now (`_display_read`).
        client = self.display
        try:
            mode = client.mode()
            # **A display at another rate than the session's frames are paced at refuses the run**
            # (build E's whole-build review, I2), as a person's resume is refused in a run (Call 7):
            # every duration of the run is turned into frames at the session's frame period, which
            # cannot change under it, so a display restarted at another rate between runs would pace
            # each trial at that rate and record it at this one.
            paced = 1000 / self.spec.frame_period
            if abs(mode.refresh_mhz - paced) > REFRESH_WITHIN * paced:
                raise SystemExit(
                    "task refused, session not started: "
                    + _other_rate(mode.refresh_mhz, paced, "this session's", "the rate it opened on")
                    + ", so the run does not start at another rate: end the session, or bring the "
                      f"display back at {paced / 1000:g} Hz")
            if client.wants_screens:
                if self.display_setup is None:
                    raise SystemExit(
                        "task refused, session not started: the display draws the session's "
                        "screens, and no setup (viewports, calibration, patches) was given for it")
                client.begin(self.display_setup)
        except (_shm.RegionRefused, _shm.Unsupported, _display.Unwired) as refused:
            raise SystemExit(
                f"task refused, session not started: {_printable(str(refused))}") from None
        self._display_mode = mode
        self._reports = _shm.ReportBuffer(_shm.ring_len_for(mode.refresh_mhz))
        self._late_last_trial = self._unread_last_trial = self._missed_last_trial = 0
        # A restart before this run is no trial's: the feed says those found between its trials.
        self._restarts_seen = client.restarts
        # **What the start accepted, written as the run starts** (engine spec §19.3; the
        # engine B plan, call 23): after both refusals above, so a refused run leaves no row of
        # a warning accepted for it, and before the run's numbers are taken, so a fault here is
        # `Service._run`'s "the run did not start", never the service's end.
        if accepted:
            self.accept(accepted, by=by, how="start",
                        run=0 if self.run_index is None else self.run_index + 1)

        # **A run of its own** (the b3a-1 plan, decision 2): what belongs to a run
        # starts afresh; the session's welfare, clocks, record, feeds and bounded
        # config go on. A change staged before `run()` is not dropped here: it applies
        # at this run's first boundary, as a live write always has.
        self._take(task)
        # **The run reads and sets its task's reward settings** (the PI's ruling R-D, 2026-12-21),
        # taken as the run is, so a start refused before here leaves the last run's in force.
        self._rewarded = self._rewarded_by.setdefault(content_hash(task), {})
        self._run = run
        # **The run's description for the setting drawings is made at its first frame** (the
        # setting drawings plan's Task 6; `_publish`, `_describe`), between trials, never in one.
        self._describe_due = True
        # The starting values under the run's (`starts`, `given`, above). `wlx run`'s one run
        # fills its spec's own dict, as its values always were (`RunSpec.of`).
        if implied:
            for name, start in starts.items():
                self.spec.values.setdefault(name, start)
            # And a luminance brought within the panel's reach (`reached`, above).
            self.spec.values.update(reached)
        else:
            self.spec.values = {**starts, **given}
        # **Tokens the run before held, never paid out, are lost as this one starts** (item T5; the
        # PI's ruling of 2026-12-20, `_lose_held`), under that run's number -- **unless this run is
        # that run going on after its process stopped** (`_same_run_again`; the final review's I-1):
        # then they are its bank's, carried below (`tokens_from`), and no row says them lost.
        held_over = None
        if (isinstance(self.bank, _tokens.HeldAfterRestart) and self.bank.held
                and _same_run_again(self._last_run, task, run.plan, run.start_block)):
            held_over, self.bank = self.bank.balance, None
        self._lose_held(f"run {1 if self.run_index is None else self.run_index + 2} started")
        self.run_index = 0 if self.run_index is None else self.run_index + 1
        levels = self._levels
        # **The task by its declared name** (the paradigms design §5.9), its file's stem for a task
        # declaring none: the session's levels, each trial's start line and the start row name it,
        # so a task file renamed under one name is one task.
        named = _named(task, run.task)
        levels.start_run(named)
        # **The run's escape, computed before anything of the run is strobed or
        # written** (XC-205; session-levels spec §4), as a block's and a trial's are:
        # wl-preproc's `RUN_START` with the run's `run_in_session` and its task's own code
        # (`Task.code`; the paradigms design §5.10), 0 for a task declaring none. A number it
        # cannot frame raises here, ahead of the stream and of the run's start row.
        run_words = words_for_run(
            levels.runs if self.wire_number is None else self.wire_number("run", levels.runs),
            task.code)
        self.stopped_because, self.stop_kind = "", None
        self.paused_at = None
        self.system_paused = False
        self._display_failed = False
        self.scheduled_stop = None
        self._recent.clear()
        self.preflight = None
        self.question = None
        # The settings edited live in this run, which win over a condition's (engine spec §14.7).
        self._edited = frozenset()
        self._unresolved_said = frozenset()
        # The run's own values, before any live edit, which of them the run was given, and no draw
        # changed live (engine build C3).
        self._run_values = {**starts, **given}
        self._given = frozenset(given)
        self._eased_now = ()
        self._ranges = {}
        # No person's draw (the console settings build), and no change in force (schema 23).
        self._forms, self._form_ids = {}, {}
        self._applied, self._in_force_cids, self._withdrawn_cids = {}, {}, []
        # No trial's draws kept for a repeat, and every prepared list at its first place (engine
        # build C3).
        self._kept = {}
        self._listed = {}
        # No block's staircase has run yet (the pop-out search build): each starts as its block
        # opens (`_climbing`). And the rig has suggested nothing in this run.
        self._climb = self._climb_block = self._climb_stage = None
        self._left, self._handed = {}, {}
        self._suggested, self._suggestions = None, {}
        # Training on, as every run starts (the console settings design's §8; XC-513's "a run
        # starts on"), with no stage to rejoin from a full task.
        self._shaped, self._rejoin, self._stage_spent = "on", None, 0.0
        # Nor offered to widen its pool, which it has not looked at yet, nor paired a trial.
        self._widening, self._pool_was, self._paired = None, None, {}
        # Nor drawn a trial's special kind, nor a target's place.
        self._specials, self._placed = {}, {}
        # Each color set's luminances realized and written in this run (`_realize`).
        self._lights, self._realized_at = color_set_lights(task), set()
        self._reaching = frozenset()
        self._laid = None
        # Only a resumed session's first run may go on from the run its process stopped in.
        went_from, self._last_run = self._last_run, None
        self.carried_on = None
        # A restart's run goes on from the run its process stopped in: its block's count, and a
        # staff member's scheduled stop (the PI, 2026-12-07; `_with_its_process`).
        restarted = went_from if _with_its_process(went_from) else None
        # Nothing has varied in a block of this run yet, and no line is counted (engine build C3).
        self._varied = {}
        self._tallies = {}
        # The moments a revert can go back to, the run's start first, and the change ids that are
        # this run's own: those given from here (engine build C3's spec §8).
        self._moments = [Moment(0, self.wall_now(), "the run's start", {}, {})]
        self._change_at_start = self._change
        # The settings the task places a direction by: a value drawn for one is written from 0
        # to 360 (the PI, 2026-10-30, "0 to 360 in both repos"; engine build C3's call 11).
        turned = variation.directions(task)

        # Counted by each condition's structure's table (engine spec §16.1; engine build C2a; each
        # condition naming its structure since C2b), which a block's own replaces.
        plan = self._played = self._plan(run, task)
        # **At the block its start names** (the pop-out search build's Task 6; its design §3.6,
        # "the trainer picks"), else where the run it goes on from stopped, else at the first.
        start = 0
        if run.start_block is not None:
            start = start_at(plan.blocks, plan.order, run.start_block)
        elif going is not None:
            start = going.position
        scheduler = Scheduler(
            blocks=plan.blocks, seed=run.seed, counting=task.trial.counting,
            countings={name: structure.counting for name, structure in task.structures.items()},
            order=plan.order, start=start,
            # A criterion or a fall-back naming a setting reads it live (`task.rule_at`).
            values=lambda: self.spec.values, params=self._params(),
        )
        if going is not None:
            # The stage's staircase as that run's last step left it, the block it is open in this
            # run's first (`_climbing`); its bars judged again; the suggestions still standing.
            self._climb_block, self._climb = 0, going.climb
            self._climb_stage, self._left = going.stage, dict(going.left)
            self._suggested, self._widening = _carried(task, going, scheduler)
            for offered in (self._suggested, self._widening):
                if offered is not None:
                    self._suggestions[offered.change] = offered
            if restarted is not None:
                # **Its block's count goes on** (the PI, 2026-12-07, asked in the UI: "40 trials
                # done before the crash leaves 60 after"): the trials the stopped run played in the
                # stage since it entered it, counted toward the stage again (`Scheduler.carry`).
                # Through every restart before it, too (`_stage_carry`; the re-review, I3).
                scheduler.carry(_stage_carry(restarted, going.stage))
        # **The rules go on with it** (`rewardrules.carry`; the reward structure plan's Task 13, its
        # Review Focus 3): a run that goes on from the run its process stopped in draws its chances
        # by that run's seed and number, counts its streak and paid trials on from that run's
        # lines, and runs its clock on from that run's last line, the last paid timed pick with it,
        # so it pays what the stopped run would have paid. A record it cannot read back starts its
        # rules afresh, said on the changes feed; every other run starts them afresh.
        rules_carried = None
        # **Any run that goes on from the run its process stopped in** (the final review's I-9,
        # closing XC-809): a plain run's and a kiosk lane's as a plan's (`_same_run_again`).
        same = restarted is not None and _same_run_again(restarted, task, run.plan,
                                                         run.start_block)
        if same:
            try:
                rules_carried = _rules.carry(restarted.start, restarted.lines,
                                             task.trial.counting, _counted_by(task, plan))
            except (KeyError, TypeError, ValueError) as unread:
                self._feed("warning", None, self.wall_now(),
                           f"the stopped run's reward rules could not be read back ({unread}); "
                           f"this run's streak, schedule and chances start afresh")
        # **And its token bank** (the token design's §10, item T6; the reward structure plan's Task
        # 16): a run that goes on from the run its process stopped in starts its balance, and its
        # count of completed trials for the every-N exchange, where that run's record left them
        # (`resume.bank_carried`), never at zero; every other run of a token task at zero. Written
        # on its start row (`resume.TOKENS_KEY`), so a second restart carries on.
        tokens_from = None
        if task.tokens is not None:
            tokens_from = (_resume.bank_carried(restarted) if same else _resume.BankCarried(0, 0))
            if same and held_over is not None:
                # The tokens held for it since the restart, less any paid out since (the final
                # review's I-1): what the run goes on with.
                tokens_from = _resume.BankCarried(held_over, tokens_from.completed)
        if rules_carried is None:
            self._rules_seed, self._rules_run, self._rules_from_s = run.seed, self.run_index, 0.0
        else:
            self._rules_seed, self._rules_run = rules_carried.seed, rules_carried.run
            self._rules_from_s = rules_carried.run_s
        self._run_from = self._block_from = self._elapsed
        make_world = (self.world if self.world is not None
                      else self.run_world(run) if self.run_world is not None
                      else self._agent(run))
        # **Whether the next trial waits for a page's pointer** (`pointer.Worlds.waiting`; demo
        # mode's Task 10, every trial since the whole-build review's I3): asked of a demo's worlds
        # alone, at the boundary before each trial; and whether the feed has said so this wait.
        awaits = getattr(make_world, "waiting", None)
        awaited = False
        # **A session with gaze** (`_gaze_facts`; the eye-calibration block's Task 8): its eye maps,
        # made at its first such run (`_eye_maps_ready`); a run of the calibration block played by
        # its own pass (`_calibrate`; the plan's Call 6), never in a kiosk lane (Call 11); and any
        # other run's gaze worlds given the map in force and the eyes the tasks use, its starting
        # without a calibration this session, or on a poor map, warned of and accepted by name.
        self._tracker_reads = calblock.is_block(task) or _reads_gaze(task)
        facts = self._gaze_facts(make_world)
        calibrating = False
        self._gazing = facts is not None
        # Nothing held for the dots of an earlier run that never came back from them (a fault, a
        # Ctrl-C): a command for that run is not carried into this one.
        self._after_dots = []
        if self._aside_due is not None:
            # Asked for in a run that ended before its block was open again: not carried over.
            self._aside_due = None
            self._feed("eye", None, self.wall_now(),
                       "the rerun of the dots asked for in the last run ended with it before it "
                       "could step aside, so it is let go; ask for it again in this run")
        # The worlds as given, for a rerun's dots stepped aside into (`_step_aside`), which take the
        # map in force and every eye it maps, never the tasks' wrapping below.
        worlds_given = make_world
        if facts is not None:
            self._eye_maps_ready(facts)
            calibrating = self.spec.lane is None and calblock.is_block(task)
            if self._eyes is not None and self._eyes.settled:
                self._eyes.new_trial()
            # Drift is measured on a task's trials alone, never on the block's dots (`_drift_after`).
            self._drift_measured = (not calibrating and _drift.central(
                task.structures[task.default], self.spec.values, self.drift.settings))
            if not calibrating:
                worlds = make_world
                gaze_read = _reads_gaze(task)

                def make_world(trial, values, index, _worlds=worlds):
                    mapping, rule = self.eyemaps.current, self._eye_rule()
                    if gaze_read:
                        self._no_eye_warned(run.task, rule)
                    world = _worlds(trial, values, index, mapping=mapping,
                                    eyes=self._eyes_for(rule))
                    self._drift_watch(trial, values, world, mapping, rule)
                    return world

                warned = self._eye_warnings(run.task, task, run.values)
                if warned:
                    self.accept(warned, by=by, how="start", run=self.run_index)
                    for entry in warned:
                        self._feed("warning", None, self.wall_now(), f"{entry.code}: {entry.detail}")
        tally = Tally()
        self.blocks_run = [scheduler.block.name]
        record = self._record
        start_code, end_code = self._run_codes
        record.run_row(
            "start",
            self.run_index,
            self.wall_now(),
            # **The task by its declared name, and the path it was given beside it** (the
            # paradigms design §3.5, §5.9; told to wl-preproc, which reads `task` as the declared
            # name where `task_file` is present): `task` held the path until then, so every new
            # start row writes `task_file`, and its presence marks the new form.
            task=named,
            task_file=run.task,
            # The code its escapes strobe (§5.10), 0 for a task declaring none, so the record says
            # it without the neural stream.
            task_code=task.code,
            # **Its paradigms as the version that ran declared them** (§5.9: a home may move in a
            # later version, and wl.works shows a run under the home it recorded).
            paradigm_home=task.home or None,
            paradigm_also_in=list(task.also_in),
            # **The config it started from** (§5.8), attached by `Service._start_from_config` after
            # `_start`, its settings as read then, and each setting the run starts away from them; all
            # three null for a run started on the task's own values -- "no config", never
            # "unknown" (§5.9).
            config=None if run.config is None else run.config.name,
            config_settings=None if run.config is None else dict(run.config.settings),
            config_changed=(None if run.config is None else
                            config_changed(task.params, run.config.settings, self.spec.values)),
            # The calibration it ran against (the engine B plan, call 26): `config.json`
            # keeps the one the session opened with, and a resume after the rig's changed
            # is not refused.
            calibration=self.spec.calibration.id,
            allocation=self.spec.allocation,
            # The task by its content, never its path (XC-288 §4.4); the allocation is still
            # named by its path (XC-178). **And the config's, each paradigm's and each part's**
            # (§5.3, §5.9): a paradigm the rig cannot read is named with `None`, and a part only
            # another part imported is among the parts.
            versions={"task": content_hash(task), "allocation": self.spec.allocation,
                      "config": None if run.config is None else run.config.version,
                      "paradigms": paradigms, "parts": dict(loaded.parts)},
            # **Which wl-xcon runs it** (XC-340), as this process found itself at its start: a
            # session resumed by another says so here, on every run it starts.
            software=_software.taken().as_record(),
            # **The plan it plays, by its name in the task** (engine build C2b), whose content hash
            # is above; a planned run's lengths are its plan's, so it records no trial count.
            plan=run.plan,
            # **The block it started at** (the pop-out search build's Task 6; wl-preproc accepted
            # it, "absent or null means the first"): the one its start named, or the stage the run
            # it goes on from stopped in.
            start_block=(run.start_block if run.start_block is not None
                         else None if going is None else going.stage),
            # **And as declared** (the plan's science review, I4), in the form the content hash
            # reads it, so the record tells a balanced plan from a random one by itself: the
            # task's plan, its factorials unexpanded (engine build C3), never the plan played.
            plan_form=None if run.plan is None else canonical(task.plans[run.plan]),
            # **What the task draws, as declared, every field** (engine build C3's spec §10; its
            # call 12, which revises the spec's "in the hash's form"): a normal's cut filled from
            # its setting's range, a direction's places from 0 to 360; `None` where it draws
            # nothing. A block's draws and a condition's own ranges are in `plan_form`.
            draws=None if not task.draws else {
                name: variation.recorded(drawn, self._declared.get(name), direction=name in turned)
                for name, drawn in task.draws.items()
            },
            # **And the conditions each block's factors made** (the spec's §4; pitfall P20), so
            # the record needs no task file to name them.
            generated=_generated(
                task.plans[run.plan].blocks if run.plan is not None else run.blocks or [],
                self._declared, turned),
            # **Each color set it declares, defined once** (the pop-out search build's final
            # fixes; told to wl-preproc first): every line names a color-set light's set by name.
            color_sets=self._color_sets_at_start(task),
            # **Each special kind it declares** (the pop-out revision's Task 3; wl-preproc accepted
            # it, 2026-11-19, XC-543): the setting its percentage is read from and the structure it
            # plays, by kind; null for a task declaring none. Each trial's percentages are in its
            # `params`. The row's keys are written sorted, so the declared order the draw
            # cumulates in (`_special`) is the task's, which `versions` names by its content.
            specials=(None if not task.specials else {
                special.kind: {"share": special.share.name, "structure": special.structure}
                for special in task.specials}),
            # **Which settings are directions** (the plan's science review, M-4): each is an
            # angle written from 0 to 360, so a reader takes circular statistics of it -- a draw
            # from -45 to 45 sits near 0 and near 360, and a plain mean of it reads 180.
            directions=sorted(turned),
            # **Each stage's staircase value as the run starts remembering it** (the PI,
            # 2026-11-08, "Pick up where it left"; the re-review 2, I-2): a training progression's
            # run that goes on from a stopped one starts with the stages that run had left, so a
            # second crash keeps them (`went_on` seeds from it); null for a plan of any other order.
            left=(dict(self._left)
                  if isinstance(getattr(plan, "order", None), ByCriterion) else None),
            trials=None if run.plan is not None else run.trials,
            seed=run.seed,
            blocks=(None if run.plan is None and not run.blocks
                    else [block.name for block in plan.blocks]),
            layers={"task": starts, "run": given},
            resolved=dict(self.spec.values),
            # The welfare-bounded values it starts with -- a reward size set in an
            # earlier run of this session carries into this one (Question 1, PI).
            bounded={
                name: ceiling.value
                for name, ceiling in self.spec.bounds.ceilings.items()
                if name != OUT_OF_CAGE
            },
            preflight=preflight_rows,
            by=by,
            # Whether the allocation's own `RUN_START` code (4135) went out, and only
            # that: wl-preproc's run escape opens the run either way (XC-205).
            strobed=start_code is not None,
            run_in_session=levels.runs,
            run_in_task=levels.task_runs[levels.task],
            task_in_session=levels.order[levels.task],
            # **Its reward declaration, every size and rule as it starts** (the reward structure's
            # §13; its plan's Task 9), from the build above, so the record needs no task file.
            rewards=_rewards_declared(declared, opened_with, opening, self.welfare.bounds),
            # **What its rules carried from the run it went on from** (`rewardrules.Carried`; the
            # plan's Task 13), on that run's start row alone, so a second restart carries on.
            **({} if rules_carried is None
               else {_rules.CARRIED_KEY: rules_carried.as_record()}),
            **({} if tokens_from is None else {_resume.TOKENS_KEY: tokens_from.as_record()}),
            # **Its token declaration** (the token design's §10; the plan's Task 18): the rules,
            # triggers, exchange, look, maximum balance, debt and warning as the task declares
            # them, every field written, so the record needs no task file; the numbers in force
            # are each trial's (`resolved`, a line's `params` and the reward settings).
            **({} if task.tokens is None
               else {"tokens": canonical(task.tokens, every_field=True)}),
        )
        self._tally = tally
        # **The rules' counts start afresh with the run** (`rewardrules.Tally`; the reward
        # structure's §6), each trial counted by its own counting table as it ends.
        paid_count = self._paid_count = _rules.Tally(task.trial.counting)
        self._last_timed_pick_s = None
        if rules_carried is not None:
            paid_count.paid_in_row = rules_carried.paid_in_row
            paid_count.paid_trials = rules_carried.paid_trials
            self._last_timed_pick_s = rules_carried.last_timed_pick_s
        # The pour wait's seconds start afresh with the run (`_await_pour`): a wait before the run
        # began is no trial's.
        self._pour_waited = 0.0
        self.table = self.pick = None
        if isinstance(self.rig, Rig):
            self.rig.table = None
        # **The run's token bank** (`tokens.Bank`; the token design's §5): a run of a task declaring
        # tokens starts at zero, whatever the run before it left (lost as that run ended) -- but a
        # run going on from one its process stopped in, at that run's (`tokens_from`) -- and its
        # rig keeps it for the `Token`s its trials take (`Rig.token`, a kiosk lane's own). A run of
        # one declaring none has none, and a `Token` reaching its rig is refused.
        self.bank = (None if task.tokens is None
                     else _tokens.Bank(task.tokens, {**self.spec.values, **self.reward_settings()}))
        if hasattr(self.rig, "bank"):
            self.rig.bank = self.bank
        self._tokens_completed = 0
        self._exchange_owed = None
        if self.bank is not None and tokens_from is not None:
            self.bank.restore(tokens_from.balance)
            self._tokens_completed = tokens_from.completed
        # **The hand tokens given between runs** (the token design's §9; the plan's Task 17): this
        # run takes them as it starts, before its first trial, or drops them, said.
        self._tokens_from_waiting()
        # **The sizes this run uses** (`sizes_used`; the reward structure's §11): every size its
        # first table holds, by the declaration that pays it, the last run's from now on.
        self._sizes_last = {name: declared for name in opened_with.sizes}
        self._sizes_runs.update(self._sizes_last)
        self._scheduler = scheduler
        self._index = 0
        self.phase = "running"
        carried_stop = None
        if restarted is not None:
            try:
                carried_stop = _stop_left(restarted)
            except (KeyError, TypeError, ValueError) as unread:
                # A row it cannot read back holds nothing and refuses nothing (the rule for a
                # record read back), and the feed says so: a person sets the stop again.
                self._feed("schedule", None, self.wall_now(),
                           f"a scheduled stop set before the restart could not be read back "
                           f"({type(unread).__name__}: {unread}), so none is held; set it again")
        if carried_stop is not None:
            # **A staff member's scheduled stop survives the restart** (the PI, 2026-12-07, asked
            # in the UI; `_stop_left`), held again as `_schedule` holds one -- its `schedule` row
            # written again in this run, so a second restart finds it -- and asked by `_ends` from
            # this run's first boundary: one that fell due while the process was down ends it there.
            self.scheduled_stop = carried_stop
            stop, target, set_by, said = carried_stop
            self._control("schedule", set_by,
                          f"scheduled stop {said}, set before the restart, held again", 0,
                          stop=stop, target=target, said=said, replaced=None, carried=True)
        if going is not None:
            # Said on the changes feed, as the run starts, with what it comes back with.
            standing = [offered for offered in (self._suggested, self._widening)
                        if offered is not None]
            self._feed("resumed", None, self.wall_now(),
                       "this run " + _went_from(went_from, self.spec.subject)[3:]
                       + _went_said(task, going, standing=standing))
        elif restarted is not None and run.start_block is None and self.spec.lane is None:
            # **A rig's run whose task file changed while it was down starts afresh, saying why**
            # (`carry_dropped`; the PI, 2026-12-07): a kiosk lane's is said by its kiosk.
            dropped = carry_dropped(restarted, task, run.plan, Path(run.task).name,
                                    starts="this run starts", at=None, down="wlx taskd",
                                    stop="stop the run")
            if dropped is not None:
                self._feed("warning", None, self.wall_now(), dropped)
        #: Whether the allocation's own `RUN_END` code (4136) went out: only on an
        #: ending by design, and only when the allocation has one. wl-preproc's
        #: `RUN_END` marker (4, XC-205) goes out on every ending by design and is not
        #: what this records. The end row's `strobed`.
        ended_strobed = False
        #: Whether its generator was closed from outside (`GeneratorExit`: the collector's, or a
        #: closer's -- `close_run` says why first): only then is an end with no reason no defect.
        closed_outside = False
        #: Why the run ended `completed` (`END_REASONS`), for its end row; `None` otherwise.
        end_reason = None
        # **The per-frame mark check** (P4d-2b spec §5.1), handed to `run_trial` as
        # its one per-frame hook. Bound once, here, so each frame is two calls and a
        # test on a small integer; `_stamp` runs only when a signal arrived.
        signal, stamp = self.link.mark_signal, self._stamp
        also = self.each_frame_also
        # **And where the eyes are now, for the console** (`_gaze_now`; the eye-calibration block's
        # Task 12), in a run with gaze on a rig, never a kiosk lane's: after the mark's stamp.
        gaze = self._gaze_now if facts is not None and self.spec.lane is None else None
        if gaze is not None:
            self._gaze_every = max(1, math.ceil(_link.GAZE_EVERY_S / self.spec.frame_period
                                                - 1e-9))

        if also is None and gaze is None:
            def each_frame(frame: int) -> None:
                mark = signal()
                if mark:
                    stamp(mark, frame)
        elif also is None:
            def each_frame(frame: int) -> None:
                mark = signal()
                if mark:
                    stamp(mark, frame)
                gaze(frame)
        else:
            def each_frame(frame: int) -> None:
                # **And the kiosk's** (`each_frame_also`; the kiosk plan's Call 3), after the
                # mark's stamp, so a mark of the frame a trial ends on is stamped.
                mark = signal()
                if mark:
                    stamp(mark, frame)
                also(frame)

        try:
            # **Bound before the run's first emit** (the run-markers final review, item
            # 2): both handlers below call `publish`, so a card fault or a Ctrl-C on 4135
            # or on the run escape's words would otherwise raise `UnboundLocalError` from
            # the handler, chained to the real exception, with no frame naming the stop.
            index = 0
            # The trial's place in its session, run and block, taken as it starts (`begin`).
            position = None

            def publish() -> None:
                """Telemetry for the current boundary, to whoever is attached.

                Called at the top of every pass, and **again** immediately after a
                natural stop (a welfare ceiling, or every block finished) sets
                `stopped_because` -- so the last frame a session ever publishes
                always names the real reason, on every stop path alike. A
                console-issued `Stop` needs no second call: `_command` sets
                `stopped_because` before this runs, so the top-of-pass call already
                carries it. S9's "Written for a stranger" requirement says an error
                that requires knowing the design to interpret is a bug and abort
                reasons must be self-explanatory; a console that watched the stream
                simply go quiet on the out-of-cage ceiling would have neither.
                The extra frame this costs on a natural stop is free: telemetry is
                lossy and latest-wins by design (S9a §9), so nothing downstream cares
                that two frames share a `trial_index`.

                **And the rig's own resume** (build E's Call 6): on a pause the rig made when its
                display died, each pass asks whether the display is back in the session's mode, and
                resumes the session as `SYSTEM_DISPLAY` when it is (`_display_resume`), before the
                frame, so the frame says it. Here, in the paused loop's per-pass callback, so the
                welfare-listed `_hold` keeps its code; `_hold` then asks `_ends` as on every pass,
                and returns, the pause over, to the top of the loop.
                """
                self._display_resume(index)
                if self.tracker is not None:
                    self.tracker.turn(self.run_index, index, between_runs=False)
                    self.tracker_said()
                self._index = index
                self._publish()

            if start_code is not None:
                self.card.emit(start_code)
            # **wl-preproc's run escape, unbroken, right after the allocation's
            # `RUN_START`** (XC-205; session-levels spec §4: `RUN_START`, then each
            # block, its trials and its `BLOCK_END`, then `RUN_END`). Sent whether or
            # not the allocation has that code: the escape is wl-preproc's framework
            # code, not the allocation's. Nothing goes out between its four words on any
            # path the loop takes; a card fault, a Ctrl-C, a SIGTERM or a crash between
            # them cuts it short, as it does a block's or a trial's (XC-199).
            for word in run_words:
                self.card.emit(word)

            def publish_at(at: int) -> None:
                """`publish` for the boundary before trial `at` (`_calibrate`)."""
                nonlocal index
                index = at
                publish()

            def said_end(reason: str, to: str) -> None:
                """**One line on the changes feed as the plan moves to another block** (the plan's
                science review, I2: "S2 -> S1: 8 of last 20 right"): from which block to which, and
                why, with its numbers -- asked before the block is left, whose counts say it. A
                block the run ends with is said by the run's stop reason; a person's move by its
                own line (`_move`)."""
                self._feed("block", None, self.wall_now(),
                           f"{scheduler.block.name} → {to}: {scheduler.because(reason)}")

            def begin() -> tuple[Position, tuple]:
                """**The next trial's number taken and its block's words framed** (`_play`'s `begin`),
                once the trial's world is made and before anything of it is written or strobed. Its
                `position` is kept for its line."""
                nonlocal position
                if self.next_index is not None:
                    # **A lane's trial takes its number from the kiosk's one counter** (the
                    # design's §5.7; the kiosk plan's Task 4), here, as it starts, so the numbers
                    # in the one recording are unique across every lane. One not above this lane's
                    # last would number two trials alike, and raises, before anything is strobed.
                    number = self.next_index()
                    if number <= levels.trials:
                        raise RuntimeError(
                            f"the kiosk gave trial number {number}, not above this lane's last, "
                            f"{levels.trials}: a trial number is one trial's in the recording")
                    levels.trials = number - 1
                position, opened = levels.start_trial()
                if opened:
                    # The block's number in the stream, for its end-row entry (the engine C2b plan's
                    # engineering review, I4): only a block that runs a trial takes one.
                    scheduler.in_session = position.block_in_session
                # **Every word this boundary strobes is computed first** (XC-155): a
                # value that cannot be framed raises here, ahead of the stream, never
                # leaving a block or a trial opened without its number.
                words = (
                    words_for_block(
                        position.block_in_session if self.wire_number is None
                        else self.wire_number("block", position.block_in_session),
                        # Its task's own code (`Task.code`; the paradigms design §5.10), 0 for a
                        # task declaring none; a calibration block's among them.
                        task.code)
                    if opened
                    else ()
                )
                return position, words

            def sized(position: Position) -> None:
                """**The drawn trial's size table** (`_play`'s `sized`; the reward structure's §6 and
                §10; its plan's Task 6): the rule's pick for this trial, and every size it can pay,
                capped, which its `Reward`s pay from (`_size_table`), read from what this pass drew
                for it. A trial that eases pays what its rule picks, never more or less for the
                ease."""
                if self.bank is not None:
                    # The bank's numbers in force for this trial, as it will begin it, so its table
                    # holds an exchange entry for every balance it can reach (`_size_table`).
                    self.bank.settle({**values, **self.reward_settings()})
                self._size_table(task, _rules.Moment(
                    seed=self._rules_seed, run=self._rules_run, trial=position.trial_number,
                    condition=condition.name, block=scheduler.block.name,
                    place_in_block=position.trial_in_block, paid_in_row=paid_count.paid_in_row,
                    paid_trials=paid_count.paid_trials, run_seconds=run_seconds,
                    last_timed_pick_s=self._last_timed_pick_s))

            if calibrating:
                index, end_reason = yield from self._calibrate(
                    index, publish_at, make_world, each_frame=each_frame, begin=begin,
                    levels=levels, tally=tally, scheduler=scheduler, task=task, path=run.task)
            while not calibrating:
                # **The boundary, given back to whoever drives the loop** (`Turn`; the kiosk
                # plan's Call 2): `run`, which resumes it at once, or a kiosk, which resumes it
                # when this lane's animal is at the screen. Nothing of the pass is done before it.
                turn = yield index
                if turn is Turn.END and self.stopped_because:
                    # **Ended from outside, its ends strobed** (`close_run`): nothing of the pass is
                    # done -- no drain, no apply, no trial -- and the run closes below as a run that
                    # ends by design does.
                    break
                if turn is not Turn.RUN:
                    raise TypeError(
                        f"a session's trial loop is resumed with a Turn, and was sent {turn!r}")
                # **The boundary itself** (`_boundary`): what arrived, the stops, a pause held.
                after = self._boundary(index, publish)
                if after == "stop":
                    break
                if after == "again":
                    continue
                # **A block's time limit** (the PI, 2026-10-19), read on the time trials ran, pauses
                # not counting ("Pauses don't count"), and never in `_ends`, the welfare limits' (a
                # plan's time limit is none of them): the block ends at this boundary, a trial in
                # flight having finished ("Finish trial, then end"), or once a drummed trial
                # waiting is right ("Finish the drum first"; `Scheduler.ends`).
                held = scheduler.block.time_limit_s
                if (held is not None and not scheduler.expired
                        and self._elapsed - self._block_from >= held):
                    scheduler.expire()
                ending = scheduler.ends
                # **The run's time limit** ("Yes, in the plan": "the run ends at the first pause
                # between trials after its time"), read the same way, **a drummed trial waiting
                # answered right first** as for a block's ("Finish the drum first": "Same as a
                # block's limit"). The open block closes as met if its rule is met at this
                # boundary, else as the run's time's (`RUN_TIME`; the plan's science review, I3),
                # what it still owed recorded as not run.
                limit = plan.time_limit_s
                if (limit is not None and self._elapsed - self._run_from >= limit
                        and scheduler.drum_waiting is None):
                    scheduler.close(RULE if ending == RULE else RUN_TIME)
                    self.stopped_because = (
                        f"the plan's time limit is reached: {_minutes(limit)} of trials"
                    )
                    self.stop_kind, end_reason = "completed", "plan_time"
                    publish()
                    break
                if ending is not None:
                    if scheduler.following is None:
                        scheduler.close(ending)
                        self.stopped_because = (
                            "every block is finished" if ending == RULE
                            else f"block {scheduler.block.name}'s time limit is reached "
                            f"({_minutes(scheduler.block.time_limit_s)} of trials) and its plan "
                            f"has no block after it"
                        )
                        self.stop_kind, end_reason = "completed", "plan_done"
                        publish()
                        break
                    # **The per-advance progress check** (engine spec §13.5; the PI, 2026-10-19,
                    # "End run with a sentence"): an advance runs no trial, draws no condition and
                    # moves no clock, so a plan whose every block ended before it drew a trial
                    # would spin here, a rig that looks busy with an animal in the chair and
                    # nothing happening. **Asked, never counted**: a cyclic or falling-back plan
                    # advances more often than it has blocks, by design.
                    if scheduler.stalled:
                        scheduler.close(RUN)
                        names = ", ".join(block.name for block in plan.blocks)
                        self.stopped_because = (
                            f"the plan can draw no further trial: since the run's last trial each "
                            f"of its blocks ({names}) ended before it drew one, so the run ends "
                            f"here"
                        )
                        self.stop_kind, end_reason = "completed", "stalled"
                        publish()
                        break
                    # The block its type finished closes in the stream after its last
                    # `TRIAL_END`; the next trial opens the next (session-levels spec §4).
                    if levels.end_block():
                        self._end_word(BLOCK_END)
                    said_end(ending, scheduler.following.name)
                    # A suggestion standing lapses as its stage ends of itself (its time).
                    self._lapse()
                    scheduler.advance(ending)
                    self._leave()
                    self.blocks_run.append(scheduler.block.name)
                    self._block_from = self._elapsed
                    continue
                if not scheduler.drawable:
                    # A block that does not end and cannot draw -- the load-time checks refuse
                    # the known ones (XC-381) -- ends the run saying why, never faults it (the PI,
                    # 2026-10-19, "End run with a sentence").
                    scheduler.close(RUN)
                    self.stopped_because = (
                        f"block {scheduler.block.name} has no condition left to draw and its end "
                        f"rule is not met, so the run ends here"
                    )
                    self.stop_kind, end_reason = "completed", "cannot_draw"
                    publish()
                    break
                # **A pool naming no pairing** (`task.Pool`; the pop-out search build's Task 5): the
                # load, the run's start and every live change refuse one (`check.unpooled`), so
                # this is the backstop for any other way to one: the run ends here saying why, as a
                # block that cannot draw does, never faulting at its draw.
                unpaired = unpooled(task, self.spec.values)
                if unpaired:
                    scheduler.close(RUN)
                    self.stopped_because = f"{unpaired[0][1]}; so the run ends here"
                    self.stop_kind, end_reason = "completed", "cannot_draw"
                    publish()
                    break
                # **A rerun of the dots, stepped aside into** (`_step_aside`; the eye-calibration
                # block's design §9), asked for at this boundary or an earlier one: here, the plan's
                # questions asked and nothing drawn, **once the task's block is open** -- so its
                # trials lie inside that block, with no `BLOCK_START` of their own (wl-xpreproc's
                # condition, 2026-12-13) -- and back to this same boundary after, its block, counts,
                # order and staircase as they were, the time it took taken off the task's.
                if self._aside_due is not None and levels.block_trials is not None:
                    yield from self._step_aside(index, publish, worlds_given,
                                                each_frame=each_frame, levels=levels)
                    if self.stopped_because:
                        break
                    continue
                # **A demo run's trial waits for its page's pointer** (`pointer.Worlds`; demo
                # mode's Task 10, every trial since the whole-build review's I3): before the run's
                # first screen a page has nothing to point at, and a trial whose eye nobody steers
                # ends as tracker lost, so the first trial would be scored before anyone could play
                # it, and after a person lets go of the eye (Escape, a tab closed) every later one,
                # about fifteen a second. While no page steers the run waits here, the field
                # published for a page to point at, every pass the boundary's own above -- staged
                # changes applied, marks stamped, commands drained (a stop, an End, a pause among
                # them), a frame published and `_ends` asked (the out-of-cage limit, a scheduled
                # stop) -- and nothing drawn from the plan, no trial opened in the stream and no
                # trial's time counted until a report arrives. Each wait is a paused pass's
                # (`PAUSE_HOUSEKEEPING_S`), ended early by a command or a mark, which is stamped
                # here as the paused loop stamps one. The feed says so once each wait. **Last of the
                # boundary's questions, just before a trial is drawn**: a run whose last trial has
                # played, or whose plan has ended, ends without waiting for anyone to point.
                if awaits is not None and awaits(index):
                    if not awaited:
                        awaited = True
                        self._feed("demo", None, self.wall_now(), POINTER_AWAITED)
                    mark = self.link.idle(PAUSE_HOUSEKEEPING_S)
                    if mark:
                        self._stamp(mark, None)
                        self._settle_stamps(index)
                    continue
                awaited = False

                condition = scheduler.next_trial()
                drawn = scheduler.drawn
                # **The structure its condition names**, or the task's default (engine spec §13.3;
                # the PI, 2026-10-07: "each condition names its own; interleaving them in a block
                # is ordinary"); `check_task` refuses a condition naming one the task lacks. **A
                # special trial plays its kind's** (`_special`; the pop-out revision's Task 3),
                # drawn here, between trials, for a trial of the default structure.
                special = self._special(task, drawn)
                structure = (special.structure if special is not None
                             else condition.structure or task.default)
                trial = task.structures[structure]
                # **What it draws**, here between trials (engine build C3's spec §2; its call 10):
                # each setting its block's draws or its condition's own range give, but one a
                # person holds, on a repeat a `SAME` setting's value kept from the trial it shows
                # again (`_draw`).
                taken, sources = self._draw(task, scheduler.block, condition, drawn)
                # **The open block's staircase** (`task.Staircase`; engine spec §15; the pop-out
                # search build, 2026-11-07), here between trials: its level, over the run's value,
                # a condition's or a draw's, and its line names it (`STAIRCASE`) -- **unless a
                # person holds its setting** (TSK-32: "a live value on its parameter holds it"),
                # whose value then plays and leaves the staircase where it is, however the trial
                # ends; a hand-back resumes it (`_apply_pending`).
                full = self._played.full if scheduler.full else None
                if full is None:
                    climb = self._climbing()
                    giving = (climb is not None and climb.staircase.setting not in self._edited
                              and climb.staircase.setting not in self._forms)
                else:
                    # **The full task** (`task.FullTask`; the console settings design's §8): its
                    # values where a condition's own would sit, under a person's value and draw,
                    # and its block's staircase held at its hardest level, each named `FULL` on
                    # the line; no staircase runs, so none steps.
                    climb, giving = None, False
                    for name, value in full.values.items():
                        if name not in self._edited and name not in self._forms:
                            taken[name], sources[name] = value, FULL
                    staircase = scheduler.block.staircase
                    if (staircase is not None and staircase.setting not in self._edited
                            and staircase.setting not in self._forms
                            and staircase.setting not in full.values):
                        taken[staircase.setting] = self._hardest(staircase)
                        sources[staircase.setting] = FULL
                if giving:
                    taken[climb.staircase.setting] = climb.value
                    sources[climb.staircase.setting] = STAIRCASE
                # **The staircase gives a special trial its value and steps only on a normal
                # one** (the PI, 2026-11-16, "Only normal trials move it"; the design's §4): the
                # staircase keeps tracking search itself [@levitt1971transformed].
                stepping = giving and special is None
                # **Its pairing** (`task.Pool`; the pop-out search build's Task 5; the PI, "A pool
                # of four"), here between trials: one of the pairings the pool holds now, each as
                # likely, a repeat the pairing of the trial it repeats, into the odd one's look
                # and the distractors', each marked on its line (`POOL`) -- **but a look a person
                # holds**, whose value plays instead, as over any draw.
                paired = self._pairing(
                    task, drawn, None if task.pool is None or sources.get(task.pool.setting) != FULL
                    else taken[task.pool.setting])
                if paired is not None:
                    for name, look in zip((task.pool.odd, task.pool.distractor), paired):
                        if name not in self._edited and name not in self._forms:
                            taken[name], sources[name] = look, POOL
                # **A live edit to a value a condition sets wins** (engine spec §14.7; §17.1's
                # order: the task's start, the run's value, the condition's or a drawn value, a
                # live edit), and the trial still counts toward its condition; its row names each
                # value overridden, a condition's own range among them (engine build C3's §6).
                # A person's draw overrides a condition's value as a held one does (the console
                # settings build).
                overridden = sorted(name for name in condition.values
                                    if name in self._edited or name in self._forms)
                values = {
                    **self.spec.values,
                    **{name: value for name, value in condition.values.items()
                       if name not in self._edited},
                    **taken,
                }
                # **Its target's places** (`task.Array.place`; the drawings' try-out revision),
                # here between trials, on the trial's own values: a place at "any" drawn among the
                # trial's own objects into its setting, its line naming it `PLACE`; a chosen
                # position past the ring falling back to "any", given to what the trial shows and
                # records of where its target was (`shown_values`) while its line keeps the
                # position chosen.
                placed, fell = self._place(trial, values, drawn)
                for name, at in placed.items():
                    values[name], sources[name] = at, PLACE
                # **What varied in its block** (engine build C3's spec §10; XC-344): what its
                # conditions set apart, as the block's first trial is drawn, and this trial's
                # draws, its places and a person's holds, for the block's end row (`_vary`).
                self._vary(condition, drawn.number, turned, frozenset(placed))
                # **Whether a live change eased it** (engine build C3's spec §7; the PI, Q8,
                # "Merge; fix eased trials in C3", and "No, after any change"): judged here, before
                # it runs (`_eased`). An eased trial is left out of moving up and still counts
                # toward moving back and toward its condition (`Scheduler.record`).
                eased = self._eased(condition, values, sources, drawn.number)
                # **At a chosen target position** (`task.chosen_places`; the PI, 2026-11-28, on
                # the drawings' try-out revision's review: "Don't count them", and 2026-11-29,
                # "Don't step it"; TRN-15): it runs and is recorded, counts toward neither moving
                # up nor moving back (`Scheduler.record`'s `aside`) and steps no staircase.
                aside = bool(chosen_places(task.params, values))
                # **At its stage's hardest step** (the PI, 2026-11-07, "Hardest step reached, 80%
                # there"): the block's staircase at its last level as the trial is drawn -- **or,
                # while a person holds its setting, the value held nearest that level** (the PI,
                # 2026-11-07, on the build's review, I2: "Any trial played at the hardest step
                # counts, whoever set it there"; `_at_hardest`); a block with none always is. A
                # confirmed progression's bar to move up counts only such answers
                # (`Scheduler.suggestion`).
                # A special trial at the staircase's last level counts toward moving up, as any
                # trial there does (the design's §4, "like any other trial"; the controller's call).
                hardest = _at_hardest(climb, None if giving else values)
                # **Its color sets at the luminances it draws them at**, realized here, between
                # trials; a luminance new to the run is written on its line (`_realize`).
                realized_now = self._realize(values) if self._lights else None
                # Said on the console as long as it lasts (`eased`; the C3 plan's engineering
                # review, I-2), where the block's rule moves the animal on.
                self._eased_now = eased if scheduler.moves_up else ()
                # **A drawn direction is written from 0 to 360** (the PI, 2026-10-30; engine build
                # C3's call 11): the rig chose the number, so the rig spells it; the trial runs on
                # the value as drawn, in the task's own terms, at the same place. A value a person
                # or the task gives is written as given.
                params = values
                spelled = [name for name in sources if name in turned
                           and isinstance(values[name], (int, float))
                           and not isinstance(values[name], bool)]
                if spelled:
                    params = {**values,
                              **{name: shown_direction(values[name]) for name in spelled}}
                # A chosen position past its ring is shown at the index it fell to (`_place`).
                shown_values = {**values, **fell} if fell else values
                # **Played** (`_play`), from its world to its `TRIAL_END`, the map it is scored
                # through taken as it starts (the eye-calibration block's design §12), its size
                # table built as it is numbered (`sized`), its bank's changes and its row of tokens
                # its own (`_Banked`).
                mapping_version = self._mapping_version()
                run_seconds = self._rules_clock()
                bank = self.bank
                played = self._play(
                    trial, shown_values, index, make_world=make_world, each_frame=each_frame,
                    begin=begin, sized=sized, task=named,
                    banked=None if bank is None else _Banked(bank, task, values, condition.name),
                    timed=task.reaction_time)
                result, paid = played.result, played.paid
                tally.add(result, drummed=drawn.drummed)
                levels.end_trial(result, drummed=drawn.drummed)
                shown = _appeared(trial, result)
                # **The rules' counts, by the trial's own counting table** (`rewardrules.Tally`;
                # the controller's ruling F15): its block's, else its condition's structure's, as
                # the rig's bar counts it, so what breaks a streak is what the bar counts wrong;
                # paid, where any reward of it was charged. A timed schedule's pick that paid is
                # where the next one counts from.
                counting = scheduler._table(condition.name)
                if counting is not None:
                    paid_count.counting = counting
                    paid_count.after(result.outcome, bool(paid), shown=shown)
                if paid and _timed(self.pick) and any(
                        entry.why == self.pick.why for entry, _ in paid):
                    self._last_timed_pick_s = run_seconds
                written = len(scheduler.shortfalls)
                counted = scheduler.record(condition.name, result.outcome, shown=shown,
                                           eased=bool(eased), hardest=hardest, aside=aside)
                # **Whether it counted on its block's staircase**, its line's `stepped` (XC-543):
                # `None` where no staircase runs.
                stepped = None if climb is None else False
                if stepping and not scheduler.frozen and not aside:
                    # **Stepped by how the trial ended** (`task.staircase_verdict`; TSK-33),
                    # between trials, for the next: one whose value a person held moves nothing,
                    # nor a special trial, and none while training is frozen (the console settings
                    # design's §8), **nor one at a chosen target position** (the PI, 2026-11-29:
                    # "Don't step it"; TRN-15).
                    stepped = climb.step(result.outcome, shown)
                # **What the rig suggests** under a confirmed progression (the pop-out search
                # build): made, or withdrawn as its bar stops holding (`Scheduler.holds`),
                # between trials.
                self._suggest()
                # **A trial's draws are kept only while a repeat of it waits** (engine build C3's
                # call 13): a repeat placed, a drum's try or a trial again at once.
                waiting = scheduler.waiting
                for number in [number for number in self._kept if number not in waiting]:
                    del self._kept[number]
                for number in [number for number in self._paired if number not in waiting]:
                    del self._paired[number]
                for number in [number for number in self._specials if number not in waiting]:
                    del self._specials[number]
                for number in [number for number in self._placed if number not in waiting]:
                    del self._placed[number]
                if result.outcome is None:
                    # **A warning on the changes feed** (the engine C2a plan, its science review's
                    # D4): five minutes with no outcome is a loop that failed or an animal that
                    # never acquired, and the trainer hears which trial and what became of it.
                    self._feed("warning", None, self.wall_now(), _hung(
                        index, condition.name, counted, scheduler.owed(condition.name),
                        drummed=scheduler.drum_tries > 0,
                        forgiven=len(scheduler.shortfalls) > written,
                        past=scheduler.past_targets))
                if scheduler.drum_tries == DRUM_WARNING:
                    # **A warning on the changes feed** (the PI, 2026-10-12, "After 10 in a row"):
                    # drumming goes on, and the trainer may move past the trial or stop drumming.
                    self._feed("warning", None, self.wall_now(), _drum_warned(
                        condition.name, index, scheduler.owed(condition.name),
                        scheduler.clearing))
                # **A warning on the changes feed, once a block for each setting** (the C3 plan's
                # engineering review, I-2, and its science review, I-4): a person who eased a
                # block that ends on a criterion, or a training stage, sees a perfect streak and a
                # block that will not end unless told why, and how to undo it (`_kept_out`).
                opened = (self.run_index, len(scheduler.ended))
                told = [name for name in eased if (*opened, name) not in self._eased_said]
                if told and scheduler.moves_up:
                    self._eased_said |= {(*opened, name) for name in told}
                    self._feed("warning", None, self.wall_now(), _kept_out(
                        index, [name for name in told if name in self._edited],
                        [name for name in told if name not in self._edited],
                        plays_out=scheduler.plays_out))
                # **Its line counted toward its condition in its block's end** (the C3 plan's
                # science review, M-4): the lines, those a person's value overrode and those kept
                # out of moving up, as the line written next says (`counts`).
                line_counts = self._tallies.setdefault(len(scheduler.ended), {}).setdefault(
                    condition.name, {"trials": 0, "overridden": 0, "eased": 0})
                line_counts["trials"] += 1
                line_counts["overridden"] += bool(overridden)
                line_counts["eased"] += bool(eased)
                # One string for the record and for a console's recent outcomes, so
                # the two cannot disagree (P4d-2b spec §4.1).
                recorded = result.outcome.value if result.outcome else "hang"
                self._recent.append(recorded)
                if bank is not None:
                    # **The boundary's exchange** (the token design's §6, item T3; the plan's Task
                    # 16): every N completed trials and at a block's end, before this trial's line,
                    # so the line holds it (`_exchange_after`).
                    self._exchange_after(task, counted, scheduler, plan, index, result.outcome)
                stimuli = record.trial(
                    index=index,
                    outcome=recorded,
                    params=params,
                    block=scheduler.block.name,
                    condition=condition.name,
                    structure=structure,
                    # Its special kind's name, `"normal"`, or null for a task declaring none, and
                    # whether it stepped its staircase (wl-preproc's answer, 2026-11-19, XC-543).
                    trial_kind=(None if not task.specials
                                else NORMAL if special is None else special.kind),
                    stepped=stepped,
                    overridden=tuple(overridden),
                    # What it drew and from where, what a person held, and what of that kept
                    # it out of moving up (engine build C3).
                    drawn=sources,
                    live=tuple(sorted(self._edited)),
                    # The training switch for this trial (XC-513's group 4).
                    shaping=self._shaped,
                    eased=eased,
                    # Its place in a designed block's plan, which a drum's try and a trial again
                    # at once share with the trial they show again (engine build C3's spec §5).
                    planned=drawn.planned,
                    # Each color set at a luminance the run had not written yet (`_realize`).
                    color_realized=realized_now,
                    # Where each stimulus it showed was (XC-399), turned into positions as the
                    # line is written, between trials.
                    placed=result.placed,
                    # Where a chosen position past the ring put the target (`_place`).
                    places=fell,
                    # Each array's object windows, for each object's window in degrees (the
                    # console settings design's §5).
                    object_windows=tuple(window for window in trial.windows
                                         if isinstance(window, ObjectWindows)),
                    # The light each look is drawn in (`light_xy`, wl-preproc 2026-11-18, and
                    # `light_xyz_cd_m2`, XC-562), on the run's panel.
                    calibration=self.spec.calibration,
                    counting=counted,
                    shown=shown,
                    repeat_of=drawn.repeat_of,
                    at_once=drawn.at_once,
                    previous=drawn.previous,
                    drummed=drawn.drummed,
                    drumming=drawn.drumming,
                    aids=drawn.aids,
                    run=self.run_index,
                    position=position,
                    # What it commanded and what it paid, from which sizes (`_paid_line`), read now,
                    # after the boundary's exchange, which is its line's.
                    **self._paid_line(task, played),
                    # The run clock a timed schedule reads, at the trial's end (the plan's Task 13),
                    # which a resume's run goes on from (`rewardrules.carry`).
                    run_s=self._rules_clock(),
                    # **Its tokens** (the token design's §10; the plan's Task 15): the balance at its
                    # start and end and its changes in order, each with its frame; null for a task
                    # declaring none.
                    tokens=None if bank is None else bank.as_line(),
                    # The rig's own reaction time, no key where the trial had none (XC-953).
                    rig_rt_s=rig_rt_s(result, self.spec.frame_period),
                    eyes_in_doubt=self._doubted,
                    # A lane's: who the trial was bound to (the kiosk plan's Task 10), and the
                    # animal's own count of it, none for a trial ended `animal_changed`, which
                    # counts for neither animal (the kiosk plan's Task 14; the design §5.3, §5.7).
                    **({} if self.trial_identity is None else {
                        "identity_source": self.trial_identity["identity_source"],
                        "asserted_by": self.trial_identity["asserted_by"],
                        "trial_in_animal": None if recorded == Outcome.ANIMAL_CHANGED.value
                        else self.trial_identity["trial_in_animal"],
                        # The lab day it started on (the kiosk plan's Task 15).
                        "lab_day": self.trial_identity["lab_day"]}),
                    # The eye map it was scored through, null without gaze (the design's §12).
                    mapping_version=mapping_version,
                )
                # The task as this trial's start row names it (`trialstream`'s envelope): its
                # declared name since the paradigms build, its file's stem for a task declaring none.
                self.trial_stream.offer(record.last_line, session=self.spec.session_id,
                                        task=named, run=self.run_index,
                                        demo=self.spec.demo is not None)
                # Which eyes gave its gaze, as they changed (the design's §6), as it ends.
                if self._eyes is not None and self._eyes.settled:
                    self._eyes_written(position.trial_number, result.frames)
                # Its central fixation, if it gave one, for drift, and the automatic shift it may
                # make due (the design's §8), at this boundary.
                self._drift_after(trial, shown_values, result, position.trial_number)
                if bank is not None and bank.end_trial():
                    # **A balance at or below zero for the set trials** (item T7), once a spell:
                    # warned at this boundary, never refused (`_tokens_warned`).
                    self._tokens_warned(bank)
                new = [entry for entry in stimuli if entry["unresolved"]
                       and (entry["name"], entry["unresolved"]) not in self._unresolved_said]
                if new:
                    # **A warning on the changes feed, each (stimulus, reason) once a run**
                    # (XC-399, the re-review's minor 5 and the scoped check's): the line is
                    # written, what it could not resolve null with why, and the trainer hears what
                    # is new as the run goes on, where the record alone is silent.
                    self._unresolved_said |= {(e["name"], e["unresolved"]) for e in new}
                    self._feed("warning", None, self.wall_now(), _unresolved(index, new))
                if self.observe is not None:
                    self.observe(condition, shown_values, result)
                index += 1
            # **A run that ends by design closes its open block first** (spec §4):
            # `BLOCK_END`, then wl-preproc's `RUN_END` marker (4; XC-205), then the
            # allocation's `RUN_END` code. This is the one place all three go out, and
            # a fault or an interrupt in a trial never reaches it, so such a run sends none
            # of them: wl-preproc ends its run and its block at their last event. A kiosk
            # lane parked at a boundary when its kiosk ends or its process stops does
            # reach it (`Turn.END`; `close_run`).
            if levels.end_block():
                self._end_word(BLOCK_END)
            self._end_word(RUN_END_MARKER)
            # **Only the kind that was fixed is released** (PI, 2026-09-20).
            # `welfare.head_released` would accept the call for any deployment, and
            # `self.card.emit` would then put a `HEAD_RELEASED` in the stream of a
            # session that had no `HEAD_FIXED` -- a restraint record for restraint
            # nothing marked, which is the zero-where-an-absence-belongs failure
            # `chair_seconds` refuses on the other surface. On the wall, like the
            # fixation (P4d-2a spec §10). A service session's head stays fixed between
            # runs and is released by `end_runs` (the b3a-1 plan, decision 6).
            if end_code is not None:
                self.card.emit(end_code)
                ended_strobed = True
            if self.spec.deployment is Deployment.RIG_FIXED and not self.service:
                self.head_released(self.wall_now())
            return tally.census()
        except GeneratorExit:
            closed_outside = True
            raise
        except KeyboardInterrupt:
            # **Ctrl-C at the terminal is an operator's stop** (P4d-2a final review
            # I4), made at `wlx run`'s own terminal rather than from a console. It is
            # not an `Exception`, so it went past the handler below with no reason
            # set, and every frame after it -- the post-loop ones included -- read
            # `stop_kind` `None`, which means "still running". One frame names it,
            # as for a console's `Stop`, and the interrupt goes on to the caller,
            # which still owes the animal its return (`cli.main`). The head is left
            # as it was, as a fault leaves it: `await_return` releases it on entry.
            self.stopped_because = INTERRUPTED
            self.stop_kind = "operator"
            publish()
            raise
        except Exception as fault:
            # **One frame naming the fault, then it propagates unchanged** (PI,
            # 2026-09-19). `welfare.deliver` raises when the pump will not answer,
            # `welfare.Rig` deliberately does not swallow it, and it used to come
            # straight past the `finally` below with no telemetry at all -- so a
            # console watching a rig break, unattended and cage-side, saw the
            # stream simply stop. That is the failure S9's "written for a stranger"
            # rule names: an ending nobody can interpret from what is on screen.
            #
            # **The refusal is the behaviour that matters and is not touched.**
            # Swallowing a pump fault would produce a session's worth of correct
            # trials nobody was paid for, which is what `welfare.Absent` exists to
            # prevent arrived at by another route. This sets a reason, publishes,
            # and re-raises the same exception.
            #
            # `publish()` is not guarded: if telemetry itself fails here that is a
            # second fault, and Python chains the first onto it (`__context__`), so
            # the session still aborts and neither is hidden. A `try` around it
            # that did nothing would be the swallow this whole path refuses.
            self.stopped_because = (
                f"fault, session aborted: {type(fault).__name__}: {fault}"
            )
            self.stop_kind = "fault"
            publish()
            raise
        finally:
            # A trial that faulted or was interrupted has no boundary after it, so the
            # marks its frames stamped -- already strobed -- are written here. **Then
            # the run's end row, from here on every way out**, so a fault is in
            # `runs.jsonl` too; **then the close**, which depends on neither write.
            try:
                try:
                    self._press_ended()
                    if self._stamps or self._presses:
                        self._settle_stamps(self._index)
                finally:
                    # **The words, on every way out** (lab-time spec §3.1): a trial that
                    # faulted or was interrupted keeps every word it sent, and so does the run's
                    # end, written here rather than at a boundary that will not come.
                    self._lab_time()
            finally:
                try:
                    if not self.stopped_because:
                        # **Never an end row without why it stopped** (the kiosk plan's Task 12
                        # re-review 2, I4, and round 7). A run closed from outside with nobody
                        # saying why -- its generator let go and closed by the collector, as a
                        # process exiting does -- is refused one quietly, and its record reads as
                        # a run stopped with its process (`_with_its_process`), which it was: its
                        # closer has no one to tell. A run closed on purpose says why first
                        # (`close_run`). **A run that ended by itself with no reason is a defect
                        # in this loop**, refused loudly: no end row, and the error goes on.
                        if not closed_outside:
                            raise RuntimeError(
                                f"run {self.run_index} ended with no reason for its stop, so no "
                                f"end row was written: a defect in the trial loop, which sets one "
                                f"on every ending")
                        raise _NoReason
                    # The open block, ended with the run (a stop, a limit, a fault), if nothing
                    # above recorded how it ended.
                    scheduler.close(RUN)
                    # **Its tokens are lost as it ends** (item T5; the token design's §5 and §10):
                    # the bank's `lost_at_end` row, written beside the end row, which says the
                    # balance it ended at and how many were lost; no fluid is paid for them. Here,
                    # in the run's own end, never in `Service._end`; a run whose process stopped
                    # writes neither, and the run that goes on from it keeps its bank.
                    bank = self.bank
                    ending = None
                    if bank is not None:
                        balance = bank.balance
                        if self.service and self.spec.lane is None and balance > 0:
                            # **Held for a person's pay-out** (the PI, 2026-12-20: "paying early
                            # should be explicitly clicked by the experimenter, not done auto"):
                            # lost only when the next run starts or the session closes, unpaid
                            # (`_lose_held`), so no end of a run pays them by itself.
                            bank.hold()
                            ending = {"token_balance": balance, "tokens_held": balance,
                                      "lost_at_end": 0,
                                      # **And what a pay-out of them would pay** (XC-823; the
                                      # plan's Task 18): the last trial's exchange entry for each
                                      # balance up to the one held, so a session resumed after
                                      # its process stopped between runs holds them again and can
                                      # still pay them out (`resume.held_after`).
                                      _resume.HELD_EXCHANGE: _held_exchange(self.table, balance)}
                        else:
                            lost = bank.end_run(self.stopped_because)
                            ending = {"token_balance": balance, "tokens_held": 0,
                                      "lost_at_end": 0 if lost is None else -lost.count}
                        if hasattr(self.rig, "bank"):
                            self.rig.bank = None
                    record.run_row(
                        "end",
                        self.run_index,
                        self.wall_now(),
                        stopped_because=self.stopped_because,
                        stop_kind=self.stop_kind,
                        # The run's trials, a trial and its drummed repeats one, and its lines,
                        # every presentation (the PI, 2026-10-18; the controller's ruling M5).
                        trials=scheduler.trials,
                        presentations=self._index,
                        blocks_run=list(self.blocks_run),
                        # **How each block ended** (engine build C2b): its own rule, its time, the
                        # plan's fall-back, a person's next or back one (with who), or the run's
                        # end. On the end row, never rows of their own (wl-preproc reads only start
                        # and end rows), since `BLOCK_END` carries no reason.
                        block_ends=[
                            {
                                "block": end.block,
                                "ended": end.ended,
                                "by": to_map_or_none(end.by),
                                "after_trial": end.after_trial,
                                # Which block of the stream it is, `None` for one that ran no
                                # trial, and its place in the run's sequence (the engineering
                                # review, I4); when a top stage passed (the science review, I1).
                                "block_in_session": end.block_in_session,
                                "position": end.position,
                                "passed_at": end.passed_at,
                                # **What varied in it, and a designed block's plan** (engine build
                                # C3's spec §10; XC-344): each setting its conditions set apart,
                                # drew or a person held, read from what it declared and did, `{}`
                                # for a block that ran no trial; its places, or its runs, played or
                                # not.
                                "varied": _varied_written(self._varied.get(occurrence, {})),
                                "planned": _plan_written(end.planned),
                                # Each condition's lines, those overridden and those eased (the
                                # C3 plan's science review, M-4), `{}` for a block that ran none.
                                "counts": self._tallies.get(occurrence, {}),
                            }
                            for occurrence, end in enumerate(scheduler.ended)
                        ],
                        # Why a completed run ended, for a reader (`END_REASONS`).
                        end_reason=end_reason,
                        # **What still differed from its config as it ended** (the paradigms design
                        # §5.9): the start row's comparison at the run's end values, null for a run
                        # started from no config. A value changed and changed back is in the change
                        # log alone.
                        config_changed=(None if run.config is None else config_changed(
                            task.params, run.config.settings, self.spec.values)),
                        **({} if ending is None else ending),
                        strobed=ended_strobed,
                        # **Each condition's debt forgiven** (engine spec §16.6): by its repeat
                        # limit, flagged as possible avoidance when the animal's own failures
                        # reached it, or named for the rig, or cleared by a person. On the end
                        # row, never a row of its own: wl-preproc reports any `runs.jsonl` row but
                        # a start or an end as a problem (its `events/rigruns.py`).
                        shortfalls=[
                            {
                                "block": short.block,
                                "condition": short.condition,
                                "trials": short.trials,
                                "because": short.because,
                                "possible_avoidance": short.possible_avoidance,
                                "after_trial": short.after_trial,
                                "by": to_map_or_none(short.by),
                            }
                            for short in scheduler.shortfalls
                        ],
                        # **Each condition's counts, block by block** (the PI, 2026-10-18: "All
                        # of these are written into the run's end record as well"): its trials, a
                        # trial and its drummed repeats one, and presentations; its right and wrong
                        # answers and right first time; what it owes, its repeats, the trials moved
                        # past and the flag; its drummed tries, and the failed tries in a row
                        # of one being drummed as the run ended. **`presentations` here counts
                        # tries recorded, not lines written**: a run ending in a fault can leave
                        # these counts one try ahead of `trials.jsonl`, whose lines the end row's
                        # own `presentations` counts (ruling M5; a fault between
                        # `scheduler.record` and the line's write).
                        conditions=[
                            {
                                "block": report.block,
                                "condition": report.condition,
                                "trials": report.trials,
                                "presentations": report.presentations,
                                "right": report.right,
                                "wrong": report.wrong,
                                "right_first": report.right_first,
                                "owed": report.owed,
                                "repeats": report.repeats,
                                "moved_past": report.moved_past,
                                "possible_avoidance": report.possible_avoidance,
                                "drummed": report.drummed,
                                "failing": report.failing,
                            }
                            for report in scheduler.report
                        ],
                    )
                except _NoReason:
                    pass
                finally:
                    try:
                        record.close()
                    finally:
                        if self.service:
                            self._after_service_run()

    # --- The eyes: maps, the eyes in use, and the calibration block (the block's Task 8) ---------

    def _gaze_facts(self, make_world) -> "SourceFacts | None":
        """**What the session's gaze source says of itself**, which makes it a session with gaze:
        `eye_facts`, else what its worlds carry (`simulate.agent`'s `facts`), else none. Between
        runs."""
        if self.eye_facts is not None:
            return self.eye_facts
        facts = getattr(make_world, "facts", None)
        return facts if isinstance(facts, SourceFacts) else None

    def _eye_maps_ready(self, facts: SourceFacts) -> None:
        """**The session's eye maps, made at its first run with gaze** (`eyemaps.EyeMaps`; the
        design's §3 and §12): a resumed session's from its own record, its last map in force, its
        version and net shift (`EyeMaps.resumed`); any other's from the animal's last map made on
        this tracker, speed, optical setup and setup (`eyemaps.past`), put in force through
        `install` as the session's first version, judged on nothing. Where none can be used, the
        session starts with no map, and why is kept for the warnings (`_eye_warnings`). Between
        runs."""
        if self.eyemaps is not None:
            return
        view = self.spec.geometry.view
        targets = constellation(self.spec.geometry)
        if self.resumed_at is not None:
            maps = self.eyemaps = _eyemaps.EyeMaps.resumed(self.directory, facts, view,
                                                           self._eye_row, targets)
            # A block ran this session where its map in force is its own, not a carried one.
            current = maps.current
            self._calibrated = ((current.left is not None or current.right is not None)
                                and not maps.carried)
            return
        maps = self.eyemaps = _eyemaps.EyeMaps(facts, view, self._eye_row, targets)
        before, why, origin = _eyemaps.past(self.spec.root, self.spec.subject,
                                            self.spec.session_id, view, facts)
        if before is None:
            # A map passed over for what it was made on, or since no eye of it was usable, is a
            # warning; an animal with none is not.
            self._eye_unlike = (why if " is from " in why or _eyemaps.REFUSED_EYES in why else "")
            return
        # Used by the tasks from the first, unshifted and not judged today, without an eye refused
        # when its map was judged, and warned of until a block has run (the PI, 2026-12-13, "Use
        # yesterday's map, warn").
        maps.install(_eyemaps.scored(before, ((), ()), self._eye_settings), before.why, None,
                     self.wall_now(), None, ((), ()), carried=origin)
        self._eye_file()

    def _eye_row(self, row: dict) -> None:
        """One row of `eye_maps.jsonl`, as `EyeMaps` makes it (`record.SessionRecord.eye_map`)."""
        self._record.eye_map(row)

    def _eye_file(self) -> None:
        """**`eye_calibration.yaml`, rewritten whole** for the map in force (the design's §12): the
        eyes the tasks use (`EyeMaps.rule`), so a poor one is left out unless a person started
        anyway, and no file where no eye is used. Between trials."""
        maps = self.eyemaps
        rule = self._eye_rule()
        mapping = maps.current
        kept = dataclasses.replace(
            mapping, left=mapping.left if rule.left else None,
            right=mapping.right if rule.right else None)
        self._record.eye_calibration(
            None if kept.left is None and kept.right is None
            else kept.as_calibration().to_yaml())

    def _eye_rule(self) -> EyeRule:
        """**The eyes the tasks use** (`EyeMaps.rule`)."""
        return self.eyemaps.rule(self._eye_settings)

    def _eyes_for(self, rule: EyeRule) -> Eyes:
        """**The eyes for the next trial**, made again only where the rule has changed; readied for
        it either way. Between trials."""
        eyes = self._eyes
        if eyes is None or eyes.rule != rule:
            eyes = self._eyes = Eyes(rule, self.spec.frame_period)
        elif eyes.settled:
            eyes.new_trial()
        return eyes

    def _mapping_version(self) -> "int | None":
        """**The map a trial is scored through**, taken as it starts (the design's §12): the version
        in force, `0` where no eye has a map, `None` in a session without gaze."""
        maps = self.eyemaps
        if maps is None:
            return None
        current = maps.current
        return current.version if current.left is not None or current.right is not None else 0

    def _eyes_written(self, number: int, frames: int) -> None:
        """**The trial's rows of `eyes_used.jsonl`** (the design's §6), as it ends, never in it: each
        change of the eyes used, timed from its `TRIAL_START` by the frame period, then `none` as it
        ends, since between trials the rig reads no gaze; and the eyes readied for the next. Frame 1
        is the trial's first, at its `TRIAL_START`."""
        eyes = self._eyes
        if eyes is None or self._record is None:
            return
        start, period = self._trial_started_at, self.spec.frame_period
        incomplete = ({} if eyes.incomplete_from is None
                      else {"incomplete_from": eyes.incomplete_from})
        for change in eyes.changes():
            self._record.eyes_used({
                "trial_number": number, "frame": change.frame,
                "at": start + (change.frame - 1) * period, "at_from": "frame", "eyes": change.eyes,
                "why": change.why, **incomplete})
        self._record.eyes_used({
            "trial_number": number, "frame": frames + 1, "at": start + frames * period,
            "at_from": "frame", "eyes": "none", "why": "the trial ended", **incomplete})
        eyes.new_trial()

    def _eye_warnings(self, name: str, task: Task, values: dict) -> list[Entry]:
        """**The eye calibration's warnings for a run of `task`** (`warnlist.of_eye_calibration`;
        the design's §3 and §8): no block this session, a map put in force though poor, an earlier
        map passed over, a block's map left out when its run stopped, windows past the outermost dot
        at the run's starting `values`, and no eye the task could use (`warnlist.of_no_eye`; §7).
        None for a block."""
        maps = self.eyemaps
        if maps is None or calblock.is_block(task):
            return []
        if self.tracker is not None and self.tracker.not_looked_for():
            # Nobody looks for the eyes in this session, so nothing is missing (7.5).
            return []
        self._no_eye = False
        current = maps.current
        rule = self._eye_rule()
        poor = tuple(which for which, used in (("left", rule.left), ("right", rule.right))
                     if used and maps.quality(which) == "poor")
        dots = [dot for dot in current.targets]
        outermost = max((separation_deg(0.0, 0.0, *dot) for dot in dots), default=None)
        warned = of_eye_calibration(
            name, calibrated=self._calibrated, version=self._mapping_version() or 0, poor=poor,
            unlike=self._eye_unlike, left_out=maps.left_out, origin=maps.origin,
            reach_deg=_reach(task, values), outermost_deg=outermost)
        if not (rule.left or rule.right) and _reads_gaze(task):
            self._no_eye = True
            warned.append(of_no_eye(name, starting=True, quality=self._eye_words()))
        return warned

    def _eye_words(self) -> tuple[str, str]:
        """What each eye's map in force is called."""
        return self.eyemaps.quality("left"), self.eyemaps.quality("right")

    def _no_eye_warned(self, name: str, rule: EyeRule) -> None:
        """**A run that reads gaze goes on with no eye in use** (`warnlist.of_no_eye`; the design's
        §7): a limit changed or a rerun's map chosen in its middle left none, so every trial from
        here is a lost tracker. On the warnings list and the feed as it comes about, once until an
        eye is in use again; never a refusal, and a write that fails is said. Asked as each trial's
        world is made (`rule`, the eyes it will use), between trials, never in a frame."""
        if rule.left or rule.right:
            self._no_eye = False
            return
        if self._no_eye:
            return
        self._no_eye = True
        entry = of_no_eye(name, starting=False, quality=self._eye_words())
        try:
            if self._record is not None:
                self.accept([entry], by=None, how="boundary", run=self.run_index)
        except (OSError, ValueError, RuntimeError) as unwritten:
            self._feed("warning", None, self.wall_now(),
                       f"the warning that no eye is in use could not be recorded ({unwritten})")
        self._feed("warning", None, self.wall_now(), f"{entry.code}: {entry.detail}")

    @property
    def eye_frame(self) -> "_link.EyeFrame | None":
        """**The eye maps and the calibration block, for the console** (`link.EyeFrame`; schema 33),
        `None` in a session without gaze. Read at a boundary."""
        maps = self.eyemaps
        if maps is None:
            return None
        current = maps.current
        rule = self._eye_rule()
        used = {(True, True): "both", (True, False): "left", (False, True): "right",
                (False, False): "none"}[(rule.left and current.left is not None,
                                         rule.right and current.right is not None)]
        block = self._block
        drift = self._drifting()
        settings = drift.settings
        frame = dict(version=current.version, shift_left=current.offsets[0],
                     shift_right=current.offsets[1], quality_left=maps.quality("left"),
                     quality_right=maps.quality("right"), used=used, awaiting="",
                     drift_left=drift.offset("left"), drift_right=drift.offset("right"),
                     drift_used=drift.offset("used"), drift_count=drift.count,
                     drift_over=settings.over, drift_warning=drift.warning,
                     drift_measured=self._drift_measured,
                     shift_why=("no run is in progress, and a shift is made only in one"
                                if self.phase != "running" else self._shift_why()),
                     automatic=settings.automatic,
                     rerun_suggested=any(
                         eye_map is not None
                         and math.hypot(*offset) > settings.suggest_rerun_deg
                         for eye_map, offset in zip((current.left, current.right),
                                                    current.offsets)),
                     **self._rerun_fields())
        # The console's own (the block's Task 12): the settings as they stand, when the map in force
        # was made, the corrections newest first, and each eye's kind of map in force.
        frame.update(
            settings=tuple((item.name, getattr(held, item.name))
                           for held in (self._eye_settings, settings)
                           for item in dataclasses.fields(held)),
            calibrated_at=self._calibrated_at, log=tuple(reversed(self._eye_log)),
            kind_left="" if current.left is None else current.left.model.value,
            kind_right="" if current.right is None else current.right.model.value)
        if block is None:
            return _link.EyeFrame(**frame)
        chooser = block.chooser
        fits = chooser.fits()
        states = chooser.dots()
        if block.awaiting == "choice" and block.choices is None:
            block.choices = self._choices(chooser)
        scores = {}
        for which, fit in zip(calblock.EYES, fits):
            used = fit.second if (fit.map is not None
                                  and fit.map.model is Model.SECOND_ORDER) else fit.affine
            scores.update({
                f"kind_{which}": "" if fit.map is None else fit.map.model.value,
                f"affine_{which}": None if fit.affine is None else _finite_or_none(
                    fit.affine.miss_deg),
                f"second_{which}": None if fit.second is None else _finite_or_none(
                    fit.second.miss_deg),
                f"per_dot_{which}": () if used is None else tuple(
                    (float(dot[0]), float(dot[1]), float(miss), at[0], at[1])
                    for (dot, miss), at in zip(used.per_dot, used.placed)
                    if math.isfinite(miss) and math.isfinite(at[0]) and math.isfinite(at[1]))})
        return _link.EyeFrame(
            **{**frame, **scores, "awaiting": block.awaiting or (
                "key" if block.ask is not None and block.ask.by_key else "")},
            dots=tuple(_link.EyeDot(float(state.dot[0]), float(state.dot[1]), state.left,
                                    state.right, state.need, state.closed) for state in states),
            miss_left=_finite_or_none(fits[0].miss_deg),
            miss_right=_finite_or_none(fits[1].miss_deg),
            set_aside=sum(1 for state in states
                          if state.closed in (calblock.OUT_OF_REACH, calblock.NEVER_HELD)),
            seconds=self._elapsed - block.began, rewards=block.rewards, ml=block.ml,
            by_key=block.by_key,
            current=(None if block.ask is None or block.awaiting
                     else (float(block.ask.dot[0]), float(block.ask.dot[1]))),
            start_left=block.start[0], start_right=block.start[1],
            choices=block.choices if block.awaiting == "choice" else ())

    def _choices(self, chooser: calblock.Chooser) -> tuple:
        """**A poor result's four choices, each with the eyes it would have the tasks use** (the
        design's §7: "Each shows beforehand which eyes the tasks would use"), for the console, made
        once as the wait begins, between trials: `(choice, eyes, what it does)`, the eyes `""` for
        a repeat, which decides them after. The simpler map judges each eye's straight-line score;
        last session's map is scored on today's holds, as choosing it would (`eyemaps.scored`), or
        says why there is none; starting anyway uses what the rule gives with `anyway` set."""
        settings = self._eye_settings
        fits = chooser.fits()
        holds = chooser.holds()

        def eyes_of(words) -> str:
            usable = [word in ("good", "fair") for word in words]
            if not any(usable):
                return "none"
            return "both" if all(usable) else "left" if usable[0] else "right"

        def said(fit_words, misses) -> str:
            parts = [f"{which} eye off by about {miss:.1f}°: {word}" if miss is not None
                     else f"{which} eye: {word}"
                     for which, word, miss in zip(("left", "right"), fit_words, misses)]
            return "; ".join(parts).capitalize() + "."

        simpler_words = [
            "no map" if fit.map is None and fit.affine is None
            else quality(None if fit.affine is None else fit.affine.miss_deg,
                         len({hold.dot for hold in eye if hold.good}), settings.good_deg,
                         settings.fair_deg)
            for fit, eye in zip(fits, holds)]
        simpler_miss = [None if fit.affine is None else _finite_or_none(fit.affine.miss_deg)
                        for fit in fits]
        maps = self.eyemaps
        before, why, scored, _, _ = self._last_map(chooser)
        if before is None:
            last = ("last", "none", f"{why} So there is none to use.")
        else:
            last = ("last", eyes_of([fit.quality for fit in scored]),
                    "Shifted to today's center and scored on today's dots. " + said(
                        [fit.quality for fit in scored],
                        [_finite_or_none(fit.miss_deg) for fit in scored]))
        words = [maps.quality(which) for which in calblock.EYES]
        anyway = eyes_of(words)
        if anyway == "none":
            mapped = [index for index, fit in enumerate(fits) if fit.map is not None]
            if mapped:
                best = min(mapped, key=lambda index: (fits[index].miss_deg is None,
                                                      fits[index].miss_deg or 0.0))
                anyway = calblock.EYES[best]
        anyway_said = ("Keeps today's maps as they are." if anyway != "none" else
                       "No eye has a map, so no gaze window can be met, and a warning says so.")
        return (("repeat", "", "Shows the missing and worst dots again, then judges the map "
                               "again."),
                ("simpler", eyes_of(simpler_words), "The straight-line map, which needs fewer "
                                                     "dots. " + said(simpler_words, simpler_miss)),
                last,
                ("anyway", anyway, anyway_said))

    def _last_map(self, chooser: calblock.Chooser) -> tuple:
        """**Last session's map as a poor result's choice 3 would put it in force** (the design's
        §7: "shifted to today's center and scored on today's dots", in that order), for the screen
        that offers it (`_choices`) and the choice made (`_eye_chosen`) alike: the map, where it is
        from, its fits scored with the shift, each eye's shift (`None` with no good hold on the
        center today) and the readings it was measured on. `None` for the map where there is none,
        with why. Between trials."""
        maps = self.eyemaps
        before, why, _ = _eyemaps.past(self.spec.root, self.spec.subject, self.spec.session_id,
                                       maps.view, maps.facts)
        if before is None:
            return None, why, (), (), ()
        holds = chooser.holds()
        held = tuple([hold.raw for hold in eye if hold.good and hold.dot == (0.0, 0.0)]
                     for eye in holds)
        shifts = tuple(_center_offset(before, which, raws)
                       for which, raws in zip(calblock.EYES, held))
        moved = dataclasses.replace(before, offsets=tuple(shift or (0.0, 0.0) for shift in shifts))
        return before, why, _eyemaps.scored(moved, holds, self._eye_settings), shifts, held

    def _rerun_fields(self) -> dict:
        """**A rerun's fields of the console's frame** (`link.EyeFrame`; the design's §9): `rerun`,
        `"running"` while its dots are shown and `"awaiting"` while its new map waits for a choice,
        and the old map and the new side by side as last judged on its holds."""
        block = self._block
        aside = block is not None and block.aside
        compared = block.compared if aside else self._rerun
        fields = {"rerun": "running" if aside else "awaiting" if compared is not None else ""}
        if compared is not None:
            for side, fits in (("old", compared.old), ("new", compared.new)):
                for which, fit in zip(calblock.EYES, fits):
                    fields[f"{side}_miss_{which}"] = _finite_or_none(fit.miss_deg)
                    fields[f"{side}_quality_{which}"] = fit.quality
        return fields

    def _eye_command(self, command: _link.EyeCommand, index: int) -> None:
        """**A person's say in the calibration block** (`link.EyeCommand`; the plan's Call 7), taken
        at a boundary, refused with a sentence where it cannot be done: in a kiosk lane (Call 11),
        in a session without gaze, and, but for a setting, with no block running."""
        by = command.by
        if self.spec.lane is not None:
            self._refuse(command.KIND, by, "a kiosk lane runs no eye calibration, so an 'eye' "
                                           "command is refused")
            return
        if self.eyemaps is None:
            self._refuse(command.KIND, by, "this session has no gaze source to calibrate, so an "
                                           "'eye' command is refused")
            return
        block = self._block
        if command.act in ("shift", "automatic"):
            self._drift_command(command)
            return
        if command.act == "rerun":
            self._rerun_asked(by)
            return
        if command.act in _eyemaps.RERUN_CHOICES:
            self._rerun_chosen(command.act, by)
            return
        if command.act == "set":
            self._eye_set(command, index)
            return
        if block is None:
            self._refuse(command.KIND, by, f"no eye calibration block is running, so "
                                           f"'{command.act}' is refused")
            return
        chooser = block.chooser
        try:
            if command.act == "skip":
                chooser.skip(command.dot)
            elif command.act == "repeat":
                chooser.repeat(command.dot)
            elif command.act == "end":
                chooser.end()
            elif command.act == "kind":
                chooser.take(command.eye, command.kind)
                block.kind_by = by
            elif not block.awaiting:
                self._refuse(command.KIND, by, "no poor result waits for a choice, so the choice "
                                               "is refused")
                return
            else:
                block.choice = (command.choice, by)
        except ValueError as refused:
            self._refuse(command.KIND, by, f"{refused}, so '{command.act}' is refused")
            return
        self._feed("eye", by, self.wall_now(), _eye_said(command))

    def _rerun_asked(self, by: Actor) -> None:
        """**A person's `rerun`, the dots run again in the middle of the task** (the design's §9),
        between trials: held until the next boundary inside the task's open block, where the run
        steps aside (`_step_aside`), and said; or refused with a sentence where it cannot be done --
        in a calibration (the block's run, or a rerun already under way or asked for), in a run that
        reads no gaze, with no map in force to run them again from, and with no calibration task to
        play or a bounds file that lacks its reward entry (the block's one refusal, §11). Between
        runs `_command` refuses it first, and in a kiosk lane `_eye_command`."""
        block = self._block
        if block is not None:
            self._refuse("eye", by,
                         "the dots are already being run again, so a second rerun is refused"
                         if block.aside else
                         "a calibration block is running, and its own dots are being run, so a "
                         "rerun in the middle of a task is refused")
            return
        if self._aside_due is not None:
            self._refuse("eye", by, "a rerun of the dots is already asked for, at the next "
                                    "boundary inside the task's block, so a second is refused")
            return
        if not self._gazing:
            self._refuse("eye", by, "this run reads no gaze, so its dots cannot be run again and "
                                    "the rerun is refused")
            return
        current = self.eyemaps.current
        if current.left is None and current.right is None:
            self._refuse("eye", by, "no eye has a map to run the dots again from, so the rerun is "
                                    "refused; run the calibration block")
            return
        try:
            path, task, values = self._rerun_task()
        except ValueError as refused:
            self._refuse("eye", by, str(refused))
            return
        self._aside_due = (by, path, task, values)
        self._feed("eye", by, self.wall_now(),
                   f"the dots are run again from map {current.version} at the next boundary inside "
                   f"the task's block, and the task goes on where it was after them")

    def _rerun_task(self) -> tuple[str, Task, dict]:
        """**The calibration task a rerun plays, and its trials' values**: the block the session
        last ran, else the checkout's `tasks/calibration.py`; its own starting values, each dot's
        place and window given (`calblock.places`), under the values that block's trials last
        played with, so a person's changes in it hold in its rerun; a luminance the panel cannot
        show brought within reach as a run's start brings it (`check.in_reach`). Raises `ValueError` with the
        refusal's whole sentence where it cannot be played: no such file, no calibration block in
        it, a luminance out of reach, or its reward's size with no maximum in the animal's limits
        (`preflight.reward_sizes`; the design's §11, the block's one refusal, its sentence the
        pre-flight's) or one no table can be built from (`sizes.build`), said here and never raised
        at a dot. Between trials."""
        from wl_xcon import preflight as _preflight

        # The checkout's copy plays only where no block has run this session (its map a carried
        # one): the console's own task folder may hold wl-xtasks' `gaze_calibration.py`, which plays
        # the same (`tests/test_calibration_session.py`), and which file it is cannot be told here
        # until the rig pulls that library itself (XC-150).
        path = self._calibration_task or str(
            Path(__file__).resolve().parents[1] / "tasks" / "calibration.py")
        try:
            task = _load_task(Path(path))
        except (SystemExit, Exception) as error:  # noqa: BLE001 -- said, never raised in a run
            raise ValueError(f"the calibration task {_printable(path)} could not be loaded "
                             f"({type(error).__name__}: {_printable(str(error))}), so the rerun "
                             f"is refused") from None
        if not calblock.is_block(task):
            raise ValueError(f"{_printable(path)} is no calibration block, its trial waiting on no "
                             f"calibration key, so the rerun is refused")
        paid = _preflight.reward_sizes(task, self.welfare.bounds, self.spec.bounds_config or None)
        if paid.result == _preflight.FAIL:
            raise ValueError(paid.said.replace("before the run starts", "before the dots are run "
                                               "again") + "; so the rerun is refused")
        declared = rewards_of(task)
        try:
            _sizes.build(declared, self.reward_settings(), self.welfare.bounds,
                         _rules.Pick(declared.default, _rules.DEFAULT),
                         ml_per_dose=self.ml_per_dose())
        except ValueError as refused:
            raise ValueError(f"{refused}; so the rerun is refused") from None
        starts = {param.name: param.start for param in task.params if param.start is not None}
        declared = {param.name for param in task.params}
        values = {**calblock.places(task), **starts,
                  **{name: value for name, value in self._calibration_values.items()
                     if name in declared}}
        reached, _, unreachable = in_reach(task, values, self.spec.calibration)
        if unreachable:
            name, said = unreachable[0]
            raise ValueError(f"the calibration task's {name!r}: {said}; so the rerun is refused")
        values.update(reached)
        return path, task, values

    def _rerun_chosen(self, choice: str, by: Actor) -> None:
        """**A person's `use_new` or `keep_old` of a rerun's new map** (the design's §9: "nothing
        switches until he presses *Use the new map* or *Keep the old one*. Either way it is saved"),
        at a boundary, from the next trial: a `choice` row with both maps' scores; for `use_new` the
        new map then put in force as a new version, its net shift zero (`EyeMaps.install`), its file
        rewritten. Refused with a sentence where no rerun's new map awaits a choice."""
        pending = self._rerun
        if pending is None:
            self._refuse("eye", by, f"no rerun's new map awaits a choice, so '{choice}' is refused")
            return
        self._rerun = None
        maps = self.eyemaps
        at = self.wall_now()
        was = maps.current.version
        maps.choose(choice, by, at, pending.trial, pending.scores())
        if choice == "use_new":
            maps.install(pending.new, "the rerun's new map, chosen over the old", by, at,
                         pending.trial, pending.holds)
            self._calibrated = True
            self._calibrated_at = at
            self._eye_logged("calibrated", by, was, pending.trial)
            self._eye_file()
            said = (f"the rerun's new map is in force as map {maps.current.version}, in place of "
                    f"map {was}, its net shift zero")
        else:
            said = f"the old map is kept: map {was} stays in force, and the rerun's is let go"
        self._feed("eye", by, at, said)

    def _eye_set(self, command: _link.EyeCommand, index: int) -> None:
        """**One of the block's settings changed, from its next dot** (`calblock.Settings`), recorded
        as a `setting` row with what it was and is now; refused with a sentence for a name the block
        has no setting of, or a value it does not take."""
        name, by = command.name, command.by
        if name in {item.name for item in dataclasses.fields(_drift.Settings)}:
            self._drift_set(command)
            return
        settings = self._eye_settings
        fields = {item.name: item for item in dataclasses.fields(settings)}
        if name not in fields:
            drifts = ", ".join(item.name for item in dataclasses.fields(_drift.Settings))
            self._refuse(name, by, f"{name!r} is not one of the calibration block's settings "
                                   f"({', '.join(fields)}) nor drift's ({drifts}), so it is "
                                   f"refused")
            return
        was = getattr(settings, name)
        value = command.value
        if isinstance(was, bool):
            # A switch, as the console sends it: `on` or `off` (the block's Task 12).
            value = value if isinstance(value, bool) else {"on": True, "off": False}.get(value)
        elif isinstance(was, int) and isinstance(value, float) and value.is_integer():
            value = int(value)
        try:
            if value is None or isinstance(value, str):
                raise ValueError(f"{name} is {'true or false' if isinstance(was, bool) else 'a number'}, "
                                 f"not {command.value!r}")
            now = dataclasses.replace(settings, **{name: value})
        except (ValueError, TypeError) as refused:
            self._refuse(name, by, f"{refused}, so it is refused and the block runs on")
            return
        self._eye_settings = now
        if self._block is not None:
            self._block.chooser.settings = now
            # A poor result's choices, judged again by the limits as they stand now.
            self._block.choices = None
        self.eyemaps.note({"row": "setting", "at": self.wall_now(), "by": by,
                           "trial_number": None, "name": name, "was": was,
                           "now": getattr(now, name),
                           "why": "a person's change, from the next dot"})
        self._feed("eye", by, self.wall_now(),
                   f"calibration setting {name} {was} → {getattr(now, name)}, from the next dot")

    # --- Drift (the eye-calibration block's Task 10; its design §8) ---------------------------------

    def _drifting(self) -> _drift.Drift:
        """**Drift's list, started over where the map has changed** since it was taken (`install`,
        a shift, a map put back): nothing is measured twice against two maps. Between trials."""
        maps = self.eyemaps
        version = 0 if maps is None else maps.current.version
        if version != self._drift_version:
            self.drift.restart()
            self._drift_version = version
        return self.drift

    def _drift_watch(self, trial: Trial, values: dict, world, mapping, rule: EyeRule) -> None:
        """**A task's trial watched for its central fixation** (`drift`): its world's source wrapped
        in the session's slots (`drift.Frames`), so each frame keeps its sample, with the map and
        the eyes it is scored through. Between trials; a trial with no fixation point, a world with
        no source and a kiosk lane are not watched."""
        self._drift_watched = None
        self._drift_measured = _drift.central(trial, values, self.drift.settings)
        if (self.spec.lane is not None or getattr(world, "source", None) is None
                or _fixation(trial) is None):
            return
        frames = self._drift_frames
        if frames is None:
            frames = self._drift_frames = _drift.Frames(
                longest_trial_frames(self.spec.frame_period))
        world.source = frames.wrap(world.source)
        self._drift_watched = (mapping, rule)

    def _drift_after(self, trial: Trial, values: dict, result: Result, number: int) -> None:
        """**A task's trial, over: its central fixation read, and the automatic shift made if one is
        due** (the design's §8), at the boundary. Its first completed hold on the fixation point
        (`Result.fixation`), whatever its outcome, read from the frames it was acquired to the frame
        it completed, through the map the trial was scored on (`drift.reading`), and kept where it
        is central (`Drift.seen`)."""
        watched, self._drift_watched = self._drift_watched, None
        if watched is None or self.eyemaps is None or watched[0] is not self.eyemaps.current:
            return
        drift = self._drifting()
        held = _drift.held(trial, values, result.fixation, result.placed, self.spec.frame_period)
        if held is None:
            return
        mapping, rule = watched
        point, hold_s = held
        left, right, used = _drift.reading(self._drift_frames.between(*result.fixation), mapping,
                                           rule.left, rule.right)
        if drift.seen(number, self.wall_now(), point, hold_s, left, right, used) and drift.due:
            self._drift_shift(SYSTEM_AUTOMATIC)

    def _shift_why(self) -> str:
        """**Why the map cannot be shifted by its drift now**, `""` where it can: a block running or
        its dots run again in the middle of a task (`_step_aside`), no map, or too few central
        fixations since the last change. Between runs `_command` refuses it before this is asked."""
        if self._block is not None and self._block.aside:
            return ("the dots are being run again against the map in force, which does not move "
                    "under them until they are over")
        if self._block is not None:
            return "the calibration block is running, and its map is shifted on its own center"
        current = self.eyemaps.current
        if current.left is None and current.right is None:
            return "no eye has a map to shift"
        return self._drifting().why_not()

    def _drift_shift(self, by: Actor) -> None:
        """**Each eye's map moved by its drift**, between trials, as a new version (`EyeMaps.shift`;
        the design's §8): minus each eye's median over the last central fixations, the new net
        shift the old less that median, written with when, the last fixation's trial, the offset per
        eye, the old and new version, `by` (`SYSTEM_AUTOMATIC` for automatic correction) and the
        fixations it came from. The list starts over, the map's file is rewritten, and the feed
        says so. Raises `ValueError` where it cannot be made (`_shift_why`)."""
        drift = self._drifting()
        left, right = drift.shift()
        fixations = drift.fixations()
        trial = max((one["trial_number"] for eye in fixations for one in eye), default=None)
        count = drift.count
        automatic = by == SYSTEM_AUTOMATIC
        why = (f"{'automatic drift correction' if automatic else 'a shift by hand'}: each eye moved "
               f"by its median offset over the last {count} central fixations")
        was = self.eyemaps.current.version
        self.eyemaps.shift(left, right, why, by, self.wall_now(), trial, fixations)
        self._drifting()
        self._eye_file()
        self._eye_logged("shift", by, was, trial,
                         None if self.eyemaps.current.left is None else (left[0], left[1]),
                         None if self.eyemaps.current.right is None else (right[0], right[1]))
        moved = "; ".join(f"{which} ({x:+.2f}°, {y:+.2f}°)"
                          for which, (x, y), eye_map in zip(
                              ("left", "right"), (left, right),
                              (self.eyemaps.current.left, self.eyemaps.current.right))
                          if eye_map is not None)
        self._feed("eye", by, self.wall_now(),
                   f"{why}, map {was} → {self.eyemaps.current.version}: {moved}")

    def _eye_logged(self, what: str, by: "Actor | None", was: int, trial: "int | None",
                    left: "tuple | None" = None, right: "tuple | None" = None) -> None:
        """**One row of the drift strip's correction log** (`link.EyeLogRow`; the design's §8 and
        §10), for the console alone: the record's row is `eye_maps.jsonl`'s. Between trials."""
        who = ("rig, automatic" if by == SYSTEM_AUTOMATIC else "the block" if by is None
               else str(by))
        self._eye_log.append(_link.EyeLogRow(self.wall_now(), trial, what, left, right, who, was,
                                             self.eyemaps.current.version))

    def _drift_command(self, command: _link.EyeCommand) -> None:
        """**A person's `shift` or `automatic`** (`link.EyeCommand`), in a run, paused or not: the
        shift made at once, between trials, and in force from the next trial, or refused saying why
        (`_shift_why`); the switch turned and written as a `switch` row."""
        by = command.by
        if command.act == "automatic":
            self._drift_switch(command.choice == "on", by)
            return
        why = self._shift_why()
        if why:
            self._refuse(command.KIND, by, f"{why}, so the shift is refused")
            return
        self._drift_shift(by)

    def _drift_switch(self, on: bool, by: Actor | None) -> None:
        """**Automatic drift correction turned on or off**, from the next trial, as a `switch` row
        of `eye_maps.jsonl` (the design's §8) and a line on the feed."""
        settings = self.drift.settings
        was = settings.automatic
        self.drift.settings = dataclasses.replace(settings, automatic=on)
        word = {True: "on", False: "off"}
        self.eyemaps.note({"row": "switch", "at": self.wall_now(), "by": by, "trial_number": None,
                           "name": "automatic", "was": word[was], "now": word[on],
                           "why": "a person's change, from the next trial"})
        self._feed("eye", by, self.wall_now(),
                   f"automatic drift correction {word[was]} → {word[on]}, from the next trial")
        version = self.eyemaps.current.version
        self._eye_logged(f"automatic {word[on]}", by, version, None)

    def _drift_set(self, command: _link.EyeCommand) -> None:
        """**One of drift's settings changed, from the next trial** (`drift.Settings`), recorded as a
        `setting` row with what it was and is now, or refused with a sentence for a value it does
        not take. `automatic` is the switch, `"on"` or `"off"` (`_drift_switch`)."""
        name, by, value = command.name, command.by, command.value
        settings = self.drift.settings
        if name == "automatic":
            if value not in _link.EYE_SWITCH:
                self._refuse(name, by, f"automatic drift correction is turned 'on' or 'off', "
                                       f"not {value!r}, so it is refused")
                return
            self._drift_switch(value == "on", by)
            return
        was = getattr(settings, name)
        if isinstance(was, int) and isinstance(value, float) and value.is_integer():
            value = int(value)
        try:
            if isinstance(value, str):
                raise ValueError(f"{name} is a number, not {command.value!r}")
            now = dataclasses.replace(settings, **{name: value})
        except (ValueError, TypeError) as refused:
            self._refuse(name, by, f"{refused}, so it is refused and drift is measured as before")
            return
        self.drift.settings = now
        self.eyemaps.note({"row": "setting", "at": self.wall_now(), "by": by,
                           "trial_number": None, "name": name, "was": was,
                           "now": getattr(now, name),
                           "why": "a person's change, from the next trial"})
        self._feed("eye", by, self.wall_now(),
                   f"drift setting {name} {was} → {getattr(now, name)}, from the next trial")

    def _eye_install(self, chooser: calblock.Chooser, why: str, by, trial: "int | None") -> None:
        """**The block's maps put in force**, as one version, its file rewritten and the eyes for it
        readied (the design's §3: "between trials"), and the chooser told, so no map is put in
        force twice."""
        fits = chooser.fits()
        chooser.new_map = False
        self._block.kinds = chooser.kinds
        if all(fit.map is None for fit in fits):
            return
        self._eye_standing()
        self.eyemaps.install(fits, why, by, self.wall_now(), trial, chooser.holds())
        self._eye_file()

    def _eye_standing(self) -> None:
        """The map in force kept, before the block running puts its first in force (`_Block`)."""
        block = self._block
        if block is not None and block.standing is None:
            block.standing = self.eyemaps.standing()

    def _calibrate(self, index: int, publish: Callable[[int], None], make_world, *, each_frame,
                   begin, levels: Levels, tally: Tally, scheduler: Scheduler, task: Task,
                   path: str) -> Generator[int, Turn, tuple[int, "str | None"]]:
        """**The pass that takes the ordinary one's place for a calibration run** (the plan's Call
        6; the design's §2, §3 and §7): one trial a dot the block's chooser asks for
        (`calblock.Chooser`), played by the shared play-one-trial code (`_play`), each eye's hold
        judged on its last samples (`calblock.judge`), the map put in force between trials whenever
        the chooser has a new one -- at the end of each pass, however it ended: its last dot played
        or skipped, or the block ended by a person's *End now and use this map* -- and on a usual day the earlier map shifted on the first good hold on the
        center. Its boundary is the ordinary one (`_boundary`), so a stop, a pause, a mark and the
        welfare limits (`_ends`) are asked every pass; and **while a poor result waits for a
        person's choice it stays at that boundary**, asking them every pass, until the choice; a
        kind of map picked meanwhile is put in force and judged, and ends the wait where the result
        is poor no more. A stop then, or one that would leave the tasks no eye to use, leaves the
        new map out of use, and says so (`_stopped_on`).

        `publish(index)` publishes the boundary for trial `index`. Gives the index after its last
        trial and why it ended (`END_REASONS`), `None` where it did not end by itself."""
        maps = self.eyemaps
        current = maps.current
        mapped = current.left is not None or current.right is not None
        mode = "rerun" if self._calibrated and mapped else "usual" if mapped else "first"
        # The block a rerun in the middle of a task plays (`_step_aside`); and a rerun's new map
        # still awaiting a choice is let go, since this block puts its own in force.
        self._calibration_task = path
        name = _named(task, path)
        if self._rerun is not None:
            self._rerun = None
            self._feed("eye", None, self.wall_now(),
                       "the last rerun's new map, never chosen, is let go: the calibration block "
                       "puts its own in force")
        chooser = calblock.Chooser(
            constellation(self.spec.geometry), self._eye_settings,
            (self.spec.seed or 0) * 1009 + (self.run_index or 0), mode, current,
            dict(self._set_aside))
        block = self._block = _Block(chooser, calblock.HoldSamples(1), self._elapsed)
        before = current
        number = 0
        fault = False

        def published() -> None:
            publish(index)

        def finished(why: str) -> "tuple[int, str]":
            self.stopped_because = why
            self.stop_kind = "completed"
            published()
            return index, "plan_done"

        try:
            while True:
                turn = yield index
                if turn is not Turn.RUN:
                    raise TypeError(
                        f"a session's trial loop is resumed with a Turn, and was sent {turn!r}")
                after = self._boundary(index, published)
                if after == "stop":
                    break
                if after == "again":
                    continue
                if block.awaiting:
                    if chooser.kinds != block.kinds:
                        self._eye_install(chooser, "a kind of map picked of a poor result",
                                          block.kind_by, number or None)
                        block.choices = None
                        if block.choice is None and not self._poor():
                            block.awaiting = ""
                            return finished(self._calibrated_said(chooser))
                    if block.choice is None:
                        mark = self.link.idle(PAUSE_HOUSEKEEPING_S)
                        if mark:
                            self._stamp(mark, None)
                            self._settle_stamps(index)
                        continue
                    ended = self._eye_chosen(block, number)
                    if ended:
                        return finished(ended)
                    continue
                block.ask = ask = chooser.next()
                if chooser.new_map or (ask is None and chooser.kinds != block.kinds):
                    self._eye_install(chooser, _installed_why(chooser), None, number or None)
                if ask is None:
                    poor = self._poor()
                    if poor:
                        block.awaiting = "choice"
                        self._feed("eye", None, self.wall_now(), poor)
                        published()
                        continue
                    return finished(self._calibrated_said(chooser))
                dot = self._hold_dot(block, ask, task, self.spec.values, index,
                                     make_world=make_world, each_frame=each_frame, begin=begin,
                                     name=name)
                played, result, number = dot.played, dot.played.result, dot.number
                tally.add(result, drummed=False)
                levels.end_trial(result, drummed=False)
                if (maps.carried and ask.dot == (0.0, 0.0) and not block.shifted
                        and (dot.completed or dot.by_hand) and any(one.good for one in dot.judged)):
                    self._center_shift(dot.judged, number, dot.by_hand)
                    block.shifted = True
                if chooser.new_map:
                    self._eye_install(chooser, _installed_why(chooser), None, number)
                recorded = result.outcome.value if result.outcome else "hang"
                self._recent.append(recorded)
                record = self._record
                _ = record.trial(
                    index=index, outcome=recorded, params=dot.values, block=scheduler.block.name,
                    condition="", structure=task.default, run=self.run_index,
                    position=dot.position, **self._paid_line(task, played),
                    run_s=self._rules_clock(), placed=result.placed,
                    calibration=self.spec.calibration, mapping_version=dot.version,
                    rig_rt_s=rig_rt_s(result, self.spec.frame_period),
                    eyes_in_doubt=self._doubted)
                self.trial_stream.offer(record.last_line, session=self.spec.session_id,
                                        task=name, run=self.run_index,
                                        demo=self.spec.demo is not None)
                self._eyes_written(number, result.frames)
                index += 1
        except (Exception, KeyboardInterrupt):
            fault = True
            raise
        finally:
            try:
                if fault or (self.stopped_because and self.stop_kind != "completed"):
                    self._stopped_on(block, number or None, fault)
            finally:
                if maps.current is not before and maps.left_out is None:
                    self._calibrated = True
                    self._calibrated_at = self.wall_now()
                    self._eye_logged("calibrated", None, before.version, number or None)
                self._calibration_values = dict(self.spec.values)
                self._set_out_of_reach(chooser)
                self._block = None
        return index, None

    def _stopped_on(self, block: _Block, trial: "int | None", fault: bool) -> None:
        """**A calibration run stopped before its result was settled** (the design's §7), by the
        button, a limit or an error (`fault`): a map a person ended the block for is put in force
        first; then, where a poor result waited for a choice, or where the block's map gives the
        tasks no eye to use, that map is left out and the one in force before the block put back,
        recorded and said. Nothing where the block put no map in force."""
        maps = self.eyemaps
        if block.chooser.new_map and not fault:
            self._eye_install(block.chooser, _installed_why(block.chooser), None, trial)
        rule = self._eye_rule()
        if block.standing is None or not (block.awaiting or not (rule.left or rule.right)):
            return
        put = block.standing.mapping
        said = (f"the eye map this block made, version {maps.current.version}, "
                + ("waited for a choice of its poor result" if block.awaiting
                   else "had no eye good enough for the tasks to use")
                + " when the run stopped, so it is left out and "
                + (f"map {put.version}, in force before it, is put back"
                   if put.left is not None or put.right is not None
                   else "no map is in force, as before it")
                + "; the tasks use no eye of it")
        maps.put_back(block.standing, said, None, self.wall_now(), trial)
        self._eye_file()
        self._feed("eye", None, self.wall_now(), said)
        if self.stopped_because:
            self.stopped_because += f"; {said}"

    def _poor(self) -> str:
        """**Why the block's result waits for a choice** (the design's §7), or `""`: no eye is
        usable, or an eye with a map was called poor or could not be judged. An eye with no map
        beside a usable one is out of service, and the other is used alone."""
        maps = self.eyemaps
        words = {which: maps.quality(which) for which in calblock.EYES}
        usable = [which for which, word in words.items() if word in ("good", "fair")]
        bad = [f"the {which} eye's map is {word}" for which, word in words.items()
               if word in ("poor", "not judged")]
        if usable and not bad:
            return ""
        if not usable and not bad:
            bad = ["neither eye has a map"]
        return ("the calibration block ended on a poor result: " + "; ".join(bad)
                + ". Choose to repeat the worst dots, use the simpler map, use last session's map, "
                  "or start anyway")

    def _eye_chosen(self, block: _Block, number: int) -> str:
        """**A person's choice of a poor result, carried out** (the design's §7), recorded with
        who made it and the scores it was made on: why the run ends, or `""` where the block goes
        on (`repeat`) or the choice cannot be carried out, which is said and waits again."""
        choice, by = block.choice
        block.choice = None
        maps = self.eyemaps
        chooser = block.chooser
        at = self.wall_now()
        scores = {which: {"quality": maps.quality(which),
                          "miss_deg": _finite_or_none(fit.miss_deg)}
                  for which, fit in zip(calblock.EYES, chooser.fits())}
        if choice == "last":
            before, why, fits, shifts, held = self._last_map(chooser)
            if before is None:
                self._refuse("eye", by, f"{why} So 'use last session's map' cannot be done; "
                                        f"choose again")
                return ""
        maps.choose(choice, by, at, number or None, scores)
        block.awaiting = ""
        block.choices = None
        if choice == "repeat":
            chooser.again()
            return ""
        if choice == "simpler":
            for which in calblock.EYES:
                chooser.take(which, Model.AFFINE)
            self._eye_install(chooser, "the simpler map, chosen of a poor result", by, number)
        elif choice == "last":
            self._eye_standing()
            maps.install(fits, f"{before.why}, chosen of a poor result", by, at, number,
                         chooser.holds())
            if any(shift is not None for shift in shifts):
                maps.shift(*shifts, "last session's map, shifted to today's center", by, at,
                           number, held)
        self._eye_file()
        return f"{self._calibrated_said(chooser)}; {choice!r} chosen of a poor result by {by}"

    def _center_shift(self, judged: list, number: int, by_hand: bool) -> None:
        """**A usual day's first good hold on the center shifts the earlier map** by where the dot
        was less where the map put gaze, each eye whose hold was good (the design's §3)."""
        maps = self.eyemaps
        shifts = [_center_offset(maps.current, which, [one.raw] if one.good else [])
                  for which, one in zip(calblock.EYES, judged)]
        if all(shift is None for shift in shifts):
            return
        maps.shift(*shifts, "the first hold on the center today", None, self.wall_now(), number,
                   tuple([one.raw] if one.good else [] for one in judged))
        self._eye_file()

    def _step_aside(self, index: int, publish: Callable[[], None], make_world, *, each_frame,
                    levels: Levels) -> Generator[int, Turn, None]:
        """**The dots run again in the middle of a task, and back to the same place in it** (the
        eye-calibration block's design §9; its plan's Task 11): entered by `trials` at a boundary of
        the task's run, inside its open block, nothing drawn yet, with the rerun a person asked for
        (`_rerun_asked`). The task's run keeps everything it holds -- its block, its counts, its
        order, its staircase, its trial `index` -- untouched in memory; **the calibration's chooser
        (`calblock.Chooser`, mode `"rerun"`, from the map in force) plays its dots one trial each
        through the shared play-one-trial code** (`_play`), each eye's hold judged on its last
        samples as the block judges it, and at the end of each pass the new map is judged beside the
        old, both scored on the rerun's holds, the old with its shift (`_Rerun`). **Nothing is put
        in force**: once it is over the two stand side by side until a person's `use_new` or
        `keep_old` (`_rerun_chosen`).

        **Its boundary is the run's own** (`_boundary`, with the run's `index`), so a stop, a pause,
        a mark and the welfare limits (`_ends`: the out-of-cage limit, a scheduled stop after mL,
        which its rewards count toward, and one after trials, which they do not, since the index
        does not move) act on it as in any run; a stop ends the run there. **Its trials are the
        session's**: numbered by its count, each the calibration task's own (`Levels.start_aside`),
        counted at the session and that task only (`Levels.end_aside`), never in the run's tally or
        its scheduler, each line marked `interlude` with `index` -1 and its block and condition null
        (`record.INTERLUDE`), its fluid in its line as any trial's. **`CALIBRATION_START` (258) goes
        out just before its first trial's `TRIAL_START`, and `CALIBRATION_END` (259) after its last
        trial's `TRIAL_END`, on every way out but a dead process**; no `BLOCK_START` between, since
        no block opens. The time it took is taken off the task's: the open block's and the run's
        time limits count from starts moved on by it. A person may skip or repeat a dot, end it,
        pick a map's kind or change the block's settings, as in a block; a shift by drift is refused
        until it is over, as in a block (`_shift_why`), and a command that moves the run is held
        until then (`_AFTER_THE_DOTS`)."""
        by, path, task, given = self._aside_due
        self._aside_due = None
        name = _named(task, path)
        if self._rerun is not None:
            self._rerun = None
            self._feed("eye", None, self.wall_now(),
                       "the last rerun's new map, never chosen, is let go: the dots are run again")
        maps = self.eyemaps
        start = maps.current
        chooser = calblock.Chooser(
            constellation(self.spec.geometry), self._eye_settings,
            (self.spec.seed or 0) * 1009 + levels.trials, "rerun", start, dict(self._set_aside))
        block = self._block = _Block(chooser, calblock.HoldSamples(1), self._elapsed, aside=True)
        elapsed, block_from, run_from = self._elapsed, self._block_from, self._run_from
        opened = False
        number = None

        def opening():
            # `CALIBRATION_START`, as `_play` sends a block's words, just before the trial's
            # `TRIAL_START`; **opened once it is sent**, so a trial that fails before it leaves
            # the next to send it, and no `CALIBRATION_END` goes out without it.
            nonlocal opened
            yield CALIBRATION_START
            opened = True

        def numbered() -> tuple[Position, object]:
            # The session's next number; no block opens, so no block's words but 258.
            position = levels.start_aside(name)
            return position, (() if opened else opening())

        self._feed("eye", by, self.wall_now(),
                   f"the run steps aside before its trial {index} to run the dots again from map "
                   f"{start.version}")
        first = True
        try:
            while True:
                if not first:
                    # The boundary before each dot after the first, the run's own: the first's was
                    # the one `trials` stepped aside from.
                    turn = yield index
                    if turn is not Turn.RUN:
                        raise TypeError(f"a session's trial loop is resumed with a Turn, and was "
                                        f"sent {turn!r}")
                    after = self._boundary(index, publish)
                    if after == "stop":
                        break
                    if after == "again":
                        continue
                first = False
                block.ask = ask = chooser.next()
                if chooser.new_map:
                    # A rerun's pass judged, its last dot played or skipped: the new map beside the
                    # old, for the console.
                    block.compared = self._compared(chooser, number)
                    chooser.new_map = False
                if ask is None:
                    break
                dot = self._hold_dot(block, ask, task, given, index, make_world=make_world,
                                     each_frame=each_frame, begin=numbered, name=name)
                played, result, number = dot.played, dot.played.result, dot.number
                levels.end_aside(result)
                recorded = result.outcome.value if result.outcome else "hang"
                record = self._record
                _ = record.trial(
                    index=-1, outcome=recorded, params=dot.values, block=None, condition=None,
                    structure=task.default, run=self.run_index, position=dot.position,
                    # Its rewards are its own; the run's rule clock and tokens are none of its.
                    **self._paid_line(task, played),
                    placed=result.placed, calibration=self.spec.calibration,
                    mapping_version=dot.version, interlude=INTERLUDE,
                    rig_rt_s=rig_rt_s(result, self.spec.frame_period),
                    eyes_in_doubt=self._doubted)
                self.trial_stream.offer(record.last_line, session=self.spec.session_id,
                                        task=name, run=self.run_index,
                                        demo=self.spec.demo is not None)
                self._eyes_written(number, result.frames)
        finally:
            if opened:
                self.card.emit(CALIBRATION_END)
            # The time it took is not the task's.
            spent = self._elapsed - elapsed
            self._block_from, self._run_from = block_from + spent, run_from + spent
            self._set_out_of_reach(chooser)
            self._block = None
        compared = self._compared(chooser, number)
        self._rerun = compared
        held, self._after_dots = self._after_dots, []
        why = {calblock.EARLY: "every eye in use is good", "": "stopped with its run"}.get(
            chooser.ended, chooser.ended)
        if compared is None:
            said = (f"the rerun of the dots is over ({why}) with too few holds for a new map, so "
                    f"map {start.version} stays in force")
        else:
            said = (f"the rerun of the dots is over ({why}): "
                    + "; ".join(f"the {which} eye's old map {_scored(old)}, its new {_scored(new)}"
                                for which, old, new in zip(calblock.EYES, compared.old,
                                                           compared.new))
                    + f". Map {start.version} stays in force until the new map is chosen or the "
                      f"old kept")
        self._feed("eye", None, self.wall_now(), said)
        # What a person sent to move the run while the dots ran, carried out now, at the boundary
        # the run steps back to; with the run stopped there is no run left to move.
        for command in held:
            if self.stopped_because:
                self._refuse(command.KIND, command.by, "the run stopped while the dots were run "
                                                       "again, so a command held for it is not "
                                                       "applied")
            else:
                self._command(command, index)

    def _hold_dot(self, block: _Block, ask, task: Task, given: dict, index: int, *, make_world,
                  each_frame, begin, name: str) -> _Dot:
        """**One calibration dot played and its hold judged, as the block and a rerun both do it**
        (the design's §3 and §9: "the rerun judges each hold as the block does"): the trial's values,
        `given` with the dot's place and window; a ring kept of the samples it was shown, made here
        between trials; the trial played by the shared play-one-trial code (`_play`) on a world given
        the map in force and every eye it maps, `begin` numbering it; each eye's hold judged on its
        last samples (`calblock.judge`); the block's rewards and key presses counted, a press said
        on the feed, and the chooser told (`Chooser.tried`). **What the trial counts toward, and
        its line, are the caller's**: `_calibrate` counts it as its run's, `_step_aside` as no
        run's, and each writes its own line and offers it to the trial stream, as that stream's
        rule requires (`record.trial`, then `.offer(`, in each loop)."""
        maps, chooser = self.eyemaps, block.chooser
        values = {**given, "target_x": ask.dot[0], "target_y": ask.dot[1],
                  "cal_window": ask.window_deg}
        settings = chooser.settings
        # The ring a hold's last samples are kept in, made here between trials.
        block.ring = calblock.HoldSamples(
            max(1, math.ceil(settings.read_last_s / self.spec.frame_period - 1e-9) + 2))
        version = self._mapping_version()
        taken: list = []

        def made(trial, values, at):
            mapping = maps.current
            eyes = self._eyes_for(EyeRule(left=mapping.left is not None,
                                          right=mapping.right is not None,
                                          return_after_s=settings.return_after_s,
                                          difference_over_s=settings.difference_over_s))
            world = make_world(trial, values, at, mapping=mapping, eyes=eyes)
            if getattr(world, "source", None) is not None:
                world.source = block.ring.wrap(world.source)
            return world

        def numbered():
            position, words = begin()
            taken.append(position)
            return position, words

        def sized(position: Position) -> None:
            # The dot's size table (`_size_table`), the calibration's own reward, whatever the run
            # it may have stepped aside from pays: no rule picks another, so its moment is the
            # dot's place alone.
            self._size_table(task, _rules.Moment(
                seed=self._rules_seed, run=self._rules_run, trial=position.trial_number,
                condition="", block="", place_in_block=position.trial_in_block, paid_in_row=0,
                paid_trials=0, run_seconds=self._rules_clock(), last_timed_pick_s=None))

        standing = self.table, self.pick
        played = self._play(task.structures[task.default], values, index, make_world=made,
                            each_frame=each_frame, begin=numbered, sized=sized, task=name,
                            timed=task.reaction_time)
        if block.aside:
            # **The run's own table back in force as its dot ends** (the rig's with it), so a
            # person's pay-out of the run's tokens at the next boundary finds its exchange entry.
            self.table, self.pick = standing
            if isinstance(self.rig, Rig):
                self.rig.table = self.table
        (position,) = taken
        number = position.trial_number
        by_hand = self._taken_by_hand
        completed = played.result.outcome is Outcome.CORRECT and not by_hand
        samples = block.ring.last(settings.read_last_s)
        judged = tuple(calblock.judge(samples, which, maps.current, maps.facts, settings)
                       for which in calblock.EYES)
        block.by_key += by_hand
        ml = self.welfare.commanded - played.commanded_before
        if ml > 0.0:
            block.rewards += 1
            block.ml += ml
        if by_hand:
            self._feed("eye", None, self.wall_now(), _by_key_said(ask.dot, judged))
        chooser.tried(*judged, completed, by_hand, number)
        # Each eye's first score in this block, for the console (`EyeFrame.start_*`).
        for which, fit in enumerate(chooser.fits()):
            if block.start[which] is None:
                block.start[which] = _finite_or_none(fit.miss_deg)
        return _Dot(values, version, played, position, number, judged, completed, by_hand)

    def _set_out_of_reach(self, chooser: calblock.Chooser) -> None:
        """The dots a block or a rerun found out of the tracker's reach, set aside for the rest of
        the session's calibrations (`calblock.Chooser`'s `set_aside`)."""
        for state in chooser.dots():
            if state.closed == calblock.OUT_OF_REACH:
                self._set_aside[state.dot] = calblock.OUT_OF_REACH

    def _compared(self, chooser: calblock.Chooser, trial: "int | None") -> "_Rerun | None":
        """**A rerun's new map beside the old**, both scored on its holds (`_Rerun`), or `None`
        where its holds make no new map. Between trials."""
        new = chooser.fits()
        if all(fit.map is None for fit in new):
            return None
        holds = chooser.holds()
        return _Rerun(_eyemaps.scored(self.eyemaps.current, holds, self._eye_settings), new,
                      holds, trial)

    def _calibrated_said(self, chooser: calblock.Chooser) -> str:
        """Why a calibration run ended by itself, and what is in force."""
        maps = self.eyemaps
        return (f"the eye calibration block is over ({chooser.ended}): map "
                f"{maps.current.version} is in force, the left eye's {maps.quality('left')} and "
                f"the right eye's {maps.quality('right')}")

    def _boundary(self, index: int, publish: Callable[[], None]) -> str:
        """**One pass of the boundary before trial `index`, from the drain to a held pause**, and what
        comes of it: `"stop"`, the run ends, `stopped_because` saying why and the last frame sent;
        `"again"`, a pause was held here until a resume, so the pass is taken from its top, where
        what was staged while paused applies; or `"go"`, the trial may be drawn. `publish` sends the
        boundary's telemetry (`trials`).

        A stop, a pause, a mark and the welfare limits (`_ends`) are all asked here, so any pass of
        the loop that runs a trial asks them by calling this. **What it does not do is a plan's**: a
        block's and a run's time, the block that ends and the one that opens are its caller's, and
        so is the boundary given back to whoever drives the loop (`Turn`), which comes before it.
        Never called in a trial's frames."""
        # **What arrived during the trial, drained once, its withdrawals read first**
        # (the console interface rework's whole-build review, C1): a change staged at the
        # last boundary was on that boundary's frame, waiting, with its *withdraw*, and the
        # press made from it is in this drain. Read after `_apply_staged()`, as every other
        # command is, it would always find the change already in force. So each `Withdraw`
        # goes to `_command` ahead of the apply -- but one that names an act sent earlier in
        # this same drain, which is not staged until that act is read, waits for it in
        # arrival order (`_ahead`).
        drained = self.link.drain()
        early, rest = _ahead(drained)
        for command in early:
            self._command(command, index)
        self._apply_staged(index)
        # **A change to the task's pool, seen as it applies** (`_repooled`; the pop-out
        # search build's Task 5): the bars start afresh and the prompt standing is
        # answered, before this boundary's frame.
        self._repooled()
        # Between trials the frame's mark check runs once here, before the
        # drain's other commands, so a mark's stamp is written ahead of a note
        # that arrived with it (P4d-2b spec §5.1).
        self._check_marks(index)
        # Every other command is handed on *after* `_apply_staged()`, not before:
        # staging and applying in the same pass would collapse S9a §8's
        # one-boundary visibility window to nothing. A change read here is staged
        # but not yet applied -- `_apply_staged()` above already ran this pass, so
        # it will not land until the *next* one -- and `publish()` below reports it
        # queued. Reorder this and `Telemetry.staged` reads empty forever: nothing
        # else populates it, so the only sign of a queued change before it silently
        # lands would be gone. A withdrawal takes nothing in force back, so reading
        # it first narrows nothing. One drain a pass, as before: what arrives after
        # it is the next boundary's.
        for command in rest:
            self._command(command, index)
        # Publish *before* the stop check: a console watching a session that
        # stops learns that it stopped and why, rather than seeing the stream
        # simply cease.
        publish()
        if self.stopped_because:
            return "stop"
        # The wall, not `now()` (P4d-2a spec §10): one clock read replacing
        # another at the same trial boundary, never per frame. `_ends` is
        # the same question the paused loop asks.
        if self._ends(index):
            publish()
            return "stop"
        # **The next trial waits for the pour** (the reward structure's §12, item 11; the
        # controller's ruling F12): last before the trial, after every command and `_ends`,
        # so a hand reward given at this boundary pours first; past its bound the pump
        # pauses the session here, and the check below holds it. A calibration's dots, and a
        # rerun's, wait here as any trial does.
        self._await_pour(index)
        # **A display that died pauses the session, as the rig** (build E's Task 9; its
        # design §5.7): the last trial ended `FAULT` on it (`display.Paced.failed`), or it is
        # dead at this boundary -- between trials, or at the run's start -- and the session
        # is not already paused. A person's pause stays the person's.
        failed, self._display_failed = self._display_failed, False
        if self.paused_at is None and (failed or not self.display.alive()):
            self._pause(SYSTEM_DISPLAY, index)
        # **The eye tracker, last** (`_tracker_ready`): its `apply` goes only from here.
        if (self.tracker is not None and self.paused_at is None
                and not self._tracker_ready(index)):
            return "again"
        if self.paused_at is not None:
            # Held here, at the boundary, until a resume or an ending
            # (P4d-2b spec §5.1). A resume goes back to the top, where
            # anything staged while paused is applied before the next trial.
            self._hold(index, publish)
            if self.stopped_because:
                return "stop"
            return "again"
        return "go"

    def _play(self, trial: Trial, shown_values: dict, index: int, *, make_world, each_frame,
              begin: Callable[[], tuple[Position, tuple]], sized: Callable[[Position], None],
              task: str, banked: "_Banked | None" = None,
              timed: "ReactionTime | None" = None) -> Played:
        """**One trial played, from its world's making to its `TRIAL_END`**: its world made
        (`make_world(trial, shown_values, index)`) and paced on the display, its start row written
        as a trial of `task`, its block's words, its `TRIAL_START` and its number strobed, its
        frames run with `each_frame`, its marks written and its outcome marker strobed.

        `begin` takes the trial's number and says the words that open its block, `()` where it opens
        none. **It is called once the world is made, and before anything is written or strobed**: a
        world that raises takes no number, and a number or a word that cannot be framed raises with
        the stream as it was. **`sized` builds the trial's size table** at the position it took
        (`_size_table`; the reward structure's §6 and §10), there and for the same reason, so no
        trial is played with another's table and a table that cannot be built raises before the
        trial opens. **`banked` is a token task's** (`_Banked`), `None` for every other trial: its
        bank's boundary, its row of tokens, and its outcome's and condition's tokens, strobed before
        its `TRIAL_END`. **`timed` is its task's reaction time** (`Task.reaction_time`), whose
        frames the loop keeps (`Result.reaction`) for its line's `rig_rt_s`.

        **What the trial is to its run is the caller's**: which trial it is, its counts, its
        staircase and its line. A trial that raises leaves its start row and no `TRIAL_END`, and
        the caller's loop ends the run (`trials`).

        **A trial that waits on the calibration key** (`task.ByHand`; the eye-calibration block's
        Task 7), on a rig, never a kiosk lane: before it opens, the presses waiting on the mark
        socket are read off, `PRESSES_READ_OFF` at most, each paying nothing, and any mark among
        them stamped between trials, so no press made before its dot was up counts for it (Review
        Focus 1); then its frames take a press (`_by_hand`), and as they end a press not read pays
        nothing (`_press_ended`). A trial of any other task is played as it always was."""
        by_hand = self.spec.lane is None and _waits_by_hand(trial)
        if self.tracker is not None:
            # Nothing is sent to the eye tracker, waited for or heard until the trial is over, but what
            # darkens its lamps, by a thread of its own (`eyelamp.Keeper`).
            self.tracker.trial_begins()
            if self._tracker_reads:
                each_frame = _while_permitted(each_frame, self.tracker.permission)
        made = make_world(trial, shown_values, index)
        # **Its gaze world, for the console's live view** (`_gaze_now`), between trials: sent from
        # its first frame, and let go as its frames end.
        self._gaze_world = made if isinstance(made, Tracked) else None
        self._gaze_holds = _hold_states(trial) if self._gaze_world is not None else frozenset()
        self._gaze_due = 0
        # **Each trial's world paced on the display** (`display.Paced`; build E's Task 6):
        # its screen resolved once a change (`screen.Resolver`, made here, between trials, for
        # this trial, the session's field, calibration and frame period), each frame written
        # and the display's tick waited for. A display that fails ends the trial `FAULT`.
        world = _display.Paced(
            made, self.display,
            Resolver(trial, self.spec.geometry, self.spec.calibration,
                     self.spec.frame_period),
            values=shown_values)
        # **The trial opens in the stream at the boundary, never in a frame**
        # (XC-155; S1 §4's between-trial surface): `TRIAL_START`, then its number
        # (`position.trial_number`, taken as it starts (`Levels.start_trial`)) in
        # the `TRIAL_NUMBER` escape's four words, from `encode.words_for`.
        # **Unbroken** (S2 §6 item 3): wl-preproc reads the payload by position, so
        # a word strobed inside it fails the checksum and loses the trial. The four
        # go out here, consecutively, on the loop's one thread: after everything
        # this boundary strobes, and before the trial's first frame. They are
        # computed before `TRIAL_START`, and a block's with them (`begin`), so `words_for`
        # and `words_for_block`, the calls here that can raise, raise ahead of the
        # stream and never leave a trial opened without its number. Once
        # `TRIAL_START` is out, a card that fails between the emits, a Ctrl-C, a
        # SIGTERM or a crash can still cut the escape short (XC-199).
        position, block_words = begin()
        # **Its size table, here between trials** (the reward structure's §6 and §10; its
        # plan's Task 6): after what was staged applied and its condition was drawn, before
        # anything of it is strobed.
        sized(position)
        escape = words_for(TRIAL_NUMBER, position.trial_number)
        if by_hand:
            # **The presses from before this dot, read off** (Review Focus 1), between trials and
            # before anything of this trial is written or strobed.
            read = 0
            while read < PRESSES_READ_OFF:
                read += 1
                signal = self.link.mark_signal()
                if not signal:
                    break
                self._stamp(signal, None)
            else:
                # As many as a boundary reads, and there may be more: read in its first frames.
                self._backlog = 0
            if self._stamps or self._presses:
                self._settle_stamps(index)
        # XC-026 §8a item 1: the start, once its words are framed and before
        # any of them is strobed; and the fluid before it, for its line.
        if self.trial_gap is not None:
            # **A lane's break, before the trial that ends it** (the kiosk plan's Task 14;
            # the design §5.7): its gap row, here, at the boundary, once the trial has its
            # number and before its start row and its first strobe; a pass that runs no
            # trial writes none, and the kiosk owes it again.
            self._record.gap(self.trial_gap)
            self.trial_gap = None
        self._record.trial_start(
            position, run=self.run_index, task=task,
            # A kiosk lane's start row says when, and on which lab day (the kiosk plan's
            # Task 19); a rig's is unchanged.
            started=None if self.trial_identity is None else (
                self.trial_identity["at"], self.trial_identity["lab_day"]))
        commanded_before = self.welfare.commanded
        # **How long this trial's start waited for the pour** (`_await_pour`), its line's.
        pour_wait, self._pour_waited = self._pour_waited, 0.0
        # **What this trial pays, from here** (the controller's ruling F2): the rig's list
        # emptied as the trial's fluid is read, so a hand reward given before it is never
        # this trial's.
        paid = getattr(self.rig, "paid", None)
        if paid is not None:
            paid.clear()
        # **The bank's boundary** (`tokens.Bank.begin_trial`; the token design's §10): the
        # balance this trial starts at, and its changes from here, so a hand token given
        # before it is no line's. The numbers in force read now, the trial's values and the
        # reward settings, never in a frame. **And the reward settings in the loop's values**
        # (`run._token_counts`), so a `Token`'s count is its setting's in force.
        settings_now = self.reward_settings()
        token_show = None
        if banked is not None:
            banked.bank.begin_trial({**banked.values, **settings_now})
            # **The row of tokens this trial draws** (the token design's §8; the plan's
            # Task 18): a stimulus for each count it can show, at the look in force, built
            # here, and its two codes, so a frame picks one by the balance and builds
            # nothing (`_token_show`).
            token_show = self._token_show(banked.task, banked.values, banked.bank)
        # **A block opens with its first trial** (session-levels spec §4; plan
        # ruling 1): `BLOCK_START` with its number in the session and its task's
        # code, unbroken, just before that trial's `TRIAL_START`. An abort between
        # its words cuts it short, as it does the trial's escape (XC-199).
        for word in block_words:
            self.card.emit(word)
        self.card.emit(TRIAL_START)
        # The instant its frames are timed from in `eyes_used.jsonl` (`_eyes_written`), in a
        # session with gaze alone: no other reads the clock here.
        if self._eyes is not None:
            self._trial_started_at = self.wall_now()
        for word in escape:
            self.card.emit(word)
        # The display's reports since the last trial, let go, so this trial's are its own.
        self._display_read(counting=False)
        self._display_restarted(index)
        # **The eye-calibration codes, for every task** (the eye-calibration codes design,
        # 2026-12-08): the loop strobes the fixation point's place and the bounds of each
        # completed hold on it through `self.rig`, as it strobes a task's marks, so
        # wl-xpreproc can fit this session's gaze map from the stream (`eyecodes`).
        # **Never for a kiosk lane** (the merge of 2026-12-12): its animal is head-free and
        # answers by touch, and no eye tracker reads it, so a hold its task judged by gaze
        # says nothing of an eye, and its code would be a fixation nobody made.
        self._by_hand_open = by_hand
        if self.eye_doubts is not None:
            self._doubts_from = self.eye_doubts()
        try:
            result = run_trial(
                trial,
                world,
                self.spec.frame_period,
                values={**shown_values, **settings_now},
                effects=self.rig,
                each_frame=each_frame,
                fixation_codes=self.spec.lane is None,
                tokens=token_show,
                timed=timed,
                # Named only to a trial that waits on the key, so every other is called as before.
                **({"by_hand": self._by_hand} if by_hand else {}),
            )
        finally:
            # **Its press taken, or not**, and none left for the next trial (`_press_ended`).
            self._press_ended()
            # Between trials the rig reads no gaze, so none is sent (`_gaze_now`).
            self._gaze_world = None
            if self.eye_doubts is not None:
                self._doubted = tuple(eye for eye, was, now in zip(
                    ("left", "right"), self._doubts_from, self.eye_doubts()) if now > was)
            if self.tracker is not None:
                self.tracker.trial_over()
        # **The trial has ended, at its boundary** (demo mode §3.9): a world that shows its
        # screen to a page blanks it now, as the animal's screen is until the next trial's
        # first frame. Asked of the world, once a trial, never in a frame.
        ended = getattr(world, "ended", None)
        if ended is not None:
            ended()
        # **What the display showed of it**, read at its boundary, never in a frame (the
        # design's §5.2 item 4): its late refreshes, for telemetry (`display_state`).
        self._display_read(counting=True)
        self._display_restarted(index)
        if world.fault is not None:
            # **A display that failed, said on the changes feed** (the plan's Review Focus
            # 5): the trial it ended `FAULT`, or the boundary's screen it could not show.
            self._feed("display", None, self.wall_now(),
                       f"trial {index}: {world.fault}")
        # The next boundary pauses the session as the rig when the display itself failed
        # (build E's Task 9), never for a screen it refused as too large.
        self._display_failed = world.failed
        # The marks this trial's frames stamped, written now that it is over.
        self._settle_stamps(index)
        spent = result.frames * self.spec.frame_period + self.spec.iti
        self._elapsed += spent
        if self._scheduler.clock_held:
            # **Frozen time is not the stage's** (the PI, 2026-11-18, "Stop the clock"):
            # the open block's time limit counts from a start moved on by this trial's
            # time, so its time left stands still while frozen and picks up as it was.
            self._block_from += spent
        if result.outcome is not None:
            # The terminal `Marker`, which is `wl-preproc`'s and the
            # framework's to emit -- a task declares an `Outcome` and never a
            # marker. The *reason* was strobed by the task's own transition
            # immediately before this, which is how a task's eighteen outcomes
            # share five markers without losing which one happened. A kiosk's two,
            # which the framework ends a trial with (`run.Interrupted`), strobe no
            # reason: the record alone says which (the kiosk plan's Call 4).
            self.card.emit(self.allocation.outcomes[result.outcome])
        if banked is not None:
            # **The task's rules at the trial's end** (the token design's §7), on its last
            # frame: its outcome's and its condition's gains and losses, each strobed as
            # the bank takes it (`_strobe_changes`), after the outcome marker -- whose
            # reason the task strobed just before it, the pair read together -- and before
            # `TRIAL_END`, so the trial's stream holds them (the plan's Task 18).
            taken_from = len(banked.bank.rows)
            # **A condition's tokens by the trial's own counting table** (the PI's ruling
            # R-C, 2026-12-21): its gain on a trial counted right, its loss on one counted
            # wrong, as the rules' counts read them (`rewardrules.Tally.wrong`).
            judged = self._scheduler._table(banked.condition)
            banked.bank.outcome(None if result.outcome is None else result.outcome.value,
                                banked.condition, result.frames,
                                right=result.outcome in RIGHT,
                                wrong=(result.outcome is not None
                                       and result.outcome not in RIGHT
                                       and (judged is None
                                            or judged.of(result.outcome,
                                                         _appeared(trial, result)) != OWED)))
            self._strobe_changes(banked.bank, taken_from, token_show)
        # **The trial closes after its outcome marker** (XC-155): `TRIAL_END`, for
        # every trial `run_trial` returned from -- one that reached no outcome (a
        # hang) ended too. A trial that raised never gets here and strobes none:
        # the card may be what failed, and wl-preproc infers its end
        # (`schema/events.py::_trial_stop_time`).
        self.card.emit(TRIAL_END)
        return Played(result, world, commanded_before, paid, pour_wait)

    def _paid_line(self, task: Task, played: Played) -> dict:
        """**What a trial of `task` commanded and paid, as its line says it**, read as the line is
        written, so a token exchange the boundary paid after it is its line's: one place for a
        run's trials, a calibration's dots and a rerun's.

        - `fluid_ml`, **the trial's whole commanded difference**, and `resume.read` adds it to every
          hand reward's `ml` in `controls.jsonl` (XC-026 spec §4). Disjoint today: a hand reward is
          given only outside a trial. One given during a trial (XC-157, unbuilt) would land in both,
          and a resume would overcount the fluid and shrink the supplement: XC-157 counts it here
          or in its row, never both (the final review's I5); and `last_reward_at`, when the last of
          it was delivered, null for none.
        - **What it paid, and from which sizes** (the reward structure's §13; its plan's Task 9):
          the label, and each reward its charge returned from, in order, from the rig's list
          emptied as it started (ruling F2), so a hand reward is never a trial's; `fluid_ml` is
          their sum. The mark from the first trial a person's change to a task's own amount applied
          to (§9), the last trial numbered being this one.
        - How long its start waited for the pour before it (§12; the plan's Task 12), null on a
          kiosk lane's line, whose kiosk waits for its pump at its own boundary (XC-807)."""
        commanded = self.welfare.commanded
        return dict(
            fluid_ml=commanded - played.commanded_before,
            last_reward_at=(self.welfare.last_delivery_wall_at
                            if commanded > played.commanded_before else None),
            reward_sizes=rewards_of(task).kind,
            rewards=() if played.paid is None else tuple(
                entry.as_record(at) for entry, at in played.paid),
            task_amounts_changed=(
                self.task_amounts_changed_from is not None
                and self._levels.trials >= self.task_amounts_changed_from),
            pour_wait_s=None if self.spec.lane is not None else played.pour_wait_s)

    def await_return(self, give_up: threading.Event, heartbeat: float = 1.0) -> None:
        """Keep a rig session's out-of-cage clock visible until the animal is home.

        **P4d-2a.** Since ruling 4 (PI, 2026-09-20) the interval runs on the wall
        until the return, but nothing published it after the last trial, so a console
        showed a frozen clock and a limit crossed after the loop was seen by nobody.
        This publishes a frame every `heartbeat` seconds -- **a display cadence for a
        console, not a measurement of this system**, and well inside `ZmqConsole`'s
        5 s receive timeout so a waiting console never times out between frames -- with
        the clock read from the wall, as every welfare duration is (P4d-2a spec §10).

        **Draining the link is for post-loop refusals now, never for the return
        itself** (P4d-2a spec §10, Task 8). It used to be where the return could
        arrive too, drained here and routed by `_command` to `returned_to_cage`; the
        PI ruled the wl-works ELN owns the return, not a console, so `link.py` carried
        no such command until P4d-2b b3a's `EndSession`, which is `wlx taskd`'s and is
        refused here like any other command after the loop. What still arrives here is
        a late `SetParameter` or `Stop`, and `_command` still refuses both with the
        session's one sentence for the post-loop phase (see its own docstring) and puts
        the refusal on the wire for whoever is watching.

        **It ends when the return is recorded, by the terminal alone, from another
        thread** (`cli._close_interval` runs this method on a background thread while
        `_settle_return` holds the terminal prompt on its own) -- this loop notices
        through `welfare.returned_wall_at`, never by being told, and then publishes
        one `closed` frame. **It never ends on its own otherwise**: `give_up` is its
        owner's to set, and then it publishes nothing further and the owner writes
        `return_not_recorded`.

        **A head a fault left fixed is released first.** `run()` releases it at a
        normal end, but a fault re-raises past that, and `welfare` refuses a return
        while the head is recorded as fixed. Head-post release bounds nothing (PI,
        2026-09-19, restated 2026-09-26), so it is marked here rather than asked for.

        **One frame naming the fault, then it propagates unchanged** -- the same rule
        `run()`'s own `except Exception as fault:` follows (fix round 1), covering
        whatever this method's own work can still raise -- the head release on entry
        (final review M7), `link.drain()`, `_command`, `_publish()` -- now that
        `returned_to_cage` is never one of them. Left
        unguarded, such an exception would escape with `phase` stuck at
        `awaiting_return` forever, no `closed` frame, and -- on the background thread
        `cli._close_interval` runs this on -- a traceback nobody joins. This publishes
        one `fault` frame, unguarded as `run()`'s is (a second failure here chains
        onto the first rather than hiding it), and then re-raises. **Surfacing that
        exception is the thread's owner's job, never this method's**:
        `cli._close_interval` re-raises it on the main thread rather than swallowing
        or retrying it. A write failure recording the return itself is no longer this
        method's to guard at all -- `returned_to_cage` runs only on the terminal's own
        thread now, and `test_a_failed_row_write_is_never_swallowed`
        (`tests/test_taskd.py`) pins that it is not swallowed there.

        A cage-side session has no interval, and this returns at once.
        """
        if self.spec.deployment is Deployment.CAGE_SIDE:
            return
        if self._scheduler is None:
            raise RuntimeError(
                "await_return before run() started a run: there is no session "
                "whose clock could be published"
            )
        try:
            # Inside the handler (final review M7): a card that fails strobing
            # `HEAD_RELEASED` is a post-loop fault like any other here, and gets the
            # frame that names it. It escaped with none until then.
            if (
                self.welfare.fixed_wall_at is not None
                and self.welfare.released_wall_at is None
            ):
                self.head_released(self.wall_now())
            self.phase = "awaiting_return"
            while self.welfare.returned_wall_at is None and not give_up.is_set():
                for command in self.link.drain():
                    self._command(command, self._index)
                if self.welfare.returned_wall_at is not None:
                    break
                self._publish()
                give_up.wait(heartbeat)
            if self.welfare.returned_wall_at is not None:
                self.phase = "closed"
                self._publish()
        except Exception as fault:
            self.stopped_because = (
                f"fault after the loop, the return may not be recorded: "
                f"{type(fault).__name__}: {fault}"
            )
            self.stop_kind = "fault"
            self._publish()
            raise
