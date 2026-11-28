"""**The once-per-task description the setting drawings are drawn from** (the setting drawings
design, `docs/superpowers/specs/2026-11-20-setting-drawings-design.md` §5.1-§5.3; approved by the
PI 2026-11-20): `describe` turns a run's `Task` and its viewports into **names and structure, never
values** -- which drawing kinds each setting has, the trial timeline walked from the task's states,
the screen, the looks, the colors, the special trials, the plan, and the relations the page's
layout *estimate* reads. Values come from the frame's rows and the page's drafts, so one
description serves a whole run.

**Every leaf that refers to a setting is its name**; a number is a task literal (a fixed position,
a staircase's hardest end, a criterion written in) or a rig number (a viewport's centimeters, the
field's half-angles, the vergence offset, the hues' linear sRGB at their set's own luminance),
never a setting's value: changing every `Param.start` leaves the description equal.

**Kinds by structure, not by a list** (§5.3's second table), so another task needs none: a seconds
setting timing a state on the walked path is a `timeline` (`timeline-catch` where it times catch
trials alone) and a `distribution`; a tolerance an `allowance`; a window's radius or scale, an
array's count, ring, size or phase, a stimulus's position a `screen`; a fixation look, its size or
hole `fixation` and `screen`, its color, saturation or brightness `fixation`; the pool and the two
looks it draws into `pairings`; the array's brightness or fraction `brightness` and `pairings`; a
share `shares`; a group of shares `shares` and `timeline-catch`; a criterion's bar or window, the
margin and their groups `answers`; a staircase's counts or their group `staircase-rule`; a
staircase's step or floor `staircase-levels`. A ceiling is no setting of the task and gets nothing;
a setting placed nowhere is absent, and the page says "no drawing for this setting yet".

**The walk** (§5.1): from the structure's `start` toward its correct outcome (`CORRECT`, or
`CORRECT_REJECT` for a catch), each state leaving by the edge nearest that outcome. An `After` is a
wait of its seconds; a `Hold` a hold of its seconds, its state's plain `After` its limit; any other
guard (`Entered`, `Exited`, `SaccadeTo` ...) runs "up to" that `After`. Each segment's `marks` are
the event words strobed **as it ends**: its edge's `Mark`s, then the next state's entry `Mark`s
(`mark_words`, from the allocation's names; an `OUTCOME_*` code is never a mark, since the trial's
end is labeled by its outcome). Every other edge of a path state is a branch, its guard in the
review report's words (`review._guard_label`), to its outcome straight (`"to"` then `None`) or
through the state it names (`"to"`), the error state that blanks the screen for its timeout
(`"then"`, that wait's setting).

Pure: no I/O, no clock, no logging. `taskd` calls it once per run start, between runs, never in a
trial. Not welfare-critical: it reads the task and the rig, and nothing it returns reaches reward,
the session's clocks or stimulation.
"""

from __future__ import annotations

import hashlib
import json
import math

from wl_xcon.codes import Allocation
from wl_xcon.declarations import color_set_lights
from wl_xcon.geometry import Geometry, separation_deg
from wl_xcon.photometry import SRGB, ColorSetLight, realized
from wl_xcon.review import _guard_label
from wl_xcon.task import (
    After,
    Annulus,
    Array,
    Blank,
    Cross,
    Disc,
    Exited,
    Hold,
    Mark,
    ObjectWindows,
    Outcome,
    P,
    Polar,
    SaccadeTo,
    Show,
    Square,
    Task,
    Trial,
    Update,
    Window,
    actions_of,
    array_actions,
    is_point,
    kind_words,
)
from wl_xcon.viewport import Viewport

#: The description's own version: a page reading another draws nothing from it. 2 since the
#: drawings' try-out revision (2026-11-27): an array's `place`, and `colors.odd_fraction`.
DRAWINGS_VERSION = 2

#: **Every drawing kind** (§5.2), the words `drawings` maps each setting to, in its order.
KINDS = ("timeline", "timeline-catch", "allowance", "distribution", "screen", "fixation",
         "pairings", "brightness", "shares", "answers", "staircase-rule", "staircase-levels")

#: **The layout codes the page estimates** (the plan's Call 10, the PI's list): the page's copy of
#: the layout checks covers these alone; `window-inside-object`, `scaled-small`,
#: `longer-than-declared` and the color codes are the rig's alone.
ESTIMATED = ("stimulus-off-screen", "crowded-array", "answer-window-reaches-objects",
             "overlapping-windows", "objects-touch", "specials-over-100")

#: **Each timeline's title, by the outcome its path ends at** (§5.2, Q2: one correct trial; the
#: catch settings show the catch trial). Words the spec fixes for the first; the second follows it.
TITLES = {Outcome.CORRECT: "One trial, a correct one",
          Outcome.CORRECT_REJECT: "One catch trial, a correct reject"}

#: The outcomes a path is walked to, the first a structure reaches.
_GOALS = (Outcome.CORRECT, Outcome.CORRECT_REJECT)

#: An allocation name's prefix for the codes that end a trial, never drawn as marks (§5.1).
_OUTCOME_PREFIX = "OUTCOME_"

#: The fields of an appearance that are full widths in degrees (`check._SIZES`'s list).
_SIZES = ("size", "width", "height", "length", "thickness", "outer", "sigma", "aperture")

#: What `background: None` is: the engine's black bottom layer (`Trial.background`).
_BLACK = "#000000"

