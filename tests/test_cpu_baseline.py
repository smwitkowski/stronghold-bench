"""Exercise the CPU baseline's signed result and cleanup checks without Docker."""

import json
from contextlib import closing
from functools import partial
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, call

import pytest

from bridge.referee import Log
from eval import cpu_baseline
from eval.verify import verify


def export_episode(directory, *, winner=1, scenario="cpu-rat", seed=1, key=b"offline", slices=True):
    outcome = {"winner": winner}
    with closing(Log(Path(directory) / "episode-test.jsonl", key)) as log:
        log.write("start", scenario={}, scenario_name=scenario, scenario_sha256="test", seed=seed, tick=0)
        if slices:
            log.write("slice", slice=0, tick=10, fingerprint="first", match_over=None)
            log.write("slice", slice=1, tick=20, fingerprint="last", match_over=outcome)
        log.write("match_end", outcome=outcome)


@pytest.fixture
def baseline(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    container = MagicMock(log_key="offline")
    container.name = "baseline"
    container.logs.side_effect = export_episode
    game = container.client.return_value
    game.end_turn.side_effect = [{"match_over": None}, {"match_over": {"winner": 1}}]
    bot = Mock(turn=2)
    signals = Mock()
    docker = Mock(return_value="other-container\n")
    clock = Mock(side_effect=[100, 107, 112.5])
    monkeypatch.setattr(cpu_baseline, "BridgeContainer", Mock(return_value=container))
    monkeypatch.setattr(cpu_baseline, "RushBot", Mock(return_value=bot))
    monkeypatch.setattr(cpu_baseline, "subprocess", SimpleNamespace(check_output=docker))
    monkeypatch.setattr(cpu_baseline, "signal", signals)
    monkeypatch.setattr(cpu_baseline, "time", SimpleNamespace(monotonic=clock))
    return SimpleNamespace(container=container, game=game, bot=bot, signals=signals, docker=docker)


def assert_deadline_released(signals):
    assert signals.method_calls[-2:] == [call.alarm(0), call.signal(signals.SIGALRM, signals.signal.return_value)]


def test_interrupted_alarm_setup_releases_deadline(baseline):
    baseline.signals.alarm.side_effect = [KeyboardInterrupt, 0]
    with pytest.raises(KeyboardInterrupt):
        cpu_baseline.main()

    assert_deadline_released(baseline.signals)
    baseline.bot.step.assert_not_called()
    baseline.game.close.assert_called_once_with()
    baseline.container.__exit__.assert_called_once()


def test_baseline_publishes_verified_terminal_result(baseline, capsys):
    cpu_baseline.main()

    assert_deadline_released(baseline.signals)
    result = json.loads(capsys.readouterr().out)
    assert result == {"outcome": {"winner": 1}, "slices": 2, "tick": 20, "seconds": 12.5,
                      "log": "logs/episode-test.jsonl", "container_removed": True}
    audit = verify(result["log"], baseline.container.log_key)
    assert audit["valid"] and audit["outcome"] == result["outcome"]
    assert baseline.bot.resolved.call_args_list == [call({"match_over": None}), call({"match_over": result["outcome"]})]


@pytest.mark.parametrize("change, reason", [
    ({"key": b"different"}, "invalid MAC"),
    ({"winner": 2}, "SDK/signed log mismatch"),
    ({"slices": False}, "SDK/signed log mismatch"),
    ({"scenario": "pvp"}, "unexpected scenario or seed"),
    ({"seed": 2}, "unexpected scenario or seed"),
])
def test_rejected_episode_is_not_published(baseline, change, reason, tmp_path, capsys):
    baseline.container.logs.side_effect = partial(export_episode, **change)
    with pytest.raises(ValueError, match=reason):
        cpu_baseline.main()

    assert not (tmp_path / "logs").exists()
    assert capsys.readouterr().out == ""
    baseline.game.close.assert_called_once_with()
    baseline.container.__exit__.assert_called_once()
    baseline.docker.assert_called_once()


def test_deadline_includes_startup_and_closes_without_export(baseline):
    def expire():
        handler = baseline.signals.signal.call_args.args[1]
        handler(baseline.signals.SIGALRM, None)

    baseline.game.end_turn.side_effect = expire
    with pytest.raises(cpu_baseline.MatchDeadline):
        cpu_baseline.main()

    assert baseline.signals.alarm.call_args_list == [call(893), call(0)]
    assert_deadline_released(baseline.signals)
    baseline.game.close.assert_called_once_with()
    baseline.container.__exit__.assert_called_once()
    baseline.container.logs.assert_not_called()
    baseline.docker.assert_called_once()


def test_client_close_failure_preserves_deadline(baseline):
    deadline = cpu_baseline.MatchDeadline("expired")
    baseline.game.end_turn.side_effect = deadline
    baseline.game.close.side_effect = OSError("close failed")
    with pytest.raises(cpu_baseline.MatchDeadline) as caught:
        cpu_baseline.main()

    assert caught.value is deadline
    baseline.game.close.assert_called_once_with()
    baseline.container.__exit__.assert_called_once()
    baseline.docker.assert_called_once()


@pytest.mark.parametrize("leftover", [True, False])
def test_removal_check_does_not_hide_invalid_log(baseline, leftover, caplog):
    baseline.container.logs.side_effect = partial(export_episode, winner=2)
    if leftover:
        baseline.docker.return_value = "baseline\n"
    else:
        baseline.docker.side_effect = OSError("docker unavailable")

    with pytest.raises(ValueError, match="SDK/signed log mismatch"):
        cpu_baseline.main()

    baseline.docker.assert_called_once()
    assert ("container not removed: baseline" if leftover else "docker unavailable") in caplog.text


@pytest.mark.parametrize("failure", ["close", "docker"])
def test_cleanup_failure_alone_prevents_success_report(baseline, failure, capsys):
    cleanup = baseline.game.close if failure == "close" else baseline.docker
    cleanup.side_effect = OSError("cleanup failed")
    with pytest.raises(OSError, match="cleanup failed"):
        cpu_baseline.main()
    baseline.docker.assert_called_once()
    assert capsys.readouterr().out == ""


def test_leftover_container_prevents_success_report(baseline, capsys):
    baseline.docker.return_value = "other-container\nbaseline\n"
    with pytest.raises(RuntimeError, match="container not removed: baseline"):
        cpu_baseline.main()
    assert capsys.readouterr().out == ""
