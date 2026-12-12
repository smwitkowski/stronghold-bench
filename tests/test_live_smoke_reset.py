"""Check the in-place reset smoke contract without Docker or a game image."""

import subprocess
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, call

import pytest

from eval import live_smoke


@pytest.fixture
def smoke(monkeypatch):
    container = MagicMock(owned=True)
    container.name = "offline"
    container.__enter__.return_value = container
    factory = Mock(return_value=container)
    monkeypatch.setattr(live_smoke, "BridgeContainer", factory)

    # Equivalent states in different key orders must hash identically.
    before = {p: {"tick": 0, "player": p, "gold": 100} for p in (1, 2)}
    after = {p: dict(reversed(state.items())) for p, state in before.items()}
    clients = []

    def client(player):
        game = Mock()
        game.state.return_value = (after if container.reset.called else before)[player]
        game.end_turn.return_value = {"results": [], "match_over": None}
        clients.append(game)
        return game

    container.client.side_effect = client
    check = SimpleNamespace(container=container, clients=clients, before=before, after=after,
                            elapsed=19.99, identity="original")

    def inspect(cmd, **kwargs):
        if cmd != ["docker", "inspect", "--format", "{{.Id}}", "offline"]:
            pytest.fail(f"unexpected command: {cmd}")
        return SimpleNamespace(stdout=check.identity if container.reset.called else "original")

    monkeypatch.setattr(subprocess, "run", inspect)
    monkeypatch.setattr(live_smoke, "time", SimpleNamespace(
        monotonic=lambda: check.elapsed if container.reset.called else 0,
    ))
    yield check
    factory.assert_called_once_with("pvp-ltn-fast", 1)
    container.__exit__.assert_called_once()
    for game in clients:
        game.close.assert_called_once_with()


def test_reset_replays_initial_states_on_same_container(smoke, capsys):
    live_smoke.reset()

    smoke.container.reset.assert_called_once_with(scenario="pvp-ltn-fast", seed=1)
    assert smoke.container.client.call_args_list == [call(1), call(2)] * 3
    assert [game.state.call_count for game in smoke.clients] == [1, 1, 0, 0, 1, 1]
    assert [game.end_turn.call_count for game in smoke.clients] == [0, 0, 3, 3, 0, 0]
    assert capsys.readouterr().out == "LIVE-RESET PASS\n"


@pytest.mark.parametrize("failure", ["deadline", "replaced", "unowned", "state_drift", "nonzero_tick"])
def test_reset_rejects_invalid_restarts(smoke, capsys, failure):
    if failure == "deadline":
        smoke.elapsed = 20
    elif failure == "replaced":
        smoke.identity = "replacement"
    elif failure == "unowned":
        smoke.container.reset.side_effect = lambda **kwargs: setattr(smoke.container, "owned", False)
    elif failure == "state_drift":
        smoke.after[2]["gold"] -= 1
    else:
        # Matching snapshots alone would accept two equally stale states.
        smoke.before[2]["tick"] = smoke.after[2]["tick"] = 1

    with pytest.raises(AssertionError):
        live_smoke.reset()

    assert smoke.container.reset.call_count == (0 if failure == "nonzero_tick" else 1)
    assert capsys.readouterr().out == ""