#: **Each role a setting takes in the task's structure, and the kinds it gives, in this order**:
#: a setting with several roles takes each role's kinds in turn, each kind once.
_ROLE_KINDS = (
    ("timing", ("timeline", "distribution")),
    ("timing-catch", ("timeline-catch", "distribution")),
    ("tolerance", ("allowance",)),
    ("fixation", ("fixation", "screen")),
    ("fixation-color", ("fixation",)),
    ("screen", ("screen",)),
    ("pool", ("pairings",)),
    ("light", ("brightness", "pairings")),
    ("share", ("shares",)),
    ("answers", ("answers",)),
    ("staircase-rule", ("staircase-rule",)),
    ("staircase-levels", ("staircase-levels",)),
)


def mark_words(name: str) -> str:
    """**An event code's allocation name in words** (the plan's Call 11; §5.1, Q3): lowercased,
    `_` as spaces, so `ARRAY_ON` is "array on" and `GO_CUE` "go cue". Formatting, not derivation."""
    return name.lower().replace("_", " ")


def key_of(body: dict, viewports) -> str:
    """**The description's key**: 16 hex of the SHA-256 of `body`'s canonical JSON (sorted keys, no
    spaces, ASCII), `:`, and 8 hex of the SHA-256 of the viewports' own numbers, so a page holding
    a description knows a new one by its key, and the stereoscope's viewports from direct view's."""
    content = hashlib.sha256(_canonical(body).encode("ascii")).hexdigest()[:16]
    views = hashlib.sha256(_canonical([_viewport_numbers(vp) for vp in viewports])
                           .encode("ascii")).hexdigest()[:8]
    return f"{content}:{views}"


def describe(task: Task, viewports: "tuple[Viewport, ...]", *, allocation: Allocation,
             geometry: Geometry) -> dict:
    """**The once-per-task description** (§5.1): top-level `version`, `key`, `drawings` (each
    setting's or group title's kinds, in order), `labels` (each setting's plain name), `timelines`
    (by structure), `screen`, `looks`, `colors`, `specials`, `plan` and `estimate`
    (`relations`). Names and structure, never values; JSON-ready (lists, dicts, text, finite
    numbers, `None`). Between runs, never in a trial; it raises on nothing a task can hold, leaving
    out what it cannot place."""
    declared = {param.name: param for param in task.params}
    names = mark_names(allocation)
    timelines = {name: _timeline(structure, names) for name, structure in task.structures.items()}
    body = {
        "version": DRAWINGS_VERSION,
        "drawings": _drawings(task, declared, timelines),
        "labels": {name: (param.label or name) for name, param in declared.items()},
        "timelines": timelines,
        "screen": _screen(task, viewports, geometry),
        "looks": _looks(task, declared),
        "colors": _colors(task),
        "specials": [{"kind": special.kind, "share": special.share.name,
                      "structure": special.structure,
                      "label": getattr(declared.get(special.share.name), "label", "")
                      or special.share.name}
                     for special in task.specials],
        "plan": _plan(task),
        "estimate": {"codes": list(ESTIMATED),
                     "relations": relations(task, viewports, geometry)},
    }
    rest = {key: value for key, value in body.items() if key != "version"}
    return {"version": DRAWINGS_VERSION, "key": key_of(body, viewports), **rest}


def mark_names(allocation: Allocation) -> dict:
    """Each allocated code's mark words, by code; `None` for an outcome's code, never drawn as a
    mark (§5.1)."""
    return {code: None if name.startswith(_OUTCOME_PREFIX) else mark_words(name)
            for code, name in allocation.task_events.items() if isinstance(name, str)}


# --- Leaves -----------------------------------------------------------------------------------


def _number(value: object) -> "int | float | None":
    """A number as JSON holds it: a finite float, an int, else `None` (a `bool` is no number)."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and math.isfinite(value):
        return value
    return None


def _ref(value: object) -> "str | int | float | None":
    """A value as the description holds it: a setting by its name, a literal number as itself,
    anything else `None`."""
    if isinstance(value, P):
        return value.name
    return _number(value)


def _at(at: object) -> object:
    """A position: a setting by name, a `Polar` as `{"eccentricity", "direction"}`, a pair as
    `[x, y]`, each part a name or a literal; `None` for what is none of these."""
    if isinstance(at, P):
        return at.name
    if isinstance(at, Polar):
        return {"eccentricity": _ref(at.eccentricity), "direction": _ref(at.direction)}
    if isinstance(at, (tuple, list)) and len(at) == 2:
        return [_ref(at[0]), _ref(at[1])]
    return None


def _words(outcome: object) -> "str | None":
    """An outcome in words, `fixation break` for `FIXATION_BREAK`."""
    return outcome.value.replace("_", " ") if isinstance(outcome, Outcome) else None


def _canonical(value: object) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def _viewport_numbers(vp: Viewport) -> dict:
    return {"eye": vp.eye, "width_px": _number(vp.width_px), "height_px": _number(vp.height_px),
            "pitch_cm": [_number(float(p)) for p in vp.pitch_cm],
            "distance_cm": _number(float(vp.distance_cm)),
            "ahead_cm": [_number(float(a)) for a in vp.ahead_cm]}


# --- The timeline -----------------------------------------------------------------------------


def _goal(trial: Trial) -> "Outcome | None":
    """The outcome a structure's path is walked to: `CORRECT`, else `CORRECT_REJECT`, else none."""
    reached = {edge.to for state in trial.states for edge in state.go}
    return next((goal for goal in _GOALS if goal in reached), None)


