"""The task object (engine spec §3.5; engine build C1): a task file's one `Task` -- its trial
structures by name, the default one the plain run plays, its plans (engine build C2b), and what
XC-288 §4 has a task declare about itself: what each setting means, what it offers to choose, and
how its reaction time is defined."""

from __future__ import annotations

import dataclasses

import pytest

from wl_xcon import scheduler, task as vocabulary
from wl_xcon.check import check, check_task
from wl_xcon.cli import _load_task
from wl_xcon.findings import SESSION_KINDS, Finding
from wl_xcon.task import (
    BACKGROUND,
    CHOSEN_BY,
    CLEAR_CUT,
    CRITERION,
    EASIER,
    EXPECTED,
    HARDER,
    NEITHER,
    NO_CHOICE,
    NOT_DIFFICULTY,
    OWED,
    STIMULUS,
    After,
    Block,
    Choice,
    Condition,
    Counting,
    Disc,
    Meaning,
    On,
    Outcome,
    P,
    Param,
    Plan,
    ReactionTime,
    Reward,
    SaccadeTo,
    Show,
    State,
    Stimulus,
    Task,
    Trial,
    Window,
)
from wl_xcon.welfare import Deployment

HOLD = Param("fix_hold", unit="s", low=0.05, high=2.0, start=0.3)
LONGER_HOLD = Param("fix_hold", unit="s", low=0.05, high=5.0, start=0.3)
WINDOW = Param("fix_window", unit="deg", low=0.5, high=5.0, start=2.0)
CONTRAST = Param("contrast", unit="fraction", low=0.02, high=1.0, start=0.5)


def _trial(*params: Param, view: str = "either", hold: Param = HOLD,
           rewarded: str = "reward_correct") -> Trial:
    """One target, chosen from `wait` by a saccade landing on it, or a `NO_RESPONSE` after
    `fix_hold`; `chose` pays through `rewarded`. Declares `hold` and `params`."""
    return Trial(
        start="wait",
        view=view,
        params=[hold, *params],
        windows=[Window("target", at=(5.0, 0.0), radius=2.0, on="target")],
        states=[
            State(
                "wait",
                enter=[Show(Stimulus("target", at=(5.0, 0.0), looks=Disc(size=1.0)))],
                go=[On(SaccadeTo("target"), "chose"), On(After(P("fix_hold")), Outcome.NO_RESPONSE)],
            ),
            State("chose", go=[On(After(0.1), Outcome.CORRECT, do=[Reward(rewarded)])]),
        ],
        counting=Counting(after_stimulus=OWED, appears="wait"),
    )


def test_a_meaning_is_one_of_three_kinds():
    """TRN-03: clear-cut, expected, or not a difficulty setting; nothing else."""
    with pytest.raises(ValueError, match="a setting's meaning is"):
        Meaning("hard", CRITERION)


def test_a_meaning_says_whether_its_setting_is_a_criterion_or_a_stimulus():
    """The PI, 2026-10-11: each setting says whether it is a criterion (what counts as success) or
    a stimulus (what the animal sees); the bounded settings are neither. Required, as the kind is."""
    with pytest.raises(TypeError, match="role"):
        Meaning(CLEAR_CUT, raising=EASIER)
    with pytest.raises(ValueError, match="a setting's role is"):
        Meaning(CLEAR_CUT, "success", raising=EASIER)

    assert [Meaning(CLEAR_CUT, role, raising=EASIER).role for role in (
        CRITERION, STIMULUS, NEITHER)] == ["criterion", "stimulus", "neither"]


def test_a_clear_cut_or_expected_meaning_says_which_way_raising_it_moves_the_task():
    with pytest.raises(ValueError, match="says which way raising it moves the task"):
        Meaning(CLEAR_CUT, CRITERION)
    with pytest.raises(ValueError, match="says which way raising it moves the task"):
        Meaning(EXPECTED, STIMULUS, raising="up", note="why")

    assert Meaning(CLEAR_CUT, CRITERION, raising=EASIER).raising == EASIER
    assert Meaning(EXPECTED, STIMULUS, raising=HARDER, note="some animals").note == "some animals"


