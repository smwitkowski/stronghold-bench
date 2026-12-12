"""Exercise owned bridge lifecycle without Docker, network calls, or OS signals."""

from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

import env.container as bridge


@pytest.fixture
def exit_hooks(monkeypatch):
    exits = set()
    hooks = SimpleNamespace(register=exits.add, unregister=exits.discard)
    monkeypatch.setattr(bridge, "atexit", hooks)
    return exits


@pytest.fixture
def startup(monkeypatch, exit_hooks):
    # Keep process-wide handlers isolated even when startup fails to unwind.
    monkeypatch.setattr(bridge, "_active", set())
    monkeypatch.setattr(bridge, "_previous_handlers", {})
    monkeypatch.setattr(bridge, "_signal_scopes", 0)
    handlers = {}
    signals = SimpleNamespace(
        SIG_DFL=0,
        SIG_IGN=1,
        SIGTERM=15,
        SIGINT=2,
        SIGHUP=1,
        getsignal=handlers.get,
        signal=handlers.__setitem__,
    )
    original = {
        signals.SIGINT: Mock(),
        signals.SIGTERM: signals.SIG_DFL,
        signals.SIGHUP: signals.SIG_IGN,
    }
    handlers.update(original)
    monkeypatch.setattr(bridge, "signal", signals)
    clock, docker = Mock(), Mock()
    monkeypatch.setattr(bridge, "time", clock)
    monkeypatch.setattr(bridge, "subprocess", SimpleNamespace(run=docker))

    instance = bridge.BridgeContainer()
    instance.client_factory = Mock(side_effect=AssertionError("unexpected probe"))
    yield instance, docker, clock
    assert not exit_hooks
    assert not bridge._active
    assert not bridge._previous_handlers
    assert bridge._signal_scopes == 0
    assert handlers == original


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


@pytest.mark.parametrize("failure", [RuntimeError("port lookup failed"), KeyboardInterrupt()])
def test_failed_removal_does_not_mask_startup_failure(startup, caplog, failure):
    container, docker, _ = startup
    docker.side_effect = [None, failure, OSError("docker unavailable")]

    with pytest.raises(type(failure)) as caught:
        container.start()

    assert caught.value is failure
    assert [call.args[0][1] for call in docker.call_args_list] == ["run", "port", "rm"]
    assert not container.owned and container.url is None
    assert container.name in caplog.text
    assert "docker unavailable" in caplog.text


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


@pytest.fixture
def ready_bridge(startup, monkeypatch):
    container, docker, clock = startup
    docker.return_value.stdout = "127.0.0.1:41001\n"
    clock.monotonic.return_value = 0
    container.client_factory = Mock()
    process = SimpleNamespace(
        getenv=lambda name, default=None: default, getpid=lambda: 123, kill=Mock()
    )
    monkeypatch.setattr(bridge, "os", process)
    return container, docker, bridge.signal, process


@pytest.mark.parametrize("failure", [RuntimeError("match failed"), KeyboardInterrupt()])
def test_failed_removal_does_not_mask_match_failure(ready_bridge, caplog, failure):
    container, docker, _, _ = ready_bridge
    with pytest.raises(type(failure)) as caught, container:
        docker.side_effect = OSError("docker unavailable")
        raise failure

    assert caught.value is failure
    assert [call.args[0][1] for call in docker.call_args_list] == ["run", "port", "rm"]
    assert not container.owned and container.url is None
    assert container.name in caplog.text
    assert "docker unavailable" in caplog.text


def test_failed_removal_propagates_after_successful_match(ready_bridge):
    container, docker, _, _ = ready_bridge
    with pytest.raises(OSError, match="docker unavailable"), container:
        docker.side_effect = OSError("docker unavailable")


def test_non_owning_bridges_do_not_leave_exit_hooks(exit_hooks):
    bridge.BridgeContainer()
    bridge.BridgeContainer(url="http://offline.invalid").start()
    bridge.BridgeContainer(client_factory=Mock()).start()
    assert not exit_hooks


def test_owned_bridge_keeps_exit_cleanup_across_repeated_start(ready_bridge, exit_hooks):
    container, docker, _, _ = ready_bridge
    container.start()
    container.start()
    cleanup, = exit_hooks
    cleanup()
    assert not container.owned
    assert [call.args[0][1] for call in docker.call_args_list] == ["run", "port", "rm"]


def test_restart_after_failed_removal_does_not_reuse_stale_url(ready_bridge):
    container, docker, _, _ = ready_bridge
    container.start()
    docker.side_effect = OSError("cannot launch docker")
    with pytest.raises(OSError, match="cannot launch docker"):
        container.close()
    assert not container.owned
    assert container.url is None

    docker.side_effect = None
    docker.return_value.stdout = "127.0.0.1:41002\n"
    with container:
        assert container.owned
        assert container.url == "http://127.0.0.1:41002"
    assert [call.args[0][1] for call in docker.call_args_list] == ["run", "port", "rm"] * 2


