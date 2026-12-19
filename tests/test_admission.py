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
        return ref.call(player, cmd, args)
    except GameError as exc:
        return str(exc)


def wait_ready(ref, player):
    deadline = time.monotonic() + 5
    while player not in ref.ready:
        assert time.monotonic() < deadline
        time.sleep(0.001)


def read(ref):
    return [json.loads(line) for line in ref.log.path.read_text().splitlines()]


def end_both(ref):
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = {p: pool.submit(ref.call, p, "end_turn", {}) for p in (1, 2)}
        return {p: f.result(timeout=5) for p, f in futures.items()}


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
        return {"accepted": True, "target": target_id}


def attack(target):
    return {"unit_ids": [5], "target_id": target}


def early_end(directory, end_first, **kwargs):
    """Astra's case on a 200-tick slice: seat 2 queues three orders; seat 1 queues one and ends with max_ticks=1, either
    before or after seat 2's third order. Returns seat 2's replies, both seats' end_turn payloads, flushes and the log."""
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
            payloads = {1: ended.result(timeout=5), 2: last.result(timeout=5)}
    finally:
        ref.log.close()
    assert all(r["ticks_run"] == 1 for r in payloads.values())
    return replies, payloads, game.flushed, read(ref)


def test_early_end_hint_does_not_change_the_other_seats_cap(tmp_path):
    early, early_payloads, early_flushed, early_log = early_end(tmp_path / "early", True)
    late, late_payloads, late_flushed, late_log = early_end(tmp_path / "late", False)
    assert early == late == [{"queued": True, "queue_order": 0}, {"queued": True, "queue_order": 1},
                             {"queued": True, "queue_order": 0}, {"queued": True, "queue_order": 2}]
    assert early_payloads == late_payloads  # the complete public payload of both seats
    assert [r["result"]["target"] for r in early_payloads[2]["results"]] == [1, 2, 3]
    assert early_flushed == late_flushed
    assert exec_rows(early_log) == exec_rows(late_log)
    slices = [[{k: row[k] for k in ("tick", "ticks_run", "fingerprint")} for row in log if row["kind"] == "slice"] for log in (early_log, late_log)]
    assert slices[0] == slices[1]


def test_public_results_do_not_carry_arrival_order(tmp_path):
    """Seat-local queue positions only: the global input_seq (a log position) stays in the signed rows."""
    payloads, logs = [], []
    for i, order in enumerate(([(1, 9), (2, 1), (2, 2)], [(2, 1), (2, 2), (1, 9)])):
        ref = MatchReferee(OrderGame(), {}, 1, b"k", tmp_path / str(i))
        try:
            for player, target in order:
                ref.call(player, "attack", attack(target))
            payloads.append(end_both(ref))
        finally:
            ref.log.close()
        logs.append(read(ref))
    assert payloads[0] == payloads[1]
    assert payloads[0][2]["results"] == [{"ok": True, "result": {"accepted": True, "target": t}, "cmd": "attack", "queue_order": q}
                                         for q, t in enumerate((1, 2))]
    seqs = [[row["input_seq"] for row in log if row["kind"] == "command" and row["player"] == 2] for log in logs]
    assert seqs[0] != seqs[1]  # the signed join key still records arrival


def test_state_reports_the_slice_open_cap_after_an_early_end(tmp_path):
    ref = MatchReferee(OrderGame(), {}, 1, b"k", tmp_path)
    try:
        assert ref._order_cap() == 12
        ref.hints[1] = 1  # what an early end_turn(max_ticks=1) records
        assert ref._order_cap() == 12
    finally:
        ref.log.close()


def test_arrival_admission_keeps_the_live_hint_cap_for_legacy_replay(tmp_path):
    early, _, _, early_log = early_end(tmp_path / "early", True, admission="arrival")
    late, _, _, _ = early_end(tmp_path / "late", False, admission="arrival")
    assert early[3] == "order cap exceeded" and late[3] == {"queued": True, "queue_order": 2}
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
    _, _, _, log = early_end(tmp_path / "original", True, admission=admission)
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


# 2. Placement claims, through the real placement methods, EffectBuffer.flush and dispatch arguments

