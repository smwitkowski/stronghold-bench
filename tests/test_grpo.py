import pytest

from rl.grpo import group_advantages


def test_group_advantages_normalize_population():
    advantages, zero_variance = group_advantages([-1, 0, 1])
    assert advantages == pytest.approx([-1.224744871, 0, 1.224744871])
    assert not zero_variance


def test_one_shot_rewards_keep_episode_order_and_ties():
    # Mean 3, population variance 6. Each advantage belongs to its input episode.
    advantages, zero_variance = group_advantages(iter([7, 1, 3, 1]))
    assert advantages == pytest.approx([delta / (6 ** 0.5) for delta in (4, -2, 0, -2)])
    assert not zero_variance


def test_small_nonzero_spread_still_has_signal():
    advantages, zero_variance = group_advantages([-1e-12, 1e-12])
    assert advantages == pytest.approx([-1.0, 1.0])
    assert not zero_variance


def test_zero_variance_group():
    assert group_advantages([1, 1, 1]) == ([0.0, 0.0, 0.0], True)
    assert group_advantages([0]) == ([0.0], True)


def test_invalid_rewards():
    for rewards in ([], [float("nan")], [float("inf")]):
        with pytest.raises(ValueError):
            group_advantages(rewards)
