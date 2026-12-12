"""Offline checks for the PettingZoo bridge turn boundary."""

import json
from functools import partial
from threading import Barrier, current_thread
from unittest.mock import Mock

import pytest
from crusader import CrusaderError

from env.parallel_env import CrusaderParallelEnv


def test_cpu_turn_runs_inline_and_only_success_advances_the_cycle():
    container = Mock(owned=False)
    game = container.client.return_value
    game.state.side_effect = [{"slice": 0}, {"slice": 1}]
    caller = current_thread()
    error = CrusaderError("bridge unavailable", status=503, stage="end_turn")

    def end_turn():
        assert current_thread() is caller
        if game.end_turn.call_count == 1:
            raise error
        return {"match_over": {"winner": 1}}

    game.end_turn.side_effect = end_turn
    env = CrusaderParallelEnv(container=container, scenarios=["cpu-rat"], max_cycles=1)
    try:
        env.reset(seed=0)
        with pytest.raises(CrusaderError) as caught:
            env.step({"seat_1": 0})
        assert caught.value is error
        assert env.cycles == 0
        game.state.assert_called_once_with()

        obs, rewards, terms, truncs, _ = env.step({"seat_1": 12})
        game._call.assert_called_once_with("set_tax", level=8)
        assert game.end_turn.call_count == 2
        assert json.loads(obs["seat_1"]) == {"slice": 1}
        assert rewards == {"seat_1": 1}
        assert terms == {"seat_1": True}
        assert truncs == {"seat_1": False}
        assert env.cycles == 1 and not env.agents
    finally:
        env.close()


@pytest.fixture
def swapped_match():
    games = {1: Mock(), 2: Mock()}
    container = Mock(owned=False)
    container.client.side_effect = games.__getitem__
    for seat, game in games.items():
        game.state.return_value = {"player": seat, "slice": 0}

    env = CrusaderParallelEnv(container=container, swap_seats=True, max_cycles=1)
    try:
        _, info = env.reset(seed=0)
        assert {a: i["seat"] for a, i in info.items()} == {"seat_1": 2, "seat_2": 1}
        yield env, games
    finally:
        env.close()


def test_both_players_end_turn_together_and_receive_their_own_results(swapped_match):
    env, games = swapped_match
    # The bridge waits for both players. Bound the wait so serial dispatch fails
    # the test instead of hanging it.
    ready = Barrier(2, timeout=5)

    def end_turn(seat):
        ready.wait()
        games[seat].state.return_value = {"player": seat, "slice": 1}
        return {"events": [{"player": seat}], "match_over": {"winner": 1}}

    for seat, game in games.items():
        game.end_turn.side_effect = partial(end_turn, seat)

    obs, rewards, terms, truncs, infos = env.step({"seat_2": 0, "seat_1": 1})

    games[1]._call.assert_not_called()
    games[2]._call.assert_called_once_with("set_tax", level=-3)
    for agent, seat in (("seat_1", 2), ("seat_2", 1)):
        games[seat].end_turn.assert_called_once_with()
        assert json.loads(obs[agent]) == {"player": seat, "slice": 1}
        assert infos[agent]["events"] == [{"player": seat}]
    assert rewards == {"seat_1": -1, "seat_2": 1}
    assert terms == {"seat_1": True, "seat_2": True}
    assert truncs == {"seat_1": False, "seat_2": False}
    assert env.agents == []


@pytest.mark.parametrize("boundary", ["reset", "close", "terminal", "truncation", "failure"])
def test_pvp_workers_are_reused_only_within_an_episode(swapped_match, boundary):
    env, games = swapped_match
    env.max_cycles = 2 if boundary == "truncation" else None
    ready = Barrier(2, timeout=5)
    workers = set()

    def end_turn(seat):
        workers.add(current_thread())
        ready.wait()
        if env.cycles == 1:
            if boundary == "failure" and seat == 2:
                raise RuntimeError("turn failed")
            if boundary == "terminal":
                return {"match_over": {"winner": 1}}
        return {}

    for seat, game in games.items():
        game.end_turn.side_effect = partial(end_turn, seat)
    actions = {"seat_1": 0, "seat_2": 0}
    env.step(actions)
    if boundary == "failure":
        with pytest.raises(RuntimeError, match="turn failed"):
            env.step(actions)
        assert env.cycles == 1
    else:
        env.step(actions)
        if boundary == "reset":
            env.reset(seed=1)
        elif boundary == "close":
            env.close()
        else:
            assert not env.agents

    assert len(workers) == 2
    assert not any(worker.is_alive() for worker in workers)


def test_failed_end_turn_does_not_count_a_partial_cycle(swapped_match):
    env, games = swapped_match
    games[2].end_turn.return_value = {"match_over": {"winner": 1}}
    error = CrusaderError("bridge unavailable", status=503, stage="end_turn")
    games[1].end_turn.side_effect = error

    with pytest.raises(CrusaderError) as caught:
        env.step({"seat_1": 0, "seat_2": 0})

    assert caught.value is error
    assert env.cycles == 0
    assert env.agents == ["seat_1", "seat_2"]
    for game in games.values():
        game.end_turn.assert_called_once_with()
        game.state.assert_called_once_with()  # Only the initial reset observation.


