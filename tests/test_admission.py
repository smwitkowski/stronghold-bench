"""What a seat may queue in a slice does not depend on which seat's submit took the referee lock first.

Two submit-time races predate the fixed flush order (PR #38): an early end_turn with a small max_ticks hint lowered the
other seat's order cap mid-slice, and the second of two same-slice placement claims on one tile was refused at submit.
Admission "by-slice" fixes the cap at slice open and decides contested claims before the flush by slice priority.
Admission "arrival" (unstamped logs) keeps both old behaviours for replay."""
import json
import struct
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from unittest.mock import mock_open

import pytest

import bridge.game as module
from bridge.errors import GameError
from bridge.game import EffectBuffer
from bridge.referee import Log, MatchReferee
from tests.test_flush_order import IgnoringBridge, exec_rows, stamped_episode
from tests.test_paused_market import PausedGame


def submit(ref, player, cmd, args):
    try:
        ref.call(player, cmd, args)
        return "queued"
    except GameError as exc:
        return str(exc)


def wait_ready(ref, player):
    deadline = time.monotonic() + 5
    while player not in ref.ready:
        assert time.monotonic() < deadline
        time.sleep(0.001)


def read(ref):
    return [json.loads(line) for line in ref.log.path.read_text().splitlines()]


# 1. Order cap

class OrderGame:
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

    def attack(self, unit_ids, target_id, *, player):
        self.effect_buffer.append(self.flushed.append, (player, target_id))
        return {"accepted": True}


def attack(target):
    return {"unit_ids": [5], "target_id": target}


def early_end(directory, end_first, **kwargs):
    """Astra's case on a 200-tick slice: seat 2 queues three orders; seat 1 queues one and ends with max_ticks=1, either
    before or after seat 2's third order. Returns seat 2's replies, the flushed orders and the signed log."""
    game = OrderGame()
    ref = MatchReferee(game, {}, 1, b"k", directory, **kwargs)
    try:
        replies = [submit(ref, 2, "attack", attack(1)), submit(ref, 2, "attack", attack(2)), submit(ref, 1, "attack", attack(9))]
        with ThreadPoolExecutor(max_workers=2) as pool:
            if end_first:
                ended = pool.submit(ref.call, 1, "end_turn", {"max_ticks": 1})
                wait_ready(ref, 1)
                replies.append(submit(ref, 2, "attack", attack(3)))
            else:
                replies.append(submit(ref, 2, "attack", attack(3)))
                ended = pool.submit(ref.call, 1, "end_turn", {"max_ticks": 1})
            last = pool.submit(ref.call, 2, "end_turn", {})
            results = [ended.result(timeout=5), last.result(timeout=5)]
    finally:
        ref.log.close()
    assert all(r["ticks_run"] == 1 for r in results)
    return replies, game.flushed, read(ref)


def test_early_end_hint_does_not_change_the_other_seats_cap(tmp_path):
    early, early_flushed, early_log = early_end(tmp_path / "early", True)
    late, late_flushed, late_log = early_end(tmp_path / "late", False)
    assert early == late == ["queued"] * 4
    assert early_flushed == late_flushed
    assert exec_rows(early_log) == exec_rows(late_log)
    slices = [[{k: row[k] for k in ("tick", "ticks_run", "fingerprint")} for row in log if row["kind"] == "slice"] for log in (early_log, late_log)]
    assert slices[0] == slices[1]


def test_state_reports_the_slice_open_cap_after_an_early_end(tmp_path):
    ref = MatchReferee(OrderGame(), {}, 1, b"k", tmp_path)
    try:
        assert ref._order_cap() == 12
        ref.hints[1] = 1  # what an early end_turn(max_ticks=1) records
        assert ref._order_cap() == 12
    finally:
        ref.log.close()


def test_arrival_admission_keeps_the_live_hint_cap_for_legacy_replay(tmp_path):
    early, _, early_log = early_end(tmp_path / "early", True, admission="arrival")
    late, _, _ = early_end(tmp_path / "late", False, admission="arrival")
    assert early[3] == "order cap exceeded" and late[3] == "queued"
    assert early_log[0]["admission"] == "arrival"


