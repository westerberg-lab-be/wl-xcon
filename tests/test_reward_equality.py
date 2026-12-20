"""`task.Reward` compares by the size it names (XC-342; the reward-structure plan, Task 1).

Until this fix a `Reward` inherited `Action`'s field-less dataclass `__eq__` and `__hash__`, so
every two rewards compared equal whatever bounded entry each named: a test holding two tasks'
states equal could not see one paying a different size. The reward rules (Task 3 on) name sizes
by `Reward`, so they must tell them apart.
"""

from __future__ import annotations

from dataclasses import replace

import pytest

from test_reference_tasks import _load
from wl_xcon.declarations import content_hash
from wl_xcon.task import After, Bounded, On, Outcome, Reward, State, Task, Trial


def _task(*sizes: str) -> Task:
    """A one-state task whose transitions pay `sizes`, the first after 1 s, the next after 2 s."""
    go = [On(After(float(n)), Outcome.CORRECT, do=[Reward(size)])
          for n, size in enumerate(sizes, 1)]
    trial = Trial(start="wait", states=[State("wait", go=go)])
    return Task({"wait": trial}, default="wait")


def test_two_rewards_naming_different_sizes_differ():
    correct, big = Reward("reward_correct"), Reward("reward_big")

    assert correct != big
    assert not correct == big
    assert hash(correct) != hash(big)
    assert len({correct, big}) == 2
    assert "reward_big" in repr(big) and "reward_correct" not in repr(big)


def test_two_rewards_naming_one_size_are_equal():
    assert Reward("reward_correct") == Reward("reward_correct")
    assert Reward("reward_correct") == Reward(Bounded("reward_correct"))
    assert hash(Reward("reward_correct")) == hash(Reward(Bounded("reward_correct")))
    assert len({Reward("reward_correct"), Reward("reward_correct")}) == 1
    assert repr(Reward("reward_correct")) == repr(Reward(Bounded("reward_correct"))) == (
        "Reward('reward_correct')")


def test_tasks_differing_only_in_a_rewards_name_have_different_content_hashes():
    """A guard that passed before the fix (the pre-flight scan's F23): `declarations.canonical`
    already reads a `Reward` by its ref (engine C1, call 19). The swapped pair names the same two
    sizes, so only the transitions' rewards, not the task's list of named entries, tell it apart."""
    assert content_hash(_task("reward_correct")) != content_hash(_task("reward_big"))
    assert content_hash(_task("reward_correct")) == content_hash(_task("reward_correct"))
    assert content_hash(_task("reward_correct", "reward_big")) != content_hash(
        _task("reward_big", "reward_correct"))


@pytest.mark.parametrize("amount", [0.15, 1, None, ("reward_correct",)])
def test_reward_still_refuses_a_number(amount):
    """A guard that passed before the fix (F23): a task names a size, never an amount."""
    with pytest.raises(TypeError, match="never how much it is"):
        Reward(amount)  # type: ignore[arg-type]


def test_the_training_variant_still_compares_its_reward():
    """The comparison `test_the_training_variant_is_the_search_task_with_ordinary_colors` makes
    (`test_reference_tasks`) sees a reward that names another size: with the training variant's
    one `Reward` renamed, its states no longer equal the search task's."""
    search, training = _load("visual_search", "search"), _load("visual_search_training", "search")
    assert training.states == search.states

    renamed = []
    for state in training.states:
        go = [replace(edge, do=[Reward("reward_big") if isinstance(action, Reward) else action
                                for action in edge.do]) for edge in state.go]
        renamed.append(replace(state, go=go))
    paying = [action for state in renamed for edge in state.go for action in edge.do
              if isinstance(action, Reward)]

    assert paying == [Reward("reward_big")]
    assert renamed != search.states