def test_an_expected_direction_comes_with_its_note():
    """XC-288 §4.1: "with the direction expected and a short context note"."""
    for note in ("", "   "):
        with pytest.raises(ValueError, match="comes with a note"):
            Meaning(EXPECTED, STIMULUS, raising=HARDER, note=note)


def test_a_setting_that_is_not_a_difficulty_setting_takes_no_direction():
    with pytest.raises(ValueError, match="takes no direction"):
        Meaning(NOT_DIFFICULTY, STIMULUS, raising=EASIER)
    with pytest.raises(ValueError, match="takes no direction"):
        Meaning(NOT_DIFFICULTY, STIMULUS, relative_to=0)

    assert Meaning(NOT_DIFFICULTY, STIMULUS, note="turns the ring").note == "turns the ring"


def test_a_meanings_words_are_text_and_its_reference_a_number_a_name_or_the_background():
    """A direction reads relative to a reference (the engine C1 plan's call 4): none, a number,
    another setting's name, or the trial's background."""
    with pytest.raises(ValueError, match="note is text"):
        Meaning(CLEAR_CUT, CRITERION, raising=EASIER, note=3)
    with pytest.raises(ValueError, match="overrides the shared one is text"):
        Meaning(CLEAR_CUT, CRITERION, raising=EASIER, overrides=None)
    for wrong in (True, "", float("nan"), [0], (0.0, 0.0)):
        with pytest.raises(ValueError, match="relative_to is None"):
            Meaning(EXPECTED, STIMULUS, raising=HARDER, note="n", relative_to=wrong)

    for reference in (None, 0, -2.5, "green_luminance", BACKGROUND):
        assert Meaning(EXPECTED, STIMULUS, raising=HARDER, note="n",
                       relative_to=reference).relative_to == reference


def test_a_reaction_time_names_its_state_where_it_ends_and_what_it_measures():
    timed = ReactionTime("stim_on", ("verify", Outcome.WRONG_TARGET), "onset to landing")

    assert (timed.state, timed.to) == ("stim_on", ("verify", Outcome.WRONG_TARGET))
    for state, to, note in [
        ("", ("verify",), "x"),
        ("stim_on", (), "x"),
        ("stim_on", ["verify"], "x"),
        ("stim_on", (3,), "x"),
        ("stim_on", ("verify",), " "),
    ]:
        with pytest.raises(ValueError):
            ReactionTime(state, to, note)


def test_a_choice_names_its_objects_and_the_act_that_chooses_one():
    assert tuple(CHOSEN_BY) == ("saccade", "gaze", "touch", "lever")
    assert Choice(("search.target", "search.distractor"), "saccade").by == "saccade"
    with pytest.raises(ValueError, match="is made by saccade, gaze, touch, lever"):
        Choice(("target",), "wink")
    for objects in [(), ("",), ["target"], (3,)]:
        with pytest.raises(ValueError):
            Choice(objects, "gaze")


def test_a_task_holds_its_structures_by_name_and_plays_the_default():
    a, b = _trial(view="direct"), _trial(CONTRAST, view="direct")

    task = Task({"a": a, "b": b}, default="b")

    assert task.trial is b and task.view == "direct"
    assert Task({"a": a}, default="a", choice=NO_CHOICE).choice is NO_CHOICE


def test_a_task_refuses_a_shape_it_cannot_be():
    a = _trial()
    for structures, default, said in [
        ({}, "a", "a dict, at least one"),
        ([a], "a", "a dict, at least one"),
        ({"": a}, "", "named by text"),
        ({"a": "a trial"}, "a", "is a Trial"),
        ({"a": a}, "b", "is not one of its structures"),
    ]:
        with pytest.raises(ValueError, match=said):
            Task(structures, default=default)
    for wrong in [
        {"reaction_time": ("stim_on", "verify")},
        {"choice": ("target",)},
        {"meanings": [("contrast", Meaning(CLEAR_CUT, STIMULUS, raising=EASIER))]},
        {"meanings": {"contrast": "clear-cut"}},
    ]:
        with pytest.raises(ValueError):
            Task({"a": a}, default="a", **wrong)


