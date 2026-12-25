"""What a human reviews instead of source.

ADR-0006's acceptance test: a task Claude wrote is approved from a rendered state
diagram, a table of every event code with the state that emits it, the declared
parameters with their ranges, and a simulation report. **If a task cannot be
reviewed from these, the design failed rather than the reviewer.**

The diagram is Mermaid, so it renders in the repository, in a pull request, and in
anything the lab already reads -- rather than needing a viewer nobody has installed
at 8am.
"""

from __future__ import annotations

import math
from dataclasses import fields, is_dataclass
from decimal import Context, Decimal

from wl_xcon import variation
from wl_xcon.task import (
    BY_CONDITIONS,
    COUNTED,
    NO_LIMIT,
    OWED,
    REPEATS,
    Balanced,
    ByCriterion,
    Constrained,
    Cyclic,
    Distribution,
    Factorial,
    NonAging,
    Priming,
    Random,
    SequenceBalanced,
    Staircase,
    Steps,
    WithReplacement,
    SPENT,
    UNPAID,
    After,
    Background,
    Custom,
    Mark,
    Guard,
    NoChoice,
    Outcome,
    P,
    Hide,
    ObjectWindows,
    Reward,
    Show,
    Stimulus,
    Task,
    Trial,
    Update,
    actions_of,
    array_actions,
)


#: The separator in every sequence this artifact renders. A named constant
#: because it is a non-ASCII escape and `review.py` is the one module where such an
#: escape reached an f-string expression and broke Python 3.11.
ARROW = " \u2192 "


def _value_label(value: object) -> str:
    """A parameter reference by name, a literal duration with its unit.

    The unit belongs to the *literal*, not to the name: `After(fix_acquisitions)` reads
    as a parameter nobody declared, and a reviewer who stops trusting the diagram
    goes back to reading source -- which is the thing this artifact replaces.
    """
    if isinstance(value, P):
        return value.name
    if isinstance(value, float):
        return f"{value:g}"
    return str(value)


def _guard_label(guard: Guard) -> str:
    """A guard as a reviewer would say it out loud.

    Unset optional fields are omitted rather than rendered as `None`: a diagram that
    says `After(0.3s, None)` is noisier than the source it replaces, and noise is how
    a reviewer stops reading the artifact. What is *set* is always shown -- an SOA
    timed from photodiode onset rather than state entry is a different experiment,
    so `since` appears whenever it is there.
    """
    given = [
        (name, getattr(guard, name))
        for name in guard.__slots__
        if getattr(guard, name) is not None
    ]
    rendered = [
        _value_label(value) if name != "since" else f"since={_guard_label(value)}"
        for name, value in given
    ]
    label = f"{type(guard).__name__}({', '.join(rendered)})"
    if isinstance(guard, After) and isinstance(guard.seconds, float):
        head, _, tail = label.partition(f"{guard.seconds:g}")
        label = f"{head}{guard.seconds:g}s{tail}"
    return label


def _point_label(at: object) -> str:
    """A position, **eccentricity and direction first, its per-axis (x, y) beside them** (the PI,
    2026-10-19, "Polar first, x-y allowed"): `8° at 45° · (x, y) (5.675, 5.675)`, a `Polar` as
    written and a pair converted exactly (`geometry.polar_deg`'s inverse), what is converted to
    a thousandth and what is written to six significant figures (`_value_label`); a value a
    setting holds by its name, and a pair holding one per axis alone, as no number converts.
    **Every direction from 0° to 360°, and none at the center** (the PI, 2026-10-30, "0 to 360
    everywhere" and "Empty at center", through `geometry.shown_direction` and `shown_polar`):
    `Polar(8, -90)` reads `8° at 270°`, a direction a hair under 360° that its precision rounds up
    reads `0°`, and a position at eccentricity 0 -- a `Polar` written at 0 or -0, whatever its
    direction, or a pair whose eccentricity shown to a thousandth is 0, as this report already
    rounded it -- reads `0°` alone, never `-0°`, its (x, y) beside it.
    **A number that is not finite** -- an infinity or a NaN, which has no direction and which
    converting raised on, or an integer past a float's range, written in the same `g` form
    (`1e+400`) -- says it is not a position, the rest as written (XC-401's fix rounds, M1 and N2).
    Anything else is shown as written: a position's shape is refused at load
    (`check._position_kind_faults`), but a caller may hand it one, and an artifact that raises
    shows nothing at all."""
    from wl_xcon.geometry import polar_deg, shown_direction, shown_polar
    from wl_xcon.task import Polar

    def number(value) -> bool:
        return isinstance(value, (int, float)) and not isinstance(value, bool)

    def finite(value) -> bool:
        try:
            return math.isfinite(value)
        except OverflowError:  # an integer past a float's range
            return False

    def written(value) -> str:
        if number(value) and isinstance(value, int) and not finite(value):
            # Its own digits past 4,300 are refused by `str`; six significant figures, as `g`.
            return format(Decimal(value).normalize(Context(prec=6)), "g")
        return _value_label(value)

    def deg(value: float) -> str:
        return f"{round(value, 3) + 0.0:g}"

    if isinstance(at, Polar):
        e, d = at.eccentricity, at.direction
        # As written, to six significant figures, from 0° to 360°, what prints as 360 being 0
        # (`shown_direction`); and none at the center, where a setting's name would be a direction
        # word too (the PI, 2026-10-30).
        shown = d
        if number(d) and finite(d):
            shown = shown_direction(float(f"{shown_direction(d):g}"))
        if number(e) and e == 0 and (isinstance(d, P) or number(d) and finite(d)):
            # The origin: "0°", never "-0°", and (0, 0) whatever the direction (review 1's M2).
            return "0° · (x, y) (0, 0)"
        polar = " at ".join(f"{written(v)}°" if number(v) else _value_label(v) for v in (e, shown))
        if not (number(e) and number(d)):
            return polar
        if not (finite(e) and finite(d)):
            return f"not a position: {polar}"
        x, y = polar_deg(e, d)
        return f"{polar} · (x, y) ({deg(x)}, {deg(y)})"
    if isinstance(at, tuple) and len(at) == 2:
        pair = f"(x, y) ({written(at[0])}, {written(at[1])})"
        if not (number(at[0]) and number(at[1])):
            return pair
        if not (finite(at[0]) and finite(at[1])):
            return f"not a position: {pair}"
        e, d = shown_polar(float(at[0]), float(at[1]))
        # Converted, so shown to a thousandth, what rounds to 360 being 0; no direction where the
        # eccentricity shown is 0, as this report rounds it.
        toward = (f" at {deg(shown_direction(round(d, 3)))}°" if d is not None and round(e, 3)
                  else "")
        return f"{deg(e)}°{toward} · {pair}"
    return _value_label(at)


def _position_label(stimulus: Stimulus) -> str:
    """Where a stimulus is drawn: each eye's own position when it has them, which are
    drawn in place of `at` (engine spec §5.4)."""
    if stimulus.at_left is not None or stimulus.at_right is not None:
        return f"L {_point_label(stimulus.at_left)} / R {_point_label(stimulus.at_right)}"
    return _point_label(stimulus.at)


def _light_label(color: object) -> str:
    """A background as the source declares it, its parameters by name. Unset is said:
    the drawer puts black there, and a blank would read as nothing declared. Something
    that is not a color is shown as written: `wlx review` checks nothing first, and an
    artifact that raises shows nothing at all."""
    if color is None:
        return "black (default)"
    if isinstance(color, P) or not is_dataclass(color):
        return _value_label(color)
    values = ", ".join(_value_label(getattr(color, f.name)) for f in fields(color))
    return f"{type(color).__name__}({values})"


