"""Group-relative reward normalization for a single scenario/seed group."""

import math


def group_advantages(rewards):
    """Return population-standardized advantages and whether the group has no signal.

    A zero-variance group has all-zero advantages and is flagged for monitoring.
    """
    rewards = list(rewards)
    if not rewards:
        raise ValueError("a group must contain at least one reward")
    if not all(math.isfinite(reward) for reward in rewards):
        raise ValueError("rewards must be finite")
    mean = math.fsum(rewards) / len(rewards)
    std = math.sqrt(math.fsum((reward - mean) ** 2 for reward in rewards) / len(rewards))
    if std == 0:
        return [0.0] * len(rewards), True
    return [(reward - mean) / std for reward in rewards], False
