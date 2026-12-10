import pytest

import bridge.game as module


def game_with_units(types, monkeypatch):
    game = module.Game.__new__(module.Game)
    game.pid, game.level, game.allies = 1, 2, set()
    game.finished, game.rt_runout, game.game_over = False, False, None
    game._slice_attacks = []
    game._check_budget = lambda: None
    game._own_army = lambda ids, player: {i: {"id": i, "type": types[i], "x": 1, "y": 2, "crew": 3} for i in ids}
    game._unit_short = lambda unit_id, offset: 20
    game._campaign_lord = lambda *args, **kwargs: None
    game._select = lambda ids, player: 42
    game._wall_owner = lambda tile: 2
    game._drop_orders = lambda ids: None
    game._note_order = lambda *args, **kwargs: None
    game.commands = []
    game._queue_command = lambda *args, **kwargs: game.commands.append(args)
    game._order = lambda *args, **kwargs: game.commands.append(args)
    class Terrain:
        def __init__(self, pid): self.logic = {9: module.L_WALL}
        def tile(self, x, y): return 9
    monkeypatch.setattr(module, "Terrain", Terrain)
    return game


def test_move_waypoints_precede_destination(monkeypatch):
    game = game_with_units({1: 5}, monkeypatch)
    result = game.move([1], 8, 9, [[2, 3], [4, 5]])
    assert result["markers"] == [[2, 3], [4, 5], [8, 9]]
    assert game.commands == [(module.MOVE, 42, 2, 3, -1, 1),
                             (module.MARKER, 42, 4, 5, 2),
                             (module.MARKER, 42, 8, 9, 3)]


def test_move_without_waypoints(monkeypatch):
    game = game_with_units({1: 5}, monkeypatch)
    game.move([1], 8, 9)
    assert game.commands == [(module.MOVE, 42, 8, 9, 0, 1)]


@pytest.mark.parametrize("unit_type", [22, 23, 70, 72, 74])
def test_wall_rejects_ranged_only(monkeypatch, unit_type):
    game = game_with_units({1: unit_type}, monkeypatch)
    with pytest.raises(module.RealGameError, match="ranged soldiers cannot damage stone walls"):
        game.attack_wall([1], 8, 9)
    assert game.commands == []


@pytest.mark.parametrize("types", [{1: 5}, {1: 40}, {1: 22, 2: 5}])
def test_wall_allows_melee_siege_and_mixed(monkeypatch, types):
    game = game_with_units(types, monkeypatch)
    game.attack_wall(list(types), 8, 9)
    assert game.commands == [(list(types), module.I_ATTACK_WALL, 9)]


def test_siege_order_guards(monkeypatch):
    game = game_with_units({1: 40}, monkeypatch)
    with pytest.raises(module.RealGameError, match="cannot move"):
        game.move([1], 8, 9)
    with pytest.raises(module.RealGameError, match="cannot move"):
        game.patrol([1], [[8, 9]])
    game = game_with_units({1: 39}, monkeypatch)
    game._unit_short = lambda unit_id, offset: 0
    with pytest.raises(module.RealGameError, match="ammunition"):
        game.attack_wall([1], 8, 9)
    assert not game.commands


def test_building_attack_guard_and_tracking(monkeypatch):
    game = game_with_units({1: 5}, monkeypatch)
    game.allies = set()
    building = {"id": 4, "uid": 44, "owner": 2, "type": "keep", "hp": 100}
    game._check_buildings = lambda: [building]
    with pytest.raises(module.RealGameError, match="keeps"):
        game.attack([1], building_id=4)
    building["type"] = "hovel"
    game.attack([1], building_id=4)
    assert game._slice_attacks == [{"player": 1, "building_id": 4, "target_hp": 100, "positions": {1: (1, 2)}}]
    game = game_with_units({1: module.UNIT_TYPE["engineer"]}, monkeypatch)
    game._check_buildings = lambda: [building]
    with pytest.raises(module.RealGameError, match="cannot attack buildings"):
        game.attack([1], building_id=4)


@pytest.mark.parametrize("types,crew,ammo,moving,allowed", [
    ({1: 40}, 3, 20, True, False),
    ({1: 41}, 2, 20, True, False),
    ({1: 61}, 2, 20, True, False),
    ({1: 39}, 0, 20, False, False),
    ({1: 39}, 2, 0, False, False),
    ({1: 39}, 2, 20, False, True),
    ({1: 39, 2: 5}, 0, 0, False, True),
    ({1: 40, 2: 5}, 3, 20, True, True),
])
def test_siege_capability_matrix(monkeypatch, types, crew, ammo, moving, allowed):
    game = game_with_units(types, monkeypatch)
    live = game._own_army(list(types), 1)
    for unit in live.values():
        unit["crew"] = crew
    game._unit_short = lambda uid, off: ammo
    if allowed:
        game._check_siege_orders(list(types), live, moving=moving)
    else:
        with pytest.raises(module.RealGameError):
            game._check_siege_orders(list(types), live, moving=moving)