def _background_label(trial: Trial) -> str:
    """The trial's background; each eye's on the stereoscope, where each can have its own
    (`screen.resolve`: an eye's own, else the trial's, else black)."""
    per_eye = trial.background_left is not None or trial.background_right is not None
    if trial.view == "stereoscope" or per_eye:
        left = trial.background if trial.background_left is None else trial.background_left
        right = trial.background if trial.background_right is None else trial.background_right
        return f"left eye {_light_label(left)}; right eye {_light_label(right)}"
    return _light_label(trial.background)


def _scores_label(on: object) -> str:
    """What a window scores. `REMEMBERED` is spelled out, because a window with
    deliberately nothing in it is a claim the reviewer should see made."""
    if on is None:
        return "**nothing declared**"
    if isinstance(on, str):
        return f"`{on}`"
    return "*remembered location*"


def _target_label(target: object) -> str:
    return target.name if isinstance(target, Outcome) else str(target)


def _timeline(trial: Trial) -> list[str]:
    """When each stimulus is on the display, and what happens to it.

    **Position and disparity are not enough.** Every defect the 2026-08-31 reviews
    found was about *when* something was on screen -- a fixation point removed at the
    moment fixation was asked for, an SOA timed from the wrong zero -- so an artifact
    showing only position is a picture a reviewer trusts of the half of the task that
    was never the problem.

    States are listed in declaration order, which is the order a reader follows; it
    is not an execution order, and a branching task has none.
    """
    events: dict[str, list[str]] = {}
    for state in trial.states:
        for action in list(state.enter) + [a for e in state.go for a in e.do]:
            if isinstance(action, Show):
                events.setdefault(action.stimulus.name, []).append(
                    f"shown in `{state.name}`"
                )
            elif isinstance(action, Hide):
                events.setdefault(action.stimulus, []).append(
                    f"hidden in `{state.name}`"
                )
            elif isinstance(action, Update):
                changed = ", ".join(sorted(action.changes()))
                events.setdefault(action.stimulus, []).append(
                    f"changed in `{state.name}` ({changed})"
                )
    if not events:
        return []
    lines = ["## Display timeline", "", "| Stimulus | On screen |", "|---|---|"]
    for name, happenings in events.items():
        if not any(step.startswith("hidden") for step in happenings):
            # Said explicitly rather than left blank: an empty cell reads as missing
            # information, and "never taken down" is a decision worth seeing.
            happenings = happenings + ["**until the trial ends**"]
        # Joined outside the f-string: a backslash inside an f-string *expression*
        # is a syntax error before Python 3.12 (PEP 701 relaxed it), and this
        # package declares >=3.11. The 3.11 CI job is the only thing that can catch
        # that -- a 3.12+ interpreter parses it happily, so it cannot be found
        # locally, and it made `wlx review` unimportable on the declared floor for
        # four days while nothing was pushed.
        sequence = ARROW.join(happenings)
        lines.append(f"| `{name}` | {sequence} |")
    lines.append("")
    return lines


def _printable_lines(lines: list[str]) -> str:
    """The report's `lines` joined, each first made safe for a terminal by `cli._printable`,
    the helper `cli.render` uses for every wire string (XC-119). **Once, at the output edge,
    and per element rather than per line of the joined text**: every element is one report
    line by construction, so a line feed inside a name is the replacement character and never
    a line, which the joined text could not tell from the report's own breaks (the review's
    I1: a name could forge a heading). A report names states, windows, settings, blocks,
    conditions and notes, every one text a task file wrote, and an edge catches one added
    later. Imported here, not at the top: `cli` imports this module."""
    from wl_xcon.cli import _printable

    return "\n".join(_printable(line) for line in lines)


def render(trial: Trial, allocation_names: dict[int, str] | None = None) -> str:
    names = allocation_names or {}
    lines: list[str] = ["## Trial structure", "", "```mermaid", "stateDiagram-v2"]
    lines.append(f"    [*] --> {trial.start}")
    for state in trial.states:
        for edge in state.go:
            lines.append(
                f"    {state.name} --> {_target_label(edge.to)}: "
                f"{_guard_label(edge.guard)}"
            )
    lines += ["```", ""]

    # **Named by transition, not only by state.** A state can strobe one code on
    # entry and another on each outgoing edge, and an artifact attributing them all
    # to the state cannot be checked against a recording -- which is the one thing
    # this table is for.
    lines += ["## Event codes", "", "| Code | Meaning | Emitted by | When |",
              "|---|---|---|---|"]
    for state in trial.states:
        for action in state.enter:
            if isinstance(action, Mark):
                lines.append(
                    f"| {action.code} | {names.get(action.code, '**UNALLOCATED**')} "
                    f"| `{state.name}` | on entry |"
                )
        for edge in state.go:
            for action in edge.do:
                if isinstance(action, Mark):
                    lines.append(
                        f"| {action.code} "
                        f"| {names.get(action.code, '**UNALLOCATED**')} "
                        f"| `{state.name}` | on {ARROW.strip()} {_target_label(edge.to)} |"
                    )
    lines.append("")

    lines += _timeline(trial)

    if trial.windows:
        lines += ["## Windows", "", "| Name | Centre | Radius | Scores | Eye |",
                  "|---|---|---|---|---|"]
        # Every array a `Show` or an `Update` gives each stimulus, as the checker reads them
        # (`task.array_actions`): an `Update` that grows an array makes windows its `Show` does
        # not (XC-402), and the row read only the `Show`'s count (XC-411).
        counts: dict[str, list[str]] = {}
        for _, name, _, array in array_actions(trial):
            label = _value_label(array.n)
            if label not in counts.setdefault(name, []):
                counts[name].append(label)
        for window in trial.windows:
            if isinstance(window, ObjectWindows):
                # A family, described as one: how many members it has is a
                # parameter, so listing them would be listing one configuration.
                count = " or ".join(counts.get(window.of, [])) or "?"
                # A ratio of each object's radius (`ObjectWindows.scale`; the console settings
                # design's §5), said as one.
                radius = (_value_label(window.radius) if window.scale is None
                          else f"{_value_label(window.scale)} × each object's radius")
                lines.append(
                    f"| `{window.of}.*` | {count} objects on a ring "
                    f"| {radius} | `{window.of}` "
                    f"| {window.eye} |"
                )
                continue
            lines.append(
                f"| `{window.name}` | {_point_label(window.at)} | {_value_label(window.radius)} "
                f"| {_scores_label(window.on)} | {window.eye} |"
            )
        lines.append("")

    if trial.params:
        lines += ["## Parameters", "", "| Name | Unit | Range | Live |", "|---|---|---|---|"]
        for param in trial.params:
            lines.append(
                f"| {param.name} | {param.unit} | {param.low}–{param.high} "
                f"| {'yes' if param.live else 'no'} |"
            )
        lines.append("")

    welfare = [
        (name, action)
        for name, action in actions_of(trial)
        if isinstance(action, (Reward, Custom))
    ]
    if welfare:
        lines += ["## Needs human review", ""]
        for name, action in welfare:
            what = (
                f"reward, bounded by `{action.ref.name}`"
                if isinstance(action, Reward)
                else f"custom component `{action.name}`"
            )
            lines.append(f"- `{name}`: {what}")
        lines.append("")

    stimuli = [
        (name, action.stimulus)
        for name, action in actions_of(trial)
        if isinstance(action, Show)
    ]
    # Everything the drawer places and combines by (engine spec §4.4, §5.4), as each `Show`
    # declares it: a table of position and disparity alone left the rest of the screen
    # unreviewed (XC-259). The background is stated with or without a `Show`: a blank
    # screen is still one the animal sees.
    lines += ["## Stimuli", "", f"Background: {_background_label(trial)}", ""]
    if not stimuli:
        lines += ["Nothing is shown: no state has a `Show`.", ""]
    else:
        # On the stereoscope a cyclopean position is drawn at ± the vergence offset; an
        # L / R row is already each eye's own direction (engine spec §5.4).
        lines += ["Disparity° is azimuth-longitude disparity: the left eye's image at x − d/2 and "
                  "the right eye's at x + d/2, in per-axis horizontal degrees (STE-07).", "",
                  "| State | Stimulus | Position° (cyclopean, or each eye's) | Disparity° | Eye "
                  "| Layer | Combination | Opacity |",
                  "|---|---|---|---|---|---|---|---|"]
        for name, stimulus in stimuli:
            lines.append(
                f"| `{name}` | `{stimulus.name}` | {_position_label(stimulus)} "
                f"| {_value_label(stimulus.disparity)} | {stimulus.eye} "
                f"| {_value_label(stimulus.layer)} | {stimulus.combine} "
                f"| {_value_label(stimulus.opacity)} |"
            )
        lines.append("")

    return _printable_lines(lines)


