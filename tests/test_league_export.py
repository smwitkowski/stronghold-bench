"""Offline terminal-log selection through the built-in PvP league runner."""

import json
from contextlib import closing
from pathlib import Path
from unittest.mock import MagicMock, Mock

import pytest

from bridge.referee import Log
from env import container
from eval import league
from eval.verify import verify

OUTCOME = {"winner": 2, "reason": "elimination"}


def run_export(tmp_path, monkeypatch, *, copies=1, lost_response=False, broken_closes=()):
    row = {"match_id": "m", "seed": 7, "scenario": "pvp-ltn-fast", "p1": "nop", "p2": "nop"}
    clients = {p: Mock(spec=["end_turn", "close"]) for p in (1, 2)}
    for client in clients.values():
        client.end_turn.side_effect = [{"match_over": OUTCOME, "results": []}]
    for seat in broken_closes:
        clients[seat].close.side_effect = OSError(f"seat {seat} close failed")
    if lost_response:
        clients[2].end_turn.side_effect = ConnectionError("lost terminal response")

    bridge = MagicMock(log_key=b"offline")
    bridge.__enter__.return_value = bridge
    bridge.client.side_effect = clients.__getitem__
    monkeypatch.setattr(container, "BridgeContainer", Mock(return_value=bridge))

    def export(directory):
        # The obvious filename belongs to another run. Only nested logs use this key.
        def episode(path, key):
            with closing(Log(path, key)) as log:
                log.write("start", scenario={}, scenario_name=row["scenario"],
                          scenario_sha256="offline", seed=row["seed"], tick=0)
                log.write("slice", slice=0, tick=1, fingerprint="offline", match_over=OUTCOME)
                log.write("match_end", tick=1, outcome=OUTCOME)

        episode(Path(directory) / "episode.jsonl", b"other-run")
        nested = Path(directory) / "logs"
        nested.mkdir()
        for i in range(copies):
            episode(nested / f"run-{i}.jsonl", bridge.log_key)

    bridge.logs.side_effect = export
    path = league.run_league([row], tmp_path, league.run_match, continue_on_error=True)
    bridge.logs.assert_called_once()
    bridge.__exit__.assert_called_once()
    for client in clients.values():
        client.end_turn.assert_called_once_with()
        client.close.assert_called_once_with()
    return json.loads(path.read_text())


def test_only_matching_signed_log_is_published(tmp_path, monkeypatch):
    result = run_export(tmp_path, monkeypatch)
    assert result["status"] == "finished"
    assert result["winner"] == 2
    audit = verify(tmp_path / "m.jsonl", b"offline")
    assert audit["valid"] and audit["outcome"] == result["outcome"] == OUTCOME
    assert not (tmp_path / "m.error.jsonl").exists()


@pytest.mark.parametrize("copies", [0, 2], ids=["wrong-key-only", "ambiguous"])
def test_no_unique_signed_log_rejects_terminal_result(tmp_path, monkeypatch, copies):
    result = run_export(tmp_path, monkeypatch, copies=copies)
    assert result["status"] == "error"
    assert "expected one canonical episode log" in result["error"]
    assert result["winner"] is result["outcome"] is None
    assert not (tmp_path / "m.jsonl").exists()
    assert not (tmp_path / "m.error.jsonl").exists()


@pytest.mark.parametrize("broken_closes", [(1,), (1, 2)], ids=["first", "both"])
def test_close_failure_still_closes_peer_and_reports_first_error(tmp_path, monkeypatch, broken_closes):
    result = run_export(tmp_path, monkeypatch, broken_closes=broken_closes)
    assert result["status"] == "error"
    assert "seat 1 close failed" in result["error"]
    assert result["winner"] is result["outcome"] is None
    assert verify(tmp_path / "m.jsonl", b"offline")["valid"]


@pytest.mark.parametrize("broken_closes", [(), (1, 2)], ids=["normal-close", "both-close-fail"])
def test_lost_response_keeps_signed_outcome_for_diagnostics_only(tmp_path, monkeypatch, broken_closes):
    result = run_export(tmp_path, monkeypatch, lost_response=True, broken_closes=broken_closes)
    assert result["status"] == "error"
    assert "lost terminal response" in result["error"]
    assert result["winner"] is result["outcome"] is None
    assert not (tmp_path / "m.jsonl").exists()
    audit = verify(tmp_path / "m.error.jsonl", b"offline")
    assert audit["valid"] and audit["outcome"] == OUTCOME
    assert result["cost"] == result["actual_cost"] == result["requests"] == 0


def test_invalid_export_takes_priority_over_close_failure(tmp_path, monkeypatch):
    result = run_export(tmp_path, monkeypatch, copies=2, broken_closes=(1,))
    assert result["status"] == "error"
    assert "expected one canonical episode log" in result["error"]
    assert not (tmp_path / "m.jsonl").exists()


def test_diagnostic_export_failure_cannot_replace_setup_interrupt(tmp_path, monkeypatch):
    row = {"match_id": "m", "seed": 7, "scenario": "pvp-ltn-fast", "p1": "nop", "p2": "nop"}
    bridge = MagicMock()
    bridge.__enter__.return_value = bridge
    client = Mock(spec=["close"])
    interrupt = KeyboardInterrupt()
    bridge.client.side_effect = [client, interrupt]
    bridge.logs.side_effect = OSError("container unavailable")
    monkeypatch.setattr(container, "BridgeContainer", Mock(return_value=bridge))

    with pytest.raises(KeyboardInterrupt) as caught:
        league.run_match(row, tmp_path / "m.jsonl")
    assert caught.value is interrupt
    bridge.logs.assert_called_once()
    client.close.assert_called_once_with()
    bridge.__exit__.assert_called_once()