KEEPS = {1: (100, 200), 2: (300, 200)}  # bisector x=200
SHIELD = {"engineer_ids": [1], "engine": "portable_shield", "x": 140, "y": 200}  # deep in seat 1's half, after peace
MIDLINE_WALL = {"x1": 200, "y1": 190, "x2": 200, "y2": 194}  # on the bisector: in both seats' halves


def wall(y1, y2=None, **kw):
    return {"x1": 200, "y1": y1, "x2": 200, "y2": y1 if y2 is None else y2, **kw}


class ClaimGame(PausedGame):
    """The paused fixture with a 400x400 map, real flush and a recorded dispatch boundary."""
    view_version = 2
    wall_kinds = module.G5_WALL_KINDS

    def __init__(self):
        super().__init__()
        self._wall_carry = {1: 0, 2: 0}
        t = self._terrain_snapshot
        t.tile = lambda x, y: y * 400 + x if 0 <= x < 400 and 0 <= y < 400 else None
        t.logic, t.height = [0] * 160000, [0] * 160000
        self._toggle_overlay = {}
        self.events, self.dispatched = [], []

    def _engineers(self, unit_ids, player=1):
        pass

    def match_result(self):
        return None

    def state(self, player=1):
        return {"tick": self.tick, "pending": sorted(map(str, self._pending + self._pending_walls))}

    def advance_observed(self, ticks, observe):
        self.tick += ticks
        observe()
        self._pending.clear()  # what _resolve_pending and the next snapshot do once time has moved
        self._pending_walls.clear()
        self._reserved.clear()
        self._wall_sim = {}


def play(directory, monkeypatch, turns, fault=None, crenel=None, memory=None, **kwargs):
    """turns: per slice, the (seat, cmd, args) submits in arrival order. Returns each seat's replies in its own order,
    both seats' end_turn payloads, the calls that reached the dispatch boundary per slice, and the signed log."""
    game = ClaimGame()
    def dispatch(name):
        def record(*args, pid=None, player=None, **kw):
            if fault is not None and player == fault:
                raise RuntimeError("dispatch fault")
            args = tuple(a.resolve() if isinstance(a, module._DeferredSelection) else a for a in args)
            game.dispatched.append((name, player, args))
        return record
    monkeypatch.setattr(module, "queue_command", dispatch("queue_command"))
    monkeypatch.setattr(module, "build", dispatch("build"))
    monkeypatch.setattr(module, "set_tax", dispatch("set_tax"))
    monkeypatch.setattr(module, "select", lambda ids, pid=None, player=1: ("selected", tuple(ids)))
    monkeypatch.setattr(module, "i32", lambda pid, addr: (memory or {}).get(addr, 0))
    monkeypatch.setattr(module, "game_refuses", lambda *args, **kw: None)
    monkeypatch.setattr(module, "game_call", lambda *args, **kw: 1)
    monkeypatch.setattr(module, "open", mock_open(read_data=struct.pack("<5i", 0, 0, 0, 0, 5)), raising=False)
    for x, y in crenel or ():
        game._terrain_snapshot.logic[y * 400 + x] = module.L_WALL
    ref = MatchReferee(game, {}, 1, b"k", directory, **kwargs)
    ref.keeps = KEEPS
    ref._observation = lambda player: None
    ref._alerts = lambda *args, **kw: []
    game.pid = 0
    replies, payloads, dispatched = [], [], []
    try:
        for arrivals in turns:
            seat_replies = {1: [], 2: []}
            for player, cmd, args in arrivals:
                seat_replies[player].append(submit(ref, player, cmd, args))
            replies.append(seat_replies)
            game.dispatched = []
            try:
                payloads.append(end_both(ref))
            except GameError as exc:
                payloads.append(str(exc))
            dispatched.append(game.dispatched)
    finally:
        ref.log.close()
    return replies, payloads, dispatched, read(ref)


def contested(slice_number, first):
    return f"contested: seat {first} has priority on slice {slice_number} and claimed a tile of it"


def refused_events(log):
    return [{k: row[k] for k in ("player", "building", "x", "y", "reason")} for row in log if row.get("type") == "build_refused"]


