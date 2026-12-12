"""Offline checks for observation reuse and episode isolation during reward shaping."""
import json
from unittest.mock import Mock, patch

import pytest

from env.parallel_env import CrusaderParallelEnv


@pytest.fixture
def container():
    def client(seat):
        game = Mock()
        game.state.return_value = {"gold": 1000 if seat == 1 else 500}
        game.end_turn.return_value = {}
        return game

    container = Mock(owned=False)
    container.client.side_effect = client
    return container


@pytest.mark.parametrize(("scenario", "shaping", "expected"), [
    ("pvp-ltn-fast", True, {"seat_1": 0.025, "seat_2": -0.025}),
    ("pvp-ltn-fast", False, {"seat_1": 0.0, "seat_2": 0.0}),
    ("cpu-snake", True, {"seat_1": 0.05}),
])
def test_step_decodes_each_observation_only_once_when_shaping(
    scenario, shaping, expected, container
):
    env = CrusaderParallelEnv(scenarios=[scenario], container=container, shaping=shaping, max_cycles=2)
    env.reset(seed=1)
    orders = {agent: [] for agent in env.agents}
    with patch("env.parallel_env.json", wraps=json) as codec:
        observations, rewards, _, _, infos = env.step_orders(orders)
        assert rewards == pytest.approx(expected)
        assert {a: i["shaped_reward"] for a, i in infos.items()} == rewards
        assert codec.loads.call_count == (len(expected) if shaping else 0)
        if shaping:
            for observation in observations.values():
                codec.loads.assert_any_call(observation)

    # Truncation must cancel the previous potential for each seat.
    _, rewards, _, truncated, _ = env.step_orders(orders)
    assert all(truncated.values())
    assert rewards == pytest.approx({a: -v for a, v in expected.items()})
    env.close()


@pytest.mark.parametrize(
    ("first_seed", "next_seed", "seats", "expected"),
    [
        (0, 1, {"seat_1": 1}, {"seat_1": 0.05}),
        (1, 0, {"seat_1": 2, "seat_2": 1}, {"seat_1": -0.025, "seat_2": 0.025}),
    ],
    ids=["swapped-pvp-to-cpu", "cpu-to-swapped-pvp"],
)
def test_mid_episode_reset_clears_shaping_and_cycle_count(
    container, first_seed, next_seed, seats, expected
):
    env = CrusaderParallelEnv(
        scenarios=["cpu-snake", "pvp-ltn-fast"],
        container=container,
        swap_seats=True,
        shaping=True,
        max_cycles=2,
    )
    try:
        # Interrupt the first episode with nonzero potential, before truncation.
        env.reset(seed=first_seed)
        assert set(env.agents) != seats.keys()
        _, rewards, _, truncated, _ = env.step({a: 0 for a in env.agents})
        assert all(rewards.values()) and not any(truncated.values())

        observations, infos = env.reset(seed=next_seed)
        assert observations.keys() == seats.keys() == set(env.agents)
        assert {a: info["seat"] for a, info in infos.items()} == seats

        actions = {a: 0 for a in seats}
        _, rewards, _, truncated, _ = env.step(actions)
        assert truncated == dict.fromkeys(seats, False)
        assert rewards == pytest.approx(expected)

        _, rewards, _, truncated, _ = env.step(actions)
        assert truncated == dict.fromkeys(seats, True)
        assert rewards == pytest.approx({a: -v for a, v in expected.items()})
        assert not env.agents
    finally:
        env.close()
