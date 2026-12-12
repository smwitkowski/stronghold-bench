"""Exercise the environment smoke audit without Docker or a game image."""

import subprocess
from contextlib import closing, nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from bridge.referee import Log
from eval import live_smoke


def write_episode(path, container, *, slices=True, key=None):
    with closing(Log(path, key or container.log_key)) as log:
        log.write("start", scenario={}, scenario_name=container.scenario,
                  scenario_sha256="test", seed=container.seed, tick=0)
        if slices:
            for i in range(container.game.end_turn.call_count):
                log.write("slice", slice=i, tick=i + 1, fingerprint=f"slice-{i}", match_over=None)


@pytest.fixture
def smoke(monkeypatch):
    audit = SimpleNamespace(containers=[], before="a\nb\n", after="b\na\n", failure=None)

    def docker_ps(cmd, **kwargs):
        assert cmd == ["docker", "ps", "-aq", "--filter", "name=crusader-"]
        return SimpleNamespace(stdout=audit.after if audit.containers else audit.before)

    class OfflineContainer:
        def __init__(self, scenario, seed):
            self.scenario, self.seed = scenario, seed
            self.log_key = f"offline-{len(audit.containers)}".encode()
            self.game = Mock()
            self.game.state.return_value = {"player": 1, "units": [], "buildings": []}
            self.game.end_turn.return_value = {"events": [], "results": [], "match_over": None}
            self.owned = False
            self.exported = False
            audit.containers.append(self)

        def start(self):
            self.owned = True
            return self

        def client(self, seat):
            return self.game

        def logs(self, directory):
            assert self.owned
            self.exported = True
            if audit.failure == "export error":
                raise OSError("cannot export episode")
            # Break only the second export so the first audit cannot mask it.
            failure = audit.failure if len(audit.containers) == 2 else None
            if failure == "missing":
                return
            write_episode(directory / "episode-main.jsonl", self, slices=failure != "no slices")
            if failure == "mixed keys":
                write_episode(directory / "episode-extra.jsonl", self, key=b"other")

        def close(self):
            self.owned = False

    monkeypatch.setattr(subprocess, "run", docker_ps)
    monkeypatch.setattr(live_smoke, "BridgeContainer", OfflineContainer)
    return audit


def assert_both_closed(smoke):
    assert len(smoke.containers) == 2
    for container in smoke.containers:
        assert container.exported and not container.owned
        assert container.game.end_turn.call_count == 3
        container.game.close.assert_called_once_with()


def test_cpu_audits_each_export_once_and_accepts_a_prefix_without_slices(monkeypatch, capsys):
    container = SimpleNamespace(scenario="cpu-rat", seed=1, log_key=b"offline", game=Mock())
    container.game.end_turn()

    def export(directory):
        path = Path(directory)
        write_episode(path / "episode-prefix.jsonl", container, slices=False)
        (path / "nested").mkdir()
        write_episode(path / "nested" / "episode-played.jsonl", container)

    container.logs = export
    monkeypatch.setattr(live_smoke, "BridgeContainer", Mock(return_value=nullcontext(container)))
    monkeypatch.setattr(live_smoke, "_run_match", Mock())
    verify = Mock(wraps=live_smoke.verify)
    monkeypatch.setattr(live_smoke, "verify", verify)
    live_smoke.cpu()
    assert verify.call_count == 2
    assert {call.args[0].name for call in verify.call_args_list} == {"episode-prefix.jsonl", "episode-played.jsonl"}
    assert "LIVE-CPU PASS" in capsys.readouterr().out


def test_env_audits_both_rollouts_and_accepts_reordered_inventory(smoke, capsys, monkeypatch):
    verify = Mock(wraps=live_smoke.verify)
    monkeypatch.setattr(live_smoke, "verify", verify)
    live_smoke.env()
    assert_both_closed(smoke)
    assert verify.call_count == 2
    assert all(isinstance(call.args[0], Path) for call in verify.call_args_list)
    assert "LIVE-ENV PASS" in capsys.readouterr().out


def test_env_closes_parallel_container_and_stops_if_export_fails(smoke, capsys):
    smoke.failure = "export error"
    with pytest.raises(OSError, match="cannot export episode"):
        live_smoke.env()
    (container,) = smoke.containers
    assert not container.owned
    container.game.close.assert_called_once_with()
    assert "LIVE-ENV PASS" not in capsys.readouterr().out


@pytest.mark.parametrize("failure", ["missing", "no slices", "mixed keys"])
def test_env_closes_rollout_on_failed_audit(smoke, failure, capsys):
    smoke.failure = failure
    with pytest.raises(AssertionError):
        live_smoke.env()
    assert_both_closed(smoke)
    assert "LIVE-ENV PASS" not in capsys.readouterr().out


@pytest.mark.parametrize("after", ["a\nb\nc\n", "a\n", "a\nc\n"], ids=["leak", "lost", "replaced"])
def test_env_rejects_changed_inventory_after_cleanup(smoke, after, capsys):
    smoke.after = after
    with pytest.raises(AssertionError, match="containers leaked or pre-existing containers changed"):
        live_smoke.env()
    assert_both_closed(smoke)
    assert "LIVE-ENV PASS" not in capsys.readouterr().out
