"""A task's reward declaration and its load checks (XC-451; the reward structure plan's Task 2;
its design's §5, §6, §7, §9 and §10).

A task declares one kind of reward sizes, the animal's or its own, its sizes, its default size and
the rules that pick which size a trial pays (`task.Rewards`). A task declaring nothing is the
animal's sizes paying `reward_correct` (`task.ANIMAL_DEFAULT`), so every task written before it
loads as it did. `check.check_task` refuses a malformed declaration with a sentence, refuses
pulses or a delay on the Python loop naming the Rust engine's pacer (the controller's ruling F5),
and warns a delay past 10 s without refusing it (the PI, 2026-12-19, "No top, warn past 10 s").

The new names are imported inside each test, so that before they exist a test fails rather
than erroring at collection.
"""

from __future__ import annotations

import dataclasses
import math
import os
from pathlib import Path

import pytest

from wl_xcon.check import check_task
from wl_xcon.cli import _load_task
from wl_xcon.findings import SESSION_KINDS
from wl_xcon.task import Block, Condition, Factorial, Param, Plan, Reward, Staircase, Uniform

ROOT = Path(__file__).resolve().parents[1]
BASE = _load_task(ROOT / "tasks" / "fixation_detection.py")

#: The codes the reward declaration's checks give: a malformed declaration, a `Reward` naming a
#: size the task does not declare, pulses or a delay on the Python loop, a delay past 10 s.
CODES = ("bad-rewards", "undeclared-size", "needs-pacer", "long-reward-delay")

#: The pacer sentence (the plan's Task 2, verbatim), for a size and what it sets.
PACER = ("{size} sets {what}, which needs the Rust trial engine's pacer (ADR-0015); on today's "
         "loop it would pay one pour at once while the record said otherwise, so the task is "
         "refused")

#: The two conditions the plan below plays, and its one block's name.
NEAR = Condition("near", {"target_x": 5.0}, target=2)
FAR = Condition("far", {"target_x": 12.0}, target=2)
PLAN = Plan([Block("b", [NEAR, FAR])])


def _found(task, *, engine: bool = False, codes: tuple = CODES) -> list:
    return [f for f in check_task(task, engine=engine) if f.code in codes]


def _sizes(*sizes, kind: str = "animal", default: str = "reward_correct", rules: tuple = ()):
    from wl_xcon.task import Rewards

    return Rewards(kind, tuple(sizes), default, rules)


def _declaring(rewards, **over):
    """The fixation detection task declaring `rewards`, with `over` replaced."""
    return dataclasses.replace(BASE, rewards=rewards, **over)


def _linked():
    """The animal's `reward_correct` and `reward_big`, twice it."""
    from wl_xcon.task import Size

    return Size("reward_correct"), Size("reward_big", base="reward_correct", multiple=2.0)


def test_a_task_with_no_declaration_is_the_animals_sizes_paying_reward_correct():
    """The design's §5: "a task that declares nothing is the animal's sizes, paying
    `reward_correct`, so every existing task loads unchanged"; and it may name only that size,
    as today."""
    from wl_xcon import task as vocabulary
    from wl_xcon.task import ANIMAL_DEFAULT, Rewards, Size, rewards_of

    assert BASE.rewards is None
    assert ANIMAL_DEFAULT == Rewards("animal", (Size("reward_correct"),), "reward_correct")
    assert rewards_of(BASE) is vocabulary.ANIMAL_DEFAULT
    assert (ANIMAL_DEFAULT.kind, ANIMAL_DEFAULT.default, ANIMAL_DEFAULT.rules) == (
        "animal", "reward_correct", ())
    assert _found(BASE) == []
    # Declaring it in so many words is the same task to every check.
    assert check_task(BASE) == check_task(_declaring(ANIMAL_DEFAULT))

    (refused,) = _found(_paying(BASE, "reward_big"))
    assert refused.blocking and refused.code == "undeclared-size"
    assert refused.detail == (
        "the task pays 'reward_big', which is no size it declares; a task with no reward "
        "declaration pays the animal's reward_correct alone, so declare its sizes "
        "(Task(rewards=Rewards(...))) or pay 'reward_correct'")


