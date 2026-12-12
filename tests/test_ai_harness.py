"""Offline unit tests for Phase 1 (harness fixes), Phase 2 (4-loop SDK bots), and Phase 3 (native AIC)."""
from types import SimpleNamespace
import pytest

from bridge import aic, commands, game as game_module, memory, world
from bridge.errors import GameError
from bridge.referee import MatchReferee
from bridge.view import Camera, redact_state
from env.bots import BotConfig, StrongholdBot, PRESETS
from env.opponents import make_opponent
from env.rewards import potential
from env.verifiers_env import discover_scenarios, CPU_SCENARIOS, PVP_SCENARIOS


def _grid_camera(center=(50, 50)):
    at = {(y, x): (x, y) for y in range(100) for x in range(100)}
    return Camera({v: k for k, v in at.items()}, at, center)


# ---- Phase 1: Harness Fixes ----

def test_redact_state_preserves_unit_groups_and_lord_hp_over_cap():
    cam = _grid_camera((50, 50))
    own = [{"id": 1, "owner": 1, "type": "lord", "x": 10, "y": 10, "hp": 40, "max_hp": 100}]
    own += [{"id": i, "owner": 1, "type": "archer", "x": 16, "y": 16, "hp": 10} for i in range(2, 62)]
    own += [{"id": i, "owner": 1, "type": "swordsman", "x": 40, "y": 40, "hp": 20} for i in range(62, 112)]
    res = redact_state({"units": own, "lord_alive": True, "gold": 500}, 1, cam, [], [], {}, set())
    assert res["units"] == []
    assert res["unit_count"] == 111
    assert res["lord_hp"] == 40 and res["lord_max_hp"] == 100
    groups = {g["type"]: g for g in res["unit_groups"]}
    assert groups["archer"]["count"] == 60
    assert groups["archer"]["unit_ids"] == list(range(2, 62))
    assert groups["swordsman"]["count"] == 50
    assert potential(res, 1) == pytest.approx(0.1 * 0.4 + 0.05 + 0.025)


def test_camera_walls_reports_enemy_walls_and_stairs():
    cam = _grid_camera((50, 50))
    logic = [0] * 10000
    building = [0] * 10000
    owners = bytearray(10000)
    # tile (50, 50) -> enemy player 2 wall (owner byte = 1)
    logic[50 * 100 + 50] = memory.L_WALL
    owners[50 * 100 + 50] = 1
    # tile (51, 50) -> enemy player 2 stairs
    logic[50 * 100 + 51] = memory.L_WALL | memory.L_STAIRS
    owners[50 * 100 + 51] = 1
    # tile (52, 50) -> own player 1 wall (must be excluded)
    logic[50 * 100 + 52] = memory.L_WALL
    owners[50 * 100 + 52] = 0
    terrain = SimpleNamespace(tile=lambda x, y: y * 100 + x, logic=logic, building=building)
    assert cam.walls(terrain, owners, player=1) == [[50, 50, 2, "wall"], [51, 50, 2, "stairs"]]


