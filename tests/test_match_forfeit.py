"""Offline match settlement across the Verifiers and PettingZoo environments."""

import asyncio
import json
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from env.parallel_env import CrusaderParallelEnv
from env.verifiers_env import CrusaderMatchEnv, CrusaderMatchEnvConfig, CrusaderTaskset


class MatchAgent:
    def __init__(self, quits):
        self.quits = quits
        self.feedback = []
        self.trace = Mock(info={})

    @asynccontextmanager
    async def interaction(self, task):
        yield self

    async def turn(self, message):
        self.feedback.append(json.loads(message)["feedback"])
        return SimpleNamespace(
            terminated=self.quits and len(self.feedback) == 3,
            last_reply="[]",
            messages=[],
        )


@pytest.mark.parametrize(
    ("quitters", "scores"),
    [
        (["seat_1"], (-1, 1)),
        (["seat_2"], (1, -1)),
        (["seat_1", "seat_2"], (0, 0)),
    ],
)
def test_match_forfeit_settles_both_traces_without_another_step(quitters, scores):
    # The lead changes hands: closing only the last delta would leak shaping.
    games = {1: Mock(), 2: Mock()}
    for seat, gold in [(1, [500, 1000, 250]), (2, [500, 500, 500])]:
        games[seat].state.side_effect = [{"gold": value} for value in gold]
        games[seat].end_turn.side_effect = [{"slice": 1}, {"slice": 2}]
    container = Mock(owned=False)
    container.client.side_effect = games.__getitem__
    config = CrusaderMatchEnvConfig(shaping=True, max_slices=4)
    env = CrusaderMatchEnv(config)
    env.backend_factory = lambda task, opponent: CrusaderParallelEnv(
        scenarios=[task.data.scenario],
        shaping=config.shaping,
        max_cycles=config.max_slices,
        container=container,
    )
    task = next(iter(CrusaderTaskset(config.taskset)))
    agents = {seat: MatchAgent(seat in quitters) for seat in ("seat_1", "seat_2")}
    asyncio.run(env.run(task, SimpleNamespace(**agents)))

    for seat, score in enumerate(scores, start=1):
        agent = agents[f"seat_{seat}"]
        _, first, second = agent.feedback
        assert first["shaped_reward"] * second["shaped_reward"] < 0
        assert first["shaped_reward"] + second["shaped_reward"] != 0
        assert agent.trace.record_reward.call_count == 2
        agent.trace.record_reward.assert_any_call("game_reward", score, 1.0)
        agent.trace.record_reward.assert_any_call(
            "shaped_reward", pytest.approx(0), 1.0
        )
        info = agent.trace.info["game_info"]
        assert info["slice"] == 2
        assert info["termination"] == "forfeit"
        assert info["forfeited_seats"] == quitters
        assert games[seat].end_turn.call_count == 2
        games[seat].close.assert_called_once_with()
    container.close.assert_called_once_with()
