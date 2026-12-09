import pytest

from rl.grpo import group_advantages


def test_group_advantages_normalize_population():
    advantages, zero_variance = group_advantages([-1, 0, 1])
    assert advantages == pytest.approx([-1.224744871, 0, 1.224744871])
    assert not zero_variance


def test_zero_variance_group():
    assert group_advantages([1, 1, 1]) == ([0.0, 0.0, 0.0], True)
    assert group_advantages([0]) == ([0.0], True)


def test_invalid_rewards():
    for rewards in ([], [float("nan")], [float("inf")]):
        with pytest.raises(ValueError):
            group_advantages(rewards)
