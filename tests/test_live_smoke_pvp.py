"""Exercise both signed PvP smoke replays without Docker or the game image."""

from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, call

import pytest

from bridge.referee import Log
from eval import live_smoke, replay


def offline_match(key):
    container = MagicMock(log_key=key)
    container.__enter__.return_value = container
    container.players = {seat: Mock(spec=["end_turn", "close"]) for seat in (1, 2)}
    for player in container.players.values():
        player.end_turn.return_value = {"results": [], "match_over": None}
    container.client.side_effect = container.players.__getitem__
    container.drift = False

    def export(directory):
        with closing(Log(Path(directory) / "episode-test.jsonl", key)) as log:
            log.write("start", scenario={"slice_ticks": 10}, scenario_name="pvp-ltn-fast",
                      scenario_sha256="test", seed=1, tick=0)
            for turn in range(3):
                for seat in (1, 2):
                    log.write("input", slice=turn, player=seat, cmd="end_turn", args={})
                fingerprint = "drift" if container.drift and turn == 1 else str(turn)
                log.write("slice", slice=turn, tick=10 * (turn + 1), ticks_run=10,
                          fingerprint=fingerprint, match_over=None)

    container.logs.side_effect = export
    return container


@pytest.fixture
def matches(monkeypatch):
    containers = [offline_match(key) for key in (b"original", b"first", b"second")]
    factory = Mock(side_effect=containers)
    # Both seats only submit end_turn, matching the synthetic episode inputs.
    monkeypatch.setattr(live_smoke, "RushBot", live_smoke.NopBot)
    monkeypatch.setattr(live_smoke, "BridgeContainer", factory)
    monkeypatch.setattr(replay, "BridgeContainer", factory)
    return SimpleNamespace(factory=factory, containers=containers)


def assert_finished(matches, attempts):
    count = 1 + attempts  # The original match runs before any replays.
    assert matches.factory.call_args_list == [call("pvp-ltn-fast", 1)] * count
    for container in matches.containers[:count]:
        container.logs.assert_called_once()
        container.__exit__.assert_called_once()
        for player in container.players.values():
            assert player.end_turn.call_count == 3
            player.close.assert_called_once_with()


def test_pass_requires_two_fresh_signed_replays(matches, capsys):
    live_smoke.pvp_replay()
    assert_finished(matches, 2)
    assert capsys.readouterr().out.splitlines() == ["REPLAY-SAME 2/2", "LIVE-PVP PASS"]


@pytest.mark.parametrize("attempt", [1, 2])
def test_drift_stops_at_first_failed_replay(matches, capsys, attempt):
    matches.containers[attempt].drift = True
    with pytest.raises(ValueError, match="REPLAY-DIFF: slice 1 fingerprint"):
        live_smoke.pvp_replay()
    assert_finished(matches, attempt)
    assert not capsys.readouterr().out


def test_wrong_original_key_stops_before_replay(matches, capsys):
    matches.containers[0].log_key = b"wrong"
    with pytest.raises(AssertionError):
        live_smoke.pvp_replay()
    assert_finished(matches, 0)
    assert not capsys.readouterr().out