def both_orders(tmp_path, monkeypatch, turns, **kwargs):
    """Play each slice with all of seat 1's submits first, then with all of seat 2's first (each seat's own order
    kept); assert everything public and signed agrees."""
    runs = [play(tmp_path / f"seat{first}", monkeypatch, [sorted(t, key=lambda o: o[0] != first) for t in turns], **kwargs)
            for first in (1, 2)]
    (replies, payloads, dispatched, log), (replies2, payloads2, dispatched2, log2) = runs
    assert replies == replies2
    assert payloads == payloads2
    assert dispatched == dispatched2
    assert exec_rows(log) == exec_rows(log2)
    assert refused_events(log) == refused_events(log2)
    assert [r["fingerprint"] for r in log if r["kind"] == "slice"] == [r["fingerprint"] for r in log2 if r["kind"] == "slice"]
    return runs[0]


@pytest.mark.parametrize("cmd, args", [("build_siege", SHIELD), ("build_wall", MIDLINE_WALL)], ids=["post-peace-siege", "midline-wall"])
def test_contested_claims_are_decided_by_slice_priority_not_arrival(tmp_path, monkeypatch, cmd, args):
    turn = [(1, cmd, args), (2, cmd, args)]
    replies, payloads, dispatched, log = both_orders(tmp_path, monkeypatch, [turn, turn])
    queued = [{"queued": True, "queue_order": 0}]
    assert replies == [{1: queued, 2: queued}] * 2  # both provisionally accepted at submit
    for number, (winner, loser) in enumerate(((1, 2), (2, 1))):
        won, lost = payloads[number][winner]["results"], payloads[number][loser]["results"]
        assert [(r["ok"], r.get("error")) for r in won] == [(True, None)]
        assert [(r["ok"], r.get("error")) for r in lost] == [(False, contested(number, winner))]
        assert [e["player"] for e in payloads[number][loser]["events"] if e["type"] == "build_refused"] == [loser]
        assert payloads[number][winner]["events"] == []
        assert {player for _, player, _ in dispatched[number]} == {winner}  # the loser's effects never reach the game
    rows = {(r["slice"], r["player"]): r["flush_index"] for r in exec_rows(log)}
    assert rows == {(0, 1): 0, (0, 2): None, (1, 2): 0, (1, 1): None}


def test_own_claims_still_block_the_same_seat(tmp_path, monkeypatch):
    replies, payloads, _, _ = play(tmp_path, monkeypatch, [[(1, "build_siege", SHIELD), (1, "build_siege", SHIELD)]])
    assert replies[0][1][1].startswith("cannot place a portable_shield tent at (140,200): tile (140,200) is taken")
    assert [r["ok"] for r in payloads[0][1]["results"]] == [True]


def test_a_contest_leaves_no_trace_on_the_losing_seats_surviving_orders(tmp_path, monkeypatch):
    """Astra's High 1: seat 2 (8 stone, no carry) loses (200,190) to seat 1, then its wall at (200,210) must cost and
    dispatch exactly what it would have had seat 2 never asked for (200,190)."""
    contest = [(1, "build_wall", wall(190)), (2, "build_wall", wall(190)), (2, "build_wall", wall(210))]
    control = [(1, "build_wall", wall(190)), (2, "build_wall", wall(210))]
    _, payloads, dispatched, _ = both_orders(tmp_path / "contest", monkeypatch, [contest])
    _, control_payloads, control_dispatched, _ = play(tmp_path / "control", monkeypatch, [control])
    survivor = payloads[0][2]["results"][1]
    assert survivor["ok"] is True and survivor["result"] == control_payloads[0][2]["results"][0]["result"]
    assert survivor["result"]["stone"] == 0
    assert [d for d in dispatched[0] if d[1] == 2] == [d for d in control_dispatched[0] if d[1] == 2]
    assert [d for d in dispatched[0] if d[1] == 2][-1][2][-1] == 16  # the stone allowance sent with the wall


