"""Cross-seat flush order does not depend on which seat's submit took the referee lock first.

Root cause (pvp-ltn-fast match 1, 7 of 26 runs off the main trajectory): both seats' accepted orders share one
EffectBuffer, flushed once before time moves, and it used to flush in lock-arrival order. Submits below are made one
at a time from the test thread, which is exactly what the lock does to two concurrent bots."""
import json
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing

import pytest

from bridge.game import EffectBuffer
from bridge.referee import Log, MatchReferee


class Game:
    """Each order buffers two effects (a selection and a command), like a real attack, so per-seat order shows."""
    def __init__(self):
        self.tick, self.budget, self.events = 0, 1000, []
        self.effect_buffer = EffectBuffer()
        self.flushed = []

    def state(self, *, player):
        return {"player": player, "tick": self.tick}

    def match_result(self):
        return None

    def flush_deferred_effects(self):
        self.effect_buffer.flush()

    def advance_observed(self, ticks, observe):
        self.tick += ticks
        observe()

    def _order(self, player, name):
        self.effect_buffer.append(self.flushed.append, (player, name, "select"))
        self.effect_buffer.append(self.flushed.append, (player, name, "command"))
        return {"accepted": True}

    def attack(self, unit_ids, target_id, *, player):
        return self._order(player, f"attack {target_id}")

    def build(self, building, x, y, *, player):
        return self._order(player, f"build {building}")


ATTACK = (1, "attack", {"unit_ids": [5], "target_id": 7})
BUILD = (2, "build", {"building": "woodcutter", "x": 146, "y": 206})


def play(directory, turns, **referee_kwargs):
    """Submit each turn's orders in the given (arrival) order, end both turns concurrently; return flushes and log."""
    game = Game()
    ref = MatchReferee(game, {}, 1, b"secret", directory, **referee_kwargs)
    flushes = []
    try:
        for arrivals in turns:
            for player, cmd, args in arrivals:
                ref.call(player, cmd, args)
            with ThreadPoolExecutor(max_workers=2) as pool:
                for future in [pool.submit(ref.call, p, "end_turn", {}) for p in (1, 2)]:
                    future.result(timeout=5)
            flushes.append(list(game.flushed))
            game.flushed.clear()
    finally:
        ref.log.close()
    return flushes, [json.loads(line) for line in ref.log.path.read_text().splitlines()]


def exec_rows(log):
    # input_seq is the log position of the input row, so it differs with arrival order by construction.
    return [{k: v for k, v in row.items() if k not in ("seq", "prev", "mac", "input_seq")}
            for row in log if row["kind"] == "command" and row.get("stage") == "exec"]


@pytest.mark.parametrize("turn", range(2))
def test_both_arrival_orders_flush_and_log_identically(tmp_path, turn):
    """The ltn-fast case: Rush's attack and Turtle's woodcutter, in either arrival order, at both slice parities."""
    first, first_log = play(tmp_path / "a", [[ATTACK, BUILD]] * (turn + 1))
    second, second_log = play(tmp_path / "b", [[BUILD, ATTACK]] * (turn + 1))
    assert first == second
    assert exec_rows(first_log) == exec_rows(second_log)
    assert sorted(row["flush_index"] for row in exec_rows(first_log) if row["slice"] == turn) == [0, 1]


def test_seat_one_goes_first_on_even_slices_and_seat_two_on_odd(tmp_path):
    flushes, log = play(tmp_path, [[ATTACK, BUILD]] * 4)
    assert [[seat for seat, _, step in flush if step == "command"] for flush in flushes] == [[1, 2], [2, 1], [1, 2], [2, 1]]
    first_by_slice = {row["slice"]: row["player"] for row in exec_rows(log) if row["flush_index"] == 0}
    assert first_by_slice == {0: 1, 1: 2, 2: 1, 3: 2}


def test_each_seats_own_submission_order_is_kept(tmp_path):
    turn = [(1, "attack", {"unit_ids": [5], "target_id": 7}), (2, "build", {"building": "woodcutter", "x": 1, "y": 1}),
            (1, "attack", {"unit_ids": [5], "target_id": 8}), (2, "build", {"building": "quarry", "x": 2, "y": 2})]
    flushes, log = play(tmp_path, [turn, turn])
    seat1 = [(1, "attack 7", "select"), (1, "attack 7", "command"), (1, "attack 8", "select"), (1, "attack 8", "command")]
    seat2 = [(2, "build woodcutter", "select"), (2, "build woodcutter", "command"),
             (2, "build quarry", "select"), (2, "build quarry", "command")]
    assert flushes == [seat1 + seat2, seat2 + seat1]
    index = {(row["slice"], row["player"], row["queue_order"]): row["flush_index"] for row in exec_rows(log)}
    assert [index[1, 2, 0], index[1, 2, 1], index[1, 1, 0], index[1, 1, 1]] == [0, 1, 2, 3]