def render_task(task: Task, allocation_names: dict[int, str] | None = None) -> str:
    """A task's review report (engine spec §18.1; engine build C1). **First what a reviewer
    confirms** (XC-288 §4: "the person reviewing the task confirms it, in the review report"): the
    task's content hash, each setting's role, meaning and where it comes from -- the shared list,
    the task's own, or the task's override of the shared list with why (the PI, 2026-10-11) -- the
    bounded settings it rewards through, how its reaction time is defined, what it offers to
    choose, whether it needs a fixed head, what each trial does to its condition's count (engine
    build C2a), what each trial draws (engine build C3), and its plans in tables (engine spec
    §18.1: "the plan in tables"; engine build C2b). **Then each trial structure**, the default
    first, as `render` draws one, a heading level down. Nothing is checked first, as `wlx review`
    checks nothing: an undeclared meaning is shown as one, and a content that cannot be hashed
    says so."""
    from wl_xcon.declarations import (
        OVERRIDE, bounded_meanings, content_hash, resolved, rewarded_through,
    )

    try:
        identity = "`" + content_hash(task) + "`"
    except (TypeError, ValueError) as unread:
        identity = "**cannot be hashed**: " + _cell(str(unread))
    lines = [
        "# Task review",
        "",
        f"Content: {identity} (XC-288 §4.4), as each run's start row names it.",
        "",
        "## What a reviewer confirms",
        "",
        "### What each setting means",
        "",
        "| Setting | Unit | Role | Meaning | Direction | Note | From |",
        "|---|---|---|---|---|---|---|",
    ]
    meanings = resolved(task)
    for param in task.params:
        found = meanings.get(param.name)
        if found is None:
            lines.append(f"| {param.name} | {param.unit} | **UNDECLARED** | | | | |")
            continue
        meaning, origin = found
        source = origin + ": " + _cell(meaning.overrides) if origin == OVERRIDE else origin
        lines.append(
            f"| {param.name} | {param.unit} | {meaning.role} | {meaning.kind} "
            f"| {_direction(meaning, param)} | {_cell(meaning.note)} | {source} |"
        )
    lines.append("")
    rewarded = sorted(rewarded_through(task))
    if rewarded:
        lines += ["### Bounded settings it rewards through", "",
                  "| Setting | Role | Meaning | Note |", "|---|---|---|---|"]
        # A size the task declares has its meaning, `BOUNDED`'s or a declared size's (XC-451).
        meanings = bounded_meanings(task)
        for name in rewarded:
            meaning = meanings.get(name)
            lines.append(
                f"| {name} | **UNDECLARED** | | |" if meaning is None
                else f"| {name} | {meaning.role} | {meaning.kind} | {_cell(meaning.note)} |"
            )
        lines.append("")
    timed = task.reaction_time
    if timed is None:
        said = "**Not declared.**"
    else:
        ends = " or ".join("`" + _target_label(end) + "`" for end in timed.to)
        said = f"From entering `{timed.state}` to leaving it for {ends}: {_cell(timed.note)}."
    lines += ["### Reaction time", "", said, ""]
    if task.choice is None:
        offered = "**Not declared.**"
    elif isinstance(task.choice, NoChoice):
        offered = "None: the task offers no choice."
    else:
        objects = ", ".join("`" + window + "`" for window in task.choice.objects)
        offered = f"{objects}, chosen by a {task.choice.by}."
    lines += ["### Choice", "", offered, ""]
    head = (
        "Needs a fixed head: a warning, not a refusal, in any session not declared head-fixed "
        "(`RIG_FIXED`; engine spec §20.1)."
        if task.needs_fixed_head
        else "Runs with the head fixed or free; a chaired session lists its free head as a warning."
    )
    lines += ["### Head", "", head, ""]
    lines += _counting(task)
    lines += _draws(task)
    lines += _pool(task)
    lines += _specials(task)
    lines += _plans(task)
    for name in (task.default, *(other for other in task.structures if other != task.default)):
        heading = f"## Structure `{name}`"
        if name == task.default:
            heading += (", the default: the plain run plays it, and a condition that names no "
                        "structure")
        lines += [heading, "", *_demoted(render(task.structures[name], allocation_names)).split("\n"), ""]
    return _printable_lines(lines)


def _pool(task: Task) -> list[str]:
    """**The task's pool of pairings** (`task.Pool`; the pop-out search build's Task 5; the PI,
    2026-11-07, "A pool of four"): what its setting's number means -- each pairing's number, in
    the pool's order, and its two looks -- the two settings each trial's pairing gives, how a
    trial draws it, where it starts and how it widens, so a reader of a record's value of the
    pool, or a reviewer of the task file, reads here which pairings it holds. Nothing where the
    task has no pool."""
    pool = task.pool
    if pool is None:
        return []
    declared = next((param for param in task.params if param.name == pool.setting), None)
    start = None if declared is None else declared.start
    if start is None or pool.unpooled(start) is not None:
        starts = "It declares no start that names a pool, which the load-time check refuses."
    else:
        held = ", ".join(pool.named(pool.choices.index(pairing))
                         for pairing in pool.pairings(start))
        starts = f"It starts at {start:g}: {held}."

    def look(value: object) -> str:
        return _cell(value if isinstance(value, str) else repr(value))

    rows = [f"| {1 << at} | {_cell(pool.named(at))} | {look(odd)} | {look(among)} |"
            for at, (odd, among) in enumerate(pool.choices)]
    return ["### The pool of pairings", "",
            f"Each trial draws one pairing of those `{pool.setting}` holds, each as likely, into "
            f"`{pool.odd}` and `{pool.distractor}`; a repeat shows the pairing of the trial it "
            f"repeats, and a person's value on either look holds it. `{pool.setting}` is the sum "
            f"of the numbers of the pairings it holds. A person widens the pool with a value "
            f"holding more; under a confirmed progression the rig suggests widening it by the "
            f"stage's bar to move up, judged over every pairing pooled, and a change to it starts "
            f"the bars afresh, the staircase staying where it is. {starts}", "",
            "| Number | Pairing | The target's look | The distractors' look |",
            "|---|---|---|---|", *rows, ""]