#: The pop-out search, read by path from a wl-xtasks checkout, as `test_popout_search` reads it.
POPOUT = next((candidate / "tasks" / "popout_search.py"
               for candidate in (ROOT / "wl-xtasks", ROOT.parent / "wl-xtasks")
               if (candidate / "tasks" / "popout_search.py").is_file()), None)


@pytest.mark.parametrize("name", [
    "fixation_detection", "adaptive_detection", "visual_search", "visual_search_training",
    "popout_search"])
def test_the_reference_tasks_and_the_popout_search_load_unchanged(name):
    """Each but the calibration, which declares its one size (below), declares nothing, gives no finding of the declaration's, checks as the animal's
    default declared in so many words does, and keeps its content hash: the reference tasks'
    as pinned before every task carried the screen between trials, the pop-out search's with no
    `rewards` in it."""
    from test_display_client import HASHES_BEFORE
    from wl_xcon.declarations import content, content_hash
    from wl_xcon.task import ANIMAL_DEFAULT

    if name == "popout_search":
        if POPOUT is None:
            if os.environ.get("WLX_REQUIRE_XTASKS") == "1":  # pragma: no cover - CI's
                pytest.fail("WLX_REQUIRE_XTASKS=1 but no wl-xtasks checkout holds "
                            "tasks/popout_search.py; the lab's first real task went unchecked")
            pytest.skip("no wl-xtasks checkout holding tasks/popout_search.py")
        task = _load_task(POPOUT)
    else:
        task = _load_task(ROOT / "tasks" / f"{name}.py")

    assert task.rewards is None
    assert _found(task) == []
    assert check_task(task) == check_task(dataclasses.replace(task, rewards=ANIMAL_DEFAULT))
    assert "rewards" not in content(task)["task"]["fields"]
    if name in HASHES_BEFORE:
        assert content_hash(task) == HASHES_BEFORE[name]


def test_the_calibration_declares_its_own_size_alone():
    """The eye-calibration block's design §11: a calibration pays `reward_calibration`, the animal's
    own size, and no other, with no rule that could pick one; the declaration has no finding."""
    from wl_xcon.task import ANIMAL, Rewards, Size

    task = _load_task(ROOT / "tasks" / "calibration.py")

    assert task.rewards == Rewards(ANIMAL, (Size("reward_calibration"),), "reward_calibration")
    assert _found(task) == []
    assert [size.name for size in task.rewards.sizes] == ["reward_calibration"]


def test_a_task_declaring_both_kinds_is_refused():
    """The design's §5: one kind per task, so the label is never mixed. An amount in mL is a
    task's own size; the animal's sizes take theirs from its limits."""
    from wl_xcon.task import Size

    animal = _declaring(_sizes(Size("reward_correct"), Size("reward_big", ml=0.4)))
    task = _declaring(_sizes(Size("reward_correct", ml=0.2), Size("reward_big"), kind="task"))

    assert [(f.code, f.detail) for f in _found(animal)] == [("bad-rewards", (
        "size 'reward_big' sets ml=0.4 in a declaration of the animal's sizes, whose amounts "
        "come from the animal's limits; declare kind='task' to give every size its amount, or "
        "take the ml out"))]
    assert [(f.code, f.detail) for f in _found(task)] == [("bad-rewards", (
        "size 'reward_big' sets no ml in a declaration of the task's sizes, where every size "
        "states its amount in mL; give it ml=, or declare kind='animal'"))]
    assert all(f.blocking for f in _found(animal) + _found(task))