class Seat:
    """A replay player backed by an in-process referee."""
    def __init__(self, ref, seat):
        self.ref, self.seat = ref, seat

    def health(self):
        return {"ok": True, "flush_order": self.ref.flush_order, "admission": self.ref.admission}

    def _call(self, cmd, **args):
        return self.ref.call(self.seat, cmd, args)


@pytest.mark.parametrize("admission, outcome", [("by-slice", "REPLAY-SAME"), ("arrival", "REPLAY-DIFF: expected refusal")])
def test_strict_replay_of_an_early_end_log(tmp_path, admission, outcome):
    """Replay sends both ends after every other input. Under by-slice that no longer changes what is accepted; an
    arrival log whose early end refused an order still cannot be replayed, as before."""
    from eval.replay import compare, replay
    _, _, log = early_end(tmp_path / "original", True, admission=admission)
    ref = MatchReferee(OrderGame(), {}, 1, b"k", tmp_path / "replay", admission=admission)
    try:
        if outcome == "REPLAY-SAME":
            replay(log, {1: Seat(ref, 1), 2: Seat(ref, 2)}, b"k")
            assert compare(log, read(ref), b"k") == "REPLAY-SAME"
        else:
            with pytest.raises(ValueError, match=outcome):
                replay(log, {1: Seat(ref, 1), 2: Seat(ref, 2)}, b"k")
    finally:
        ref.log.close()


# 2. Placement claims

KEEPS = {1: (100, 200), 2: (300, 200)}  # bisector x=200
SHIELD = {"engineer_ids": [1], "engine": "portable_shield", "x": 140, "y": 200}  # deep in seat 1's half, after peace
MIDLINE_WALL = {"x1": 200, "y1": 190, "x2": 200, "y2": 194}  # on the bisector: in both seats' halves


class ClaimGame(PausedGame):
    view_version = 2
    wall_kinds = module.G5_WALL_KINDS

    def __init__(self):
        super().__init__()
        self._wall_carry = {1: 0, 2: 0}
        self._terrain_snapshot.logic = [0]
        self.events, self.flushed = [], []

    def _engineers(self, unit_ids, player=1):
        pass

    def match_result(self):
        return None

    def state(self, player=1):
        return {"tick": self.tick, "pending": sorted(map(str, self._pending + self._pending_walls))}

    def flush_deferred_effects(self):
        self.flushed.append([tag[0] for *_, tag in self.effect_buffer.effects])
        self.effect_buffer.effects.clear()

    def advance_observed(self, ticks, observe):
        self.tick += ticks
        observe()
        self._pending.clear()  # what _resolve_pending and the next snapshot do once time has moved
        self._pending_walls.clear()
        self._reserved.clear()
        self._wall_sim = {}


def claims(directory, monkeypatch, cmd, args, slices, **kwargs):
    """Each slice, both seats claim the same tiles in the arrival order given; returns replies, flushes, results, log."""
    monkeypatch.setattr(module, "i32", lambda pid, addr: 0)
    monkeypatch.setattr(module, "game_refuses", lambda *args, **kw: None)
    monkeypatch.setattr(module, "open", mock_open(read_data=struct.pack("<5i", 0, 0, 0, 0, 5)), raising=False)
    game = ClaimGame()
    ref = MatchReferee(game, {}, 1, b"k", directory, **kwargs)
    ref.keeps = KEEPS
    ref._observation = lambda player: None
    ref._alerts = lambda *args, **kw: []
    game.pid = 0
    replies, results = [], []
    try:
        for arrivals in slices:
            replies.append({p: submit(ref, p, cmd, args) for p in arrivals})
            with ThreadPoolExecutor(max_workers=2) as pool:
                futures = {p: pool.submit(ref.call, p, "end_turn", {}) for p in (1, 2)}
                results.append({p: [(r["ok"], r.get("error")) for r in f.result(timeout=5)["results"]] for p, f in futures.items()})
    finally:
        ref.log.close()
    return replies, game.flushed, results, read(ref)