def _specials(task: Task) -> list[str]:
    """**The task's kinds of special trial** (`task.Special`; the pop-out revision's Task 3): each
    kind, the setting its percentage of trials is read from and what that starts at, and the
    structure it plays, with how a trial is drawn special, so a reviewer of the task file reads
    here what its catches and probes are. Nothing where the task declares none."""
    if not task.specials:
        return []
    declared = {param.name: param for param in task.params}

    def start(name: str) -> str:
        value = getattr(declared.get(name), "start", None)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return "no start"
        return f"{value:g}%"

    rows = [f"| {_cell(special.kind)} | `{special.share.name}` | {start(special.share.name)} "
            f"| `{special.structure}` |" for special in task.specials]
    return ["### Special trials", "",
            f"Each trial of the default structure, `{task.default}`, is drawn special or normal "
            f"between trials from the run's seed, each kind at its percentage, in the order "
            f"below; past 100 in all, each in proportion and none normal. A special trial plays "
            f"its kind's structure with its stage's values, its staircase's value and its "
            f"pairing, and counts in the stage's bars, but steps no staircase; a repeat of one is "
            f"the same kind. Each trial line says its kind (`trial_kind`) and whether it stepped "
            f"(`stepped`).", "",
            "| Kind | Its percentage | Starts at | Plays |", "|---|---|---|---|", *rows, ""]


#: A counting class in the words the PI confirms it in (the engine C2a plan's Appendix B).
_CLASS_WORDS = {COUNTED: "counted", SPENT: "used up", OWED: "shown again", UNPAID: "pays nothing"}


def _counting(task: Task) -> list[str]:
    """What each trial does to its condition's count, structure by structure (engine spec
    §16.1-16.2; engine build C2a): the state its stimulus appears in; every outcome's class once
    the stimulus has appeared and before it, and a hang's; whether withholding is an answer; the
    repeat limit. A structure without a table, or whose table names no such state, says so, which
    the load-time check refuses (`undeclared-counting`)."""
    lines = ["### What each trial does to its condition's count", ""]
    for name in (task.default, *(other for other in task.structures if other != task.default)):
        table = task.structures[name].counting
        if table is None:
            lines += [f"Structure `{name}`: **no counting table**, which the load-time check "
                      f"refuses.", ""]
            continue
        appears = (f"its stimulus appears in `{table.appears}`" if table.appears is not None
                   else "**it names no state its stimulus appears in**")
        withholding = ("withholding is an answer, so no response is a miss" if table.withholding
                       else "withholding is no answer")
        limit = ("no repeat limit: a condition is repeated until done"
                 if table.cap in (None, NO_LIMIT)
                 else f"a repeat limit of {table.cap} failed repeats in a row")
        lines += [f"Structure `{name}`: {appears}; {withholding}; {limit}.", "",
                  "| Outcome | After the stimulus appears | Before it |", "|---|---|---|"]
        rows = [(outcome.value, outcome) for outcome in Outcome]
        for said, outcome in [*rows, ("hang (the five-minute cap)", None)]:
            lines.append(f"| {said} | {_CLASS_WORDS[table.of(outcome)]} "
                         f"| {_CLASS_WORDS[table.of(outcome, shown=False)]} |")
        lines.append("")
    return lines


def _setting(part: object, params: dict | None, shown) -> str:
    """A rule's or a staircase's number in words: as written, or a setting by its name and what it
    starts at (the pop-out search build's fix round: "everything should be adjustable in the
    console")."""
    if not isinstance(part, P):
        return shown(part)
    param = (params or {}).get(part.name)
    start = getattr(param, "start", None)
    at = "" if not isinstance(start, (int, float)) else f", {shown(start)} to start"
    return f"`{part.name}` (a setting{at})"


def _rule(rule: tuple, answers: str = "answers", params: dict | None = None) -> str:
    """A criterion or a fall-back rule in words: a proportion of 1.0 is a streak. A fall-back
    judges each trial's first answer only (the PI, 2026-10-19, "First answer only"). **A number a
    setting gives** is named with what it starts at (`_setting`), read live at each judgment."""
    proportion, window = rule
    if isinstance(proportion, P) or isinstance(window, P):
        share = _setting(proportion, params, lambda v: f"{100 * v:g}%")
        count = _setting(window, params, lambda v: f"{v:g}")
        return f"{share} right over the last {count} {answers}"
    if proportion >= 1.0:
        return f"{window} right in a row"
    return f"{100 * proportion:g}% right over the last {window} {answers}"


def _seconds(seconds: float) -> str:
    """A time in whole minutes and seconds, or seconds under a minute (the engine C2b plan's
    engineering review, Minor 4: "1 minutes", "3.33333 minutes")."""
    if seconds < 60:
        return f"{seconds:g} s"
    minutes, rest = divmod(round(seconds), 60)
    return f"{minutes} minute{'' if minutes == 1 else 's'}" + (f" {rest} s" if rest else "")


def _order(order, params: dict | None = None) -> str:
    """How a plan's blocks follow one another, in words (engine spec §13.5)."""
    if isinstance(order, Cyclic):
        times = ("until a time limit, a stop or the out-of-cage limit" if order.cycles is None
                 else f"{order.cycles} passes")
        return f"In order, over and over: {times}."
    if isinstance(order, Balanced):
        count = ("round after round until a time limit, a stop or the out-of-cage limit"
                 if order.blocks is None else f"{order.blocks} blocks")
        return (f"In shuffled rounds within the run, each block type once a round, drawn from the "
                f"run's seed, never one type twice in a row: {count}.")
    if isinstance(order, Random):
        count = ("until a time limit, a stop or the out-of-cage limit" if order.blocks is None
                 else f"{order.blocks} blocks")
        return f"Each block a type drawn at random from the run's seed: {count}."
    if isinstance(order, ByCriterion):
        back = ("no fall-back" if order.fall_back is None
                else f"back one, its counts started fresh (its staircase where the run left "
                     f"it), under {_rule(order.fall_back, 'first answers', params)}")
        if order.confirm:
            # The pop-out search build (the PI, 2026-11-07, "Rig suggests, trainer confirms"): no
            # stage moves of itself on its rules; a stage's time still moves it up.
            margin = order.margin
            stays = ("" if margin == 0 else
                     f"; a suggestion stands until its bar is missed by more than "
                     f"{_setting(margin, params, lambda v: f'{v:g}')} answers")
            return ("A training progression, stage by stage from the first, each move suggested "
                    "by the rig and made only when a person confirms it: up when a stage's rule is "
                    f"met on its answers at its hardest step; {back}{stays}; a stage "
                    "whose time runs out moves up on its own; the top stage keeps working until a "
                    "time limit, a stop or the session's end.")
        return ("A training progression, stage by stage from the first: up one when a stage's "
                f"rule is met or its time runs out; {back}; the top stage keeps working until a "
                "time limit, a stop or the session's end.")
    return "Each block once, in order."