def _malformed():
    """Every refusal of the declaration's shape: an id, the declaration as a function of the
    vocabulary module, and the one sentence it is refused with."""
    def kinds(word):
        return lambda v: v.Rewards(word, (v.Size("reward_correct"),), "reward_correct")

    def sized(*sizes, kind="animal", default="reward_correct", rules=()):
        return lambda v: v.Rewards(kind, tuple(size(v) for size in sizes), default,
                                   tuple(rule(v) for rule in rules))

    def correct(v):
        return v.Size("reward_correct")

    def big(**fields):
        return lambda v: v.Size("reward_big", **fields)

    def linked(multiple):
        return big(base="reward_correct", multiple=multiple)

    def ruled(*rules):
        return sized(correct, linked(2.0), rules=rules)

    cases = [
        ("kind-both", kinds("both"),
         "the reward declaration's kind is 'both', and it is the word 'animal' (the animal's "
         "sizes) or 'task' (the task's own), written out"),
        ("kind-capital", kinds("Animal"),
         "the reward declaration's kind is 'Animal', and it is the word 'animal' (the animal's "
         "sizes) or 'task' (the task's own), written out"),
        ("sizes-a-list", lambda v: v.Rewards("animal", [v.Size("reward_correct")],
                                             "reward_correct"),
         "the reward declaration's sizes are [Size(name='reward_correct', base=None, "
         "multiple=None, ml=None, form=Pour(), delay_s=0.0)], and they are a tuple of Sizes"),
        ("not-a-size", lambda v: v.Rewards("animal", (v.Size("reward_correct"), "reward_big"),
                                           "reward_correct"),
         "the reward declaration's sizes hold 'reward_big', which is no Size"),
        ("twice", sized(correct, correct),
         "size 'reward_correct' is declared twice; each size is declared once"),
        ("unnamed", sized(correct, lambda v: v.Size("")),
         "a size is named '', and a size's name is text, not empty, without ':' (its settings "
         "are named reward:<size>:<field>)"),
        ("colon", sized(correct, lambda v: v.Size("reward:big")),
         "a size is named 'reward:big', and a size's name is text, not empty, without ':' (its "
         "settings are named reward:<size>:<field>)"),
        ("default", sized(correct, default="reward_big"),
         "the default size 'reward_big' is no size the declaration declares; declare it, or name "
         "one of: 'reward_correct'"),
        ("base-undeclared", sized(correct, big(base="reward_huge", multiple=2.0)),
         "size 'reward_big' is linked to 'reward_huge', which is no size the declaration "
         "declares; a linked size's base is an independent size declared beside it"),
        ("base-alone", sized(correct, big(base="reward_correct")),
         "size 'reward_big' sets base='reward_correct' and no multiple; a linked size sets both, "
         "an independent one neither"),
        ("multiple-alone", sized(correct, big(multiple=2.0)),
         "size 'reward_big' sets multiple=2.0 and no base; a linked size sets both, an "
         "independent one neither"),
        ("linked-with-ml", sized(lambda v: v.Size("reward_correct", ml=0.2),
                                 big(base="reward_correct", multiple=2.0, ml=0.4), kind="task"),
         "size 'reward_big' is linked and sets ml=0.4; a size is independent, linked (base and "
         "multiple) or the task's own (ml), one of the three"),
    ]
    for value in (0.0, -1.0, math.nan, math.inf, True, "2"):
        cases.append((f"multiple-{value!r}", sized(correct, linked(value)),
                      f"size 'reward_big''s multiple is {value!r}, and a linked size's multiple "
                      f"is a finite number above 0"))
    for field, values in (("ml", (-0.1, math.nan, math.inf, "0.2")),
                          ("delay_s", (-1.0, math.nan, math.inf, None))):
        for value in values:
            kind = "task" if field == "ml" else "animal"
            fields = {field: value, **({"ml": 0.2} if kind == "task" and field != "ml" else {})}
            first = (lambda v: v.Size("reward_correct", ml=0.2)) if kind == "task" else correct
            cases.append((f"{field}-{value!r}", sized(first, big(**fields), kind=kind),
                          f"size 'reward_big''s {field} is {value!r}, and it is a finite number "
                          f"of 0 or more"))
    for value in (0, -1, 1.5, True, "2"):
        cases.append((f"groups-{value!r}",
                      (lambda value: sized(correct, lambda v: v.Size(
                          "reward_big", form=v.Pulses(value, 0.1))))(value),
                      f"size 'reward_big''s pulses come in {value!r} groups, and that is a whole "
                      f"number, 1 or more"))
    for value in (-0.5, math.nan, math.inf):
        cases.append((f"gap-{value!r}",
                      (lambda value: sized(correct, lambda v: v.Size(
                          "reward_big", form=v.Pulses(2, value))))(value),
                      f"size 'reward_big''s gap_s is {value!r}, and it is a finite number of 0 "
                      f"or more"))
    cases.append(("form", sized(correct, lambda v: v.Size("reward_big", form="pulses")),
                  "size 'reward_big''s form is 'pulses', and it is Pour() or Pulses(groups, "
                  "gap_s)"))
    for rule, field in (("ByChance", "one_in"), ("ByStreak", "after"),
                        ("BySchedule", "every")):
        for value in (0, -3, 2.5, True, None if rule != "BySchedule" else "3"):
            cases.append((f"{field}-{value!r}",
                          (lambda rule, field, value: ruled(lambda v: getattr(v, rule)(
                              "jackpot", "reward_big", **{field: value})))(rule, field, value),
                          f"rule 'jackpot''s {field} is {value!r}, and it is a whole number, "
                          f"1 or more"))
    for value in (-1.0, math.nan, math.inf, "10"):
        cases.append((f"every_s-{value!r}",
                      (lambda value: ruled(lambda v: v.BySchedule(
                          "timed", "reward_big", every_s=value)))(value),
                      f"rule 'timed''s every_s is {value!r}, and it is a finite number of "
                      f"seconds, 0 or more"))
    cases += [
        ("schedule-none", ruled(lambda v: v.BySchedule("timed", "reward_big")),
         "rule 'timed' sets none of every, every_s and trials; a schedule sets exactly one"),
        ("schedule-two", ruled(lambda v: v.BySchedule("timed", "reward_big", every=3,
                                                       every_s=60.0)),
         "rule 'timed' sets every and every_s; a schedule sets exactly one of every, every_s and "
         "trials"),
        ("schedule-block", ruled(lambda v: v.BySchedule("listed", "reward_big",
                                                         trials={"other": (3,)})),
         "rule 'listed' lists trials of block 'other', which no plan of the task has"),
        ("schedule-place", ruled(lambda v: v.BySchedule("listed", "reward_big",
                                                         trials={"b": (3, 0)})),
         "rule 'listed' lists trials (3, 0) of block 'b', and each is a trial's place in its "
         "block, a whole number from 1"),
        ("schedule-list", ruled(lambda v: v.BySchedule("listed", "reward_big",
                                                        trials=[("b", (3,))])),
         "rule 'listed' lists trials [('b', (3,))], and they are a dict of block names to "
         "tuples of places"),
        ("rule-size", ruled(lambda v: v.ByChance("jackpot", "reward_huge", one_in=20)),
         "rule 'jackpot' picks 'reward_huge', which is no size the declaration declares"),
        ("rule-twice", ruled(lambda v: v.ByChance("jackpot", "reward_big", one_in=20),
                             lambda v: v.ByStreak("jackpot", "reward_big", after=5)),
         "two rules are named 'jackpot'; each rule's settings are named by it "
         "(reward:rule:<rule>:<field>), so each has its own"),
        ("rule-colon", ruled(lambda v: v.ByChance("jack:pot", "reward_big", one_in=20)),
         "a rule is named 'jack:pot', and a rule's name is text, not empty, without ':' (its "
         "settings are named reward:rule:<rule>:<field>)"),
        ("not-a-rule", ruled(lambda v: "jackpot"),
         "the reward declaration's rules hold 'jackpot', which is no rule: ByCondition, "
         "ByChance, ByStreak or BySchedule"),
        ("condition-absent", ruled(lambda v: v.ByCondition("by", {"middle": "reward_big"})),
         "rule 'by' pays by condition 'middle', which no plan of the task has"),
        ("pays-a-list", ruled(lambda v: v.ByCondition("by", [("near", "reward_big")])),
         "rule 'by' pays [('near', 'reward_big')], and it is a dict of condition names to size "
         "names, one or more"),
    ]
    return cases


