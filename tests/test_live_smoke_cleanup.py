"""Check live-smoke client ownership without Docker or a game image."""

from io import BytesIO
from unittest.mock import MagicMock, Mock

import pytest

from eval import live_smoke


def match(container):
    bots = {p: live_smoke.NopBot(p) for p in (1, 2)}
    live_smoke._run_match(container, bots, slices=1)


@pytest.mark.parametrize("run", [match, live_smoke._snapshot])
def test_second_seat_setup_failure_closes_first(run):
    container, first = Mock(), Mock()
    container.client.side_effect = [first, RuntimeError("seat unavailable")]

    with pytest.raises(RuntimeError, match="seat unavailable"):
        run(container)

    first.close.assert_called_once_with()


@pytest.mark.parametrize("run", [match, live_smoke._snapshot])
def test_first_close_failure_does_not_skip_second_seat(run):
    container, first, second = Mock(), Mock(), Mock()
    container.client.side_effect = [first, second]
    for game in (first, second):
        game.state.return_value = {"tick": 0}
        game.end_turn.return_value = {"results": []}
    error = OSError("first close")
    first.close.side_effect = error
    second.close.side_effect = OSError("second close")

    with pytest.raises(OSError) as raised:
        run(container)

    assert raised.value is error
    first.close.assert_called_once_with()
    second.close.assert_called_once_with()


@pytest.mark.parametrize("run", [match, live_smoke._snapshot])
def test_close_error_does_not_mask_interrupt(run):
    container, first, second = Mock(), Mock(), Mock()
    container.client.side_effect = [first, second]
    interrupt = KeyboardInterrupt()
    first.state.side_effect = first.end_turn.side_effect = interrupt
    first.close.side_effect = OSError("close failed")

    with pytest.raises(KeyboardInterrupt) as raised:
        run(container)

    assert raised.value is interrupt
    first.close.assert_called_once_with()
    second.close.assert_called_once_with()


@pytest.fixture
def negative_clients(monkeypatch):
    container = MagicMock()
    container.__enter__.return_value = container
    monkeypatch.setattr(live_smoke, "BridgeContainer", Mock(return_value=container))
    bad = Mock()
    monkeypatch.setattr(live_smoke.Game, "connect", Mock(return_value=bad))
    return container, bad


@pytest.mark.parametrize("failure", ["setup", "close"])
def test_negative_always_closes_invalid_client(negative_clients, failure):
    container, bad = negative_clients
    error = OSError(failure)
    if failure == "setup":
        container.client.side_effect = error
    else:
        bad.state.side_effect = RuntimeError("abort before HTTP checks")
        container.client.return_value.close.side_effect = error
        bad.close.side_effect = OSError("second close")

    with pytest.raises(OSError) as raised:
        live_smoke.negative()

    assert raised.value is error
    bad.close.assert_called_once_with()
    container.__exit__.assert_called_once()


@pytest.mark.parametrize("failure", [None, ConnectionResetError, KeyboardInterrupt])
def test_negative_closes_detached_response(negative_clients, monkeypatch, failure):
    container, bad = negative_clients
    game = container.client.return_value
    bad.state.side_effect = live_smoke.CrusaderError("invalid", status=401)
    game._call.side_effect = live_smoke.CrusaderError("invalid", status=400)
    game.reset.side_effect = live_smoke.CrusaderError("invalid", status=401)
    game.state.return_value = {}
    game._parsed.hostname, game._parsed.port = "offline.invalid", 80
    container.tokens = {1: "offline"}

    # HTTP/1.0 detaches the response from the connection before the body is read.
    stream = BytesIO(b'HTTP/1.0 400 Bad Request\r\n\r\n{"stage":"parse"}')
    sock = Mock()
    sock.makefile.return_value = stream
    monkeypatch.setattr(live_smoke.http.client.HTTPConnection, "connect", lambda conn: setattr(conn, "sock", sock))
    if failure is None:
        live_smoke.negative()
        game.state.assert_called_once_with()
    else:
        error = failure()
        monkeypatch.setattr(stream, "read", Mock(side_effect=error))
        with pytest.raises(failure) as raised:
            live_smoke.negative()
        assert raised.value is error
        game.state.assert_not_called()

    assert stream.closed
    game.close.assert_called_once_with()
    bad.close.assert_called_once_with()
    container.__exit__.assert_called_once()