def _block_order(order) -> str:
    """How a block orders its conditions, in words: shuffled passes or drawn with replacement, or
    since engine build C3 a designed order (`_balanced_words`, `_priming_words`), which read
    "shuffled passes" before it."""
    if isinstance(order, Constrained):
        weights = f", weighted {order.weights}" if order.weights else ""
        return f"drawn with replacement, runs of at most {order.max_run}{weights}"
    if isinstance(order, WithReplacement):
        return "drawn with replacement" + (f", weighted {order.weights}" if order.weights else "")
    if isinstance(order, SequenceBalanced):
        return _balanced_words(order)
    if isinstance(order, Priming):
        return _priming_words(order)
    return "shuffled passes"


def _balanced_words(order: SequenceBalanced) -> str:
    """**A sequence-balanced order in words** (TSK-23; the PI, 2026-10-30, Q5a, "Block picks; pairs
    default", and Q5b, "'Again at once' as an option"): each cycle a linear de Bruijn sequence from
    the run's seed, how far back its balance reaches, every pair or triple once a cycle, its first
    `depth - 1` trials a lead-in that only precedes what follows (the PI, 2026-10-31, on the engine
    C3 plan's Appendix B, item 1; engine build C3's call 15), its cycles, and what a broken trial
    does."""
    reach = ("pair of" if order.depth == 2 else "triple of" if order.depth == 3
             else f"run of {order.depth}")
    cycles = f"{order.cycles} cycle{'' if order.cycles == 1 else 's'}"
    broken = ("a broken trial comes back at once, under the repeat limit" if order.again_at_once
              else "a broken trial is not repeated, its place a designed shortfall")
    lead = ("its first trial" if order.depth == 2
            else f"its first {order.depth - 1} trials")
    return (f"sequence-balanced from the run's seed: each cycle a linear de Bruijn sequence, each "
            f"ordered {reach} conditions, a condition after itself included, once a cycle, {lead} "
            f"a lead-in that only precedes what follows; {cycles}; {broken}")


def _priming_words(order: Priming) -> str:
    """**A priming order in words** (the PI, 2026-10-30, Q6, "Both of the last two"): its feature;
    its chance that the next trial repeats the last shown trial's value, or its runs of one value
    with drawn lengths, exactly one of them, said where it declares both or neither (refused at
    load); within a value, shuffled passes; and what a broken trial does (engine build C3's calls
    16 and 17). Runs whose lengths a distribution draws are said in the rig's words (the C3 plan's
    science review, I-8)."""
    if order.runs is None and order.chance is not None:
        how = (f"the next trial repeats the last shown trial's value with a chance of "
               f"{_value_label(order.chance)}, else another value at random")
    elif order.chance is None and isinstance(order.runs, tuple) and len(order.runs) == 2:
        how = (f"runs of one value, each {order.runs[0]} to {order.runs[1]} shown trials long, "
               f"drawn, then another value at random")
    elif order.chance is None and isinstance(order.runs, Distribution):
        how = (f"runs of one value, each its length drawn "
               f"{variation.words(order.runs, 'shown trials')}, rounded down, then another value "
               f"at random")
    else:
        how = "**a chance or runs, exactly one**, which the load-time check refuses otherwise"
    broken = ("a broken trial comes back at once, under the repeat limit" if order.again_at_once
              else "a broken trial is not repeated")
    return (f"priming on `{order.feature}`: {how}; within a value, its conditions in shuffled "
            f"passes; {broken}")


def declares_position(choices) -> bool:
    """**Whether a setting is declared as a whole position**: it offers choices, and every one is a
    point as check 8 reads one among a whole-position setting's choices (`check._points`), both
    through `task.is_point` -- a `Polar` of two numbers, or an (x, y) pair of two numbers, a tuple
    or a list (XC-401's fix rounds, M2 and N1). No unit says it: a coordinate and a size are `deg`
    alike."""
    from wl_xcon.task import is_point

    return (isinstance(choices, (tuple, list)) and bool(choices)
            and all(is_point(c) for c in choices))


def position_words(value: object, choices=()) -> str | None:
    """**A setting's value that is a whole position**, as every position in this report is shown,
    eccentricity and direction first with its (x, y) beside them (`_point_label`; the PI,
    2026-10-19, "Polar first, x-y allowed"): a `Polar`, a position by its type wherever it is, as
    the record writes one (REC-25), and an (x, y) pair, a tuple or a list, only for a setting whose
    `choices` declare it a position (`declares_position`; XC-401's fix rounds, M2 and N1), since
    `(0.3, 0.6)` may be two numbers of anything; `None` for any other value. The plan's tables show
    a condition's value through it, and the console a setting's (`link.ParamRow.of`, the rig
    making the words, so no console converts; XC-401)."""
    from wl_xcon.task import Polar

    if isinstance(value, Polar):
        return _point_label(value)
    if isinstance(value, (tuple, list)) and len(value) == 2 and declares_position(choices):
        return _point_label(tuple(value))
    return None


#: The longest an appearance's words run (`appearance_words`): a frame is re-encoded at every
#: trial boundary, and an appearance nests; a display bound, as `link.TEXT_LIMIT` is.
APPEARANCE_WORDS_LIMIT = 200


def appearance_words(value: object) -> str | None:
    """**A setting's value that is an appearance or a color, or a piece of one, in the rig's words**
    (XC-420; the console settings design's §6: a color pick is the first console path that puts
    one among the run's values): what a console shows in its place, made by the rig, so that no
    console reads a declaration -- telemetry carries the words and a null value
    (`link.ParamRow.words`, a staged row's `was` and `now`). **A color-set light by its set and
    hue**, then each level not at full, in the order the light declares them: `isohue blue`,
    `isohue red at saturation 0.5`, `isohue blue at fraction distractor_fraction, luminance
    color_luminance`; a gray by its cd/m²; any other declaration by its kind in people's words
    (`task.kind_words`: a ring for an `Annulus`, the PI, 2026-11-20) and each field not at its
    default, a setting by its name: `Disc: size disc_size, color isohue blue at luminance
    color_luminance`. **These words are what a `choice` names a look by** (`link.choice_words`), a
    wire word between the page and the rig that the record never writes. Cut at `APPEARANCE_WORDS_LIMIT`
    characters. `None` for any other value: a number, a word, a position (`position_words`)."""
    from wl_xcon.look import Edge, Fill, Outline, Shape
    from wl_xcon.photometry import Color, ColorSetLight, Contrast, Gray
    from wl_xcon.task import Appearance, kind_words

    def said(part: object) -> str:
        if isinstance(part, P):
            return part.name
        if isinstance(part, bool) or part is None:
            return str(part)
        if isinstance(part, (int, float)):
            return f"{part:g}"
        if isinstance(part, ColorSetLight):
            levels = [f"{field} {said(getattr(part, field))}"
                      for field, full in (("fraction", 1.0), ("luminance", None),
                                          ("saturation", 1.0))
                      if getattr(part, field) != full]
            return (f"{part.colorset.name} {part.color}"
                    + (f" at {', '.join(levels)}" if levels else ""))
        if isinstance(part, Gray):
            return f"gray at {said(part.cd_m2)} cd/m²"
        if is_dataclass(part) and not isinstance(part, type):
            shown = [f"{spec.name} {said(getattr(part, spec.name))}" for spec in fields(part)
                     if getattr(part, spec.name) != spec.default]
            # A look by its kind in people's words, a ring for an `Annulus` (`task.kind_words`;
            # the PI, 2026-11-20).
            return kind_words(part) + (f": {', '.join(shown)}" if shown else "")
        if isinstance(part, (tuple, list)):
            return "(" + ", ".join(said(item) for item in part) + ")"
        return str(part)

    if not isinstance(value, (Appearance, Color, Contrast, Shape, Fill, Edge, Outline)):
        return None
    words = said(value)
    if len(words) > APPEARANCE_WORDS_LIMIT:
        words = words[:APPEARANCE_WORDS_LIMIT - 1] + "…"
    return words