def _distances(trial: Trial, goal: "Outcome | None") -> dict:
    """Each state's least count of edges to `goal`, for the states that reach it."""
    if goal is None:
        return {}
    distance: dict[str, int] = {}
    for _ in range(len(trial.states)):
        changed = False
        for state in trial.states:
            for edge in state.go:
                if edge.to == goal:
                    step = 1
                elif isinstance(edge.to, str) and edge.to in distance:
                    step = distance[edge.to] + 1
                else:
                    continue
                if step < distance.get(state.name, math.inf):
                    distance[state.name] = step
                    changed = True
        if not changed:
            break
    return distance


def _plain_after(state, skip: int) -> "After | None":
    """The state's first `After` timed from its entry, the edge at `skip` aside."""
    return next((edge.guard for at, edge in enumerate(state.go)
                 if at != skip and isinstance(edge.guard, After) and edge.guard.since is None),
                None)


def _time(state, at: int) -> dict:
    guard = state.go[at].guard
    limit = _plain_after(state, at)
    if isinstance(guard, After):
        return {"kind": "wait", "setting": _ref(guard.seconds), "limit": None}
    if isinstance(guard, Hold):
        return {"kind": "hold", "setting": _ref(guard.seconds),
                "limit": None if limit is None else _ref(limit.seconds)}
    return {"kind": "up_to", "setting": None if limit is None else _ref(limit.seconds),
            "limit": None}


def _marks(actions, names: dict) -> list:
    """The words of each `Mark` among `actions`: its allocated name's, an outcome's left out, a code
    the allocation does not name said by its number (the load refuses one in a task's own `Mark`)."""
    words = [names[action.code] if action.code in names else f"code {action.code}"
             for action in actions if isinstance(action, Mark)]
    return [word for word in words if word is not None]


def _end(to: object, states: dict) -> tuple:
    """Where an edge that leaves the path ends: `(outcome words, the timeout's setting)`. An
    outcome is itself; a state that waits once and ends (`_timeout`'s) gives its outcome and that
    wait; any other state the first outcome it reaches, with no timeout; nothing reached, `None`."""
    if isinstance(to, Outcome):
        return _words(to), None
    state = states.get(to)
    if state is None:
        return None, None
    if (len(state.go) == 1 and isinstance(state.go[0].guard, After)
            and isinstance(state.go[0].to, Outcome)):
        return _words(state.go[0].to), _ref(state.go[0].guard.seconds)
    seen, queue = {to}, [state]
    while queue:
        for edge in queue.pop(0).go:
            if isinstance(edge.to, Outcome):
                return _words(edge.to), None
            if isinstance(edge.to, str) and edge.to not in seen and edge.to in states:
                seen.add(edge.to)
                queue.append(states[edge.to])
    return None, None


def _timeline(trial: Trial, names: dict) -> dict:
    """**One structure's timeline** (§5.1): its path from `start` to its correct outcome, each
    segment's time, its marks as it ends and its outcome at the last, and the branches off it."""
    goal = _goal(trial)
    distance = _distances(trial, goal)
    states = {state.name: state for state in trial.states}
    path: list[dict] = []
    branches: list[dict] = []
    name, walked = trial.start, set()
    while name in distance and name not in walked:
        walked.add(name)
        state = states[name]
        steps = [(0 if edge.to == goal else distance.get(edge.to, math.inf)
                  if isinstance(edge.to, str) else math.inf, at)
                 for at, edge in enumerate(state.go)]
        _, at = min(steps)
        edge = state.go[at]
        after = states.get(edge.to) if isinstance(edge.to, str) else None
        path.append({"state": name, "time": _time(state, at),
                     "marks": _marks([*edge.do, *(after.enter if after else ())], names),
                     "outcome": _words(edge.to) if edge.to == goal else None})
        for other, branch in enumerate(state.go):
            if other == at:
                continue
            outcome, then = _end(branch.to, states)
            branches.append({"from": name, "when": _guard_label(branch.guard),
                             "to": branch.to if isinstance(branch.to, str) else None,
                             "outcome": outcome, "then": then})
        if edge.to == goal:
            break
        name = edge.to
    tolerances = trial.tolerances
    return {"title": TITLES.get(goal), "path": path, "branches": branches,
            "tolerances": {"blink": _ref(getattr(tolerances, "blink", None)),
                           "tracker_lost": _ref(getattr(tolerances, "tracker_lost", None))},
            "outcome": _words(goal)}


def _timed(timeline: dict) -> list:
    """The settings a timeline's segments and branches are timed by."""
    found = []
    for segment in timeline["path"]:
        found += [segment["time"]["setting"], segment["time"]["limit"]]
    found += [branch["then"] for branch in timeline["branches"]]
    return [name for name in found if isinstance(name, str)]


# --- Kinds ------------------------------------------------------------------------------------


def _each_choice(value: object, declared: dict, inside: frozenset = frozenset()):
    """`value` itself, or each choice of the setting it names (each setting walked once)."""
    if isinstance(value, P):
        param = declared.get(value.name)
        if param is None or value.name in inside:
            return
        for choice in param.choices:
            yield from _each_choice(choice, declared, inside | {value.name})
        return
    yield value


