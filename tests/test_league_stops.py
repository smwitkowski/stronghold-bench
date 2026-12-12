"""Offline settlement of limited matches through the built-in league runner."""

import json
from contextlib import closing
from functools import partial
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import MagicMock, Mock

import pytest

from bridge.referee import Log
from env import container, opponents
from eval import league
from eval.verify import verify


def completion(arguments):
    call = NS(id="end", function=NS(name="end_turn", arguments=arguments))
    message = NS(content="", tool_calls=[call])
    return NS(choices=[NS(message=message, finish_reason="tool_calls")],
              usage=NS(prompt_tokens=50, completion_tokens=10))


def setup_match(monkeypatch, player, *, outcome=None):
    row = {"match_id": "m", "seed": 7, "scenario": "cpu-rat" if player == 1 else "pvp-ltn-fast",
           "p1": "llm:offline" if player == 1 else "nop", "p2": "cpu" if player == 1 else "llm:offline"}
    games = {p: Mock(spec=["state", "end_turn", "close"]) for p in range(1, player + 1)}
    for game in games.values():
        game.state.return_value = {"tick": 0}
        game.end_turn.side_effect = [{"match_over": outcome, "results": []}]

    def export(directory):
        with closing(Log(Path(directory) / "episode.jsonl", bridge.log_key)) as log:
            log.write("start", scenario={}, scenario_name=row["scenario"],
                      scenario_sha256="offline", seed=row["seed"], tick=0)
            for i in range(games[1].end_turn.call_count):
                log.write("slice", slice=i, tick=i + 1, fingerprint="offline", match_over=outcome)
                if outcome is not None:
                    log.write("match_end", tick=i + 1, outcome=outcome)

    bridge = MagicMock(log_key=b"offline")
    bridge.__enter__.return_value = bridge
    bridge.client.side_effect = games.__getitem__
    bridge.logs.side_effect = export
    monkeypatch.setattr(container, "BridgeContainer", Mock(return_value=bridge))

    # The second call is malformed. Only a two-request budget lets it reach the model.
    create = Mock(side_effect=[completion("{}"), completion("{")])
    client = NS(chat=NS(completions=NS(create=create)))
    monkeypatch.setattr(opponents, "LLMOpponent", partial(
        opponents.LLMOpponent, client=client, max_requests=1, max_consecutive_malformed=1,
    ))
    return row, games, bridge, create


@pytest.mark.parametrize("player", [1, 2], ids=["cpu", "pvp"])
@pytest.mark.parametrize("status, requests", [("budget_stopped", 1), ("forfeit", 2)])
def test_league_stops_before_second_slice(tmp_path, monkeypatch, player, status, requests):
    row, games, bridge, create = setup_match(monkeypatch, player)
    results = league.run_league(
        [row], tmp_path, league.run_match, prices={"offline": (0, 1)},
        max_output_tokens=20, budget=requests * 0.00002,
    )
    result = json.loads(results.read_text())
    assert result["status"] == status
    assert result["requests"] == result["seats"][str(player)]["requests"] == create.call_count == requests
    assert result["cost"] == result["actual_cost"] == requests * 0.00001
    for game in games.values():
        game.end_turn.assert_called_once_with()
        game.close.assert_called_once_with()
    bridge.__exit__.assert_called_once()

    path = tmp_path / "m.jsonl"
    audit = verify(path, bridge.log_key)
    assert audit["valid"] and len(audit["slices"]) == 1 and audit["outcome"] is None
    error_log = tmp_path / "m.error.jsonl"
    if status == "budget_stopped":
        assert result["unfinished_reason"] == "budget"
        assert result["winner"] is result["outcome"] is None
        assert not error_log.exists()
    else:
        assert result["forfeit_player"] == player
        assert result["winner"] == 3 - player
        assert result["outcome"] == {"winner": 3 - player, "player": player, "reason": "forfeit"}
        assert result["outcome_signed"] is False
        assert error_log.read_bytes() == path.read_bytes()


@pytest.mark.parametrize("player", [1, 2], ids=["cpu", "pvp"])
@pytest.mark.parametrize("limit, turns, outcome", [
    pytest.param(0, 0, None, id="expired-before-first-request"),
    pytest.param(1, 1, None, id="exact-deadline"),
    pytest.param(0.5, 1, {"winner": 1, "reason": "elimination"}, id="terminal-turn-overruns"),
])
def test_wall_clock_between_turns(tmp_path, monkeypatch, player, limit, turns, outcome):
    row, games, bridge, create = setup_match(monkeypatch, player, outcome=outcome)
    # Advance only the runner's clock by one second per joint turn.
    clock = NS(monotonic=lambda: 100.0 + games[1].end_turn.call_count)
    monkeypatch.setattr(league, "time", clock)
    results = league.run_league(
        [row], tmp_path, league.run_match, prices={"offline": (0, 1)},
        max_output_tokens=20, max_seconds=limit,
    )
    result = json.loads(results.read_text())
    assert result["requests"] == result["seats"][str(player)]["requests"] == create.call_count == turns
    assert result["cost"] == result["actual_cost"] == turns * 0.00001
    for game in games.values():
        assert game.end_turn.call_count == turns
        game.close.assert_called_once_with()
    bridge.__exit__.assert_called_once()

    audit = verify(tmp_path / "m.jsonl", bridge.log_key)
    assert audit["valid"] and len(audit["slices"]) == turns
    assert audit["outcome"] == result["outcome"] == outcome
    assert not (tmp_path / "m.error.jsonl").exists()
    if outcome is None:
        assert result["status"] == "unfinished"
        assert result["unfinished_reason"] == "wall_clock"
        assert result["winner"] is None
    else:
        assert result["status"] == "finished"
        assert result["winner"] == outcome["winner"]