def test_referee_multi_front_seen_regions(tmp_path, monkeypatch):
    class StubGame:
        tick = 0
        budget = 1000
        events = []
        unit_names = {22: "archer", 55: "lord"}
        bt_names = {60: "keep"}
        keeps = {1: (10, 10), 2: (90, 90)}
        def __init__(self):
            self.pid = 999
        def state(self, player=1):
            return {"tick": 0, "units": [], "buildings": [], "stock": {k: 0 for k in memory.FOODS}}
        def attack(self, unit_ids, target_id=None, building_id=None, player=1):
            return {"ok": True, "target_id": target_id}
        def flush_deferred_effects(self): pass
        def advance_observed(self, n, obs): self.tick += n

    fake_units = [
        {"id": 10, "owner": 1, "type": 22, "x": 10, "y": 10, "hp": 50, "uid": 10},
        {"id": 20, "owner": 2, "type": 22, "x": 12, "y": 12, "hp": 50, "uid": 20},
        {"id": 30, "owner": 2, "type": 55, "x": 85, "y": 85, "hp": 100, "uid": 30},
    ]
    fake_buildings = [
        {"id": 1, "type": "keep", "owner": 1, "x": 10, "y": 10, "hp": 0, "max_hp": 0, "uid": 1},
        {"id": 2, "type": "keep", "owner": 2, "x": 90, "y": 90, "hp": 0, "max_hp": 0, "uid": 2},
    ]
    monkeypatch.setattr(memory, "ui_write", lambda *a, **k: None)
    monkeypatch.setattr(memory, "i32", lambda *a, **k: 1)
    monkeypatch.setattr(memory, "Terrain", lambda pid: SimpleNamespace(tile=lambda x, y: None, building=[], logic=[]))
    monkeypatch.setattr(memory, "buildings", lambda *a, **k: fake_buildings)
    monkeypatch.setattr(memory, "fort_snapshot", lambda *a, **k: ({1: {}, 2: {}}, {1: False, 2: False}))
    monkeypatch.setattr(memory, "units", lambda *a, **k: fake_units)
    monkeypatch.setattr(world, "units", lambda *a, **k: fake_units)
    monkeypatch.setattr(world, "lord_alive", lambda *a, **k: True)
    monkeypatch.setattr(memory, "read_state", lambda *a, **k: {"stock": {f: 10 for f in memory.FOODS}})
    monkeypatch.setattr(memory, "lord", lambda *a, **k: {"hp": 100})
    monkeypatch.setattr(Camera, "from_game", classmethod(lambda cls, g, c: _grid_camera(c)))

    ref = MatchReferee(StubGame(), {"slice_ticks": 200, "alert_min_ticks": 100}, 1, b"k" * 16, tmp_path)
    # Look at enemy base, then look back home: both targets should be attackable in the same turn.
    ref.call(1, "look", {"x": 85, "y": 85})
    ref.call(1, "look", {"x": 12, "y": 12})
    ref._validate_order(1, "attack", {"unit_ids": [10], "target_id": 30})
    ref._validate_order(1, "attack", {"unit_ids": [10], "target_id": 20})
    # After turn resolves, old seen regions reset so distant target 30 is no longer visible.
    ref._reset_seen_regions()
    with pytest.raises(GameError, match="visible enemy unit"):
        ref._validate_order(1, "attack", {"unit_ids": [10], "target_id": 30})


def _wall_game():
    game = game_module.Game.__new__(game_module.Game)
    game.pid = 1
    game.finished = False
    game.rt_runout = False
    game.game_over = False
    game.budget = 100
    game.start_tick = 0
    game.realtime = False
    game.level = 5
    game.view_version = 2
    game.wall_kinds = {"wall": 25, "low_wall": 46, "stairs": 27, "crenel": 26}
    game._mvm_paused = True
    game._pending_walls = []
    game._wall_carry = {1: 0, 2: 0}
    game._wall_sim = {}
    game._stock_snapshot = {1: {"stone": 20}}
    game._reserved = {1: {}}
    game._trade_credits = {1: {}}
    game._pending = []
    game._pending_demolish = []
    queued = []
    game._queue_command = lambda *a, **k: queued.append(a)
    game._check_budget = lambda: None
    game._taken = lambda: {}

    class Terrain:
        logic = [0] * 10000
        def tile(self, x, y): return y * 100 + x
        def free(self, i): return i != 103  # block (3, 1)

    game._terrain_snapshot = Terrain()
    return game, queued


def test_build_wall_partial_splits_around_blocker():
    game, queued = _wall_game()
    res = game.build_wall(1, 1, 5, 1, kind="wall", partial=True, player=1)
    assert res["tiles"] == 4
    assert res["segments"] == [[1, 1, 2, 1], [4, 1, 5, 1]]
    assert res["skipped"] == [[3, 1]]
    assert [cmd[-1] for cmd in queued] == [40, 38]
    assert res["stone"] == -2
    commands.validate("build_wall", {"x1": 1, "y1": 1, "x2": 5, "y2": 1, "partial": True})


def test_build_wall_carries_quarters_between_partial_and_full_lines():
    game, queued = _wall_game()
    partial = game.build_wall(1, 1, 4, 1, kind="low_wall", partial=True)
    assert partial["stone"] == 0
    assert game._wall_sim[1] == (2, 20, 3)
    full = game.build_wall(1, 2, 1, 2, kind="low_wall")
    assert [cmd[-1] for cmd in queued] == [40, 38, 39]
    assert full["stone"] == -1
    assert game._reserved[1] == {"stone": 1}
    assert game._wall_sim[1] == (3, 19, 0)


def test_build_wall_checks_all_segments_before_queueing():
    game, queued = _wall_game()
    game._stock_snapshot[1]["stone"] = 1
    with pytest.raises(game_module.RealGameError, match="4 tiles of wall cost 2 stone; you have 1"):
        game.build_wall(1, 1, 5, 1, partial=True)
    assert not queued and not game._pending_walls and not game._wall_sim
    assert not game._reserved[1]


# ---- Phase 2: Modular 4-Loop SDK Bots ----