MALFORMED = _malformed()


@pytest.mark.parametrize("built, sentence", [case[1:] for case in MALFORMED],
                         ids=[case[0] for case in MALFORMED])
def test_each_malformed_declaration_is_refused_with_its_sentence(built, sentence):
    """Each is refused at load, blocking, in one sentence saying what is wrong and what to write.
    Checked as the Rust engine would load it, so that pulses and delays are judged by their
    numbers alone."""
    from wl_xcon import task as vocabulary

    task = _declaring(built(vocabulary), plans={"p": PLAN})

    found = [f for f in _found(task, engine=True) if f.blocking]
    assert [(f.code, f.detail) for f in found] == [("bad-rewards", sentence)]


def test_a_task_setting_in_the_reward_namespace_is_refused():
    """The plan's call 1: the reward settings are named `reward:...`, and a task's own setting of
    such a name could not be told from one."""
    named = dataclasses.replace(BASE, structures={
        name: dataclasses.replace(structure, params=[
            *structure.params, Param("reward:extra", unit="mL", low=0.0, high=1.0, start=0.1)])
        for name, structure in BASE.structures.items()})

    assert [(f.code, f.detail) for f in _found(named)] == [("bad-rewards", (
        "setting 'reward:extra' is named in the reward settings' namespace (reward:...), "
        "which only the reward declaration's settings use; give it another name"))]