@pytest.mark.parametrize(
    ("plans", "said"),
    [
        ([("hold", "a plan")], "a dict of plan names to Plans"),
        ({"": "a plan"}, "named by text"),
        ({"hold": "a plan"}, "is a Plan, not str"),
    ],
)
def test_a_tasks_plans_are_refused_as_built_when_malformed(plans, said):
    """Engine build C2b: a task's plans are a dict of names to `Plan`s, refused as built otherwise,
    as its structures are."""
    with pytest.raises(ValueError, match=said):
        Task({"a": _trial()}, default="a", plans=plans)


@pytest.mark.parametrize(
    ("fields", "said"),
    [
        ({"blocks": (Block("b", []),)}, "a list of Blocks"),
        ({"blocks": [Block("b", []), "b"]}, "a list of Blocks"),
        ({"blocks": [], "order": "fixed"}, "a BlockOrder"),
        ({"blocks": [], "time_limit_s": "10 minutes"}, "a number of seconds"),
        ({"blocks": [], "time_limit_s": True}, "a number of seconds"),
    ],
)
def test_a_plan_is_refused_as_built_when_malformed(fields, said):
    """Its shape as it is built; what it declares -- an empty plan, a limit of no time -- at load
    (`check.check_task`)."""
    with pytest.raises(ValueError, match=said):
        Plan(**fields)


def test_the_block_vocabulary_is_the_tasks_and_the_scheduler_plays_it():
    """Engine build C2b: a plan's blocks are declared in the task object, so `Block`, `Condition`
    and the orders are the task's vocabulary, the classes the format pins hold
    (`tests/test_declarations.py`); the scheduler imports the same classes under its old names."""
    for name in ("Order", "Shuffled", "WithReplacement", "Constrained", "Condition", "Block"):
        assert getattr(scheduler, name) is getattr(vocabulary, name)
        assert getattr(vocabulary, name).__module__ == "wl_xcon.task"
    plan = Plan([Block("b", [Condition("c", {}, target=1, structure="a")])])
    task = Task({"a": _trial()}, default="a", plans={"p": plan})
    assert task.plans["p"].blocks[0].conditions[0].structure == "a"
    assert Task({"a": _trial()}, default="a").plans == {}


def test_a_tasks_settings_are_its_structures_union_the_defaults_first():
    """Engine spec §3.5: "the union of their declared parameters, which `Session.set` validates
    against". Each name once; the default structure's declaration first."""
    a, b = _trial(WINDOW), _trial(CONTRAST, hold=LONGER_HOLD)

    # Then every task's own two (the screen between trials, DISP-35), whatever it declares.
    every = list(vocabulary.between_settings({"a": a, "b": b}))
    assert Task({"a": a, "b": b}, default="b").params == [LONGER_HOLD, CONTRAST, WINDOW, *every]
    assert Task({"a": a, "b": b}, default="a").params == [HOLD, WINDOW, CONTRAST, *every]
    assert [param.name for param in every] == ["between_trials", "between_trials_gray"]


#: The findings `check_task` adds to a structure's own (engine build C1).
TASK_CODES = frozenset({
    "parameter-mismatch", "view-mismatch", "undeclared-meaning", "override-without-why",
    "bad-meaning", "meaning-for-nothing", "no-reaction-time", "bad-reaction-time",
    "undeclared-choice", "bad-choice", "unhashable-task", "head-not-fixed", "undeclared-counting",
    "bad-counting", "undeclared-size",
})
TIMED = ReactionTime("wait", ("chose",), "from entering wait to a saccade landing on the target")