def refused_events(log):
    return [{k: row[k] for k in ("player", "building", "x", "y", "reason")} for row in log if row.get("type") == "build_refused"]


@pytest.mark.parametrize("cmd, args", [("build_siege", SHIELD), ("build_wall", MIDLINE_WALL)], ids=["post-peace-siege", "midline-wall"])
def test_contested_claims_are_decided_by_slice_priority_not_arrival(tmp_path, monkeypatch, cmd, args):
    runs = [claims(tmp_path / str(order), monkeypatch, cmd, args, [order, order]) for order in ((1, 2), (2, 1))]
    (replies, flushed, results, log), (replies2, flushed2, results2, log2) = runs
    assert replies == replies2 == [{1: "queued", 2: "queued"}] * 2  # both provisionally accepted at submit
    contested = lambda slice_number, first: f"contested: seat {first} has priority on slice {slice_number} and claimed a tile of it"
    assert results == results2 == [{1: [(True, None)], 2: [(False, contested(0, 1))]},
                                   {1: [(False, contested(1, 2))], 2: [(True, None)]}]
    assert flushed == flushed2 == [[1], [2]]  # the loser's effects never reach the game
    assert exec_rows(log) == exec_rows(log2)
    assert refused_events(log) == refused_events(log2) and [e["player"] for e in refused_events(log)] == [2, 1]
    fingerprints = [[row["fingerprint"] for row in run[3] if row["kind"] == "slice"] for run in runs]
    assert fingerprints[0] == fingerprints[1]


def test_own_claims_still_block_the_same_seat(tmp_path, monkeypatch):
    replies, _, results, _ = claims(tmp_path, monkeypatch, "build_siege", SHIELD, [(1, 1)])
    assert replies[0][1].startswith("cannot place a portable_shield tent at (140,200): tile (140,200) is taken")
    assert results == [{1: [(True, None)], 2: []}]


@pytest.mark.parametrize("cmd, args", [("build_siege", SHIELD), ("build_wall", MIDLINE_WALL)], ids=["post-peace-siege", "midline-wall"])
def test_arrival_admission_keeps_first_come_claims_for_legacy_replay(tmp_path, monkeypatch, cmd, args):
    for first in (1, 2):
        replies, _, results, log = claims(tmp_path / str(first), monkeypatch, cmd, args, [(first, 3 - first)], admission="arrival")
        assert replies[0][first] == "queued" and "is taken by a " in replies[0][3 - first]
        assert results[0][first] == [(True, None)] and results[0][3 - first] == []
        assert log[0]["admission"] == "arrival" and refused_events(log) == []


# 3. Stamp and replay

def test_start_record_stamps_the_rule_and_unknown_rules_are_refused(tmp_path):
    from bridge.referee import ADMISSION
    assert ADMISSION == "by-slice"
    ref = MatchReferee(OrderGame(), {}, 1, b"k", tmp_path)
    ref.log.close()
    assert read(ref)[0]["admission"] == "by-slice"
    with pytest.raises(ValueError, match="admission"):
        MatchReferee(OrderGame(), {}, 1, b"k", tmp_path, admission="first-come")


def signed(path, key, start):
    with closing(Log(path, key)) as log:
        log.write("start", scenario={}, seed=1, tick=0, scenario_name="pvp", scenario_sha256="s", **start)
        log.write("slice", slice=0, tick=10, ticks_run=10, fingerprint="f", match_over=None)
    return path