def _look_settings(looks: object, declared: dict) -> "tuple[list, list, list]":
    """An appearance's settings: `(sizes, colors, lights)`, each a list of names -- its full widths
    and a ring's hole, its color settings, and the settings a color-set light reads."""
    sizes, colors, lights = [], [], []
    for look in _each_choice(looks, declared):
        for field in (*_SIZES, "inner"):
            value = getattr(look, field, None)
            if isinstance(value, P):
                sizes.append(value.name)
        color = getattr(look, "color", None)
        if isinstance(color, P):
            colors.append(color.name)
        for light in _each_choice(color, declared):
            if isinstance(light, ColorSetLight):
                lights += [part.name for part in (light.fraction, light.luminance,
                                                  light.saturation) if isinstance(part, P)]
    return sizes, colors, lights


def _arrays_of(looks: object, declared: dict) -> list:
    return [one for one in _each_choice(looks, declared) if isinstance(one, Array)]


def _roles(task: Task, declared: dict, timelines: dict) -> dict:
    """Each setting's roles in the task's structure, in the order first met."""
    roles: dict[str, list] = {}

    def add(name: object, role: str) -> None:
        if isinstance(name, P):
            name = name.name
        if isinstance(name, str) and name in declared and role not in roles.setdefault(name, []):
            roles[name].append(role)

    def position(at: object) -> None:
        if isinstance(at, P):
            add(at, "screen")
        elif isinstance(at, Polar):
            add(at.eccentricity, "screen")
            add(at.direction, "screen")
        elif isinstance(at, (tuple, list)):
            for part in at:
                add(part, "screen")

    catch = {name for name, line in timelines.items() if line["outcome"] == _words(_GOALS[1])}
    in_catch = {name for structure in catch for name in _timed(timelines[structure])}
    elsewhere = {name for structure, line in timelines.items() if structure not in catch
                 for name in _timed(line)}
    for name in declared:
        if name in elsewhere:
            add(name, "timing")
        elif name in in_catch:
            add(name, "timing-catch")
    pool = task.pool
    if pool is not None:
        for name in (pool.setting, pool.odd, pool.distractor):
            add(name, "pool")
    for structure in task.structures.values():
        for value in (getattr(structure.tolerances, "blink", None),
                      getattr(structure.tolerances, "tracker_lost", None)):
            add(value, "tolerance")
        for window in structure.windows:
            if isinstance(window, ObjectWindows):
                add(window.radius, "screen")
                add(window.scale, "screen")
            else:
                add(window.radius, "screen")
                position(window.at)
        for _, action in actions_of(structure):
            if isinstance(action, Show):
                looks, at = action.stimulus.looks, action.stimulus.at
                position(at)
            elif isinstance(action, Update) and "looks" in action.changes():
                looks = action.looks
            else:
                continue
            arrays = _arrays_of(looks, declared)
            if arrays:
                for array in arrays:
                    for part in (array.n, array.radius, array.phase, array.target,
                                 array.place):
                        add(part, "screen")
                    for objects in (array.looks, array.among):
                        if isinstance(objects, P) and not (pool is not None and objects.name in (
                                pool.odd, pool.distractor)):
                            add(objects, "screen")
                        sizes, _, lights = _look_settings(objects, declared)
                        for name in sizes:
                            add(name, "screen")
                        for name in lights:
                            add(name, "light")
                continue
            add(looks, "fixation")
            sizes, colors, lights = _look_settings(looks, declared)
            for name in sizes:
                add(name, "fixation")
            for name in (*colors, *lights):
                add(name, "fixation-color")
    for special in task.specials:
        add(special.share, "share")
    for plan in task.plans.values():
        for block in plan.blocks:
            for part in block.criterion or ():
                add(part, "answers")
            staircase = block.staircase
            if staircase is not None:
                add(staircase.down, "staircase-rule")
                add(staircase.up, "staircase-rule")
                add(getattr(staircase.levels, "by", None), "staircase-levels")
                add(getattr(staircase.levels, "start", None), "staircase-levels")
        for part in getattr(plan.order, "fall_back", None) or ():
            add(part, "answers")
        add(getattr(plan.order, "margin", None), "answers")
    return roles


def _kinds(roles: list) -> list:
    kinds: list[str] = []
    for role, given in _ROLE_KINDS:
        if role in roles:
            kinds += [kind for kind in given if kind not in kinds]
    return kinds


def _drawings(task: Task, declared: dict, timelines: dict) -> dict:
    """**Each setting's kinds and each group's** (§5.3), in the task's order; a setting placed
    nowhere is absent. A group of shares takes the shares and, where a special plays a catch, the
    catch trial; a group of a criterion's or a staircase's settings their kind; another group each
    of its settings' kinds in turn."""
    roles = _roles(task, declared, timelines)
    drawings = {name: kinds for name in declared
                for kinds in (_kinds(roles.get(name, [])),) if kinds}
    catch = any(timelines.get(special.structure, {}).get("outcome") == _words(_GOALS[1])
                for special in task.specials)
    for group in task.groups:
        held = {role for name in group.settings for role in roles.get(name, [])}
        if "share" in held:
            kinds = ["shares", *(["timeline-catch"] if catch else [])]
        elif "answers" in held:
            kinds = ["answers"]
        elif "staircase-rule" in held:
            kinds = ["staircase-rule"]
        elif "staircase-levels" in held:
            kinds = ["staircase-levels"]
        else:
            kinds = []
            for name in group.settings:
                kinds += [kind for kind in drawings.get(name, []) if kind not in kinds]
        if kinds and group.name not in drawings:
            drawings[group.name] = kinds
    return drawings


