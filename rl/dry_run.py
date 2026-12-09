"""Run one offline step: PYTHONPATH=.:bridge:sdk python -m rl.dry_run.

This uses an in-memory game and fake policy; no game, server, network or GPU is needed.
"""
import asyncio
import json

from rl.grpo import group_advantages


class FakeBackend:
    """One-turn stand-in for the game backend."""

    agents = ["seat_1"]

    def __init__(self, reward):
        self.reward = reward

    def reset(self, seed):
        return {"seat_1": {"seed": seed}}, {"seat_1": {}}

    def step_orders(self, orders):
        return ({"seat_1": {}}, {"seat_1": self.reward}, {"seat_1": True},
                {"seat_1": False}, {"seat_1": {"shaped_reward": 0.0}})

    def close(self):
        pass


async def fake_policy(messages):
    return "[]"


def main():
    from rl.rollout import rollout, run_batch

    rewards = iter([-1.0, 1.0, -1.0, 1.0])

    def backend_factory(task, opponent):
        return FakeBackend(next(rewards))

    def transport(url, request):
        return asyncio.run(run_batch(request, policy_factory=lambda **kwargs: fake_policy,
                                     backend_factory=backend_factory))

    result = rollout("http://offline.invalid", {
        "scenario": "cpu-rat", "seeds": [0, 0, 0, 0], "max_slices": 1,
        "policy": {"base_url": "http://offline.invalid/v1", "model": "fake"},
    }, transport=transport)
    returns = [sum(episode["rewards"].values()) for episode in result["episodes"]]
    advantages, zero_variance = group_advantages(returns)
    summary = {"episodes": len(returns), "rewards": returns,
               "advantages": advantages, "zero_variance": zero_variance}
    print(json.dumps(summary))
    return summary


if __name__ == "__main__":
    main()