def test_a_rerun_that_reaches_a_won_tile_is_contested_too(tmp_path, monkeypatch):
    """Seat 2's partial wall skipped (200,191) only because its own lost claim held it. Re-run without that claim, the
    line covers the tile seat 1 won, so it loses whole as well, exactly as if seat 2 had never sent the first order."""
    turn = [(1, "build_wall", wall(191)), (2, "build_wall", wall(191)), (2, "build_wall", wall(190, 192, partial=True))]
    _, payloads, dispatched, log = both_orders(tmp_path, monkeypatch, [turn])
    assert [(r["ok"], r.get("error")) for r in payloads[0][2]["results"]] == [(False, contested(0, 1))] * 2
    assert {player for _, player, _ in dispatched[0]} == {1}
    assert [e["player"] for e in refused_events(log)] == [2, 2]


def test_a_contest_survives_a_dispatch_fault(tmp_path, monkeypatch):
    """Astra's Medium 5: seat 2 lost the wall before the flush. Seat 1's dispatch then faults: the match ends with that
    error, but seat 2's exec row keeps the contest and the signed log has its build_refused event exactly once."""
    _, payloads, _, log = play(tmp_path, monkeypatch, [[(1, "build_wall", MIDLINE_WALL), (2, "build_wall", MIDLINE_WALL)]], fault=1)
    assert payloads == ["match over: {'error': 'dispatch fault'}"]
    rows = {r["player"]: r for r in exec_rows(log)}
    assert (rows[1]["error"], rows[1]["flush_index"]) == ("dispatch fault", 0)
    assert (rows[2]["error"], rows[2]["flush_index"]) == (contested(0, 1), None)
    assert refused_events(log) == [{"player": 2, "building": "wall", "x": 200, "y": 190, "reason": contested(0, 1)}]
    assert [r["outcome"] for r in log if r["kind"] == "match_end"] == [{"error": "dispatch fault"}]


def test_crenels_over_existing_wall_are_not_claims(tmp_path, monkeypatch):
    """Astra's Medium 6: (200,190) is already wall. Seat 1's two zero-tile crenel lines there lay nothing, so they
    must not beat seat 2's crenel line whose only new tile is (200,191)."""
    turn = [(1, "build_wall", wall(190, kind="crenel")), (1, "build_wall", wall(190, kind="crenel")),
            (2, "build_wall", wall(190, 191, kind="crenel"))]
    _, payloads, dispatched, log = both_orders(tmp_path, monkeypatch, [turn], crenel=[(200, 190)])
    assert [r["ok"] for p in (1, 2) for r in payloads[0][p]["results"]] == [True, True, True]
    assert payloads[0][2]["results"][0]["result"]["tiles"] == 1 and refused_events(log) == []
    assert {player for _, player, _ in dispatched[0]} == {1, 2}


STONE = module.GOODS["stone"]
STONE_MARKET = {module.TRADEABLE + 4 * STONE: 1, module.PRICES + 8 * STONE + 4: 5, module.MARKET_ID + module.STRIDE: 1}  # seat 2's


def test_a_sale_the_rerun_invalidates_fails_and_the_turn_goes_on(tmp_path, monkeypatch):
    """Astra's High 1a: seat 2 (8 stone) queues a partial wall on y=190-197 (4 stone reserved), sells the other 4 (all
    its unreserved stock below 5) and sets tax 2. Once the wall loses (200,190), the sale no longer sells all remaining
    stock: it fails with a null flush index and no settlement, and the tax still runs and is logged."""
    turn = [(1, "build_wall", wall(190)), (2, "build_wall", wall(190, 197, partial=True)),
            (2, "trade", {"good": "stone", "qty": -4}), (2, "set_tax", {"level": 2})]
    replies, payloads, dispatched, log = both_orders(tmp_path / "contest", monkeypatch, [turn], memory=STONE_MARKET)
    assert replies[0][2][1]["queued"] is True  # the sale was valid at submit
    results = payloads[0][2]["results"]
    assert [(r["cmd"], r["ok"]) for r in results] == [("build_wall", False), ("trade", False), ("set_tax", True)]
    assert results[0]["error"] == contested(0, 1) and results[1]["result"] is None
    assert results[1]["error"].startswith("refused when re-run after a contest: qty must be a multiple of 5")
    assert results[2]["result"] == {"tax": 2} and payloads[0][2]["match_over"] is None
    rows = [(r["player"], r["cmd"], r["ok"], r["flush_index"]) for r in exec_rows(log)]
    assert rows == [(1, "build_wall", True, 0), (2, "build_wall", False, None), (2, "trade", False, None), (2, "set_tax", True, 1)]
    assert [d[1] for d in dispatched[0]].count(2) == 1  # the tax only
    _, control, control_dispatched, _ = play(tmp_path / "control", monkeypatch, [[(1, "build_wall", wall(190)), (2, "set_tax", {"level": 2})]],
                                             memory=STONE_MARKET)
    assert [d for d in dispatched[0] if d[1] == 2] == [d for d in control_dispatched[0] if d[1] == 2]


