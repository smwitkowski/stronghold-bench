"""Offline failure boundaries for replay in a fresh container."""

from contextlib import closing
from pathlib import Path
from unittest.mock import MagicMock, Mock

import pytest

from bridge.referee import Log
from eval.replay import replay_verified, replay_watch
from eval.verify import read_log


def episode(path, key):
    with closing(Log(path, key)) as log:
        log.write("start", scenario={}, scenario_name="pvp", scenario_sha256="test", seed=1, tick=0)
        for seat in (1, 2):
            log.write("input", slice=0, player=seat, cmd="end_turn", args={})
        log.write("slice", slice=0, tick=10, ticks_run=10, fingerprint="test", match_over=None)
    return path


@pytest.fixture
def original(tmp_path):
    return episode(tmp_path / "original.jsonl", b"original")


def test_invalid_signature_never_starts_container(original):
    factory = Mock()
    with pytest.raises(ValueError, match="invalid or empty replay log"):
        replay_verified(original, b"wrong", container_factory=factory)
    factory.assert_not_called()


@pytest.mark.parametrize("failure", ["connect", "end_turn"])
@pytest.mark.parametrize("close_fails", [False, True])
def test_partial_replay_closes_acquired_clients_without_export(original, failure, close_fails):
    factory = MagicMock()
    container = factory.return_value.__enter__.return_value
    first, second = Mock(), Mock()
    error = ConnectionError("seat two failed")
    if close_fails:
        first.close.side_effect = OSError("close failed")
    if failure == "connect":
        container.client.side_effect = [first, error]
    else:
        container.client.side_effect = [first, second]
        second._call.side_effect = error

    with pytest.raises(ConnectionError) as caught:
        replay_verified(original, b"original", container_factory=factory)

    assert caught.value is error
    first.close.assert_called_once_with()
    if failure == "connect":
        first._call.assert_not_called()
    else:
        first._call.assert_called_once_with("end_turn")
        second._call.assert_called_once_with("end_turn")
        second.close.assert_called_once_with()
    container.logs.assert_not_called()
    factory.return_value.__exit__.assert_called_once()


@pytest.mark.parametrize("play", [replay_verified, replay_watch])
@pytest.mark.parametrize("both_fail", [False, True])
def test_replay_closes_both_clients_before_exit_on_close_error(original, play, both_fail):
    factory = MagicMock()
    container = factory.return_value.__enter__.return_value
    first, second = Mock(), Mock()
    container.client.side_effect = [first, second]
    error = OSError("first close failed")
    first.close.side_effect = error
    if both_fail:
        second.close.side_effect = OSError("second close failed")

    def check_exit(*args):
        first.close.assert_called_once_with()
        second.close.assert_called_once_with()

    factory.return_value.__exit__.side_effect = check_exit
    with pytest.raises(OSError) as caught:
        play(original, key=b"original", container_factory=factory)

    assert caught.value is error
    factory.return_value.__exit__.assert_called_once()
    container.logs.assert_not_called()


def test_streamed_source_compares_initial_snapshot(original, monkeypatch):
    factory = MagicMock()
    container = factory.return_value.__enter__.return_value
    players = [Mock(), Mock()]
    container.client.side_effect = players
    container.log_key = b"fresh"

    def export(directory):
        original.write_text("source replaced after playback")
        episode(Path(directory) / "episode-test.jsonl", b"fresh")

    container.logs.side_effect = export
    monkeypatch.setattr("eval.replay.read_log", Mock(side_effect=AssertionError("eager source read")))
    assert replay_verified(original, b"original", container_factory=factory) == "REPLAY-SAME"
    for player in players:
        player._call.assert_called_once_with("end_turn")


def test_mutable_source_is_still_rechecked_after_playback(original):
    entries = read_log(original)
    factory = MagicMock()
    container = factory.return_value.__enter__.return_value
    container.client.side_effect = [Mock(), Mock()]
    container.log_key = b"fresh"

    def export(directory):
        entries[1]["args"]["max_ticks"] = 1
        episode(Path(directory) / "episode-test.jsonl", b"fresh")

    container.logs.side_effect = export
    with pytest.raises(ValueError, match="REPLAY-DIFF: invalid log"):
        replay_verified(entries, b"original", container_factory=factory)


@pytest.mark.parametrize("from_file", [False, True])
def test_streamed_export_must_be_signed_by_fresh_container(original, monkeypatch, from_file):
    entries = original if from_file else read_log(original)
    factory = MagicMock()
    container = factory.return_value.__enter__.return_value
    container.client.side_effect = [Mock(), Mock()]
    container.log_key = b"fresh"

    def export(directory):
        # Matching slices, but signed with the original key instead of the fresh one.
        episode(Path(directory) / "episode-test.jsonl", b"original")

    container.logs.side_effect = export
    monkeypatch.setattr("eval.replay.read_log", Mock(side_effect=AssertionError("eager export read")))
    with pytest.raises(ValueError, match="REPLAY-DIFF: invalid log"):
        replay_verified(entries, b"original", container_factory=factory)
    factory.return_value.__exit__.assert_called_once()


@pytest.mark.parametrize("count", [0, 1, 2])
def test_requires_one_canonical_episode_across_export_tree(original, count):
    factory = MagicMock()
    container = factory.return_value.__enter__.return_value
    container.client.side_effect = [Mock(), Mock()]
    container.log_key = b"fresh"

    def export(directory):
        root = Path(directory)
        (root / "debug.jsonl").write_text("not a referee log")
        for index in range(count):
            folder = root / str(index)
            folder.mkdir()
            episode(folder / "episode-test.jsonl", b"fresh")

    container.logs.side_effect = export
    if count == 1:
        assert replay_verified(original, b"original", container_factory=factory) == "REPLAY-SAME"
    else:
        with pytest.raises(ValueError, match="expected exactly one canonical log"):
            replay_verified(original, b"original", container_factory=factory)
    container.logs.assert_called_once()
    factory.return_value.__exit__.assert_called_once()
