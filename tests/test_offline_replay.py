"""Exercise strict and viewer playback with synthetic inputs and no container."""

from contextlib import contextmanager, nullcontext
from types import SimpleNamespace
from unittest.mock import Mock, call

import pytest

from bridge.referee import Log
from eval.replay import replay, replay_watch


def episode(path, commands):
    log = Log(path, b"test")
    try:
        log.write("start", scenario={"ai_seat": 1, "slice_ticks": 12},
                  scenario_name="cpu", scenario_sha256="test", seed=1, tick=0)
        for cmd in commands:
            log.write("input", slice=0, player=2, cmd=cmd, args={})
        log.write("slice", slice=0, tick=12, fingerprint="test", match_over=None)
    finally:
        log.close()
    return path


def watch(path, player, callback=None):
    container = SimpleNamespace(client=lambda seat: {2: player}[seat])
    replay_watch(path, container_factory=lambda *args, **kwargs: nullcontext(container),
                 on_slice=callback)


def test_only_viewer_tolerates_read_failure_and_uses_terminal_state(tmp_path):
    path = episode(tmp_path / "episode", ["state", "end_turn"])
    terminal = {"match_over": {"winner": 2}, "state": {"tick": 12}}
    player = Mock()
    player._call.side_effect = [RuntimeError("read"), RuntimeError("read"), terminal]
    with pytest.raises(RuntimeError, match="read"):
        replay(path, {2: player}, b"test")
    player.close.assert_not_called()
    seen = []
    watch(path, player, lambda entry, states: seen.append(states))
    assert seen == [{2: {"tick": 12}}]
    player.state.assert_not_called()
    player.close.assert_called_once_with()


@pytest.mark.parametrize("commands, message", [
    ([], "missing end_turn"),
    (["end_turn", "state"], "malformed or out-of-order input"),
    (["build", "end_turn"], "unexpected failure"),
])
def test_modes_agree_on_invalid_turns_and_viewer_closes_client(tmp_path, commands, message):
    path = episode(tmp_path / "episode", commands)
    player = Mock()
    player._call.side_effect = ValueError("unexpected failure")
    with pytest.raises(ValueError, match=message):
        replay(path, {2: player}, b"test")
    with pytest.raises(ValueError, match=message):
        watch(path, player)
    player.close.assert_called_once_with()


@pytest.fixture
def repeated_commands(tmp_path):
    path = tmp_path / "episode"
    log = Log(path, b"test")
    try:
        log.write("start", scenario={"ai_seat": 1}, scenario_name="cpu",
                  scenario_sha256="test", seed=1, tick=0)
        for level, accepted in [(1, True), (99, False), (2, True)]:
            entry = log.write("input", slice=0, player=2, cmd="set_tax", args={"level": level})
            log.write("submission", slice=0, player=2, cmd="set_tax", input_seq=entry["seq"],
                      stage="submit", ok=accepted)
        log.write("input", slice=0, player=2, cmd="end_turn", args={})
        log.write("slice", slice=0, tick=12, fingerprint="test", match_over=None)
    finally:
        log.close()
    return path


def strict(path, player):
    replay(path, {2: player}, b"test")


@pytest.mark.parametrize("play", [strict, watch])
def test_refusal_applies_only_to_middle_command(repeated_commands, play):
    player = Mock()
    player._call.side_effect = [{}, RuntimeError("refused"), {}, {}]
    play(repeated_commands, player)
    assert player._call.call_args_list == [
        call("set_tax", level=1), call("set_tax", level=99), call("set_tax", level=2), call("end_turn"),
    ]


@pytest.mark.parametrize("play", [strict, watch])
@pytest.mark.parametrize("levels, results, error, message", [
    ([1], [RuntimeError("refused")], RuntimeError, "refused"),
    ([1, 99], [{}, {}], ValueError, "expected refusal"),
    ([1, 99, 2], [{}, RuntimeError("refused"), RuntimeError("refused")], RuntimeError, "refused"),
])
def test_refusal_drift_stops_at_first_mismatch(repeated_commands, play, levels, results, error, message):
    player = Mock()
    player._call.side_effect = results
    with pytest.raises(error, match=message):
        play(repeated_commands, player)
    assert player._call.call_args_list == [call("set_tax", level=level) for level in levels]


def test_viewer_ignores_inputs_outside_recorded_slices():
    entries = [
        {"kind": "start", "scenario": {"ai_seat": 1}, "scenario_name": "cpu", "seed": 1},
        {"kind": "input", "slice": [], "player": 2, "cmd": "state", "args": {}},
        {"kind": "input", "slice": 0, "player": 2, "cmd": "end_turn", "args": {}},
        {"kind": "slice", "slice": 0},
    ]
    player = Mock()
    watch(entries, player)
    player._call.assert_called_once_with("end_turn")


@pytest.mark.parametrize("failure", ["connect", "end_turn", "state", "observer"])
def test_pvp_watch_stops_and_closes_acquired_clients_before_container_exit(failure):
    entries = [{"kind": "start", "scenario": {}, "scenario_name": "pvp", "seed": 1}]
    for number in (0, 1):
        for seat in (1, 2):
            entries.append({"kind": "input", "slice": number, "player": seat, "cmd": "end_turn", "args": {}})
        entries.append({"kind": "slice", "slice": number})

    error = RuntimeError(failure)
    players = {1: Mock(), 2: Mock()}
    states = {1: {"gold": 10}, 2: {"gold": 20}}
    for seat, player in players.items():
        player._call.return_value = {}
        player.state.return_value = states[seat]
    observer = Mock()
    if failure == "end_turn":
        players[2]._call.side_effect = error
    elif failure == "state":
        players[2].state.side_effect = error
    elif failure == "observer":
        observer.side_effect = error

    def client(seat):
        if failure == "connect" and seat == 2:
            raise error
        return players[seat]

    @contextmanager
    def container(*args, **kwargs):
        try:
            yield SimpleNamespace(client=client)
        finally:
            players[1].close.assert_called_once_with()
            if failure == "connect":
                players[2].close.assert_not_called()
            else:
                players[2].close.assert_called_once_with()

    with pytest.raises(RuntimeError) as caught:
        replay_watch(entries, container_factory=container, on_slice=observer)
    assert caught.value is error
    for player in players.values():
        if failure == "connect":
            player._call.assert_not_called()
        else:
            player._call.assert_called_once_with("end_turn")
    if failure == "observer":
        observer.assert_called_once_with({"kind": "slice", "slice": 0}, states)
    else:
        observer.assert_not_called()