def test_a_failure_on_an_intermediate_pass_is_not_final(tmp_path, monkeypatch):
    """Astra's High 1b: seat 2 queues a tent at (200,190) (lost), a partial wall on y=190-193 (one tile beside the tent)
    and a 15-tile wall on y=210-224. Without the tent the partial line grows to 4 tiles (2 stone) and the 15-tile wall
    briefly lacks stone, but the grown line loses (200,190) too. The final pass must match the control without both."""
    tent = {"engineer_ids": [1], "engine": "portable_shield", "x": 200, "y": 190}
    turn = [(1, "build_wall", wall(190)), (2, "build_siege", tent), (2, "build_wall", wall(190, 193, partial=True)),
            (2, "build_wall", wall(210, 224))]
    _, payloads, dispatched, log = both_orders(tmp_path / "contest", monkeypatch, [turn])
    results = payloads[0][2]["results"]
    assert [(r["ok"], r.get("error")) for r in results] == [(False, contested(0, 1))] * 2 + [(True, None)]
    _, control, control_dispatched, control_log = play(tmp_path / "control", monkeypatch, [[(1, "build_wall", wall(190)), (2, "build_wall", wall(210, 224))]])
    assert results[2]["result"] == control[0][2]["results"][0]["result"]
    assert [d for d in dispatched[0] if d[1] == 2] == [d for d in control_dispatched[0] if d[1] == 2]
    assert [d for d in dispatched[0] if d[1] == 2][-1][2][-1] == 16
    assert json.dumps(results[2]["result"]).count('"stone": -7') == 1
    flush = {(r["player"], r["queue_order"]): r["flush_index"] for r in exec_rows(log)}
    assert flush == {(1, 0): 0, (2, 0): None, (2, 1): None, (2, 2): 1}


def test_survivors_keep_their_input_order_under_the_arrival_flush(tmp_path, monkeypatch):
    """Astra's Medium 1c: admission by-slice with flush_order "arrival". Seat 2's wall at (200,210) arrived first and
    survives seat 1's win at (200,190), so it still dispatches first, as in the control without the lost order."""
    def run(name, turn):
        _, _, dispatched, log = play(tmp_path / name, monkeypatch, [turn], flush_order="arrival")
        return [d[1] for d in dispatched[0]], {(r["player"], r["queue_order"]): r["flush_index"] for r in exec_rows(log)}
    order, flush = run("contest", [(2, "build_wall", wall(210)), (2, "build_wall", wall(190)), (1, "build_wall", wall(190))])
    control_order, control_flush = run("control", [(2, "build_wall", wall(210)), (1, "build_wall", wall(190))])
    assert order == control_order and order[0] == 2
    assert flush == {(2, 0): 0, (2, 1): None, (1, 0): 1} and control_flush == {(2, 0): 0, (1, 0): 1}


@pytest.mark.parametrize("cmd, args", [("build_siege", SHIELD), ("build_wall", MIDLINE_WALL)], ids=["post-peace-siege", "midline-wall"])
def test_arrival_admission_keeps_first_come_claims_for_legacy_replay(tmp_path, monkeypatch, cmd, args):
    for first in (1, 2):
        replies, payloads, _, log = play(tmp_path / str(first), monkeypatch, [[(first, cmd, args), (3 - first, cmd, args)]], admission="arrival")
        assert replies[0][first] == [{"queued": True, "queue_order": 0}] and "is taken by a " in replies[0][3 - first][0]
        assert [r["ok"] for r in payloads[0][first]["results"]] == [True] and payloads[0][3 - first]["results"] == []
        assert log[0]["admission"] == "arrival" and refused_events(log) == []


