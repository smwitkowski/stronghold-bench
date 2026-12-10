"""Offline regressions for paused match order settlement."""
import pytest
from bridge.game import Game, ReservationOverlay
from bridge.errors import GameError
from bridge.referee import MatchReferee


def test_scenario_filters_building_enums_without_mutating_defaults():
    from bridge.commands import openai_tools
    def enum(tools, name):
        return next(t["function"]["parameters"]["properties"]["building"]["enum"]
                    for t in tools if t["function"]["name"] == name)
    limited = openai_tools({"mvm": {"allowed_buildings": ["hovel"]}}, llm=True)
    assert enum(limited, "build") == ["hovel"]
    assert "hunters_post" not in enum(limited, "find_sites")
    assert "catapult" in enum(limited, "find_sites")
    assert "hunters_post" in enum(openai_tools(), "build")


def test_multiple_sales_settle_when_totals_match(monkeypatch):
    game = Game.__new__(Game)
    game.pid = 1
    game._mvm_paused = True
    game._pending = []; game._pending_demolish = []; game._pending_walls = []
    game._buildings_snapshot = []; game._toggle_overlay = {}
    game._snapshot_stock = lambda: None
    game._mvm_trade_before = [{}, {33: 4}, {33: 30}]
    receipts = [{}, {}]
    game._mvm_trade_pending = [dict(direction=1, player=1, resource=1, good="wood", qty=-10,
                                    lots=1, receipt=r) for r in receipts]
    events = []
    game._emit = lambda kind, **data: events.append((kind, data))
    monkeypatch.setattr("bridge.game.trade_counters", lambda pid: [{}, {33: 6}, {33: 50}])
    game._resolve_pending()
    assert receipts == [{"completed": 1, "lots": 1, "sold_qty": 10}] * 2
    assert not events


def test_buy_checks_room_across_queued_orders(monkeypatch):
    import bridge.game as module
    game = Game.__new__(Game)
    game.pid = 1; game._mvm_paused = True; game.realtime = False
    game.finished = False; game.rt_runout = False; game.game_over = None
    game._check_budget = lambda: None
    game._check_buildings = lambda **kwargs: [{"owner": 1, "type": "stockpile"}]
    game._check_stock = lambda player: {"gold": 1000}
    game._room = lambda player, resource: 10
    game._mvm_trade_pending = []
    game.reservations = ReservationOverlay(); game._reserved = game.reservations.resources
    game._queue_command = lambda *a, **k: None
    game._reserve_stock = lambda *a, **k: None
    monkeypatch.setattr(module, "i32", lambda *args: 1)
    game.trade("wood", 10)
    with pytest.raises(GameError, match="storage room"):
        game.trade("wood", 5)


def test_referee_marks_refused_build_and_demolition(tmp_path):
    class Fake:
        tick = 0; budget = 100; events = []; keeps = {1: (10, 10), 2: (90, 90)}
        def __init__(self):
            self.events = []; self._pending = []; self._pending_demolish = []; self._pending_walls = []
        def build(self, building, x, y, player=1):
            self._pending.append((building, x, y, player)); return {}
        def demolish(self, building_id, player=1):
            self._pending_demolish.append((building_id, 88, "hovel")); return {}
        def state(self, player): return {"tick": self.tick}
        def match_result(self): return None
        def flush_deferred_effects(self): pass
        def advance_observed(self, ticks, observe):
            self.tick += ticks
            for item in self._pending + self._pending_demolish:
                order = self._mvm_pending_orders[id(item)]
                self.events.append({"type": "build_refused" if len(item) == 4 else "demolish_refused",
                                    "player": order[0], "_order": order, "reason": "rejected"})
    game = Fake()
    ref = MatchReferee(game, {"slice_ticks": 10}, 1, b"key", tmp_path)
    try:
        ref.call(1, "build", {"building": "hovel", "x": 10, "y": 10})
        ref.call(1, "demolish", {"building_id": 7})
        with ref.condition:
            ref._resolve()
        result = ref.results[0, 1]
        assert [r["ok"] for r in result["results"]] == [False, False]
        assert all(r["error"] == "rejected" for r in result["results"])
        assert all("_order" not in event for event in result["events"])
    finally:
        ref.log.close()
