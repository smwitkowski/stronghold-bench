"""Exercise strict and viewer playback with synthetic inputs and no container."""

from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import Mock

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