def test_a_linked_size_cannot_be_the_base_of_another():
    """The design's §7: "A linked size cannot be the base of another, so there is no chain to
    follow" -- itself included."""
    from wl_xcon.task import Size

    correct, big = _linked()
    chained = Size("reward_huge", base="reward_big", multiple=2.0)
    itself = Size("reward_loop", base="reward_loop", multiple=2.0)

    assert _found(_declaring(_sizes(correct, big))) == []
    assert [(f.code, f.detail) for f in _found(_declaring(_sizes(correct, big, chained)))] == [
        ("bad-rewards", "size 'reward_huge' is linked to 'reward_big', which is itself linked; a "
                        "linked size's base is an independent size, so no chain is followed")]
    assert [(f.code, f.detail) for f in _found(_declaring(_sizes(correct, itself)))] == [
        ("bad-rewards", "size 'reward_loop' is linked to 'reward_loop', which is itself linked; "
                        "a linked size's base is an independent size, so no chain is followed")]


def test_a_condition_naming_an_undeclared_size_is_refused():
    """The design's §6: a condition's choice is a size's name, resolved against the task's
    declared sizes; and a `Reward` naming a size is held to them too."""
    from wl_xcon.task import ByCondition, Size

    correct, big = _linked()
    paying = ByCondition("by", {"near": "reward_big", "far": "reward_huge"})
    declared = _declaring(_sizes(correct, big, rules=(paying,)), plans={"p": PLAN})

    assert [(f.code, f.detail) for f in _found(declared)] == [("bad-rewards", (
        "rule 'by' pays condition 'far' 'reward_huge', which is no size the declaration "
        "declares"))]
    fine = _declaring(_sizes(correct, big, rules=(ByCondition("by", {"near": "reward_big"}),)),
                      plans={"p": PLAN})
    assert _found(fine) == []
    # A `Reward` in a structure naming a size the declaration lacks.
    lacking = _declaring(_sizes(Size("reward_big"), default="reward_big"), plans={"p": PLAN})
    assert [(f.code, f.detail) for f in _found(lacking, codes=("undeclared-size",))] == [
        ("undeclared-size", "the task pays 'reward_correct', which is no size its reward "
                            "declaration declares; declare it, or pay one of: 'reward_big'")]


