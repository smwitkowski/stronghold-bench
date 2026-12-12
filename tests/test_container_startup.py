"""Exercise owned bridge startup without Docker, network calls, or real sleeps."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest

import env.container as bridge


@pytest.fixture
def startup(monkeypatch):
    # Keep process-wide handlers isolated even when startup fails to unwind.
    exits = set()
    hooks = SimpleNamespace(register=exits.add, unregister=exits.discard)
    monkeypatch.setattr(bridge, "atexit", hooks)
    monkeypatch.setattr(bridge, "_active", set())
    monkeypatch.setattr(bridge, "_previous_handlers", {})
    handlers = {}
    signals = SimpleNamespace(
        SIGTERM=15,
        SIGINT=2,
        SIGHUP=1,
        getsignal=handlers.get,
        signal=handlers.__setitem__,
    )
    monkeypatch.setattr(bridge, "signal", signals)
    clock, docker = Mock(), Mock()
    monkeypatch.setattr(bridge, "time", clock)
    monkeypatch.setattr(bridge, "subprocess", SimpleNamespace(run=docker))

    instance = bridge.BridgeContainer()
    instance.client_factory = Mock(side_effect=AssertionError("unexpected probe"))
    yield instance, docker, clock
    assert not exits
    assert not bridge._active
    assert not bridge._previous_handlers
    assert not any(handlers.values())


@pytest.mark.parametrize("failure", ["run", "port"])
def test_docker_failure_removes_only_an_owned_container(startup, failure):
    container, docker, _ = startup
    commands = []

    def run(args, **kwargs):
        commands.append(args[1])
        if args[1] == failure:
            raise OSError("docker failed")
        if args[1] == "rm":
            assert args == ["docker", "rm", "-f", container.name]

    docker.side_effect = run
    with pytest.raises(OSError, match="docker failed"):
        container.start()
    assert not container.owned
    assert container.url is None
    assert container not in bridge._active
    expected = ["run"] if failure == "run" else ["run", "port", "rm"]
    assert commands == expected
    container.close()
    assert commands == expected


def test_health_deadline_releases_probes_and_allows_fresh_start(startup):
    container, docker, clock = startup
    docker.return_value.stdout = "127.0.0.1:41001\n"
    # First probe fails before the deadline, second at exactly 120 seconds.
    clock.monotonic.side_effect = [10, 11, 130, 140]
    first, last, ready = Mock(), Mock(), Mock()
    first.health.side_effect = ConnectionError("warming up")
    last.health.side_effect = ConnectionError("still unavailable")
    container.client_factory.side_effect = [first, last, ready]

    with pytest.raises(ConnectionError, match="still unavailable"):
        container.start()
    first.close.assert_called_once_with()
    last.close.assert_called_once_with()
    clock.sleep.assert_called_once_with(0.25)
    assert container.url is None
    assert not container.owned
    assert container not in bridge._active
    assert docker.call_args.args[0] == ["docker", "rm", "-f", container.name]

    docker.return_value.stdout = "127.0.0.1:41002\n"
    with container:
        assert container.url == "http://127.0.0.1:41002"
        assert container in bridge._active
        ready.health.assert_called_once_with()
        ready.close.assert_called_once_with()
    commands = [call.args[0][1] for call in docker.call_args_list]
    assert commands == ["run", "port", "rm"] * 2