def _whole(**over) -> Task:
    """A task declaring everything: a shared setting and its own, its reaction time, its choice."""
    fields = dict(
        structures={"main": _trial(CONTRAST)},
        default="main",
        reaction_time=TIMED,
        choice=Choice(("target",), "saccade"),
        meanings={"contrast": Meaning(CLEAR_CUT, STIMULUS, raising=EASIER)},
    )
    fields.update(over)
    return Task(**fields)


def _task_findings(task: Task, **kwargs) -> list[Finding]:
    """What `check_task` found about the task itself, a structure's own findings left out."""
    return [f for f in check_task(task, **kwargs) if f.code in TASK_CODES]


def _codes(task: Task, **kwargs) -> set[str]:
    return {f.code for f in _task_findings(task, **kwargs)}


def test_a_task_that_declares_everything_adds_no_finding_of_its_own():
    assert _task_findings(_whole()) == []
    assert all(f.blocking for f in _task_findings(_whole(reaction_time=None, choice=None)))


def test_a_structure_that_does_not_say_what_its_breaks_do_is_refused_naming_it():
    """The PI, 2026-10-11: a break after the stimulus has "no default; each task declares", and the
    load-time check refuses a task that does not say -- an authoring rule. Each structure without a
    table is named; a bare `Trial` checked alone needs none."""
    declared = _trial(CONTRAST)
    bare = dataclasses.replace(declared, counting=None)

    (refused,) = _task_findings(_whole(structures={"main": bare}))
    both = _task_findings(_whole(structures={"main": declared, "cued": bare}))

    assert refused.code == "undeclared-counting" and refused.blocking
    assert "'main'" in refused.detail and "after_stimulus=SPENT or OWED" in refused.detail
    assert [f.detail.split(" has ")[0] for f in both] == ["structure 'cued'"]
    assert "undeclared-counting" not in {f.code for f in check_task(_whole())}
    assert "undeclared-counting" not in {f.code for f in check(bare)}


def test_a_structure_whose_table_does_not_say_where_its_stimulus_appears_is_refused_naming_it():
    """The PI, 2026-10-13, "Task names it, required": "Each task's counting table names the step
    where its stimulus appears, and the load check refuses a table without one." A table naming no
    state, or one the structure does not have, is refused, saying which structure and why."""
    declared = _trial(CONTRAST)
    silent = dataclasses.replace(declared, counting=Counting(after_stimulus=OWED))
    elsewhere = dataclasses.replace(declared, counting=Counting(after_stimulus=OWED, appears="cue"))

    (none,) = _task_findings(_whole(structures={"main": silent}))
    (unknown,) = _task_findings(_whole(structures={"main": elsewhere}))

    assert (none.code, none.blocking) == ("undeclared-counting", True)
    assert "'main'" in none.detail and "appears=" in none.detail
    assert (unknown.code, unknown.blocking) == ("bad-counting", True)
    assert "'cue'" in unknown.detail and "'chose', 'wait'" in unknown.detail


def test_each_structures_findings_name_it_when_the_task_has_several():
    """A one-structure task's findings read as `check`'s always have (call 13). **A finding
    several structures make alike is said once, naming each** (XC-545), about each one's
    subjects; one a single structure makes names it alone."""
    orphaned = Trial(start="a", states=[State("a", go=[On(After(1.0), Outcome.CORRECT)]),
                                        State("orphan", go=[On(After(1.0), Outcome.CORRECT)])])
    (own,) = [f for f in check(orphaned) if f.code == "unreachable-state"]

    alone = check_task(Task({"only": orphaned}, default="only"))
    both = check_task(Task({"one": orphaned, "two": orphaned}, default="one"))

    assert [f.detail for f in alone if f.code == "unreachable-state"] == [own.detail]
    assert [f.detail for f in both if f.code == "unreachable-state"] == [
        f"in structures 'one', 'two': {own.detail}"]
    other = Trial(start="a", states=[State("a", go=[On(After(1.0), Outcome.CORRECT)])])
    mixed = check_task(Task({"one": orphaned, "two": other}, default="one"))
    assert [f.detail for f in mixed if f.code == "unreachable-state"] == [
        f"in structure 'one': {own.detail}"]