def test_unstamped_logs_replay_under_arrival_admission(tmp_path):
    from eval.replay import compare, replay_verified
    legacy = signed(tmp_path / "legacy", b"k", {})
    assert compare(legacy, signed(tmp_path / "arrival", b"k", {"admission": "arrival"}), b"k") == "REPLAY-SAME"
    with pytest.raises(ValueError, match="REPLAY-DIFF: start admission"):
        compare(legacy, signed(tmp_path / "new", b"k", {"admission": "by-slice"}), b"k")
    with pytest.raises(ValueError, match="REPLAY-DIFF: unknown admission"):
        compare(legacy, signed(tmp_path / "bad", b"k", {"admission": "first-come"}), b"k")

    asked = []
    class Container:
        def __init__(self, scenario, seed, **kwargs):
            asked.append(kwargs.get("admission"))
            raise RuntimeError("stop before docker")
    for start in ({}, {"admission": "by-slice"}):
        with pytest.raises(RuntimeError, match="stop before docker"):
            replay_verified(str(signed(tmp_path / f"r{len(asked)}", b"k", start)), b"k", container_factory=Container)
    assert asked == ["arrival", "by-slice"]


def test_container_forwards_the_rule_to_the_bridge(monkeypatch):
    from env import container as module
    commands = []
    def run(command, **kwargs):
        commands.append(command)
        raise RuntimeError("no docker")
    monkeypatch.setattr(module.subprocess, "run", run)
    with pytest.raises(RuntimeError):
        module.BridgeContainer("pvp-ltn-fast", 1, admission="arrival").start()
    assert "BENCH_ADMISSION=arrival" in commands[0]


def admission_episode(path, rule):
    stamped_episode(path, b"k", "alternate-by-slice")
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    path.unlink()
    with closing(Log(path, b"k")) as log:
        start = {k: v for k, v in rows[0].items() if k not in ("seq", "prev", "mac", "kind")}
        log.write("start", **start, **({"admission": rule} if rule else {}))
        for row in rows[1:]:
            log.write(row["kind"], **{k: v for k, v in row.items() if k not in ("seq", "prev", "mac", "kind")})
    return path


@pytest.mark.parametrize("rule, health", [
    ("by-slice", {"ok": True, "flush_order": "alternate-by-slice"}),                      # image before this change
    ("by-slice", {"ok": True, "flush_order": "alternate-by-slice", "admission": "arrival"}),
    (None, {"ok": True, "flush_order": "alternate-by-slice", "admission": "by-slice"}),  # unstamped log, new rule
])
def test_every_playback_route_refuses_a_bridge_on_another_admission(tmp_path, rule, health):
    from eval import replay_viewer
    from eval.replay import replay, replay_watch
    path = admission_episode(tmp_path / "episode-x.jsonl", rule)
    calls, shown = [], []
    with pytest.raises(ValueError, match="REPLAY-DIFF: bridge admission"):
        replay_watch(path, key=b"k", container_factory=IgnoringBridge(health, calls), on_slice=lambda *a: shown.append(a))
    out = tmp_path / "frames.replay.jsonl"
    with pytest.raises(ValueError, match="REPLAY-DIFF: bridge admission"):
        replay_viewer.capture_frames(path, out, key=b"k", container_factory=IgnoringBridge(health, calls))
    bridge = IgnoringBridge(health, calls)
    with pytest.raises(ValueError, match="REPLAY-DIFF: bridge admission"):
        replay(path, {1: bridge.client(1), 2: bridge.client(2)}, b"k")
    assert shown == [] and not out.exists()
    assert calls == [("container", "alternate-by-slice")] * 2  # refused before any input reached the bridge


def test_watch_plays_when_the_bridge_runs_the_logged_admission(tmp_path):
    from eval.replay import replay_watch
    path = admission_episode(tmp_path / "episode-x.jsonl", "by-slice")
    shown = []
    replay_watch(path, key=b"k", container_factory=IgnoringBridge({"ok": True, "flush_order": "alternate-by-slice", "admission": "by-slice"}, []),
                 on_slice=lambda entry, states: shown.append(entry["slice"]))
    assert shown == [0]


def test_health_reports_the_effective_rule(tmp_path):
    from starlette.testclient import TestClient
    from bridge.server import create_app
    ref = MatchReferee(OrderGame(), {}, 1, b"k", tmp_path, admission="arrival")
    try:
        assert TestClient(create_app(ref, b"k")).get("/health").json()["admission"] == "arrival"
    finally:
        ref.log.close()
