from bridge.referee import MatchReferee
from bridge.view import redact_event


def observation():
    return {"threats": {}, "enemies": {}, "lord": None, "units": {}, "buildings": {}, "food": 1, "engines": set()}


def test_remote_soldier_damage_does_not_alert_but_home_damage_does():
    old, now = observation(), observation()
    old["units"][(1, 1)] = {"id": 1, "type": 5, "x": 90, "y": 0, "hp": 10}
    now["units"][(1, 1)] = {**old["units"][(1, 1)], "hp": 9}
    keeps = {1: (0, 0), 2: (100, 0)}
    assert not MatchReferee._alerts(old, now, keeps=keeps, player=1)
    old["units"][(1, 1)]["x"] = 10
    assert MatchReferee._alerts(old, now, keeps=keeps, player=1) == ["Own soldier damaged: id 1 type tunneler"]


def test_self_demolished_building_is_not_alert():
    old, now = observation(), observation()
    old["buildings"][(2, 3)] = {"hp": 10}
    assert not MatchReferee._alerts(old, now, demolished={(2, 3)})
    assert MatchReferee._alerts(old, now) == ["Own building destroyed"]


def test_wall_stall_event_survives_redaction():
    event = {"type": "order_stalled", "player": 1, "x": 4, "y": 5, "units": [8], "reason": "unreachable_target"}
    assert redact_event(event, 1) == event
    assert redact_event(event, 2) is None


def test_small_sale_requires_all_unreserved_stock(monkeypatch):
    import pytest
    import bridge.game as module
    game = module.Game.__new__(module.Game)
    game.pid, game.budget, game.realtime = 1, None, False
    game.finished, game.rt_runout, game.game_over = False, False, None
    game._mvm_paused = True
    game._mvm_trade_pending, game._reserved = [], {}
    game._stock_snapshot = {1: {"wood": 3, "gold": 10}}
    monkeypatch.setattr(module, "i32", lambda *args: 1)
    queued = []
    game._queue_command = lambda *args, **kw: queued.append(args)
    with pytest.raises(module.RealGameError):
        game.trade("wood", -2)
    assert game.trade("wood", -3)["qty"] == -3
    assert len(queued) == 1
    with pytest.raises(module.RealGameError):
        game.trade("wood", -3)


def test_wall_attack_records_attacker_positions(monkeypatch):
    import bridge.game as module
    game = module.Game.__new__(module.Game)
    game.pid, game.budget, game.allies = 1, None, set()
    game.finished, game.rt_runout, game.game_over = False, False, None
    game._slice_attacks = []
    game._own_army = lambda ids, player: {7: {"x": 4, "y": 8, "type": 5}}
    game._wall_owner = lambda tile: 2
    game._order = lambda *args, **kwargs: None
    game._drop_orders = lambda ids: None
    class Terrain:
        def __init__(self, pid): self.logic = {9: module.L_WALL}
        def tile(self, x, y): return 9
    monkeypatch.setattr(module, "Terrain", Terrain)
    game.attack_wall([7], 11, 12)
    assert game._slice_attacks == [{"player": 1, "wall": (11, 12), "positions": {7: (4, 8)}}]


def test_lord_damage_remains_alert_regardless_of_location():
    old, now = observation(), observation()
    old["lord"], now["lord"] = {"hp": 10}, {"hp": 9}
    assert MatchReferee._alerts(old, now, keeps={1: (0, 0), 2: (100, 0)}, player=1) == ["Own lord damaged"]


def test_month_end_is_tagged_and_uses_each_seats_own_state(monkeypatch):
    import bridge.game as module
    game = module.Game.__new__(module.Game)
    game.pid, game._mvm_paused = 1, True
    game._last_food = {f: 0 for f in module.FOODS}
    game._last_eaten = {f: 0 for f in module.FOODS}
    game._last_tax, game._last_bribes, game._months_done = 0, 0, 0
    game.lord_died, game.enemy_lords_died = False, set()
    game.game_over, game.mission = None, None
    stocks = {p: {**{f: p for f in module.FOODS}, "gold": 100 * p} for p in (1, 2)}
    def state(pid, player=1):
        return {"stock": stocks[player], "popularity": player, "population": player, "rations": 0, "tax": 3, "tick": 800}
    monkeypatch.setattr(module, "read_state", state)
    monkeypatch.setattr(module, "delivered", lambda pid: {f: 0 for f in module.FOODS})
    monkeypatch.setattr(module, "eaten", lambda pid: {f: 0 for f in module.FOODS})
    monkeypatch.setattr(module, "tax_receipts", lambda pid: 0)
    monkeypatch.setattr(module, "bribes_paid", lambda pid: 0)
    game._watch = lambda: []
    game._armies = lambda live: ([], [])
    game._enemy_month = lambda live: {}
    events = []
    game._emit = lambda kind, **data: events.append((kind, data))
    game._close_month()
    assert [(kind, event["player"], event["gold"]) for kind, event in events] == [("month_end", 1, 100), ("month_end", 2, 200)]