# --- The screen, the looks and the colors -----------------------------------------------------


def _field(geometry: Geometry) -> dict:
    """**The field a stimulus is drawn in, as `_offscreen_stimuli` reads it** (`Geometry.can_show`):
    `half_deg` the half-field on each axis; `box_cm` that box as `[left, bottom, right, top]` in
    the centimeters `demoscreen.cm_of` draws in, `D·tan` of each axis's degrees; `housings_cm` each
    light sensor's housing, widened by its margin, in the same frame (the check maps a position to
    the panel's corner-origin cm as `W/2 + D·tan x`). Rig numbers, never a setting's."""
    h, v = geometry.half_field_h_deg, geometry.half_field_v_deg
    d = geometry.viewing_distance_cm
    across, up = d * math.tan(math.radians(h)), d * math.tan(math.radians(v))
    half_w, half_h = geometry.panel_width_cm / 2, geometry.panel_height_cm / 2
    housings = [[_number(float(one.left_cm - one.margin_cm - half_w)),
                 _number(float(one.bottom_cm - one.margin_cm - half_h)),
                 _number(float(one.right_cm + one.margin_cm - half_w)),
                 _number(float(one.top_cm + one.margin_cm - half_h))]
                for one in geometry.housings]
    return {"half_deg": [_number(h), _number(v)],
            "box_cm": [_number(-across), _number(-up), _number(across), _number(up)],
            "housings_cm": housings}


def _shape(look: object) -> dict:
    """One appearance as a drawing's shape, each size a name or a literal."""
    color = _light_or_name(getattr(look, "color", None))
    if isinstance(look, Disc):
        return {"shape": "disc", "size": _ref(look.size), "color": color}
    if isinstance(look, Square):
        return {"shape": "square", "size": _ref(look.size), "color": color}
    if isinstance(look, Annulus):
        return {"shape": "ring", "outer": _ref(look.outer), "inner": _ref(look.inner),
                "color": color}
    if isinstance(look, Cross):
        return {"shape": "cross", "size": _ref(look.size), "thickness": _ref(look.thickness),
                "color": color}
    if isinstance(look, Blank):
        return {"shape": "blank"}
    return {"shape": kind_words(look).lower()}


def _light(light: object) -> "dict | None":
    """A color-set light: its hue and set by name, its fraction, luminance and saturation each a
    name or a literal (`None` luminance, the set's own)."""
    if not isinstance(light, ColorSetLight):
        return None
    return {"light": light.color, "set": light.colorset.name, "fraction": _ref(light.fraction),
            "luminance": _ref(light.luminance), "saturation": _ref(light.saturation)}


def _light_or_name(color: object) -> object:
    return color.name if isinstance(color, P) else _light(color)


def _look_ref(looks: object) -> object:
    return looks.name if isinstance(looks, P) else _shape(looks)


def _place_ref(place: object) -> object:
    """**An array's place** (`task.Array.place`): a place setting by its name; a literal place
    (`"any"` or `"chosen"`) as `{"literal": it}`, so no word is read as a setting's name; `None`
    for an array whose target is its `target` alone."""
    if isinstance(place, P):
        return place.name
    return {"literal": place} if isinstance(place, str) else None


def _array(array: Array, declared: dict) -> dict:
    sizes = [size for objects in (array.looks, array.among)
             for look in _each_choice(objects, declared)
             for size in (_ref(getattr(look, "size", None)),) if size is not None]
    return {"n": _ref(array.n), "radius": _ref(array.radius), "size": sizes[0] if sizes else None,
            "phase": _ref(array.phase), "target": _ref(array.target),
            "place": _place_ref(array.place),
            "looks": _look_ref(array.looks), "among": _look_ref(array.among),
            "found_by": array.found_by}


def _ordered(task: Task) -> list:
    """The task's structures, its default first."""
    return [task.trial, *(s for name, s in task.structures.items() if name != task.default)]


def _background(trial: Trial) -> object:
    from wl_xcon.photometry import _XYZ, srgb_hex, xyY

    background = trial.background
    if background is None:
        return _BLACK
    if isinstance(background, P):
        return background.name
    if isinstance(background, xyY):
        try:
            return srgb_hex(_XYZ(background))
        except (ValueError, ZeroDivisionError):
            return None
    return None