def _set_label(value: object, choices=(), unit: str = "", direction: bool = False) -> str:
    """A value a condition sets, as the plan's table shows it: **a position eccentricity and
    direction first, its (x, y) beside them** (`position_words`), whether the setting takes a
    `Polar` or a pair, its `choices` declaring which; **a range of its own** (the PI, 2026-10-30,
    Q1b: "a condition may draw its own setting from its own range") in the rig's words in its
    setting's `unit`, a `direction` setting's from 0 to 360 (`variation.words`), with what a
    repeat takes; anything else as written, a direction as given."""
    if isinstance(value, Distribution):
        return (f"{variation.words(value, unit, direction=direction)} "
                f"({_repeat(value)} on a repeat)")
    words = position_words(value, choices)
    return f"{value}" if words is None else words


def _plans(task: Task) -> list[str]:
    """**The plan in tables** (engine spec §18.1; engine build C2b): each plan's order and run time
    limit, then a row for each block -- what ends it, how it orders its conditions, what it counts
    by, whether it drums -- and a row for each condition: the structure it plays, its target and
    the values it sets. A task with none says the plain run is its only run.

    **What varies, since engine build C3** (its spec §3-§5): a designed order in words, and what
    ends its block (`_ends`); the conditions a block makes from factors, listed after its
    hand-listed ones (`variation.generated`), then its factors, exclusions and each level's share
    (`_factorial`); a condition's own range in words (`_set_label`); the draws in force in each
    block, its own or the task's, and a setting it leaves to its conditions (`_block_draws`); and
    each wait the block or its conditions draw of their own, with its hazard (`_block_waits`).
    **And each block's staircase** (`_staircases`; the pop-out search build, 2026-11-07)."""
    lines = ["### Plans", ""]
    if not task.plans:
        return lines + ["None: the plain run only -- one block of the default structure, every "
                        "trial paying.", ""]
    params = {param.name: param for param in task.params}
    turned = variation.directions(task)
    for name, plan in task.plans.items():
        limit = ("No run time limit." if plan.time_limit_s is None
                 else f"The run ends at the first pause between trials after "
                      f"{_seconds(plan.time_limit_s)} of trials.")
        lines += [f"#### Plan `{name}`", "", f"{_order(plan.order, params)} {limit}", "",
                  "| Block | Ends once | Conditions drawn | Counts by | Drums |",
                  "|---|---|---|---|---|"]
        for block in plan.blocks:
            counts = ("its own table" if block.counting is not None
                      else "each condition's structure's table")
            # Every name through `_cell`, so a bar in one is never a new column (the final review
            # of engine build C2b, T11).
            lines.append(f"| {_cell(f'{block.name}')} | {_cell(_ends(block, params))} | "
                         f"{_cell(_block_order(block.order))} | {counts} | "
                         f"{'yes' if block.drum else 'no'} |")
        lines += ["", "| Block | Condition | Structure | Target | Values |",
                  "|---|---|---|---|---|"]
        for block in plan.blocks:
            for condition in _conditions(block):
                values = ", ".join(
                    f"{k} = {_set_label(v, _choices(k, params), _unit(k, params), k in turned)}"
                    for k, v in condition.values.items()) or "none"
                lines.append(f"| {_cell(f'{block.name}')} | {_cell(f'{condition.name}')} | "
                             f"{_cell(f'{condition.structure or task.default}')} | "
                             f"{condition.target} | {_cell(values)} |")
        lines.append("")
        lines += _block_draws(task, plan, params, turned)
        lines += _staircases(plan, params)
        for block in plan.blocks:
            lines += _factorial(block) + _block_waits(task, block, params) + _switches(block)
    return lines


def _staircases(plan, params: dict) -> list[str]:
    """**Each block's staircase** (`task.Staircase`; engine spec §15; the pop-out search build,
    2026-11-07): the setting it steps, its levels easiest first in the setting's unit, how many
    right answers in a row step it a level harder and how many failures a level easier, and where
    each block of it starts; a block's staircase that is no `Staircase` said not to be one
    (refused at load). Nothing where no block has one."""
    rows = []
    for block in plan.blocks:
        staircase = block.staircase
        if staircase is None:
            continue
        named = _cell(f"{block.name}")
        if not isinstance(staircase, Staircase):
            rows.append(f"| {named} | | **not a staircase**: {_cell(repr(staircase))} | | | |")
            continue
        unit = _unit(staircase.setting, params)
        if isinstance(staircase.levels, Steps):
            # Levels by a step a setting may give (the pop-out search build's fix round).
            steps = staircase.levels
            levels = (f"{_setting(steps.start, params, lambda v: f'{v:g}')} to {steps.end:g} by "
                      f"{_setting(steps.by, params, lambda v: f'{v:g}')}")
            first = None if staircase.start is None else f"level {staircase.start + 1}"
        else:
            levels = ", ".join(f"{level:g}" for level in staircase.levels)
            first = (None if staircase.start is None
                     else f"{staircase.levels[staircase.start]:g}")
        levels += f" {unit}" if unit else ""
        start = "the level nearest the run's value, else the easiest" if first is None else first
        if isinstance(plan.order, ByCriterion):
            start += "; on a return, where the run left it"
        down = _setting(staircase.down, params, lambda v: f"{v:g}")
        up = _setting(staircase.up, params, lambda v: f"{v:g}")
        rows.append(f"| {named} | {_cell(f'{staircase.setting}')} | {_cell(levels)} | "
                    f"{down} right in a row | {up} failed in a row | "
                    f"{_cell(start)} |")
    if not rows:
        return []
    return ["Each block's staircase, between trials (TSK-32, TSK-33): a level harder after its run "
            "of right answers, a level easier after its run of failures -- any other answer, no "
            "response, a look to empty space, leaving the target before its hold or a break on a "
            "catch trial -- never past either end, a trial ending before its stimulus appears "
            "moving nothing; started afresh as each block opens" + (
                ", but in this training progression a stage the run returns to resumes at the level "
                "its staircase was at when the run left it, its count fresh (TSK-57, the PI, "
                "2026-11-08)" if isinstance(plan.order, ByCriterion) else "")
            + "; a person's value on the setting holds it until handed back.", "",
            "| Block | Steps | Levels, easiest first | A level harder after | A level easier after "
            "| Starts at |", "|---|---|---|---|---|---|", *rows, ""]


def _switches(block) -> list[str]:
    """**A priming block's chance of a switch after each trial of a run**, given the run lasted that
    long (the C3 plan's science review, I-8: run position is what priming studies, so a switch that
    grows more expected along a run confounds it, as an aging wait does time): for a block whose
    runs have drawn lengths, `(low, high)` or a distribution, each length's chance from
    `variation.switch_chances`, to two decimal places. Lengths drawn evenly make the chance climb
    to certain at the longest; a non-aging draw keeps it near one value until the cut. A block
    whose runs are refused at load says so, never raising. Arithmetic of the declaration, no
    timing claim."""
    order = block.order
    if not isinstance(order, Priming) or order.runs is None:
        return []
    try:
        chances = variation.switch_chances(order.runs)
    except (ArithmeticError, LookupError, TypeError, ValueError, AttributeError):
        return [f"Block `{block.name}`'s runs give no switch chances: the load-time check refuses "
                f"runs that are not (low, high), whole numbers from 1, or a distribution of "
                f"lengths from 1.", ""]
    return [f"Block `{block.name}`: the chance its run switches after each shown trial, given the "
            f"run lasted that long -- arithmetic of its declared lengths, not a measurement.", "",
            "| Shown trials in the run | Chance it switches next |", "|---|---|",
            *(f"| {length} | {chance:.2f} |" for length, chance in chances), ""]


