"""Check live-smoke client ownership without Docker or a game image."""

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


@pytest.mark.parametrize("failure", ["setup", "close"])
def test_negative_always_closes_invalid_client(monkeypatch, failure):
    container = MagicMock()
    container.__enter__.return_value = container
    monkeypatch.setattr(live_smoke, "BridgeContainer", Mock(return_value=container))
    bad = Mock()
    monkeypatch.setattr(live_smoke.Game, "connect", Mock(return_value=bad))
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
