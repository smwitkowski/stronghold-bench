import subprocess
import sys
from pathlib import Path

import pytest

from bridge import memory
from bridge.referee import MatchReferee


@pytest.mark.parametrize(("directory", "prefix"), [(".", "bridge."), ("bridge", "")])
def test_referee_loads_memory_only_when_needed(directory, prefix):
    # Use a fresh interpreter: pytest already imported bridge.memory during collection.
    root = Path(__file__).resolve().parents[1]
    script = """
import importlib, sys
sys.path.insert(0, sys.argv[1])
prefix = sys.argv[2]
referee = importlib.import_module(prefix + "referee")
assert "memory" not in sys.modules and "bridge.memory" not in sys.modules
match = referee.MatchReferee.__new__(referee.MatchReferee)
match.game = object()
assert match._summary_counters(1) == {"tax": 0, "bribes": 0, "delivered": 0, "kills": 0}
assert prefix + "memory" in sys.modules
"""
    subprocess.run([sys.executable, "-I", "-c", script, str(root / directory), prefix], check=True)


def test_army_and_siege_values_ignore_dead_and_uncrewed():
    units = [dict(owner=1, hp=10, type=22), dict(owner=1, hp=1, type=39, crew=2),
             dict(owner=1, hp=1, type=40, crew=0), dict(owner=1, hp=1, type=5),
             dict(owner=2, hp=1, type=28), dict(owner=1, hp=0, type=28)]
    assert memory.army_values(units, 1) == (267, 240)


def test_fort_hp_weighted_and_self_removal(monkeypatch):
    assert memory.fort_building_value(dict(type="round_tower", hp=50, max_hp=100)) == 280
    r = MatchReferee.__new__(MatchReferee)
    r.game = type("Game", (), {"pid": 1, "bt_names": {}})()
    r.keeps = {1: (0, 0), 2: (1, 1)}
    r._fort_peak = {1: 300, 2: 0}
    r._fort_self_removed = {1: 0, 2: 0}
    r._was_enclosed = {1: False, 2: False}
    r._forts = {1: {("wall", 1, 2): 7, ("building", 4, 8): 140}, 2: {}}
    monkeypatch.setattr(memory, "Terrain", lambda pid: None)
    monkeypatch.setattr(memory, "buildings", lambda *args: [])
    monkeypatch.setattr(memory, "fort_snapshot", lambda *args: ({1: {}, 2: {}}, {1: True, 2: False}))
    r._update_forts({1: {("wall", 1, 2), ("building", 4, 8)}, 2: set()})
    assert r._fort_self_removed[1] == 147
    assert r._fort_peak[1] == 300 and r._was_enclosed[1]


def test_match_summary_uses_deltas_and_only_live_units(monkeypatch):
    r = MatchReferee.__new__(MatchReferee)
    r.game = type("Game", (), {"pid": 1})()
    r.lord_uids = {1: 10, 2: 20}
    r.start_health = {1: 100, 2: 120}
    r._summary_baseline = {p: {"tax": 10, "bribes": 5, "delivered": 20, "kills": 4} for p in (1, 2)}
    r._summary_counters = lambda p: {"tax": 30, "bribes": 8, "delivered": 25, "kills": 9}
    r._forts = {1: {("wall", 1, 1): 7}, 2: {}}
    r._fort_peak, r._fort_self_removed = {1: 30, 2: 0}, {1: 5, 2: 0}
    r._enclosed, r._was_enclosed = {1: False, 2: False}, {1: True, 2: False}
    monkeypatch.setattr(memory, "units", lambda pid: [{"uid": 10, "owner": 1, "hp": 50, "type": 55}])
    monkeypatch.setattr(memory, "read_state", lambda pid, p: {"stock": {"gold": -1, "wood": 12, "stone": 10}, "population": 9, "popularity": 80})
    wood_res, stone_res = memory.GOODS["wood"], memory.GOODS["stone"]
    tradeable = {
        memory.TRADEABLE + 4 * (8 if wood_res == 7 else wood_res): 1,
        memory.TRADEABLE + 4 * (8 if stone_res == 7 else stone_res): 0,
    }
    prices = {
        memory.PRICES + 8 * wood_res + 4: 10,   # 10g per lot of 5 -> (12 * 10) // 5 = 24
        memory.PRICES + 8 * stone_res + 4: 35,  # untradeable -> 0
    }
    monkeypatch.setattr(memory, "i32", lambda pid, address: tradeable.get(address, prices.get(address, 0)))
    result = r._match_summary()
    assert result["1"] == {"lord_hp": 50, "lord_max_hp": 100, "army_gold": 0, "siege_gold": 0,
                           "kill_points": 5, "fort_gold": 7, "fort_damage_taken": 18,
                           "enclosed": False, "was_enclosed": True, "gold": 0, "stock_sell_gold": 24,
                           "tax_net": 17, "food_delivered": 5, "population": 9, "popularity": 80}
    assert result["2"]["lord_hp"] == 0


def test_enclosure_uses_walls_not_keep_as_boundary(monkeypatch):
    class Terrain:
        row_start = [0, 5, 10, 15, 20]
        row_lo = [0, 5, 10, 15, 20]
        row_hi = [5, 10, 15, 20, 25]
        logic = [0] * 25
        building = [0] * 25
        def tile(self, x, y):
            return y * 5 + x if 0 <= x < 5 and 0 <= y < 5 else None
    terrain = Terrain()
    for x, y in ((2, 1), (1, 2), (3, 2), (2, 3)):
        terrain.logic[y * 5 + x] = memory.L_WALL
    monkeypatch.setattr(memory, "MAP_SIDE", 5)
    monkeypatch.setattr(memory, "N_TILES", 25)
    monkeypatch.setattr(memory, "read_bytes", lambda *args: bytes(25))
    forts, enclosed = memory.fort_snapshot(1, terrain, [], {1: (2, 2), 2: (0, 0)})
    assert sum(forts[1].values()) == 28
    assert enclosed == {1: True, 2: False}
    terrain.logic[2 * 5 + 3] = 0
    assert not memory.fort_snapshot(1, terrain, [], {1: (2, 2), 2: (0, 0)})[1][1]


def test_counter_fallback_for_unavailable_hooks(monkeypatch):
    r = MatchReferee.__new__(MatchReferee)
    r.game = type("Game", (), {"pid": 1})()
    def unavailable(*args):
        raise AttributeError("unavailable")
    for name in ("tax_receipts", "bribes_paid", "delivered", "i32"):
        monkeypatch.setattr(memory, name, unavailable)
    assert r._summary_counters(1) == {"tax": 0, "bribes": 0, "delivered": 0, "kills": 0}
