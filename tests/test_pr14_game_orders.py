import pytest

import bridge.game as module


def game_with_units(types, monkeypatch):
    game = module.Game.__new__(module.Game)
    game.pid, game.level, game.allies = 1, 2, set()
    game.finished, game.rt_runout, game.game_over = False, False, None
    game._slice_attacks = []
    game._check_budget = lambda: None
    game._own_army = lambda ids, player: {i: {"type": types[i], "x": 1, "y": 2} for i in ids}
    game._campaign_lord = lambda *args, **kwargs: None
    game._select = lambda ids, player: 42
    game._wall_owner = lambda tile: 2
    game._drop_orders = lambda ids: None
    game._note_order = lambda *args: None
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
