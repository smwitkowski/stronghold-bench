"""Offline CPU and PvP turn boundaries in the built-in league runner."""

from contextlib import closing, nullcontext
from pathlib import Path
from threading import Barrier, current_thread
from unittest.mock import MagicMock, Mock, call

import pytest

from bridge.referee import Log
from env import container, opponents
from eval import league


@pytest.mark.parametrize("active", [(1,), (1, 2)], ids=["cpu", "pvp"])
@pytest.mark.parametrize("failure", [None, "step", "end_turn"])
def test_feedback_only_after_complete_turn(tmp_path, monkeypatch, active, failure):
    row = {"match_id": "m", "seed": 7, "scenario": "cpu-rat" if len(active) == 1 else "pvp-ltn-fast",
           "p1": "a", "p2": "cpu" if len(active) == 1 else "b"}
    outcome = {"winner": 2, "reason": "elimination"}
    clients = {p: Mock(spec=["end_turn", "close"]) for p in active}
    bots = {p: Mock(spec=["step", "resolved"]) for p in active}
    workers = set()
    planning = Barrier(len(active), timeout=5)
    submitting = Barrier(len(active), timeout=5)

    def response(player, turn):
        return {"match_over": outcome if turn == 2 else None, "results": [{"id": f"{player}:{turn}"}]}

    def make_bot(name, *, player):
        assert name == row[f"p{player}"]
        bot, client = bots[player], clients[player]

        def step(game):
            assert game is client
            turn = bot.step.call_count
            assert turn <= 2
            assert all(b.resolved.call_count == turn - 1 for b in bots.values())
            workers.add(current_thread())
            planning.wait()
            if failure == "step" and player == active[-1] and turn == 2:
                raise RuntimeError("failed step")

        def end_turn():
            turn = client.end_turn.call_count
            assert all(b.step.call_count == turn for b in bots.values())
            workers.add(current_thread())
            submitting.wait()
            if failure == "end_turn" and player == active[-1] and turn == 2:
                raise RuntimeError("failed end_turn")
            return response(player, turn)

        bot.step.side_effect = step
        client.end_turn.side_effect = end_turn
        return bot

    def export(directory):
        if len(active) == 1:
            assert workers == {current_thread()}
        else:
            # The same pair handles both phases across turns and joins before log export.
            assert len(workers) == 2
            assert not any(worker.is_alive() for worker in workers)
        with closing(Log(Path(directory) / "episode.jsonl", bridge.log_key)) as log:
            log.write("start", scenario={}, scenario_name=row["scenario"],
                      scenario_sha256="offline", seed=row["seed"], tick=0)
            log.write("slice", slice=0, tick=1, fingerprint="one", match_over=None)
            if failure is None:
                log.write("slice", slice=1, tick=2, fingerprint="two", match_over=outcome)
                log.write("match_end", tick=2, outcome=outcome)

    bridge = MagicMock(log_key=b"offline")
    bridge.__enter__.return_value = bridge
    bridge.client.side_effect = clients.__getitem__
    bridge.logs.side_effect = export
    monkeypatch.setattr(container, "BridgeContainer", Mock(return_value=bridge))
    monkeypatch.setattr(opponents, "make_opponent", make_bot)

    expected = pytest.raises(RuntimeError, match=f"failed {failure}") if failure else nullcontext()
    with expected:
        result, _ = league.run_match(row, tmp_path / "m.jsonl")
        assert result["status"] == "finished" and result["outcome"] == outcome

    # No bot should receive partial feedback, even when seat one returned successfully.
    completed = 1 if failure else 2
    for p, bot in bots.items():
        assert bot.step.call_count == 2
        assert clients[p].end_turn.call_count == (1 if failure == "step" else 2)
        assert bot.resolved.call_args_list == [call(response(p, turn)) for turn in range(1, completed + 1)]
        clients[p].close.assert_called_once_with()
    bridge.__exit__.assert_called_once()