@pytest.mark.parametrize("error", [OSError("cannot install"), KeyboardInterrupt()])
def test_failed_signal_scope_restores_handlers_before_retry(ready_bridge, monkeypatch, error):
    _, _, signals, _ = ready_bridge
    watched = (signals.SIGTERM, signals.SIGINT, signals.SIGHUP)
    original = {sig: signals.getsignal(sig) for sig in watched}
    install = signals.signal

    def fail_on_interrupt(sig, handler):
        if sig == signals.SIGINT and handler is bridge._reap_on_signal:
            if isinstance(error, KeyboardInterrupt):
                install(sig, handler)  # Interrupted just after the handler changed.
            raise error
        install(sig, handler)

    with monkeypatch.context() as patch:
        patch.setattr(signals, "signal", fail_on_interrupt)
        with pytest.raises(type(error)) as caught, bridge.container_signal_scope():
            pytest.fail("scope entered despite incomplete signal setup")
        assert caught.value is error

    assert {sig: signals.getsignal(sig) for sig in watched} == original
    with bridge.container_signal_scope():
        assert all(signals.getsignal(sig) is bridge._reap_on_signal for sig in watched)


def test_interrupt_reaps_worker_containers_before_chaining(ready_bridge):
    first, docker, signals, process = ready_bridge
    second = bridge.BridgeContainer()
    second.client_factory = Mock()
    previous = signals.getsignal(signals.SIGINT)
    frame = object()

    def interrupt(signum, received_frame):
        assert not bridge._active
        assert not first.owned and not second.owned
        raise KeyboardInterrupt

    previous.side_effect = interrupt
    with bridge.container_signal_scope(), ThreadPoolExecutor(max_workers=1) as worker:
        with pytest.raises(KeyboardInterrupt), bridge.container_signal_scope():
            for container in (first, second):
                worker.submit(container.start).result()
            assert bridge._active == {first, second}
            signals.getsignal(signals.SIGINT)(signals.SIGINT, frame)
        previous.assert_called_once_with(signals.SIGINT, frame)
        # The outer scope still protects subsequent work after an inner interruption.
        assert signals.getsignal(signals.SIGINT) is bridge._reap_on_signal
        for container in (first, second):
            worker.submit(container.close).result()

    removed = [call.args[0][-1] for call in docker.call_args_list if call.args[0][1] == "rm"]
    assert sorted(removed) == sorted([first.name, second.name])
    process.kill.assert_not_called()


def test_interrupt_chains_after_failed_removal_and_peer_cleanup(ready_bridge):
    first, docker, signals, process = ready_bridge
    second = bridge.BridgeContainer()
    second.client_factory = Mock()
    previous = signals.getsignal(signals.SIGINT)
    frame = object()
    failure = OSError("cannot launch docker")

    def interrupt(signum, received_frame):
        assert not bridge._active
        assert not first.owned and not second.owned
        raise KeyboardInterrupt

    previous.side_effect = interrupt
    with first, second:
        # Fail the first removal regardless of active-set iteration order.
        docker.side_effect = [failure, None]
        with pytest.raises(KeyboardInterrupt) as caught:
            signals.getsignal(signals.SIGINT)(signals.SIGINT, frame)
        assert caught.value.__context__ is failure
        previous.assert_called_once_with(signals.SIGINT, frame)
        removed = [call.args[0][-1] for call in docker.call_args_list if call.args[0][1] == "rm"]
        assert sorted(removed) == sorted([first.name, second.name])
        process.kill.assert_not_called()


def test_default_signal_redelivered_despite_removal_errors(ready_bridge):
    first, docker, signals, process = ready_bridge
    second = bridge.BridgeContainer()
    second.client_factory = Mock()
    failure = OSError("first removal failed")
    with first, second:
        docker.side_effect = [failure, OSError("second removal failed")]
        with pytest.raises(OSError) as caught:
            signals.getsignal(signals.SIGTERM)(signals.SIGTERM, None)
        assert caught.value is failure
        assert not bridge._active
        process.kill.assert_called_once_with(process.getpid(), signals.SIGTERM)


def test_default_signal_restored_before_redelivery(ready_bridge):
    container, _, signals, process = ready_bridge

    def redeliver(pid, signum):
        assert not container.owned
        assert signals.getsignal(signum) == signals.SIG_DFL

    process.kill.side_effect = redeliver
    with bridge.container_signal_scope(), container:
        signals.getsignal(signals.SIGTERM)(signals.SIGTERM, None)
        process.kill.assert_called_once_with(process.getpid(), signals.SIGTERM)


def test_ignored_signal_reaps_without_redelivery(ready_bridge):
    container, _, signals, process = ready_bridge
    with container:
        signals.getsignal(signals.SIGHUP)(signals.SIGHUP, None)
        assert not container.owned
        assert signals.getsignal(signals.SIGHUP) == signals.SIG_IGN
        process.kill.assert_not_called()