def _conditions(block) -> list:
    """A block's conditions as a run plays them: its hand-listed ones, then those its factorial
    makes (`variation.generated`; engine build C3's call 14)."""
    return [*block.conditions, *variation.generated(block)]


def _choices(name: str, params: dict) -> tuple:
    """The choices the setting `name` declares, `()` for none or a setting nothing declares."""
    return params[name].choices if name in params else ()


def _unit(name: str, params: dict) -> str:
    """The unit of the setting `name`, `""` for a setting nothing declares."""
    return params[name].unit if name in params else ""


def _ends(block, params: dict | None = None) -> str:
    """**What ends a block, in words**: every target used up, with its criterion, its number of
    trials and its time limit (engine build C2b). **A designed block** (engine build C3's calls 15
    and 16): a sequence-balanced block ends once its sequence is played out, `(n**depth + depth -
    1) * cycles` trials of its `n` conditions, each cycle the linear sequence (the PI, 2026-10-31),
    or at its own number of trials first, owing nothing then; a
    priming block on its trials or its time alone, said where it declares neither (refused at
    load)."""
    order = block.order
    if isinstance(order, SequenceBalanced):
        cycle = len(_conditions(block)) ** order.depth + order.depth - 1
        ends = [f"its sequence is played out, {cycle * order.cycles} trials"]
    elif isinstance(order, Priming):
        ends = []
    else:
        ends = ["every target used up"]
    if block.criterion is not None:
        ends.append(_rule(block.criterion, params=params))
    if block.trials is not None:
        cut = "or " if isinstance(order, SequenceBalanced) else ""
        ends.append(f"{cut}{block.trials} trials run")
    if block.time_limit_s is not None:
        cut = "or " if ends else ""
        ends.append(f"{cut}its time runs out at {_seconds(block.time_limit_s)}")
    return "; ".join(ends) or "**nothing declared**, which the load-time check refuses"


def _block_draws(task: Task, plan, params: dict, turned: frozenset) -> list[str]:
    """**What each block of `plan` draws** (the PI, 2026-10-30, Q1a, "Task default, block may
    replace"): the draws in force in it (`variation.in_force`), its own and the task's it does not
    replace, each in the rig's words with what a repeat takes; a setting it leaves to its
    conditions (`BY_CONDITIONS`), whose values or own ranges the conditions' table shows; and
    anything else its draws hold, said not to be a draw (refused at load). Nothing where no block
    draws."""
    rows = []
    for block in plan.blocks:
        named = _cell(f"{block.name}")
        for setting, (drawn, key) in variation.in_force(task, block).items():
            whose = "the block's own" if key[0] == "block" else "the task's"
            rows.append(f"| {named} | {_cell(setting)} | "
                        f"{_cell(_words(drawn, setting, params, turned))} | {whose} | "
                        f"{_repeat(drawn)} |")
        own = block.draws if isinstance(block.draws, dict) else {}
        for setting, drawn in own.items():
            if drawn == BY_CONDITIONS:
                rows.append(f"| {named} | {_cell(setting)} | each condition's value or own range "
                            f"(above) | by its conditions | |")
            elif not isinstance(drawn, Distribution):
                rows.append(f"| {named} | {_cell(setting)} | **not a draw**: "
                            f"{_cell(repr(drawn))} | | |")
    if not rows:
        return []
    return ["| Block | Setting | Drawn from | Whose | On a repeat |", "|---|---|---|---|---|",
            *rows, ""]


def _factorial(block) -> list[str]:
    """**A block's conditions made from factors, for review** (the C3 spec §4: "nobody writes
    generated conditions, so nobody reads them unless shown"; TSK-22; the PI, 2026-10-30, Q4, "Yes,
    each cell equal": "the review report shows each level's overall share"): how many it makes,
    listed in the conditions' table after its hand-listed ones; its factors and their levels
    (`variation.level_name`); the trials each is owed and each hand-written number; the exclusions
    applied; and each level's share of the trials its generated conditions owe, which exclusions
    and hand-written numbers make unequal. A factorial whose factors are not a dict of levels says
    so (refused at load)."""
    factorial = block.factorial
    if not isinstance(factorial, Factorial):
        return []
    made = variation.generated(block)
    factors = factorial.factors if isinstance(factorial.factors, dict) else {}
    declared = "; ".join(
        f"{factor} ({', '.join(variation.level_name(level) for level in _levels(levels))})"
        for factor, levels in factors.items()) or "**no factors**"
    targets = factorial.targets if isinstance(factorial.targets, dict) else {}
    owed = f"Each is owed {factorial.target} trials"
    if targets:
        owed += ", but " + ", ".join(f"`{name}` {number}" for name, number in targets.items())
    excluded = "; ".join(
        "`" + ", ".join(f"{factor}={variation.level_name(level)}"
                        for factor, level in exclusion.items()) + "`"
        for exclusion in _levels(factorial.exclude) if isinstance(exclusion, dict)) or "none"
    lines = [f"Block `{block.name}` makes {len(made)} conditions from its factors, its last "
             f"{len(made)} rows in the table of conditions above: {declared}. {owed}. Excluded: "
             f"{excluded}.", ""]
    rows = []
    total = sum(_owed(condition) for condition in made)
    for factor, levels in factors.items():
        for level in _levels(levels):
            having = [condition for condition in made
                      if factor in condition.values and condition.values[factor] == level]
            trials = sum(_owed(condition) for condition in having)
            share = f"{100 * trials / total:.1f}%" if total else "none owed"
            rows.append(f"| {_cell(factor)} | {_cell(variation.level_name(level))} | "
                        f"{len(having)} | {trials} | {share} |")
    if rows:
        lines += ["| Factor | Level | Conditions | Trials owed | Share of trials owed |",
                  "|---|---|---|---|---|", *rows, ""]
    return lines


def _levels(levels: object) -> tuple:
    """A factor's levels as `variation.generated` reads them: `()` for anything not a tuple or a
    list."""
    return tuple(levels) if isinstance(levels, (tuple, list)) else ()


def _owed(condition) -> int:
    """The trials a condition is owed, 0 where its target is not a whole number."""
    target = condition.target
    return target if isinstance(target, int) and not isinstance(target, bool) else 0