def test_discard_keeps_the_deferred_effects_alias():
    buffer = EffectBuffer()
    alias = buffer.effects
    buffer.tag = (2, 7)
    buffer.append(print)
    buffer.discard(lambda tag: tag is not None and tag[0] == 2)
    assert buffer.effects is alias and alias == []


# 4. Bots: a queued placement is provisional

def resolve_contested(bot, contested_name):
    """Resolve the bot's pending orders, with the first `contested_name` order refused as contested."""
    results, hit = [], False
    for name in bot.pending:
        lost = name == contested_name and not hit
        hit |= lost
        results.append({"ok": False, "error": contested(0, 2)} if lost else {"ok": True})
    assert hit
    bot.resolved({"results": results, "events": []})


def test_siege_bot_frees_the_crew_of_a_contested_tent():
    from tests.test_siege_bot import FakeGame
    from env.opponents import make_opponent
    game, bot = FakeGame(), make_opponent("siege", player=1)
    bot.step(game)
    assert bot.tent_crews == {"battering_ram": {1, 2, 3, 4}}
    resolve_contested(bot, "build_siege")
    assert bot.tent_crews == {} and "battering_ram" not in bot.tent_turn
    game.calls.clear()
    bot.step(game)  # retries at once with the same free engineers, not 8 turns later
    assert ("build_siege", [1, 2, 3, 4], "battering_ram", 16, 16) in game.calls


def test_siege_bot_searches_again_after_a_contested_building():
    from tests.test_siege_bot import FakeGame
    from env.opponents import make_opponent
    game, bot = FakeGame(), make_opponent("siege", player=1)
    game.data["buildings"] = [b for b in game.data["buildings"] if b["type"] != "market"]
    bot.step(game)
    assert ("build", "market", 16, 16) in game.calls and "market" in bot.site_retry
    resolve_contested(bot, "build")
    assert "market" not in bot.site_retry


def test_ring_is_tried_again_when_a_side_is_contested():
    from env.bots.config import SNAKE_SDK
    from env.bots.stronghold_bot import StrongholdBot
    class Game:
        def find_sites(self, *args, **kwargs): return []
        def build_wall(self, *args, **kwargs): return {"queued": True}
    bot = StrongholdBot(SNAKE_SDK, player=1)
    bot._builder_step(Game(), {"buildings": [{"type": "keep", "x": 50, "y": 50}], "stock": {}, "population": 0, "housing": 10}, {"x": 50, "y": 50})
    assert bot._ring_attempted and bot.pending.count("build_wall") == 4
    resolve_contested(bot, "build_wall")
    assert not bot._ring_attempted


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


@pytest.mark.parametrize("legacy", [True, False])
@pytest.mark.parametrize("capture", [True, False])
def test_replay_point_read_before_and_after_introduction(tmp_path, monkeypatch, legacy, capture):
    from types import SimpleNamespace
    from bridge.commands import SPECS
    from eval.replay import _play_slices, compare, replay

    def referee(name):
        game = OrderGame()
        game.keeps = KEEPS
        return MatchReferee(game, {"ai_seat": 2}, 1, b"k", tmp_path / name)

    original = referee("original")
    fresh = referee("fresh")
    with closing(original.log), closing(fresh.log):
        with monkeypatch.context() as m:
            if legacy:
                m.delitem(SPECS, "nearest_legal_point")
            result = submit(original, 1, "nearest_legal_point", {"x": 201, "y": 200})
            assert result == ("unknown command: nearest_legal_point" if legacy else {"x": 200, "y": 200})
        original.call(1, "end_turn", {})
        rows = read(original)
        player = Seat(fresh, 1)
        if capture:
            player.close = lambda: None
            player.state = lambda: fresh.game.state(player=1)
            _play_slices(rows, rows[0], [r for r in rows if r["kind"] == "slice"],
                         SimpleNamespace(client=lambda seat: player), lambda entry, states: None)
        else:
            replay(rows, {1: player}, b"k")
        current = read(fresh)
        assert any(r["kind"] == "input" and r["cmd"] == "nearest_legal_point" for r in current)
        assert not any(r["kind"] in ("submission", "command") for r in current)
        assert compare(rows, current, b"k") == "REPLAY-SAME"
