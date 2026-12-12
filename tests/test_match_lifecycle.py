"""Offline teardown checks for interrupted two-agent Verifiers matches."""

import asyncio
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from env.verifiers_env import CrusaderMatchEnv, CrusaderMatchEnvConfig, CrusaderTaskset


class Agent:
    def __init__(self, seat, events):
        self.seat = seat
        self.events = events
        self.enter = AsyncMock()
        self.trace = Mock(info={})
        self.turn = AsyncMock(return_value=SimpleNamespace(terminated=False, last_reply="[]"))

    @asynccontextmanager
    async def interaction(self, task):
        await self.enter()
        self.events.append(f"enter {self.seat}")
        try:
            yield self
        finally:
            self.events.append(f"exit {self.seat}")


@pytest.fixture
def match():
    events = []
    config = CrusaderMatchEnvConfig(max_slices=2)
    env = CrusaderMatchEnv(config)
    task = next(iter(CrusaderTaskset(config.taskset)))
    agents = SimpleNamespace(seat_1=Agent(1, events), seat_2=Agent(2, events))
    backend = Mock(agents=["seat_1", "seat_2"])
    observations = {seat: {} for seat in backend.agents}
    backend.reset.return_value = observations, {}
    backend.step_orders.return_value = observations, {"seat_1": 1, "seat_2": -1}, {}, {}, {}
    backend.close.side_effect = lambda: events.append("close")
    env.backend_factory = Mock(return_value=backend)
    return env, task, agents, backend, events


@pytest.mark.parametrize(("failure", "steps"), [("enter", 0), ("turn", 1), ("step", 2)])
def test_failed_match_unwinds_only_entered_agents_without_settlement(match, failure, steps):
    env, task, agents, backend, events = match
    error = RuntimeError(failure)
    if failure == "enter":
        agents.seat_2.enter.side_effect = error
    elif failure == "turn":
        agents.seat_2.turn.side_effect = [agents.seat_2.turn.return_value, error]
    else:
        backend.step_orders.side_effect = [backend.step_orders.return_value, error]

    async def run():
        with pytest.raises(RuntimeError) as caught:
            await env.run(task, agents)
        assert caught.value is error
        # Check before asyncio.run can finalize a leaked interaction at loop shutdown.
        if failure == "enter":
            assert events == ["enter 1", "exit 1", "close"]
        else:
            assert events == ["enter 1", "enter 2", "exit 2", "exit 1", "close"]

    asyncio.run(run())
    assert backend.step_orders.call_count == steps
    for agent in (agents.seat_1, agents.seat_2):
        agent.trace.record_reward.assert_not_called()
        assert agent.trace.info == {}


@pytest.mark.parametrize("error_type", [RuntimeError, asyncio.CancelledError])
def test_failed_turn_drains_pending_peer_before_teardown(match, error_type):
    env, task, agents, backend, events = match
    peer_started = asyncio.Event()
    error = error_type("turn failed")

    async def fail_turn(message):
        await peer_started.wait()
        raise error

    async def pending_turn(message):
        peer_started.set()
        try:
            await asyncio.Future()
        except asyncio.CancelledError:
            await asyncio.sleep(0)  # Cancellation alone is not enough; wait for cleanup.
            events.append("peer stopped")
            raise OSError("peer cleanup failed") from None

    async def run():
        agents.seat_1.turn.side_effect = fail_turn
        agents.seat_2.turn.side_effect = pending_turn
        with pytest.raises(error_type) as caught:
            await asyncio.wait_for(env.run(task, agents), timeout=5)
        assert caught.value is error
        assert events == ["enter 1", "enter 2", "peer stopped", "exit 2", "exit 1", "close"]

    asyncio.run(run())
    backend.step_orders.assert_not_called()
    for agent in (agents.seat_1, agents.seat_2):
        agent.trace.record_reward.assert_not_called()
        assert agent.trace.info == {}


def test_backend_close_error_does_not_mask_reset_failure(match, caplog):
    env, task, agents, backend, _ = match
    error = RuntimeError("reset failed")
    backend.reset.side_effect = error
    backend.close.side_effect = OSError("cleanup failed")

    with pytest.raises(RuntimeError) as caught:
        asyncio.run(env.run(task, agents))

    assert caught.value is error
    backend.close.assert_called_once_with()
    assert "cleanup failed" in caplog.text


def test_backend_close_error_propagates_after_completed_match(match):
    env, task, agents, backend, _ = match
    error = OSError("cleanup failed")
    backend.close.side_effect = error

    with pytest.raises(OSError) as caught:
        asyncio.run(env.run(task, agents))

    assert caught.value is error
    backend.close.assert_called_once_with()
    for agent in (agents.seat_1, agents.seat_2):
        assert agent.trace.record_reward.call_count == 2


@pytest.mark.parametrize("close_fails", [False, True])
def test_cancelling_match_stops_both_turns_before_teardown(match, close_fails):
    env, task, agents, backend, events = match
    both_started = asyncio.Event()

    if close_fails:
        def fail_close():
            events.append("close")
            raise OSError("cleanup failed")

        backend.close.side_effect = fail_close

    async def pending_turn(message):
        if agents.seat_1.turn.await_count and agents.seat_2.turn.await_count:
            both_started.set()
        try:
            await asyncio.Future()
        finally:
            events.append("turn stopped")

    async def run():
        agents.seat_1.turn.side_effect = agents.seat_2.turn.side_effect = pending_turn
        play = asyncio.create_task(env.run(task, agents))
        await asyncio.wait_for(both_started.wait(), timeout=5)
        play.cancel()
        with pytest.raises(asyncio.CancelledError):
            await play
        assert events == [
            "enter 1", "enter 2", "turn stopped", "turn stopped", "exit 2", "exit 1", "close"
        ]

    asyncio.run(run())
    backend.step_orders.assert_not_called()
    for agent in (agents.seat_1, agents.seat_2):
        agent.trace.record_reward.assert_not_called()
        assert agent.trace.info == {}