def test_a_setting_two_structures_declare_differently_is_refused():
    """Engine spec §3.5: one set of settings, which `Session.set` validates against."""
    same = _whole(structures={"a": _trial(CONTRAST), "b": _trial(CONTRAST)}, default="a")
    differ = _whole(structures={"a": _trial(CONTRAST), "b": _trial(CONTRAST, hold=LONGER_HOLD)},
                    default="a")

    assert _codes(same) == set()
    (found,) = _task_findings(differ)
    assert found.code == "parameter-mismatch" and "'fix_hold'" in found.detail
    assert "'a'" in found.detail and "'b'" in found.detail


def test_a_setting_one_structure_declares_twice_differently_is_refused_saying_so():
    """The final review's M4: one structure declaring a setting twice, two ways, is not two
    structures disagreeing, and the finding does not read as if it were."""
    twice = _whole(structures={"w": _trial(CONTRAST, LONGER_HOLD)}, default="w")

    (found,) = _task_findings(twice)
    assert found.code == "parameter-mismatch"
    assert found.detail.startswith("structure 'w' declares setting 'fix_hold' twice, differently")
    assert "another by" not in found.detail


def test_structures_written_for_different_setups_are_refused():
    task = _whole(structures={"a": _trial(CONTRAST, view="direct"),
                              "b": _trial(CONTRAST, view="stereoscope")}, default="a")

    assert _codes(task) == {"view-mismatch"}


def test_a_setting_with_no_meaning_is_refused_naming_it():
    """XC-288 §4.1: "Required ... a missing declaration cannot be told from a forgotten one"."""
    (found,) = _task_findings(_whole(meanings={}))

    assert found.code == "undeclared-meaning" and "'contrast'" in found.detail


def test_overriding_a_shared_meaning_needs_a_note_saying_why():
    """Review Focus 2; the PI, 2026-10-11: a task overrides a shared meaning "only with a note
    saying why"."""
    own = {"contrast": Meaning(CLEAR_CUT, STIMULUS, raising=EASIER)}
    silent = _whole(meanings={**own, "fix_hold": Meaning(CLEAR_CUT, CRITERION, raising=EASIER)})
    said = _whole(meanings={**own, "fix_hold": Meaning(CLEAR_CUT, CRITERION, raising=EASIER,
                                                       overrides="this task's hold is a reward")})

    (found,) = _task_findings(silent)
    assert found.code == "override-without-why" and "'fix_hold'" in found.detail
    assert _codes(said) == set()


def test_an_override_of_nothing_is_refused_and_a_meaning_for_no_setting_is_a_review_note():
    """Review Focus 2: an override of a name the shared list does not have is refused; a meaning
    kept for a setting the task no longer declares can never take effect, and is a review note,
    never a refusal (XC-352's A7; the PI, 2026-10-11)."""
    stale = _whole(meanings={"contrast": Meaning(CLEAR_CUT, STIMULUS, raising=EASIER),
                             "speed": Meaning(CLEAR_CUT, STIMULUS, raising=HARDER)})
    overriding = _whole(meanings={"contrast": Meaning(CLEAR_CUT, STIMULUS, raising=EASIER,
                                                      overrides="nothing to override")})

    (found,) = _task_findings(stale)
    assert found.code == "meaning-for-nothing" and "'speed'" in found.detail
    assert (found.blocking, found.accepted_in) == (False, ())
    assert found.detail.endswith("which is probably a mistake")
    (found,) = _task_findings(overriding)
    assert found.code == "bad-meaning" and "'contrast'" in found.detail