def test_lord_deaths_emit_tagged_events(monkeypatch):
    import bridge.game as module
    game = module.Game.__new__(module.Game)
    game.pid, game.lord_uid, game.lord_died = 1, 11, False
    game.enemy_lords, game.enemy_lords_died = {2: 22}, set()
    game._mvm_paused, game._orders = True, []
    game.mission, game.skirmish, game.siege = None, False, None
    monkeypatch.setattr(module, "lord_alive", lambda *args, **kwargs: False)
    events = []
    game._emit = lambda kind, **data: events.append((kind, data))
    game._watch([])
    assert [(kind, data["player"]) for kind, data in events if kind == "lord_died"] == [("lord_died", 1), ("lord_died", 2)]


def test_stationary_wall_attack_emits_stalled_after_slice(monkeypatch):
    import bridge.game as module
    game = module.Game.__new__(module.Game)
    game.pid, game.start_tick, game.budget = 1, 0, None
    game.match_over, game.game_over = False, None
    game.finished, game.rt_runout = False, False
    game._mvm_paused = False
    game._slice_attacks = [{"player": 1, "wall": (11, 12), "positions": {7: (4, 8)}}]
    tick = [0]
    monkeypatch.setattr(module, "i32", lambda pid, address: tick[0])
    monkeypatch.setattr(module, "units", lambda pid: [{"id": 7, "hp": 10, "x": 4, "y": 8}])
    class Terrain:
        def __init__(self, pid): self.logic = {9: module.L_WALL}
        def tile(self, x, y): return 9
    monkeypatch.setattr(module, "Terrain", Terrain)
    game._run = lambda n: tick.__setitem__(0, tick[0] + n)
    game._resolve_pending = lambda: None
    events = []
    game._emit = lambda kind, **data: events.append((kind, data))
    game.advance_observed(1, lambda: False)
    assert events == [("order_stalled", {"player": 1, "reason": "unreachable_target", "x": 11, "y": 12, "units": [7]})]
    assert game._slice_attacks == []


def test_lord_in_units_produces_only_lord_damage_alert():
    from bridge import memory
    old, now = observation(), observation()
    old["lord"], now["lord"] = {"hp": 10}, {"hp": 9}
    old["units"][(1, 1)] = {"id": 1, "type": memory.UNIT_TYPE["lord"], "x": 0, "y": 0, "hp": 10}
    now["units"][(1, 1)] = {**old["units"][(1, 1)], "hp": 9}
    assert MatchReferee._alerts(old, now) == ["Own lord damaged"]


def test_entering_enemy_alert_uses_unit_name():
    old, now = observation(), observation()
    old["enemies"][(2, 1)] = {"id": 2, "type": 22, "x": 4, "y": 0}
    now["threats"][(2, 1)] = {**old["enemies"][(2, 1)], "x": 3}
    assert MatchReferee._alerts(old, now) == ["Enemy soldier entered territory: id 2 type archer"]


def test_stationary_building_attack_emits_stalled_after_slice(monkeypatch):
    import bridge.game as module
    game = module.Game.__new__(module.Game)
    game.pid, game.start_tick, game.budget = 1, 0, None
    game.match_over, game.game_over = False, None
    game.finished, game.rt_runout, game._mvm_paused = False, False, False
    game._slice_attacks = [{"player": 1, "building_id": 4, "target_hp": 100, "positions": {7: (4, 8)}}]
    tick = [0]
    monkeypatch.setattr(module, "i32", lambda pid, address: tick[0])
    monkeypatch.setattr(module, "units", lambda pid: [{"id": 7, "hp": 10, "x": 4, "y": 8}])
    game._check_buildings = lambda: [{"id": 4, "hp": 100}]
    game._run = lambda n: tick.__setitem__(0, tick[0] + n)
    game._resolve_pending = lambda: None
    events = []
    game._emit = lambda kind, **data: events.append((kind, data))
    game.advance_observed(1, lambda: False)
    assert events == [("order_stalled", {"player": 1, "reason": "unreachable_target", "building_id": 4, "units": [7]})]