def test_start_record_stamps_the_rule(tmp_path):
    from bridge.referee import FLUSH_ORDER
    assert FLUSH_ORDER == "alternate-by-slice"
    _, log = play(tmp_path, [[ATTACK]])
    assert log[0]["kind"] == "start" and log[0]["flush_order"] == "alternate-by-slice"


def test_arrival_rule_still_flushes_in_arrival_order_for_legacy_replays(tmp_path):
    flushes, log = play(tmp_path, [[BUILD, ATTACK], [ATTACK, BUILD]], flush_order="arrival")
    assert [[seat for seat, _, step in flush if step == "command"] for flush in flushes] == [[2, 1], [1, 2]]
    assert log[0]["flush_order"] == "arrival"
    assert {row["slice"]: row["player"] for row in exec_rows(log) if row["flush_index"] == 0} == {0: 2, 1: 1}
    with pytest.raises(ValueError, match="flush_order"):
        MatchReferee(Game(), {}, 1, b"secret", tmp_path, flush_order="seat-1-first")


def test_untagged_effects_flush_first():
    buffer, seen = EffectBuffer(), []
    buffer.tag = (2, 3)
    buffer.append(seen.append, "seat 2")
    buffer.tag = None
    buffer.append(seen.append, "setup")
    buffer.tag = (1, 4)
    buffer.append(seen.append, "seat 1")
    buffer.order_by_seat((1, 2))
    buffer.flush()
    assert seen == ["setup", "seat 1", "seat 2"]


def signed(path, key, start):
    with closing(Log(path, key)) as log:
        log.write("start", scenario={}, seed=1, tick=0, scenario_name="pvp", scenario_sha256="s", **start)
        log.write("slice", slice=0, tick=10, ticks_run=10, fingerprint="f", match_over=None)
    return path


def test_unstamped_logs_replay_under_arrival_order(tmp_path):
    from eval.replay import compare, replay_verified
    legacy = signed(tmp_path / "legacy", b"k", {})
    assert compare(legacy, signed(tmp_path / "arrival", b"k", {"flush_order": "arrival"}), b"k") == "REPLAY-SAME"
    with pytest.raises(ValueError, match="REPLAY-DIFF: start flush_order"):
        compare(legacy, signed(tmp_path / "new", b"k", {"flush_order": "alternate-by-slice"}), b"k")

    asked = []
    class Container:
        def __init__(self, scenario, seed, **kwargs):
            asked.append(kwargs.get("flush_order"))
            raise RuntimeError("stop before docker")
    for start in ({}, {"flush_order": "alternate-by-slice"}):
        with pytest.raises(RuntimeError, match="stop before docker"):
            replay_verified(str(signed(tmp_path / f"r{len(asked)}", b"k", start)), b"k", container_factory=Container)
    assert asked == ["arrival", "alternate-by-slice"]


def test_container_forwards_the_rule_to_the_bridge(monkeypatch):
    from env import container as module
    commands = []
    def run(command, **kwargs):
        commands.append(command)
        raise RuntimeError("no docker")
    monkeypatch.setattr(module.subprocess, "run", run)
    with pytest.raises(RuntimeError):
        module.BridgeContainer("pvp-ltn-fast", 1, flush_order="arrival").start()
    assert "BENCH_FLUSH_ORDER=arrival" in commands[0]


def test_failed_flush_indexes_only_attempted_orders(tmp_path):
    """Seat 1's first effect fails: its order was attempted (index 0); seat 2's never ran, so it has no position."""
    game = Game()
    def broken(*args):
        raise RuntimeError("mailbox timeout")
    game.attack = lambda unit_ids, target_id, *, player: game.effect_buffer.append(broken) or {"accepted": True}
    ref = MatchReferee(game, {}, 1, b"secret", tmp_path)
    try:
        ref.call(*BUILD)
        ref.call(*ATTACK)
        with ThreadPoolExecutor(max_workers=2) as pool:
            for future in [pool.submit(ref.call, p, "end_turn", {}) for p in (1, 2)]:
                with pytest.raises(Exception):
                    future.result(timeout=5)
    finally:
        ref.log.close()
    log = [json.loads(line) for line in ref.log.path.read_text().splitlines()]
    rows = {row["player"]: row for row in exec_rows(log)}
    assert rows[1]["ok"] is False and rows[1]["flush_index"] == 0
    assert rows[2]["ok"] is False and rows[2]["flush_index"] is None
    assert game.flushed == []