def _screen(task: Task, viewports, geometry: Geometry) -> dict:
    """**The screen** (§5.1, §5.2's drawing 3): each viewport's rig numbers and field; the default
    structure's background; each stimulus a `Show` puts up (the default structure's first), its
    look by name or as a shape and an array's parts by name, an `Update`'s new look as `act_looks`;
    each window, a hand-written one's center and radius, an array's family's radius or scale."""
    declared = {param.name: param for param in task.params}
    field = _field(geometry)
    screen_viewports = [{
        "eye": vp.eye, "distance_cm": _number(float(vp.distance_cm)),
        "width_cm": _number(float(vp.width_px * vp.pitch_cm[0])),
        "height_cm": _number(float(vp.height_px * vp.pitch_cm[1])),
        "ahead_cm": [_number(float(a)) for a in vp.ahead_cm], "field": field,
    } for vp in viewports]
    stimuli: dict[str, dict] = {}
    windows: list[dict] = []
    for structure in _ordered(task):
        for _, action in actions_of(structure):
            if isinstance(action, Show):
                stimulus = action.stimulus
                if stimulus.name in stimuli:
                    continue
                arrays = _arrays_of(stimulus.looks, declared)
                stimuli[stimulus.name] = {
                    "name": stimulus.name, "at": _at(stimulus.at), "eye": stimulus.eye,
                    "disparity": _ref(stimulus.disparity),
                    "looks": None if isinstance(stimulus.looks, Array) else _look_ref(
                        stimulus.looks),
                    "act_looks": None,
                    "array": _array(arrays[0], declared) if arrays else None}
            elif (isinstance(action, Update) and "looks" in action.changes()
                  and action.stimulus in stimuli
                  and stimuli[action.stimulus]["act_looks"] is None
                  and not _arrays_of(action.looks, declared)):
                stimuli[action.stimulus]["act_looks"] = _look_ref(action.looks)
        for window in structure.windows:
            if isinstance(window, ObjectWindows):
                entry = {"of": window.of, "radius": _ref(window.radius),
                         "scale": _ref(window.scale), "eye": window.eye}
            else:
                entry = {"name": window.name, "at": _at(window.at), "radius": _ref(window.radius),
                         "on": window.on if isinstance(window.on, str) else None,
                         "eye": window.eye}
            if entry not in windows:
                windows.append(entry)
    # The stereoscope's vergence offset, a rig number as the viewports are (the whole-build
    # review's M3): each eye's image of a stimulus is shifted by it (`screen._eyes`), whatever the
    # estimate's relations say of any one stimulus; 0 in direct view, `None` where it cannot be read.
    return {"viewports": screen_viewports, "background": _background(task.trial),
            "stimuli": list(stimuli.values()), "windows": windows,
            "vergence_half_deg": _vergence(geometry)}


def _looks(task: Task, declared: dict) -> dict:
    """**Each look setting a stimulus not an array wears** (§5.2's drawing 4), its choices as
    shapes; and each color setting those looks read, its choices as lights."""
    looks: dict[str, list] = {}
    for structure in _ordered(task):
        for _, action in actions_of(structure):
            if isinstance(action, Show):
                given = action.stimulus.looks
            elif isinstance(action, Update) and "looks" in action.changes():
                given = action.looks
            else:
                continue
            if _arrays_of(given, declared):
                continue
            if isinstance(given, P) and given.name in declared and given.name not in looks:
                looks[given.name] = [_shape(choice) for choice in declared[given.name].choices]
            for name in _look_settings(given, declared)[1]:
                if name in declared and name not in looks:
                    looks[name] = [_light(choice) for choice in declared[name].choices]
    return looks


def _hue(look: object) -> "str | None":
    color = getattr(look, "color", None)
    return color.color if isinstance(color, ColorSetLight) else None


def _colors(task: Task) -> dict:
    """**The pool's colors** (§5.2's drawings 5 and 6): the pool's setting, the settings its
    lights' luminance, the target's fraction (`odd_fraction`, the drawings' try-out revision's
    "Target brightness") and the distractors' (`fraction`) are read from, each a setting's name or
    a literal number (`None` where no light gives one), each pairing as
    `[its bit, the odd one's hue, the distractors' hue]`; and **each hue's linear sRGB** at its
    set's own luminance, `set_cd_m2` (`photometry.SRGB.weights_of` of its light as the set is
    realized on the sRGB standard), which the page scales by the draft's luminance and fraction.
    A hue whose set the standard cannot show is left out. Two sets naming one hue: the first's."""
    pool = task.pool
    luminance = fraction = odd_fraction = None
    members = []
    if pool is not None:
        for at, (odd, among) in enumerate(pool.choices):
            members.append([1 << at, _hue(odd), _hue(among)])
            odd_light, among_light = getattr(odd, "color", None), getattr(among, "color", None)
            if luminance is None and isinstance(odd_light, ColorSetLight):
                luminance = _ref(odd_light.luminance)
            if odd_fraction is None and isinstance(odd_light, ColorSetLight):
                odd_fraction = _ref(odd_light.fraction)
            if fraction is None and isinstance(among_light, ColorSetLight):
                fraction = _ref(among_light.fraction)
    linear: dict[str, list] = {}
    set_cd_m2 = None
    for light in color_set_lights(task):
        colorset = light.colorset
        if set_cd_m2 is None:
            set_cd_m2 = _number(colorset.luminance_cd_m2)
        elif _number(colorset.luminance_cd_m2) != set_cd_m2:
            continue
        try:
            shown = realized(colorset, SRGB)
        except ValueError:
            continue
        for hue, xyz in shown.xyz.items():
            if hue not in linear:
                linear[hue] = [_number(float(w)) for w in SRGB.weights_of(xyz)]
    return {"pool": None if pool is None else pool.setting, "luminance": luminance,
            "odd_fraction": odd_fraction, "fraction": fraction, "members": members,
            "linear": linear, "set_cd_m2": set_cd_m2}