def test_failed_cpu_start_has_no_active_agents_until_retry():
    container = Mock(owned=False)
    container.start.side_effect = [TimeoutError(), None]
    container.client.return_value.state.return_value = {}
    env = CrusaderParallelEnv(container=container, scenarios=["cpu-rat"])
    try:
        with pytest.raises(TimeoutError):
            env.reset(seed=1)
        assert env.agents == []
        with pytest.raises(ValueError):
            env.step({"seat_1": 0})
        container.client.assert_not_called()

        observations, _ = env.reset(seed=2)
        assert env.agents == list(observations) == ["seat_1"]
    finally:
        env.close()


@pytest.mark.parametrize("failure", ["factory", "start"])
def test_warm_reset_retries_failed_replacement_from_cold_start(failure):
    original = Mock(owned=False)
    original.client.return_value.state.return_value = {}
    original.reset.side_effect = [None, RuntimeError("warm reset failed")]
    replacement = Mock(owned=False)
    replacement.client.return_value.state.return_value = {"slice": 0}
    factory = Mock(return_value=replacement)
    error = TimeoutError("replacement unavailable")
    if failure == "factory":
        factory.side_effect = [error, replacement]
    else:
        replacement.start.side_effect = [error, None]

    env = CrusaderParallelEnv(container=original, container_factory=factory, scenarios=["cpu-rat"])
    try:
        env.reset(seed=1)
        with pytest.raises(TimeoutError) as caught:
            env.reset(seed=2)
        assert caught.value is error
        replacement.client.assert_not_called()
        replacement.reset_mock()

        observations, _ = env.reset(seed=3)
        original.close.assert_called_once_with()
        replacement.start.assert_called_once_with()
        replacement.reset.assert_called_once_with(scenario="cpu-rat", seed=3)
        assert json.loads(observations["seat_1"]) == {"slice": 0}
    finally:
        env.close()


@pytest.mark.parametrize("failure", ["client", "observation"])
@pytest.mark.parametrize("close_fails", [False, True])
def test_failed_reset_closes_acquired_clients_before_retry(failure, close_fails):
    container = Mock(owned=False)
    env = CrusaderParallelEnv(container=container)
    first, second = Mock(), Mock()
    first.state.return_value = {"player": 1}
    error = RuntimeError("second seat unavailable")
    if failure == "observation" and close_fails:
        error = KeyboardInterrupt()
    if failure == "client":
        container.client.side_effect = [first, error]
        acquired = [first]
    else:
        second.state.side_effect = error
        container.client.side_effect = [first, second]
        acquired = [first, second]

    if close_fails:
        acquired[-1].close.side_effect = OSError("close failed")

    fresh = [Mock(), Mock()]
    for seat, game in enumerate(fresh, start=1):
        game.state.return_value = {"player": seat}
    try:
        with pytest.raises(type(error)) as caught:
            env.reset(seed=1)
        assert caught.value is error
        assert env.agents == []
        for game in acquired:
            game.close.assert_called_once_with()
        container.close.assert_not_called()

        container.client.side_effect = fresh
        observations, _ = env.reset(seed=2)
        assert env.agents == list(observations)
        assert {a: json.loads(obs)["player"] for a, obs in observations.items()} == {"seat_1": 1, "seat_2": 2}
        for game in fresh:
            game.close.assert_not_called()
    finally:
        env.close()

    for game in acquired + fresh:
        game.close.assert_called_once_with()


@pytest.mark.parametrize("boundary", ["reset", "close"])
def test_client_close_error_does_not_strand_other_resources(boundary):
    container = Mock(owned=False)
    env = CrusaderParallelEnv(container=container)
    first, second, fresh1, fresh2 = Mock(), Mock(), Mock(), Mock()
    games = [first, second, fresh1, fresh2]
    container.client.side_effect = games
    for game in games:
        game.state.return_value = {}
    env.reset(seed=1)
    error = OSError("first close failed")
    first.close.side_effect = error
    if boundary == "close":
        second.close.side_effect = OSError("second close failed")

    with pytest.raises(OSError) as caught:
        if boundary == "close":
            env.close()
        else:
            env.reset(seed=2)
    assert caught.value is error
    second.close.assert_called_once_with()
    assert not env.agents
    if boundary == "close":
        container.close.assert_called_once_with()
    else:
        container.close.assert_not_called()
        container.reset.assert_called_once_with(scenario="pvp-ltn-fast", seed=1)

    # A warm reset reuses the container; an explicit close requires a new start.
    env.reset(seed=3)
    assert container.start.call_count == (2 if boundary == "close" else 1)
    env.close()
    for game in games:
        game.close.assert_called_once_with()