def stamped_episode(path, key, rule):
    with closing(Log(path, key)) as log:
        log.write("start", scenario={}, seed=1, tick=0, scenario_name="pvp-ltn-fast", scenario_sha256="s", flush_order=rule)
        for seat in (1, 2):
            log.write("input", player=seat, slice=0, cmd="end_turn", args={})
        log.write("slice", slice=0, tick=10, ticks_run=10, fingerprint="f", match_over=None)
    return path


class IgnoringBridge:
    """A bridge that takes the requested rule but runs another one, as an older image ignores BENCH_FLUSH_ORDER."""
    def __init__(self, health, calls):
        self.reply, self.calls = health, calls

    def __call__(self, scenario, seed, **kwargs):
        self.calls.append(("container", kwargs.get("flush_order")))
        return self

    def __enter__(self): return self
    def __exit__(self, *args): pass

    def client(self, seat):
        bridge = self
        class Player:
            def health(self): return bridge.reply
            def _call(self, cmd, **args): bridge.calls.append((seat, cmd)); return {}
            def state(self): return {"units": [], "buildings": []}
            def close(self): pass
        return Player()


@pytest.mark.parametrize("rule, health", [
    ("alternate-by-slice", {"ok": True}),                              # older image: no field, so arrival
    ("alternate-by-slice", {"ok": True, "flush_order": "arrival"}),
    ("arrival", {"ok": True, "flush_order": "alternate-by-slice"}),
])
def test_watch_and_frame_export_refuse_a_bridge_on_another_rule(tmp_path, rule, health):
    from eval import replay_viewer
    from eval.replay import replay_watch
    path = stamped_episode(tmp_path / "episode-x.jsonl", b"k", rule)
    calls, shown = [], []
    with pytest.raises(ValueError, match="REPLAY-DIFF: bridge flush_order"):
        replay_watch(path, key=b"k", container_factory=IgnoringBridge(health, calls), on_slice=lambda *a: shown.append(a))
    out = tmp_path / "frames.replay.jsonl"
    with pytest.raises(ValueError, match="REPLAY-DIFF: bridge flush_order"):
        replay_viewer.capture_frames(path, out, key=b"k", container_factory=IgnoringBridge(health, calls))
    assert shown == [] and not out.exists()
    assert calls == [("container", rule)] * 2  # refused before any input reached the bridge


def test_watch_plays_when_the_bridge_runs_the_logged_rule(tmp_path):
    from eval.replay import replay_watch
    path = stamped_episode(tmp_path / "episode-x.jsonl", b"k", "alternate-by-slice")
    calls, shown = [], []
    replay_watch(path, key=b"k", container_factory=IgnoringBridge({"ok": True, "flush_order": "alternate-by-slice"}, calls),
                 on_slice=lambda entry, states: shown.append(entry["slice"]))
    assert shown == [0]
    with pytest.raises(ValueError, match="unknown flush_order"):
        replay_watch(stamped_episode(tmp_path / "episode-y.jsonl", b"k", "seat-1-first"), key=b"k",
                     container_factory=IgnoringBridge({"ok": True}, calls))


def test_health_reports_the_effective_rule(tmp_path):
    from starlette.testclient import TestClient
    from bridge.server import create_app
    ref = MatchReferee(Game(), {}, 1, b"secret", tmp_path, flush_order="arrival")
    try:
        with TestClient(create_app(ref, b"secret")) as client:
            assert client.get("/health").json()["flush_order"] == "arrival"
    finally:
        ref.log.close()


@pytest.mark.parametrize("health, match", [
    ({"ok": True}, "bridge flush_order 'arrival'"),                    # older image ignores the stamped rule
    ({"ok": True, "flush_order": "arrival"}, "bridge flush_order 'arrival'"),
    (None, "bridge health"), ([], "bridge health"), ({"ok": False}, "bridge health"),
])
def test_direct_replay_refuses_a_bridge_on_another_rule(tmp_path, health, match):
    from eval.replay import replay
    path = stamped_episode(tmp_path / "episode-x.jsonl", b"k", "alternate-by-slice")
    calls = []
    bridge = IgnoringBridge(health, calls)
    with pytest.raises(ValueError, match=match):
        replay(path, {1: bridge.client(1), 2: bridge.client(2)}, b"k")
    assert calls == []  # refused before any input reached the bridge


def test_unhealthy_reply_is_not_read_as_arrival(tmp_path):
    from eval.replay import replay_watch
    path = stamped_episode(tmp_path / "episode-x.jsonl", b"k", "arrival")
    for health in (None, [], {"ok": False}, {}):
        with pytest.raises(ValueError, match="bridge health"):
            replay_watch(path, key=b"k", container_factory=IgnoringBridge(health, []))