#: Each name a condition, factor, draw or staircase may not give a number: the bounded
#: `reward_correct`, a size the task declares, and a reward setting of a size and of a rule.
HELD = {
    "reward_correct": "a bounded setting, which the subject's bounded config sets",
    "reward_big": "a reward size, which the task's reward declaration and the subject's bounded "
                  "config set",
    "reward:reward_big:multiple": "a reward setting, which a person sets between trials",
    "reward:rule:jackpot:one_in": "a reward setting, which a person sets between trials",
}


@pytest.mark.parametrize("name", sorted(HELD))
def test_a_condition_factor_draw_or_staircase_giving_a_size_a_number_is_still_refused(name):
    """The C3 refusals stand (the design's §6), widened to every size the task declares and every
    reward setting (`declarations.is_reward_setting`; the plan's call 1), each refused by its
    name for welfare whether or not the task declares a setting of that name."""
    from wl_xcon.declarations import is_reward_setting
    from wl_xcon.task import ByChance

    assert is_reward_setting(name) is name.startswith("reward:")
    assert not any(is_reward_setting(other) for other in (None, 3, "reward", "reward_correct"))
    correct, big = _linked()
    declared = _declaring(_sizes(correct, big, rules=(
        ByChance("jackpot", "reward_big", one_in=20),)))
    what = HELD[name]
    giving = (
        ("bad-plan", dict(plans={"p": Plan([Block("b", [NEAR, Condition("big", {name: 0.5},
                                                                          target=1)])])}),
         f"block 'b''s condition 'big' sets {name!r}, {what} and no condition gives (welfare)"),
        ("bad-plan", dict(plans={"p": Plan([Block("b", [NEAR], factorial=Factorial(
            {name: (0.1, 0.2)}))])}),
         f"block 'b''s factorial varies {name!r}, {what} and no condition varies (welfare)"),
        ("bad-draw", dict(draws={name: Uniform(0.1, 0.2, repeat="same")}),
         f"the task's draw of {name!r} draws {name!r}, {what} and nothing draws (welfare)"),
        ("bad-staircase", dict(plans={"p": Plan([Block("b", [NEAR], staircase=Staircase(
            name, levels=(0.2, 0.1)))])}),
         f"block 'b' has a staircase on {name!r}, {what} and no staircase steps (welfare)"),
    )
    for code, over, said in giving:
        found = [f for f in check_task(dataclasses.replace(declared, **over)) if f.code == code]
        assert any(said in f.detail and f.blocking for f in found), (said, found)


def test_pulses_or_a_delay_are_refused_on_the_python_loop_naming_the_rust_engine():
    """The design's §10 and the controller's ruling F5: until the Rust engine's pacer, a task
    whose sizes set pulses or a delay is refused at load, rather than paid as one pour while the
    record says otherwise; one pour with no delay runs on both loops."""
    from wl_xcon.task import Pour, Pulses, Size

    correct, _ = _linked()
    pulsed = Size("reward_big", form=Pulses(3, 0.2))
    delayed = Size("reward_late", delay_s=0.5)
    both = Size("reward_both", form=Pulses(2, 0.1), delay_s=1.0)
    task = _declaring(_sizes(correct, pulsed, delayed, both))

    assert [(f.code, f.blocking, f.detail) for f in _found(task)] == [
        ("needs-pacer", True, PACER.format(size="reward_big", what="pulses")),
        ("needs-pacer", True, PACER.format(size="reward_late", what="a delay")),
        ("needs-pacer", True, PACER.format(size="reward_both", what="pulses")),
        ("needs-pacer", True, PACER.format(size="reward_both", what="a delay")),
    ]
    assert _found(task, engine=True) == []
    plain = _declaring(_sizes(correct, Size("reward_big", form=Pour(), delay_s=0.0)))
    assert _found(plain) == [] == _found(plain, engine=True)