def test_a_direction_reads_from_another_declared_setting_and_never_on_a_list_of_choices():
    """Call 4: a direction read relative to a setting reads from another one the task declares;
    a list of choices has no distance from anything, so reads on changing it alone."""
    cue = Param("cue", unit="appearance", choices=("disc", "square"))

    def relative(contrast_to: object, cue_to: object = None) -> Task:
        return _whole(structures={"main": _trial(CONTRAST, cue)}, meanings={
            "contrast": Meaning(EXPECTED, STIMULUS, raising=EASIER, note="n",
                                relative_to=contrast_to),
            "cue": Meaning(EXPECTED, STIMULUS, raising=HARDER, note="n", relative_to=cue_to)})

    for fine in (None, 0, BACKGROUND, "fix_hold"):
        assert _codes(relative(fine)) == set()
    for wrong, named in [("contrast", "'contrast'"), ("speed", "'speed'")]:
        (found,) = _task_findings(relative(wrong))
        assert found.code == "bad-meaning" and named in found.detail
    (found,) = _task_findings(relative(None, cue_to=0))
    assert found.code == "bad-meaning" and "'cue'" in found.detail


def test_a_size_the_task_rewards_through_is_one_it_declares():
    """XC-288 §4.1: a bounded setting's meaning comes from `declarations.BOUNDED`, outside
    `bounds.py`. **Since the reward declaration** (XC-451; the reward structure plan's Task 2)
    each size a task declares has its meaning there or `declarations.SIZE`, and a size it pays
    without declaring is refused once, as undeclared, no longer as a size without a meaning."""
    streak = _whole(structures={"main": _trial(CONTRAST, rewarded="reward_streak")})

    (found,) = _task_findings(streak)
    assert found.code == "undeclared-size" and "'reward_streak'" in found.detail


def test_a_task_must_say_how_its_reaction_time_is_defined():
    """XC-288 §4.3: "Every task declares how its reaction time is defined"."""
    assert _codes(_whole(reaction_time=None)) == {"no-reaction-time"}


def test_a_reaction_time_from_a_state_no_structure_has_or_to_where_it_never_goes_is_refused():
    nowhere = _whole(reaction_time=ReactionTime("stim_on", ("chose",), "x"))
    wrong_end = _whole(reaction_time=ReactionTime("wait", ("chose", Outcome.WRONG_TARGET), "x"))
    both_ends = _whole(reaction_time=ReactionTime("wait", ("chose", Outcome.NO_RESPONSE), "x"))

    (found,) = _task_findings(nowhere)
    assert found.code == "bad-reaction-time" and "'stim_on'" in found.detail
    (found,) = _task_findings(wrong_end)
    assert found.code == "bad-reaction-time" and "WRONG_TARGET" in found.detail
    assert _codes(both_ends) == set()


def test_a_task_must_say_what_it_offers_to_choose_even_when_it_is_nothing():
    """The plan's engineering review, I2: an unset choice cannot be told from a forgotten one
    (XC-288 §4.1's reason, for §4.3), so a task offering none says `NO_CHOICE`."""
    (found,) = _task_findings(_whole(choice=None))

    assert found.code == "undeclared-choice" and "NO_CHOICE" in found.detail
    assert _codes(_whole(choice=NO_CHOICE)) == set()


def test_a_choice_names_windows_chosen_by_the_act_it_names():
    """XC-288 §4.3 (amended 2026-10-11, "object", not "item"): which of its objects count as
    choices, and what choosing one is."""
    touched = _whole(choice=Choice(("target",), "touch"))
    elsewhere = _whole(choice=Choice(("target", "elsewhere"), "saccade"))

    (found,) = _task_findings(touched)
    assert found.code == "bad-choice" and "'target'" in found.detail and "touch" in found.detail
    (found,) = _task_findings(elsewhere)
    assert found.code == "bad-choice" and "'elsewhere'" in found.detail