def _plan(task: Task) -> "dict | None":
    """**The task's first plan** (the one a run preselects; §5.2's drawings 8 and 9): its stages,
    the bar to move up (the first stage's criterion with one) and back, the margin, and each
    staircase's setting, floor, hardest end, step and counts, each a name or a literal."""
    if not task.plans:
        return None
    name, plan = next(iter(task.plans.items()))
    up = next((block.criterion for block in plan.blocks if block.criterion is not None), None)
    back = getattr(plan.order, "fall_back", None)
    staircases = []
    for block in plan.blocks:
        staircase = block.staircase
        if staircase is None:
            continue
        levels = staircase.levels
        if isinstance(levels, tuple):
            floor = _ref(levels[0]) if levels else None
            end = _ref(levels[-1]) if levels else None
            step, written = None, [_ref(level) for level in levels]
        else:
            floor, end, step, written = _ref(levels.start), _ref(levels.end), _ref(levels.by), None
        staircases.append({"stage": block.name, "setting": staircase.setting, "floor": floor,
                           "end": end, "step": step, "levels": written,
                           "down": _ref(staircase.down), "up": _ref(staircase.up)})
    return {"name": name, "stages": [block.name for block in plan.blocks],
            "up": None if up is None else [_ref(part) for part in up],
            "back": None if back is None else [_ref(part) for part in back],
            "margin": _ref(getattr(plan.order, "margin", None)),
            "staircases": staircases}


# --- The estimate's relations -----------------------------------------------------------------


def _merge(found: list, entry: dict, structure: str) -> None:
    """`entry` into `found`, once: an equal entry from another structure names it too."""
    for kept in found:
        if {k: v for k, v in kept.items() if k != "structures"} == entry:
            if structure not in kept["structures"]:
                kept["structures"].append(structure)
            return
    found.append({**entry, "structures": [structure]})


def _object_windows(declared_windows: ObjectWindows, array: Array, declared: dict) -> dict:
    """What an array's object windows' radius is read from (`check._window_reach`): a radius, or a
    scale times half the widest of the objects' sizes."""
    if declared_windows.scale is None:
        return {"radius": _ref(declared_windows.radius)}
    sizes = []
    for objects in (array.looks, array.among):
        sizes += [name for name in _widths(objects, declared) if name not in sizes]
    return {"scale": _ref(declared_windows.scale), "sizes": sizes}


def _widths(objects: object, declared: dict) -> list:
    """The full widths each look an array's object can be declares (`check._widest`'s fields):
    names, or literals."""
    found = []
    for look in _each_choice(objects, declared):
        for field in _SIZES:
            value = _ref(getattr(look, field, None))
            if value is not None and value not in found:
                found.append(value)
    return found


def _signs(eye: str) -> tuple:
    return {"left": (-1, ), "right": (1, )}.get(eye, (-1, 1))


def _vergence(geometry: Geometry) -> "float | None":
    try:
        return _number(geometry.vergence_half_deg)
    except ValueError:  # a stereoscope geometry with no half-IPD
        return None


def _shown(structure: Trial) -> list:
    """Each stimulus a structure puts up as each `Show` and `Update` leaves it (`check._as_updated`
    in short: an `Update` read over its stimulus's first `Show`)."""
    first: dict[str, object] = {}
    found = []
    for _, action in actions_of(structure):
        if isinstance(action, Show):
            first.setdefault(action.stimulus.name, action.stimulus)
            found.append(action.stimulus)
        elif isinstance(action, Update) and action.stimulus in first:
            changes = {k: v for k, v in action.changes().items()
                       if k in ("at", "looks", "disparity", "eye", "at_left", "at_right")}
            if changes:
                from dataclasses import replace

                found.append(replace(first[action.stimulus], **changes))
    return found