@pytest.mark.parametrize("delay, warned", [(10.0, False), (10.5, True), (3600.0, True)])
def test_a_delay_past_10_s_is_warned_never_refused(delay, warned):
    """The PI, 2026-12-19: "No top, warn past 10 s". On the Rust engine a delay past 10 s is a
    warning in every kind and never a refusal; on the Python loop the one refusal is the pacer's,
    never one about the delay's length (the controller's ruling F5)."""
    from wl_xcon.task import Size

    correct, _ = _linked()
    task = _declaring(_sizes(correct, Size("reward_late", delay_s=delay)))

    found = _found(task, engine=True)
    assert [f for f in found if f.blocking] == []
    assert [(f.code, f.detail, f.accepted_in) for f in found] == ([(
        "long-reward-delay", f"reward_late's delay is {delay:g} s, past 10 s", SESSION_KINDS)]
        if warned else [])
    assert [f.detail for f in check_task(task) if f.blocking and f.code in CODES] == [
        PACER.format(size="reward_late", what="a delay")]


def test_the_declaration_changes_the_content_hash():
    """The design's §5: the declaration is part of what a task declares, so its content hash
    covers it -- its kind, its sizes and their numbers, its default and its rules -- and the
    meaning of each size it declares, a consequence as `reward_correct`'s is."""
    from wl_xcon.declarations import (
        BOUNDED, REWARD_SETTING, SIZE, canonical, content, content_hash,
    )
    from wl_xcon.review import render_task
    from wl_xcon.task import ANIMAL_DEFAULT, NEITHER, NOT_DIFFICULTY, ByChance, Size

    correct, big = _linked()
    jackpot = ByChance("jackpot", "reward_big", one_in=20)
    hashes = [content_hash(task) for task in (
        BASE,
        _declaring(ANIMAL_DEFAULT),
        _declaring(_sizes(correct, big)),
        _declaring(_sizes(correct, dataclasses.replace(big, multiple=3.0))),
        _declaring(_sizes(correct, big, rules=(jackpot,))),
        _declaring(_sizes(correct, big, rules=(dataclasses.replace(jackpot, one_in=10),))),
        _declaring(_sizes(correct, big, default="reward_big")),
        _declaring(_sizes(Size("reward_correct", ml=0.2), Size("reward_big", ml=0.4),
                          kind="task")),
        _declaring(_sizes(Size("reward_correct", ml=0.2), Size("reward_big", ml=0.5),
                          kind="task")),
    )]
    assert len(set(hashes)) == len(hashes)

    declared = _declaring(_sizes(correct, big))
    assert {(meaning.kind, meaning.role) for meaning in (SIZE, REWARD_SETTING)} == {
        (NOT_DIFFICULTY, NEITHER)}
    assert content(declared)["bounded"] == canonical(
        {"reward_big": SIZE, "reward_correct": BOUNDED["reward_correct"]})
    assert content(BASE)["bounded"] == canonical({"reward_correct": BOUNDED["reward_correct"]})
    # A declared size has its meaning: neither refused for want of one, nor shown as wanting one.
    paying_big = dataclasses.replace(declared, rewards=_sizes(correct, big, default="reward_big"))
    assert [f for f in check_task(paying_big) if f.code == "undeclared-meaning"] == []
    assert "UNDECLARED" not in render_task(_paying(paying_big, "reward_big"))


def _paying(task, size: str):
    """`task` with every `Reward` in its structures naming `size`."""
    return dataclasses.replace(task, structures={
        name: dataclasses.replace(structure, states=[
            dataclasses.replace(state, go=[
                dataclasses.replace(on, do=[Reward(size) if isinstance(action, Reward)
                                            else action for action in on.do])
                for on in state.go])
            for state in structure.states])
        for name, structure in task.structures.items()})