def test_a_task_whose_content_cannot_be_hashed_is_refused():
    """XC-288 §4.4: a run records which version of its task it ran, so a task that cannot be named
    by its content is refused before any run."""
    odd = Param("odd", unit="label", choices=(object(),))
    task = _whole(structures={"main": _trial(CONTRAST, odd)},
                  meanings={"contrast": Meaning(CLEAR_CUT, STIMULUS, raising=EASIER),
                            "odd": Meaning(NOT_DIFFICULTY, STIMULUS)})

    assert "unhashable-task" in _codes(task)


#: A task file of one trial and its task object.
ONE_TASK = '''from wl_xcon.task import After, On, Outcome, ReactionTime, State, Task, Trial

trial = Trial(start="wait", states=[State("wait", go=[On(After(1.0), Outcome.CORRECT)])])
TASK = Task({"wait": trial}, default="wait",
            reaction_time=ReactionTime("wait", (Outcome.CORRECT,), "the wait"))
'''


def test_a_file_with_one_task_object_loads_it(tmp_path):
    path = tmp_path / "one_task.py"
    path.write_text(ONE_TASK)

    task = _load_task(path)

    assert (list(task.structures), task.default) == (["wait"], "wait")


def test_a_file_with_trials_and_no_task_object_is_refused_saying_why(tmp_path):
    """Review Focus 1: a task file written before engine build C1 is refused by its loader, which
    says how to wrap its trials; it is never run as a task that declares nothing about itself."""
    bare = tmp_path / "bare.py"
    bare.write_text(ONE_TASK.split("TASK = ")[0])

    with pytest.raises(SystemExit) as refused:
        _load_task(bare)

    assert "defines 0 task objects; expected exactly 1" in str(refused.value)
    assert "1 trial structure(s) and no Task" in str(refused.value)
    assert "wraps its trials in one Task(...)" in str(refused.value)


def test_a_file_with_no_trial_or_two_task_objects_is_refused(tmp_path):
    empty, two = tmp_path / "empty.py", tmp_path / "two_tasks.py"
    empty.write_text("x = 1\n")
    two.write_text(ONE_TASK + "SECOND = Task({'wait': trial}, default='wait')\n")

    with pytest.raises(SystemExit) as nothing:
        _load_task(empty)
    with pytest.raises(SystemExit) as twice:
        _load_task(two)

    assert str(nothing.value).endswith("defines 0 task objects; expected exactly 1")
    assert "defines 2 task objects; expected exactly 1" in str(twice.value)


def test_a_tasks_need_for_a_fixed_head_is_true_or_false():
    with pytest.raises(ValueError, match="needs_fixed_head is True or False"):
        _whole(needs_fixed_head="yes")
    assert _whole().needs_fixed_head is False


@pytest.mark.parametrize("deployment", [None, *Deployment])
def test_a_task_that_needs_a_fixed_head_is_a_warning_unless_the_session_is_head_fixed(deployment):
    """Engine spec §20.1; STE-25, revised: in every deployment but a head-fixed one, a cage-side
    one too, a task that needs a fixed head runs with a warning saying why that may be a bad idea,
    accepted in every session kind and never refusing (the PI, 2026-10-11: "warnings are more
    appropriate most of the time ... the experimenter needs free control most of the time").
    Without a deployment (`wlx check`, `wlx review`) nothing is said."""
    needs = _whole(needs_fixed_head=True)

    found = _task_findings(needs, deployment=deployment)

    if deployment in (None, Deployment.RIG_FIXED):
        assert found == []
    else:
        (warning,) = found
        assert warning.code == "head-not-fixed" and warning.is_warning
        assert warning.accepted_in == SESSION_KINDS
        assert not any(warning.refuses(kind) for kind in (None, *SESSION_KINDS))
        assert deployment.value in warning.detail and "engine spec §20.1" in warning.detail
        assert "no head tracking" in warning.detail and "gaze" in warning.detail
    assert _task_findings(_whole(), deployment=deployment) == []
