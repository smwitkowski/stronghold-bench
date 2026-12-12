"""Exercise strict and viewer playback with synthetic inputs and no container."""

import json
import weakref
from contextlib import closing, contextmanager, nullcontext
from threading import Barrier, current_thread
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


@pytest.mark.parametrize(("scenario", "default_ticks"), [
    pytest.param({}, 200, id="default"),
    pytest.param({"slice_ticks": 17}, 17, id="flat"),
    pytest.param({"mvm": {"slice_ticks": 23}}, 23, id="nested"),
])
def test_strict_replay_mixed_clients_resolve_ticks_concurrently(tmp_path, scenario, default_ticks):
    path = tmp_path / "episode.jsonl"
    log = Log(path, b"test")
    try:
        log.write("start", scenario=scenario, scenario_name="pvp", scenario_sha256="test", seed=1, tick=0)
        for number, (first, second, tick) in enumerate([
            ({}, {"max_ticks": 7}, 7),
            ({"max_ticks": 4}, {}, 11),
        ]):
            log.write("input", slice=number, player=1, cmd="end_turn", args=first)
            log.write("input", slice=number, player=2, cmd="end_turn", args=second)
            log.write("slice", slice=number, tick=tick, fingerprint="test", match_over=None)
    finally:
        log.close()

    # Like the referee, neither seat can finish until both have submitted.
    ready = Barrier(2, timeout=5)
    first_player = Mock(spec=["end_turn"])
    second_player = Mock(spec=["_call"])
    workers = []

    def end_turn(*args, **kwargs):
        workers.append(current_thread())
        ready.wait()

    first_player.end_turn.side_effect = end_turn
    second_player._call.side_effect = end_turn

    replay(path, {1: first_player, 2: second_player}, b"test")

    assert len(set(workers)) == 2
    assert not any(worker.is_alive() for worker in workers)
    assert first_player.end_turn.call_args_list == [call(default_ticks), call(4)]
    assert second_player._call.call_args_list == [call("end_turn", max_ticks=7), call("end_turn")]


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


@pytest.mark.parametrize(("playback", "mode"), [
    ("strict", "valid"), ("strict", "tampered"), ("strict", "timeout"),
    ("signed-watch", "valid"), ("signed-watch", "tampered"), ("signed-watch", "timeout"),
    ("watch", "valid"), ("watch", "timeout"),
])
def test_file_replay_checks_events_without_retaining_them(tmp_path, monkeypatch, playback, mode):
    path = tmp_path / "episode.jsonl"
    with closing(Log(path, b"test")) as log:
        log.write("start", scenario={"ai_seat": 1}, scenario_name="cpu", scenario_sha256="test", seed=1, tick=0)
        log.write("input", slice=0, player=2, cmd="state", args={})
        log.write("event", description="original")
        # This refusal is not adjacent to the input, even when the event is discarded.
        log.write("submission", player=2, cmd="state", ok=False)
        log.write("input", slice=0, player=2, cmd="end_turn", args={})
        log.write("slice", slice=0, tick=12, fingerprint="test", match_over=None)
        if mode == "timeout":
            log.write("timeout", player=2)
    if mode == "tampered":
        path.write_text(path.read_text().replace("original", "modified"))

    player = Mock(spec=["_call", "state", "close"])
    container = SimpleNamespace(client=lambda seat: player)
    factory = Mock(return_value=nullcontext(container))

    def play():
        if playback == "strict":
            strict(path, player)
        else:
            key = b"test" if playback == "signed-watch" else None
            replay_watch(str(path), key=key, container_factory=factory)

    if mode != "valid":
        message = "timed-out"
        if mode == "tampered":
            message = "invalid or empty" if playback == "strict" else "invalid MAC at entry 2"
        with pytest.raises(ValueError, match=message):
            play()
        factory.assert_not_called()
        player._call.assert_not_called()
        return

    class Event(dict):
        pass

    events = []
    loads = json.loads

    def track(line):
        row = loads(line)
        if row["kind"] == "event":
            row = Event(row)
            events.append(weakref.ref(row))
        if row["kind"] == "slice":
            assert events and events[0]() is None, "replay retained a past event"
        return row

    monkeypatch.setattr(json, "loads", track)
    play()
    assert player._call.call_args_list == [call("state"), call("end_turn")]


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


@pytest.mark.parametrize("play,method,expected", [
    (strict, "end_turn", call(12)),
    (strict, "_call", call("end_turn")),
    (watch, "_call", call("end_turn")),
])
def test_cpu_end_turn_runs_on_caller_thread(tmp_path, play, method, expected):
    player = Mock(spec=[method, "state", "close"])
    submit = getattr(player, method)
    threads = []
    submit.side_effect = lambda *args: threads.append(current_thread())

    play(episode(tmp_path / "episode", ["end_turn"]), player)

    assert submit.call_args_list == [expected]
    assert threads == [current_thread()]


def test_pvp_watch_joins_reused_workers_before_closing_clients_on_later_failure():
    entries = [{"kind": "start", "scenario": {}, "scenario_name": "pvp", "seed": 1}]
    for number in (0, 1):
        for seat in (1, 2):
            entries.append({"kind": "input", "slice": number, "player": seat, "cmd": "end_turn", "args": {}})
        entries.append({"kind": "slice", "slice": number})

    ready = Barrier(2, timeout=5)
    workers = []

    def end_turn(cmd):
        workers.append(current_thread())
        ready.wait()
        if len(workers) == 4:
            raise RuntimeError("second turn")
        return {}

    def close():
        assert not any(worker.is_alive() for worker in workers)

    players = {1: Mock(), 2: Mock()}
    for player in players.values():
        player._call.side_effect = end_turn
        player.close.side_effect = close
    container = SimpleNamespace(client=players.__getitem__)
    with pytest.raises(RuntimeError, match="second turn"):
        replay_watch(entries, container_factory=lambda *args, **kwargs: nullcontext(container))
    for player in players.values():
        player.close.assert_called_once_with()
    assert len(workers) == 4 and len(set(workers)) == 2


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