def _block_waits(task: Task, block, params: dict) -> list[str]:
    """**Each non-aging wait a block draws of its own, with its hazard** (`_wait`; the C3 spec §3:
    "the review report's plan tables give, from the declared numbers, the hazard"): the block's
    own draw (`variation.in_force`), and each condition's own range (`variation.own_ranges`), a
    range several conditions share -- a factorial's level -- once, naming them all. The task's own
    waits are under its draws (`_draws`)."""
    found = [(setting, drawn, "its own draw")
             for setting, (drawn, key) in variation.in_force(task, block).items()
             if key[0] == "block" and isinstance(drawn, NonAging)]
    ranges: list[tuple[str, NonAging, list[str]]] = []
    for condition in _conditions(block):
        for setting, (drawn, _key) in variation.own_ranges(condition).items():
            if not isinstance(drawn, NonAging):
                continue
            shared = [entry for entry in ranges if entry[:2] == (setting, drawn)]
            if shared:
                shared[0][2].append(condition.name)
            else:
                ranges.append((setting, drawn, [condition.name]))
    found += [(setting, drawn, "the own range of " + ", ".join(f"`{name}`" for name in names))
              for setting, drawn, names in ranges]
    lines: list[str] = []
    for setting, wait, whose in found:
        unit = _unit(setting, params)
        lines += [f"`{setting}` in block `{block.name}`, {whose}: "
                  f"{variation.words(wait, unit)}.", "", *_wait(wait, unit)]
    return lines


def _draws(task: Task) -> list[str]:
    """**What each trial draws, the plain run included** (engine build C3; the PI, 2026-10-30, Q1a,
    "Task default, block may replace"): each of the task's draws in the rig's words, a direction
    from 0 to 360 (`variation.words`; call 11), with what a repeat of its trial takes (Q3, "Per
    drawn setting, required"), a setting nothing declares said so; then each non-aging wait's
    hazard (`_wait`). A block type's own draws, and what each block draws, are in its plan's
    tables (`_plans`)."""
    lines = ["### Draws", ""]
    if not task.draws:
        return lines + ["None of the task's own: the plain run draws nothing. A block type's own "
                        "draws are in its plan's tables.", ""]
    params = {param.name: param for param in task.params}
    turned = variation.directions(task)
    lines += ["Each trial draws these, in the plain run and in every block that neither draws the "
              "setting its own way nor leaves it to its conditions, from the run's seed, the "
              "trial's number in the run and the setting, so a run replays from its seed. A "
              "repeat of a trial takes the value it drew (same) or a new draw (fresh), as each "
              "says.", "", "| Setting | Drawn from | On a repeat |", "|---|---|---|"]
    for name, drawn in task.draws.items():
        setting = name if name in params else f"{name} **UNDECLARED**"
        lines.append(f"| {_cell(setting)} | {_cell(_words(drawn, name, params, turned))} | "
                     f"{_repeat(drawn)} |")
    lines.append("")
    for name, drawn in task.draws.items():
        if isinstance(drawn, NonAging):
            lines += [f"`{name}`, the task's draw: {_words(drawn, name, params, turned)}.", "",
                      *_wait(drawn, _unit(name, params))]
    return lines


def _words(drawn: Distribution, name: str, params: dict, turned: frozenset) -> str:
    """A draw of the setting `name` in the rig's words (`variation.words`): in its unit, a
    direction setting's places from 0 to 360 (`variation.directions`)."""
    return variation.words(drawn, _unit(name, params), direction=name in turned)


def _repeat(drawn: object) -> str:
    """What a repeat of a trial takes of a drawn setting (the PI, 2026-10-30, Q3, "Per drawn
    setting, required"): `same` or `fresh`, or said not declared, which the load refuses."""
    repeat = getattr(drawn, "repeat", None)
    return repeat if repeat in REPEATS else "**not declared**"


#: **Where the hazard table reads a wait besides its shortest and its mean**: four fifths and
#: nineteen twentieths of the way to its longest -- 1150 and 1225 ms of the PI's 750 to 1250 ms,
#: the C3 spec §3's example -- where the rise shows.
_NEARING = (0.8, 0.95)


def _amount(value: float, unit: str) -> str:
    """A number as the hazard table writes it, to six significant figures, with its unit."""
    return f"{value:g} {unit}" if unit else f"{value:g}"


def _wait(wait: NonAging, unit: str) -> list[str]:
    """**How much the non-aging wait's chance of ending rises near its longest** (the PI,
    2026-10-30, Q2, "Draw again": "every wait falls between the shortest and the longest; the
    review report shows how much the target's chance rises near the longest"; the C3 spec §3):
    the chance of the wait ending at each moment against the flat rate, the uncut wait's, which
    is the same at every moment (`variation.hazard_ratio`), at the shortest, the mean and two
    points nearing the longest (`_NEARING`), in order, each to two decimal places; then what its
    waits average once a wait past the longest is drawn again (`variation.realized_mean`), to
    three significant figures, below the declared mean, the wait's own (engine build C3's call 6).
    750 to 1250 ms with a mean of 1000 reads 1.16, 1.58, 3.03 and 10.51 times at 750, 1000, 1150
    and 1225 ms, which the spec's §3 rounds to 1.2, 1.6, 3 and 10, and averages 922 ms.

    **Arithmetic of the declared distribution, not a measurement of the rig**, and said so: no
    timing claim (CLAUDE.md). A wait whose numbers give no hazard -- its mean not past its
    shortest, or past its longest, or a number not finite -- says so (refused at load), never
    raising."""
    numbers = (wait.minimum, wait.mean, wait.maximum)
    if not (all(isinstance(number, (int, float)) and not isinstance(number, bool)
                and math.isfinite(number) for number in numbers)
            and wait.minimum < wait.mean <= wait.maximum):
        return ["**Its hazard cannot be computed**: a non-aging wait's mean must be past its "
                "shortest and at most its longest, each a finite number, which the load-time "
                "check refuses otherwise.", ""]
    span = wait.maximum - wait.minimum
    points = [(wait.minimum, ", the shortest"), (wait.mean, ", the mean"),
              *((wait.minimum + share * span, "") for share in _NEARING)]
    lines = ["| At | Chance per moment, against the flat rate |", "|---|---|"]
    for at, said in sorted(points, key=lambda point: point[0]):
        ratio = variation.hazard_ratio(wait, at)
        times = ("every wait not ended before ends here" if math.isinf(ratio)
                 else f"{ratio:.2f} times")
        lines.append(f"| {_amount(at, unit)}{said} | {times} |")
    realized = float(format(variation.realized_mean(wait), ".3g"))
    return lines + [
        "",
        f"A wait drawn past the longest, {_amount(wait.maximum, unit)}, is drawn again, so the "
        f"chance rises toward it. Its waits average {_amount(realized, unit)}, below the declared "
        f"mean of {_amount(wait.mean, unit)}, which is the wait's own before its tail is drawn "
        f"again. These describe the declared distribution, not the rig.",
        "",
    ]


def _demoted(text: str) -> str:
    """`render`'s report a heading level down, to sit under its structure's heading."""
    return "\n".join("#" + line if line.startswith("## ") else line for line in text.split("\n"))


def _cell(text: str) -> str:
    """Text for one cell of a Markdown table: a bar escaped, a line break a space."""
    return text.replace("|", "\\|").replace("\n", " ")


def _direction(meaning, param) -> str:
    """Which way a setting moves the task, as `Meaning.raising` reads (the engine C1 plan's call
    4): changing a list of choices; raising a number; or moving it away from what it reads
    relative to -- a number, another setting, or the trial's background."""
    if meaning.raising is None:
        return "none"
    if param.choices:
        return f"changing it: {meaning.raising}"
    relative = meaning.relative_to
    if relative is None:
        return f"raising it: {meaning.raising}"
    if isinstance(relative, Background):
        return f"farther from the background: {meaning.raising}"
    if isinstance(relative, str):
        return f"farther from `{relative}`: {meaning.raising}"
    return f"farther from {relative:g}: {meaning.raising}"