def relations(task: Task, viewports, geometry: Geometry) -> list:
    """**What the page's layout estimate reads** (§5.5; the plan's Call 10): each a dict of
    `code` (one of `ESTIMATED`), `subject`, `kind`, `structures` (where it holds) and its inputs,
    each a setting's name or a literal, as the named check reads them:

    - `field` (`stimulus-off-screen`, `check._offscreen_stimuli`): per stimulus and viewport,
      `eye`, `signs` (the eyes' images measured, -1 the left's at `x − d/2 + v`, +1 the right's at
      `x + d/2 − v`), `at` (or `at_left` and `at_right`, with no vergence), `disparity`,
      `shift_deg` (`v`, the vergence offset, a rig number) and `radius` (an array's ring, whose
      box's corners are what can leave the field); the field is that viewport's in `screen`.
    - `ring_spacing` (`crowded-array`, `check._crowded`; `objects-touch`, `check._objects_touch`):
      `n`, `radius`, `target_drawn`, `among_drawn`, and `windows` (the object windows' `radius`,
      or `scale` and `sizes`) for the one, `target_sizes` and `among_sizes` for the other.
    - `window_reach` (`answer-window-reaches-objects`, `check.answer_reaches`): the `window` whose
      exit starts the answer in `state`, its `window_radius`, the `array`, its `ring`, `apart_deg`
      (the two literal centers' separation) and the objects' `windows`.
    - `windows_meet` (`overlapping-windows`, `check._overlapping_windows`): the two hand-written
      windows one `state` scores, each `name`, `at` and `radius`.
    - `sum_over` (`specials-over-100`, `check._over_100`): the special kinds' `shares`, `over` 100.
    """
    declared = {param.name: param for param in task.params}
    found: list[dict] = []
    vergence = _vergence(geometry)
    for structure_name, structure in task.structures.items():
        for stimulus in _shown(structure):
            arrays = _arrays_of(stimulus.looks, declared)
            per_eye = stimulus.at_left is not None and stimulus.at_right is not None
            for vp in viewports:
                signs = [sign for sign in _signs(vp.eye) if sign in _signs(stimulus.eye)]
                if not signs:
                    continue
                _merge(found, {
                    "code": "stimulus-off-screen", "subject": stimulus.name, "kind": "field",
                    "eye": vp.eye, "signs": signs,
                    "at": None if per_eye else _at(stimulus.at),
                    "at_left": _at(stimulus.at_left) if per_eye else None,
                    "at_right": _at(stimulus.at_right) if per_eye else None,
                    "disparity": _ref(stimulus.disparity),
                    "shift_deg": 0.0 if per_eye else vergence,
                    "radius": _ref(arrays[0].radius) if arrays else None}, structure_name)
        families = [w for w in structure.windows if isinstance(w, ObjectWindows)]
        for _, name, _, array in array_actions(structure):
            shape = {"subject": name, "kind": "ring_spacing", "n": _ref(array.n),
                     "radius": _ref(array.radius),
                     "target_drawn": not isinstance(array.looks, Blank),
                     "among_drawn": not isinstance(array.among, Blank)}
            for family in families:
                if family.of == name:
                    _merge(found, {"code": "crowded-array", **shape,
                                   "windows": _object_windows(family, array, declared)},
                           structure_name)
            _merge(found, {"code": "objects-touch", **shape,
                           "target_sizes": _widths(array.looks, declared),
                           "among_sizes": _widths(array.among, declared)}, structure_name)
        for entry in _reaching(structure, declared):
            _merge(found, entry, structure_name)
        for entry in _meeting(structure):
            _merge(found, entry, structure_name)
    if task.specials:
        found.append({"code": "specials-over-100", "subject": "specials", "kind": "sum_over",
                      "shares": [special.share.name for special in task.specials], "over": 100,
                      "structures": [task.default]})
    return found


def _reaching(structure: Trial, declared: dict) -> list:
    """`window_reach` relations, where `check.answer_reaches` judges one: a state leaving on a
    hand-written window's exit for a state scoring a saccade on an array's objects, both centers
    literal points."""
    hand = {w.name: w for w in structure.windows if isinstance(w, Window)}
    families = {w.of: w for w in structure.windows if isinstance(w, ObjectWindows)}
    arrays: dict[str, tuple] = {}
    for _, action in actions_of(structure):
        if (isinstance(action, Show) and action.stimulus.name in families
                and isinstance(action.stimulus.looks, Array)):
            arrays.setdefault(action.stimulus.name, (action.stimulus.at, action.stimulus.looks))
    states = {state.name: state for state in structure.states}
    found = []
    for state in structure.states:
        for edge in state.go:
            if not (isinstance(edge.guard, Exited) and isinstance(edge.to, str)):
                continue
            window = hand.get(edge.guard.window)
            after = states.get(edge.to)
            if window is None or after is None:
                continue
            scored = {later.guard.window.split(".", 1)[0] for later in after.go
                      if isinstance(later.guard, SaccadeTo) and isinstance(later.guard.window, str)
                      and "." in later.guard.window}
            for name in sorted(scored & set(arrays)):
                at, array = arrays[name]
                if not (is_point(window.at) and is_point(at)):
                    continue
                try:
                    apart = separation_deg(*_point(window.at), *_point(at))
                except (OverflowError, ValueError):
                    continue
                found.append({"code": "answer-window-reaches-objects", "subject": window.name,
                              "kind": "window_reach", "state": state.name, "window": window.name,
                              "window_radius": _ref(window.radius), "array": name,
                              "ring": _ref(array.radius), "apart_deg": _number(apart),
                              "windows": _object_windows(families[name], array, declared)})
    return found


def _point(at: object) -> tuple:
    """A literal point as per-axis degrees (`task.position_of` of a point)."""
    from wl_xcon.task import position_of

    return position_of(at, {})


def _windows_named(guard: object) -> list:
    """The window names a guard reads, walking its fields (`check._window_refs` in short)."""
    found = []
    for field in getattr(guard, "__slots__", ()):
        value = getattr(guard, field, None)
        if field == "window" and isinstance(value, str):
            found.append(value)
        elif hasattr(value, "__slots__"):
            found += _windows_named(value)
    return found


def _meeting(structure: Trial) -> list:
    """`windows_meet` relations: each pair of hand-written windows one state scores."""
    hand = {w.name: w for w in structure.windows if isinstance(w, Window)}
    found, seen = [], set()
    for state in structure.states:
        scored = [name for edge in state.go for name in _windows_named(edge.guard) if name in hand]
        for at, first in enumerate(scored):
            for second in scored[at + 1:]:
                pair = tuple(sorted((first, second)))
                if first == second or pair in seen:
                    continue
                seen.add(pair)
                found.append({"code": "overlapping-windows",
                              "subject": f"{state.name}: {pair[0]} and {pair[1]}",
                              "kind": "windows_meet", "state": state.name,
                              "first": {"name": pair[0], "at": _at(hand[pair[0]].at),
                                        "radius": _ref(hand[pair[0]].radius)},
                              "second": {"name": pair[1], "at": _at(hand[pair[1]].at),
                                         "radius": _ref(hand[pair[1]].radius)}})
    return found
