"""Group-relative reward normalization for a single scenario/seed group."""

import math
from collections.abc import Iterable


def group_advantages(rewards: Iterable[float]) -> tuple[list[float], bool]:
    """Return population-standardized advantages and whether the group has no signal.

    Advantages follow input order, including for one-shot iterators. A group
    with zero standard deviation returns all zeros and a True flag.
    Empty groups and non-finite rewards raise ValueError.
    """
    rewards = list(rewards)
    if not rewards:
        raise ValueError("a group must contain at least one reward")
    if not all(math.isfinite(reward) for reward in rewards):
        raise ValueError("rewards must be finite")

    count = len(rewards)
    mean = math.fsum(rewards) / count
    population_variance = math.fsum((reward - mean) ** 2 for reward in rewards) / count
    std = math.sqrt(population_variance)
    if std == 0:
        return [0.0] * count, True
    return [(reward - mean) / std for reward in rewards], False