def test_stronghold_bot_presets_and_four_loops():
    for name in ("hybrid", "rat_sdk", "snake_sdk", "pig_sdk"):
        bot = make_opponent(name, player=1)
        assert isinstance(bot, StrongholdBot)
        assert bot.config == PRESETS[name]

    calls = []
    class FakeSDKGame:
        def state(self):
            return {
                "tick": 200, "gold": 1200, "popularity": 42, "population": 12, "housing": 12,
                "tax": 3, "rations": "normal", "idle_peasants": 6, "peace_ticks_left": 0,
                "order_cap": 12, "orders_remaining": 12,
                "stock": {"apples": 50, "wood": 120, "stone": 100},
                "buildings": [
                    {"id": 1, "type": "keep", "x": 20, "y": 20, "hp": 0, "max_hp": 0},
                    {"id": 2, "type": "lookout_tower", "x": 15, "y": 15, "hp": 50, "max_hp": 100},
                    {"id": 3, "type": "mercenary_post", "x": 25, "y": 25, "hp": 100, "max_hp": 100},
                    {"id": 4, "type": "engineers_guild", "x": 28, "y": 25, "hp": 100, "max_hp": 100},
                ],
                "units": [],
                "unit_groups": [
                    {"type": "arabian_swordsman", "count": 26, "x": 22, "y": 22, "unit_ids": list(range(100, 126))},
                    {"type": "engineer", "count": 2, "x": 24, "y": 24, "unit_ids": [200, 201]},
                ],
                "minimap": [[80, 80, 2]],
                "enemy": {"buildings": [], "walls": [[78, 78, 2, "wall"]]},
            }
        def find_sites(self, building, limit=1, near_x=None, near_y=None):
            return [{"x": 26, "y": 26}]
        def look(self, x, y):
            calls.append(("look", x, y))
            return {
                "units": [{"id": 999, "owner": 2, "type": "lord", "x": 80, "y": 80}],
                "enemy": {"walls": [[78, 78, 2, "wall"]]},
            }
        def __getattr__(self, name):
            def fn(*args, **kwargs):
                calls.append((name, args, kwargs))
                return {"queued": True}
            return fn

    bot = make_opponent("hybrid", player=1)
    bot.resolved({"results": [], "events": [{"type": "order_stalled", "target_id": 999}]})
    # Turn 0: tax/rations + repair + economy + castle ring fills the 12-order budget cleanly
    bot.step(FakeSDKGame())
    names_t0 = [c[0] for c in calls]
    assert "set_tax" in names_t0
    assert "repair" in names_t0
    assert "build_wall" in names_t0
    assert bot.accepted <= 12

    # Turn 1: with ring already built, remaining budget reaches siege & wall attack
    calls.clear()
    bot.step(FakeSDKGame())
    names_t1 = [c[0] for c in calls]
    assert "build_siege" in names_t1
    assert "attack_wall" in names_t1


# ---- Phase 3: Native AIC Overrides & Dynamic Scenarios ----

def test_aic_table_offsets_and_override():
    assert len(aic.AIC_FIELDS) == 169
    # Verified against Stronghold Crusader.exe:
    # 0x004CAD65 (TargetChoice = +0x2A0) and 0x004D3B41 (RecruitInterval = +0x164)
    assert aic.aic_address("rat", "TargetChoice") == memory.AI_PERSONALITIES + 676 + 0x2A0
    assert aic.aic_address("snake", "RecruitInterval") == memory.AI_PERSONALITIES + 2 * 676 + 0x164
    assert aic.resolve_aic_value("SiegeEngine1", "Catapult") == 0x27
    assert aic.resolve_aic_value("TargetChoice", "Gold") == 0
    assert aic.resolve_aic_value("OuterPatrolGroupsMove", True) == 1

    writes = {}
    applied = aic.apply_aic_override(
        pid=123,
        overrides={"AttForceBase": 35, "SiegeEngine1": "Catapult", "TargetChoice": "Player"},
        ai_slot="rat",
        writer=lambda addr, val: writes.__setitem__(addr, val),
    )
    assert applied == {"AttForceBase": 35, "SiegeEngine1": 0x27, "TargetChoice": 4}
    assert writes[aic.aic_address(1, "AttForceBase")] == 35
    with pytest.raises(ValueError):
        aic.resolve_aic_value("NotAField", 1)
    with pytest.raises(ValueError):
        aic.resolve_aic_value("SiegeEngine1", "LaserCannon")


def test_dynamic_scenario_discovery():
    found = discover_scenarios()
    assert "cpu-rat" in found and "pvp-ltn-fast" in found
    assert "cpu-rat" in CPU_SCENARIOS
    assert "pvp-ltn-fast" in PVP_SCENARIOS
