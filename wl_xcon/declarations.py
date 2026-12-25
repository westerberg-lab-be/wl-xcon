"""What a task declares about its settings beyond its trials (XC-288 §4; engine build C1): the shared
list of the common settings' meanings, the table of the bounded settings' meanings, each of a task's
settings' meaning as resolved, and the task's content hash.

**The shared list** (the PI, 2026-10-11: "a shared list of common settings, override allowed with a
note"). A setting several tasks use alike is declared once, here: a task using that name inherits
its meaning, and may override it only with a note saying why (`Meaning.overrides`), which the task's
declarations, its content hash and its review report all carry. A setting only one task has, or one
that means a different thing in each task using it, is declared by each task (`Task.meanings`).
Every changeable setting ends up with a meaning, and `check.check_task` refuses a task that leaves
one without (XC-288 §4.1: "a missing declaration cannot be told from a forgotten one").

**Each meaning says whether its setting is a criterion or a stimulus** (the PI, 2026-10-11): what
counts as success, or what the animal sees. The bounded settings are neither: a consequence and a
session limit.

**The bounded settings' meanings live here, outside `bounds.py`** (XC-288 §4.1): `reward_correct`
and the out-of-cage limit change live and are declared in the subject's bounded config, whose loader
is welfare-listed and which the task check does not read.

Each entry is the engine C1 plan's proposal (its Appendix B) as the PI confirmed it, item by item and
with changes, on 2026-10-11 (decisions.md TRN-10). An expected direction is recorded as expected,
never as a fact (XC-288 §4.1).
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
from enum import Enum

from wl_xcon.photometry import ColorSet, ColorSetLight
from wl_xcon.task import (
    BACKGROUND, BETWEEN_TRIALS, BETWEEN_TRIALS_GRAY, CLEAR_CUT, CRITERION, EASIER, EXPECTED,
    FIXATION_SETTLE, HARDER, NEITHER, NOT_DIFFICULTY, STIMULUS, TOKENS_DEBT_WARN_TRIALS,
    TOKENS_LOOK, TOKENS_MAX_BALANCE, Meaning, Reward, Size, Task,
    Unchanged, actions_of, rewards_of,
)

#: Where a resolved meaning came from: the shared list, the task's own declaration of a setting only
#: it has, the task's override of a shared one, or every task's own settings' (`EVERY_TASK`).
SHARED = "shared list"
OWN = "this task"
OVERRIDE = "overrides the shared list"
EVERY_TASK = "every task's"

#: **The shared list**: every setting two or more reference task files use with one meaning (the
#: engine C1 plan's call 5; its Appendix B, items 4 to 19, 22 and 23, as the PI confirmed them on
#: 2026-10-11, with `target_y` added to the detection tasks that day). A direction reads on raising
#: a number, on moving it away from a reference (`relative_to`), or on changing a list of choices
#: (call 4). **A setting whose values are a list of appearances is not a difficulty setting here**
#: (the PI: "generally speaking though, appearance is not a easier/harder thing"): a task where an
#: appearance is what the animal judges may override it with its own meaning and a note saying
#: why, and read a direction on changing it.
COMMON: dict[str, Meaning] = {
    # Fixation.
    "fix_acquisition": Meaning(CLEAR_CUT, CRITERION, raising=EASIER),
    "fix_hold": Meaning(CLEAR_CUT, CRITERION, raising=HARDER),
    "fix_window": Meaning(CLEAR_CUT, CRITERION, raising=EASIER),
    "fix_luminance": Meaning(EXPECTED, STIMULUS, raising=EASIER, relative_to=BACKGROUND, note=(
        "a point farther in luminance from the background is easier to find: on black a brighter "
        "one; on a gray one farther above or below it, so a point near the gray's luminance can "
        "vanish")),
    # Responding.
    "response_deadline": Meaning(CLEAR_CUT, CRITERION, raising=EASIER),
    "target_hold": Meaning(CLEAR_CUT, CRITERION, raising=HARDER),
    "target_window": Meaning(CLEAR_CUT, CRITERION, raising=EASIER),
    "object_window": Meaning(EXPECTED, CRITERION, raising=EASIER, note=(
        "a wider window accepts a less accurate landing on the target, and can also turn a "
        "near-miss beside a distractor into a wrong target")),
    # The target.
    "target_appearance": Meaning(NOT_DIFFICULTY, STIMULUS, note=(
        "an appearance is not easier or harder in general; a task where it is what the animal "
        "judges may declare its own meaning")),
    "target_luminance": Meaning(EXPECTED, STIMULUS, raising=EASIER, relative_to=BACKGROUND, note=(
        "a target farther in luminance from the background is easier to see: on black a brighter "
        "one, on a gray one farther above or below it; saccade latency falls as intensity rises "
        "and then levels off, so far above threshold more light changes little")),
    "target_x": Meaning(NOT_DIFFICULTY, STIMULUS, note=(
        "the target's horizontal position; a task may declare how moving it changes the task")),
    "target_y": Meaning(NOT_DIFFICULTY, STIMULUS, note=(
        "the target's vertical position; a task may declare how moving it changes the task")),
    # The search array.
    "set_size": Meaning(NOT_DIFFICULTY, STIMULUS, note=(
        "the direction depends on the search: in a pop-out search more objects make it easier, "
        "in a search without pop-out harder")),
    "distractor_appearance": Meaning(NOT_DIFFICULTY, STIMULUS, note=(
        "what a change does depends on the search, a broad category of tasks where one "
        "definition does not serve: a task declares its own as it is created")),
    "target_index": Meaning(NOT_DIFFICULTY, STIMULUS, note=(
        "which object of the array is the target")),
    "array_rotation": Meaning(NOT_DIFFICULTY, STIMULUS, note=(
        "turns the whole array; held fixed with target_index, it lets an animal answer by "
        "position rather than by the target's appearance")),
    "array_eccentricity": Meaning(NOT_DIFFICULTY, STIMULUS, note=(
        "how far the array sits from fixation; what moving it does depends on the search task, "
        "and an array need not be a ring")),
}

#: **The bounded settings' meanings** (XC-288 §4.1; Appendix B, items 29 and 30): what changes live
#: in a subject's bounded config, read here and never from `bounds.py`. Neither a criterion nor a
#: stimulus: a consequence and a session limit.
BOUNDED: dict[str, Meaning] = {
    "reward_correct": Meaning(NOT_DIFFICULTY, NEITHER, note=(
        "what a correct trial pays, a consequence: it changes what the animal works for, not how "
        "hard a trial is; a larger reward can keep an animal working, and sate it sooner")),
    # **The calibration's own reward** (the eye-calibration block's design §11; EYE-11, the PI:
    # "it stays put"): its own number, never moved by a change to `reward_correct`.
    "reward_calibration": Meaning(NOT_DIFFICULTY, NEITHER, note=(
        "what a calibration hold, or a person's press of the calibration key, pays: a consequence, "
        "its own number, which a change to the correct-trial reward never moves")),
    "out_of_cage": Meaning(NOT_DIFFICULTY, NEITHER, note=(
        "the welfare limit on time out of the home cage, a session limit: it bounds the session, "
        "not a trial")),
}

#: **The meaning of a size a task declares that `BOUNDED` does not name** (XC-451; the reward
#: structure design's §21): a consequence, as `reward_correct`'s is.
SIZE = Meaning(NOT_DIFFICULTY, NEITHER, note=(
    "a reward size the task declares, a consequence: it changes what the animal works for, not "
    "how hard a trial is"))

#: **The meaning of every reward setting** (`is_reward_setting`; the design's §6, §7 and §21): a
#: size's multiple, amount, form, groups, gap or delay, or a rule's N, K, T or list -- a
#: consequence, changing which size a trial pays or how it is paid, never how hard a trial is.
REWARD_SETTING = Meaning(NOT_DIFFICULTY, NEITHER, note=(
    "a reward setting: it changes which size a trial pays or how, a consequence, not how hard a "
    "trial is"))

#: **The reward settings' namespace** (the reward structure plan's call 1): `reward:<size>:<field>`
#: and `reward:rule:<rule>:<field>`, the token ones `reward:tokens:<field>`. The colon keeps them
#: from a task's own settings, and `check.check_task` refuses a task setting named in it.
REWARD_PREFIX = "reward:"


def is_reward_setting(name: object) -> bool:
    """**Whether `name` is a reward setting's** (the plan's call 1): the one test of the
    namespace. A reward setting is changed by a person between trials, like a bounded setting,
    and never drawn, factored, staircased, carried by a preset, reverted or handed back (the
    design's §6, REW-11 extended)."""
    return isinstance(name, str) and name.startswith(REWARD_PREFIX)


def declared_sizes(task: Task) -> tuple[str, ...]:
    """The names of the sizes `task` declares (`task.rewards_of`), in their order, each once;
    `reward_correct` alone for a task declaring none. What is no `Size` is passed over, refused at
    load (`check`'s `bad-rewards`)."""
    sizes = rewards_of(task).sizes
    named = (size.name for size in (sizes if isinstance(sizes, (list, tuple)) else ())
             if isinstance(size, Size) and isinstance(size.name, str))
    return tuple(dict.fromkeys(named))


def bounded_names(task: Task) -> frozenset[str]:
    """**Every name nothing but a person and the subject's bounds may give a number** (the C3
    refusals, widened by the reward structure plan's Task 2): the bounded settings (`BOUNDED`),
    the sizes `task` declares and the entries it rewards through. With `is_reward_setting`, what
    no condition, factor, draw, staircase, pool or task's version gives."""
    return frozenset(BOUNDED) | frozenset(declared_sizes(task)) | frozenset(rewarded_through(task))


def bounded_meanings(task: Task) -> dict[str, Meaning]:
    """**Each size's meaning `task`'s content carries**, by name, sorted: of each entry it rewards
    through and, where it declares its rewards, each size it declares (a rule may pay one no
    `Reward` names) -- `BOUNDED`'s for one it names, else `SIZE` for a size it declares. An entry
    neither is left out, and `check.check_task` refuses it (`undeclared-size`). A task declaring
    nothing carries what it did before the declaration existed."""
    declared = set(declared_sizes(task))
    named = set(rewarded_through(task))
    if task.rewards is not None:
        named |= declared
    found: dict[str, Meaning] = {}
    for name in sorted(named):
        if name in BOUNDED:
            found[name] = BOUNDED[name]
        elif name in declared:
            found[name] = SIZE
    return found


#: **The meanings of every task's own settings** (`task.EVERY_TASKS`, the screen between trials;
#: DISP-35, the PI, 2026-11-21; and the settle before `FIXATION_ACQUIRED`, EYE-31): the builder's,
#: not the shared list's, which the PI confirmed item by item. What the screen shows between trials is no difficulty setting and neither a criterion nor a
#: trial's stimulus: nothing is scored on it and no trial is shown on it. **No part of a task's
#: content** (`content`): the framework gives them, alike on every task that carries them, so they
#: would move every hash and say nothing of the task.
EVERY_TASKS_MEANINGS: dict[str, Meaning] = {
    BETWEEN_TRIALS: Meaning(NOT_DIFFICULTY, NEITHER, note=(
        "what the screen shows between trials, with nothing on it: no trial is shown or scored on "
        "it, so it makes no trial easier or harder")),
    BETWEEN_TRIALS_GRAY: Meaning(NOT_DIFFICULTY, NEITHER, note=(
        "the luminance of the gray the screen shows between trials when it shows one: no trial is "
        "shown or scored on it")),
    # The settle before FIXATION_ACQUIRED (EYE-31): when a code is strobed, never what is scored.
    FIXATION_SETTLE: Meaning(NOT_DIFFICULTY, NEITHER, note=(
        "how long a fixation hold runs before FIXATION_ACQUIRED is strobed: it moves a code in the "
        "record, never what the animal sees or how a trial is scored")),
    # The token settings (the token design's §7): the bank's, never a trial's scoring.
    TOKENS_MAX_BALANCE: Meaning(NOT_DIFFICULTY, NEITHER, note=(
        "the most tokens the run's balance holds: it limits a count, never what a trial shows or "
        "how it is scored")),
    TOKENS_DEBT_WARN_TRIALS: Meaning(NOT_DIFFICULTY, NEITHER, note=(
        "after how many trials at or below zero the console warns: a warning, never what a trial "
        "shows or how it is scored")),
    # The row of tokens' look (the token design's §8; the controller's ruling F18): how the count
    # is drawn, never what a trial asks or how it is scored.
    **{name: Meaning(NOT_DIFFICULTY, NEITHER, note=(
        "how the row of tokens looks on the screen: it draws the bank's count, never what a trial "
        "asks of the animal or how it is scored")) for name in TOKENS_LOOK},
}


def resolved(task: Task) -> dict[str, tuple[Meaning, str]]:
    """Each of `task`'s settings (`Task.params`) with its meaning and where that came from: the
    task's own declaration first -- an override when the name is on the shared list -- else the
    shared list's, else, for every task's own settings, theirs (`EVERY_TASKS_MEANINGS`,
    `EVERY_TASK`). **A setting with none is left out**, and `check.check_task` refuses the task,
    naming it."""
    found: dict[str, tuple[Meaning, str]] = {}
    for param in task.params:
        own = task.meanings.get(param.name)
        if own is not None:
            found[param.name] = (own, OVERRIDE if param.name in COMMON else OWN)
        elif param.name in COMMON:
            found[param.name] = (COMMON[param.name], SHARED)
        elif param.name in EVERY_TASKS_MEANINGS:
            found[param.name] = (EVERY_TASKS_MEANINGS[param.name], EVERY_TASK)
    return found


#: **The content's format** (the engine C1 plan's call 11), part of every task's content: raised
#: when a field's default changes, since `canonical` leaves a field at its default out and the
#: change would otherwise alter what a task does without moving its hash. A field added at its
#: default needs no raise. `tests/test_declarations.py` holds every default to the format it was
#: written at (`DEFAULTS`). *Format 1 was rewritten in place on 2026-10-11, before it shipped
#: (build C1 unmerged, no hash recorded): `ItemWindows` became `ObjectWindows` and `Choice.items`
#: `Choice.objects`, the PI's "object", not "item".*
FORMAT = 1

#: **A task's declared identity, left out of its content** (the paradigms design §5.3; the PI's hash
#: rule of 2026-11-20): what a task is called, its title, who designed it, its design documents, its
#: code and the other paradigms it is also in. `content` resets each to its default before hashing,
#: so none moves a task's version. **`home` is not among them**: the PI ruled a change of home a new
#: version (answer 13), so it stays in.
IDENTITY = ("name", "title", "designed_by", "design_documents", "code", "also_in")


def rewarded_through(task: Task) -> set[str]:
    """The bounded-config entries `task`'s structures reward through, by name (`Reward.ref`)."""
    return {
        action.ref.name
        for structure in task.structures.values()
        for _, action in actions_of(structure)
        if isinstance(action, Reward)
    }


def _at_default(spec: dataclasses.Field, value: object) -> bool:
    """Whether a dataclass field holds the default its class declares."""
    if spec.default is not dataclasses.MISSING:
        return value == spec.default
    if spec.default_factory is not dataclasses.MISSING:
        return value == spec.default_factory()
    return False


def canonical(value: object, *, every_field: bool = False, sets_by_name: bool = False) -> object:
    """`value` as plain data for the content hash (the engine C1 plan's call 11): each declaration
    by its class's name and the fields it sets away from their defaults -- so a field a later build
    adds, at its default, leaves every task's hash as it was, and a default that changes raises
    `FORMAT` -- an `Enum` by its class and value, and sequences and text-keyed dicts element by
    element. **A `Reward` is read for the entry it names before the dataclass rule**, which would
    read no field of it (call 19). Anything else raises `TypeError`: a value written by its
    address would make every process's hash its own.

    **`every_field` writes the fields at their defaults too, at every depth**: the form the session
    record writes a setting's value in when it is a declaration -- an appearance, or a piece of
    one (`record._written`; REC-27). The record differs from the hash there, and for the
    opposite reason: a hash must not move when a later build adds a field at its default, while a
    record read years later must not need the defaults of the build that wrote it.

    **`sets_by_name` writes a `photometry.ColorSet` as its name alone**, at every depth: the record's
    form too (`record._written`; the pop-out search build's final fixes, 2026-11-07), where a
    color-set light names its set and each run's start row defines the set once (`color_sets`), so
    a trial line does not carry four colors, an apex and a source sentence for each of its looks.
    The hash never takes it: a set's numbers are part of what a task declares."""
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if sets_by_name and isinstance(value, ColorSet):
        return value.name
    again = {"every_field": every_field, "sets_by_name": sets_by_name}
    if isinstance(value, Enum):
        return {"enum": type(value).__name__, "value": canonical(value.value, **again)}
    if isinstance(value, (list, tuple)):
        return [canonical(item, **again) for item in value]
    if isinstance(value, dict):
        for key in value:
            if not isinstance(key, str):
                raise TypeError(f"a declaration's keys are text, and {key!r} is not")
        return {key: canonical(item, **again) for key, item in value.items()}
    if isinstance(value, Reward):
        return {"class": "Reward", "fields": {"ref": canonical(value.ref, **again)}}
    if isinstance(value, Unchanged):
        return {"class": "Unchanged", "fields": {}}
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return {"class": type(value).__name__, "fields": {
            spec.name: canonical(getattr(value, spec.name), **again)
            for spec in dataclasses.fields(value)
            if every_field or not _at_default(spec, getattr(value, spec.name))
        }}
    raise TypeError(
        f"{type(value).__name__!r} is not a declaration the task's content hash can read"
    )


def color_set_lights(value: object) -> list:
    """**Every color-set light `value` declares** (`photometry.ColorSetLight`), each once, in the
    order first met, walking what `color_sets` walks (the pop-out search build's fix round): what
    a run reads each trial's luminance of each set from (`taskd._luminances`). At load or as a run
    starts, never in a frame."""
    found: list = []
    walked: set[int] = set()

    def walk(item: object) -> None:
        if isinstance(item, ColorSetLight):
            if item not in found:
                found.append(item)
            return
        if (item is None or isinstance(item, (bool, int, float, str, Enum, ColorSet))
                or id(item) in walked):
            return
        walked.add(id(item))
        if isinstance(item, (list, tuple)):
            for entry in item:
                walk(entry)
        elif isinstance(item, dict):
            for entry in item.values():
                walk(entry)
        elif dataclasses.is_dataclass(item) and not isinstance(item, type):
            for spec in dataclasses.fields(item):
                walk(getattr(item, spec.name))

    walk(value)
    return found


def color_sets(value: object) -> dict[str, ColorSet]:
    """**Every color set `value` declares, by its name** -- a task, or any declaration in it --
    each once, in the order first met, walking what `canonical` walks (the pop-out search build's
    final fixes, 2026-11-07): what each run's start row defines once (`taskd.Session.run`'s
    `color_sets`), since the record names a color-set light's set by its name alone (`canonical`'s
    `sets_by_name`). **Raises `ValueError` where two different sets share a name**, which no
    reader of a line could tell apart; the load check refuses such a task
    (`check`'s `color-set-named-twice`). At load or as a run starts, never in a frame."""
    found: dict[str, ColorSet] = {}
    walked: set[int] = set()

    def walk(item: object) -> None:
        if isinstance(item, ColorSet):
            kept = found.setdefault(item.name, item)
            if kept != item:
                raise ValueError(
                    f"two different color sets are named {item.name!r}, and the record names a "
                    f"color-set light's set by its name alone, so its lines could not say which "
                    f"was shown: give each set its own name in its file"
                )
            return
        if item is None or isinstance(item, (bool, int, float, str, Enum)) or id(item) in walked:
            return
        walked.add(id(item))
        if isinstance(item, (list, tuple)):
            for entry in item:
                walk(entry)
        elif isinstance(item, dict):
            for entry in item.values():
                walk(entry)
        elif dataclasses.is_dataclass(item) and not isinstance(item, type):
            for spec in dataclasses.fields(item):
                walk(getattr(item, spec.name))

    walk(value)
    return found


def content(task: Task) -> dict:
    """What `task` declares, as `canonical` writes it (XC-288 §4.4), under the content's `FORMAT`:
    the task object -- its structures, default, reaction time, choice, own meanings and whether it
    needs a fixed head, its reward and token declarations -- every setting's meaning as resolved,
    since a shared meaning is part of what a task declares, and the meaning of each size it rewards
    through or declares (`bounded_meanings`), which its review report shows beside the hash. Not
    its file, its path, or its between-trial Python (call 11), and **not its declared identity**
    (`IDENTITY`), each reset to its default first, which `canonical` then leaves out as it leaves
    out every field at its default; its `home` stays in (the paradigms design §5.3)."""
    defaults = {spec.name: spec.default for spec in dataclasses.fields(task)
                if spec.name in IDENTITY}
    return {
        "format": FORMAT,
        "task": canonical(dataclasses.replace(task, **defaults)),
        # Every task's own settings' meanings are no part of it (`EVERY_TASKS_MEANINGS`).
        "meanings": canonical({name: meaning for name, (meaning, source) in resolved(task).items()
                               if source != EVERY_TASK}),
        "bounded": canonical(bounded_meanings(task)),
    }


def content_hash(task: Task) -> str:
    """The task's identity in the record (XC-288 §4.4: "always: a hash of its content, never its file
    path"): `"sha256:"` and the hex digest of `content(task)` written as JSON with sorted keys and
    no spaces. Each run's start row carries it as `versions.task` (`taskd.Session.run`)."""
    text = json.dumps(content(task), sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return "sha256:" + hashlib.sha256(text.encode("ascii")).hexdigest()
