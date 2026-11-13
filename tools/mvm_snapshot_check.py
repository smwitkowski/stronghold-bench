#!/usr/bin/env python3
"""Offline checks of the MVM terrain snapshot; not a full determinism proof."""
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from bridge import real_game as rg


class SnapshotChecks(unittest.TestCase):
    def test_terrain_frozen_only_for_paused_mvm(self):
        game = rg.Game.__new__(rg.Game)
        game.pid, game.realtime, game._mvm_paused = 1, False, True
        game._stock = lambda player: {"gold": player}
        game.bt_names = {}
        snapshots = []
        def terrain(pid):
            value = {"version": len(snapshots)}
            snapshots.append(value)
            return value
        with patch.object(rg, "Terrain", side_effect=terrain), \
             patch.object(rg, "idle_peasants", return_value=1), \
             patch.object(rg, "i32", return_value=1), \
             patch.object(rg, "units", return_value=[]), \
             patch.object(rg, "buildings", return_value=[]):
            game._snapshot_stock()
            first = game._check_terrain()
            self.assertIs(game._check_terrain(), first)
            self.assertEqual(len(snapshots), 1)
            game._snapshot_stock()
            self.assertIsNot(game._check_terrain(), first)
            game._mvm_paused = False
            self.assertIsNot(game._check_terrain(), game._check_terrain())


class QueuedFootprintChecks(unittest.TestCase):
    def setUp(self):
        import array
        self.terrain = rg.Terrain.__new__(rg.Terrain)
        n = rg.MAP_SIDE ** 2
        self.terrain.row_start = [y * rg.MAP_SIDE for y in range(rg.MAP_SIDE)]
        self.terrain.row_lo = self.terrain.row_start[:]
        self.terrain.row_hi = [(y + 1) * rg.MAP_SIDE for y in range(rg.MAP_SIDE)]
        self.terrain.logic = array.array("i", [rg.L_LAND]) * n
        self.terrain.logic2 = array.array("B", [rg.FARMABLE]) * n
        self.terrain.building = array.array("h", [0]) * n
        self.terrain.unit = array.array("h", [0]) * n
        self.terrain.height = array.array("B", [0]) * n
        self.game = rg.Game.__new__(rg.Game)
        self.game._mvm_paused = True
        self.game._pending = [("mercenary_post", 235, 184, 1)]
        self.game._pending_walls = []

    def test_provisional_rules_cover_buildings(self):
        self.assertEqual(set(rg.QUEUED_BUILDING_RULES), set(rg.BUILDINGS))

    def test_post_border_and_candidate_border(self):
        taken = self.game._taken("hovel")
        for x in (235, 239):
            self.assertIn("queued mercenary_post", self.terrain.site_error("hovel", x, 190, taken))
        self.assertIsNone(self.terrain.site_error("hovel", 235, 191, taken))
        self.game._pending = [("hovel", 235, 184, 1)]
        taken = self.game._taken("barracks")
        self.assertIn("queued hovel", self.terrain.site_error("barracks", 235, 190, taken))
        self.assertIsNone(self.terrain.site_error("barracks", 235, 191, taken))

    def test_find_sites_respects_candidate_clearance(self):
        self.game._pending = [("hovel", 235, 184, 1)]
        taken = self.game._taken("barracks")
        sites = self.terrain.find_sites("barracks", limit=1, near=(235, 190), taken=taken)
        self.assertNotEqual(sites, [{"x": 235, "y": 190}])
        self.assertIsNone(self.terrain.site_error("barracks", sites[0]["x"], sites[0]["y"], taken))

    def test_non_mvm_keeps_original_footprint(self):
        self.game._mvm_paused = False
        taken = self.game._taken("barracks")
        self.assertEqual(len(taken), 16)
        self.assertIsNone(self.terrain.site_error("hovel", 235, 190, taken))


class DeferredEffectsChecks(unittest.TestCase):
    def game(self, paused=True):
        game = rg.Game.__new__(rg.Game)
        game.pid = 123
        game.finished = game.rt_runout = False
        game.game_over = None
        game._mvm_paused = paused
        game._deferred_effects = []
        game._toggle_overlay = {}
        return game

    def test_effect_order_and_lazy_selection(self):
        game = self.game()
        calls = []
        with patch.object(rg, "queue_command", side_effect=lambda *a, **kw: calls.append((a, kw))), \
             patch.object(rg, "ui_write", side_effect=lambda *a, **kw: calls.append((a, kw))), \
             patch.object(rg, "select", side_effect=lambda *a, **kw: calls.append(("select", a, kw)) or 77):
            game._queue_command(10, pid=123, player=1)
            tribe = game._select([3, 4], 2)
            game._queue_command(20, tribe, pid=123, player=2)
            game._queue_command(21, tribe, pid=123, player=2)
            game._ui_write(100, 2, pid=123)
            self.assertEqual(calls, [])
            game.flush_deferred_effects()
            self.assertEqual([c[0] if c[0] == "select" else c[0][0] for c in calls], [10, "select", 20, 21, 100])
            self.assertEqual(calls[2][0][1], 77)
            self.assertEqual(calls[3][0][1], 77)
            self.assertEqual(game._deferred_effects, [])

    def test_single_player_stays_immediate(self):
        game = self.game(False)
        with patch.object(rg, "queue_command") as queue, patch.object(rg, "select", return_value=42) as select:
            self.assertEqual(game._select([1], 1), 42)
            game._queue_command(8, pid=123)
            queue.assert_called_once_with(8, pid=123)
            select.assert_called_once()
            self.assertEqual(game._deferred_effects, [])

    def test_sleep_overlay_preserves_repeated_toggles(self):
        import io
        game = self.game()
        game._check_budget = lambda: None
        game._own_building = lambda *a, **kw: {"type": "woodcutter"}
        with patch("builtins.open", side_effect=lambda *a, **k: io.BytesIO(b"\0" * (rg.ASLEEP + rg.STRIDE + 256))), \
             patch.object(rg, "BT_OF", {"woodcutter": 1}), patch.object(rg, "SLEEPABLE", {1}):
            game.set_building_active(1, False)
            game.set_building_active(1, False)
            game.set_building_active(1, True)
            game.set_building_active(1, False, player=2)
        self.assertEqual(len(game._deferred_effects), 3)
        self.assertEqual([x[2]["player"] for x in game._deferred_effects], [1, 1, 2])

    def test_food_overlay_preserves_repeated_toggles(self):
        import io
        game = self.game()
        game._check_budget = lambda: None
        game._base_buildings_snapshot = [{"owner": 1, "type": "granary"}]
        with patch("builtins.open", side_effect=lambda *a, **k: io.BytesIO(b"\0" * (rg.FOOD_BANNED + rg.STRIDE + 256))), \
             patch.object(rg, "i32", return_value=0), patch.object(rg, "Terrain"), \
             patch.object(rg, "buildings", return_value=[{"owner": 1, "type": "granary"}]):
            game.set_food_allowed("bread", False)
            game.set_food_allowed("bread", False)
            game.set_food_allowed("bread", True)
        self.assertEqual(len(game._deferred_effects), 2)
        self.assertEqual([x[1][1] for x in game._deferred_effects], [1, 0])


class ChangingWorldChecks(unittest.TestCase):
    """Exercise public orders while the fake process changes after the pause snapshot."""

    def run_sequence(self, mutated):
        import io
        import struct
        from contextlib import ExitStack

        world = {"changed": False}
        stock = {p: {good: 0 for good in rg.GOODS} for p in (1, 2)}
        for values in stock.values():
            values.update(gold=100, wood=0, stone=0, iron=100, pitch=100)
        soldiers = [dict(id=11, uid=111, owner=1, type="knight", hp=100),
                    dict(id=22, uid=222, owner=2, type="knight", hp=100)]
        structures = [dict(id=31, uid=131, owner=1, type="woodcutter", hp=100),
                      dict(id=32, uid=132, owner=2, type="woodcutter", hp=100)]

        class FakeTerrain:
            def __init__(self, pid):
                self.changed = world["changed"]
            def site_error(self, kind, x, y, taken):
                if (x, y) in taken:
                    return "tile (%d,%d) is not free: %s" % (x, y, taken[(x, y)])
                if self.changed:
                    return "tile (%d,%d) is not free: a building" % (x, y)
                return None
            def tile(self, x, y):
                return None if self.changed else 1

        def read_i32(pid, addr):
            if addr in (rg.HORSES, rg.HORSES + rg.STRIDE):
                return 0 if world["changed"] else (1 if addr == rg.HORSES else 2)
            if addr in (rg.HALF_STONE, rg.HALF_STONE + rg.STRIDE):
                return 0
            if rg.RECRUIT_GOODS <= addr < rg.RECRUIT_GOODS + 1000:
                return 0
            if rg.RECRUIT_GOLD <= addr < rg.RECRUIT_GOLD + 100:
                return 10
            if addr in (rg.PRICES + 8 * rg.GOODS["wood"], rg.PRICES + 8 * rg.GOODS["wood"] + 4):
                return 5
            return 1

        game = rg.Game.__new__(rg.Game)
        game.pid, game.realtime, game._mvm_paused = 1, False, True
        game.finished = game.rt_runout = False
        game.game_over = None
        game.budget, game.level, game.menu = 100, 2, False
        game._check_budget = lambda: None
        game._reserved, game._pending, game._pending_walls = {}, [], []
        game._deferred_effects = []
        game.building_names, game.decorations = ["woodcutter"], []
        game.bt_names = {}
        game.unit_names, game.allies, game.mission = ["knight"], [], False
        game._stock = lambda player: ({k: 0 for k in stock[player]} if world["changed"] else dict(stock[player]))
        with ExitStack() as stack:
            stack.enter_context(patch.object(rg, "Terrain", FakeTerrain))
            stack.enter_context(patch.object(rg, "i32", side_effect=read_i32))
            stack.enter_context(patch.object(rg, "idle_peasants", side_effect=lambda *a, **k: 0 if world["changed"] else 1))
            stack.enter_context(patch.object(rg, "units", side_effect=lambda *a, **k: [] if world["changed"] else soldiers))
            stack.enter_context(patch.object(rg, "buildings", side_effect=lambda *a, **k: [] if world["changed"] else structures))
            stack.enter_context(patch.object(rg, "game_refuses", return_value=None))
            costs = bytearray(rg.COSTS + 20 * (max(rg.BT_OF.values()) + 1))
            struct.pack_into("<5i", costs, rg.COSTS + rg.BT_OF["woodcutter"] * 20, 5, 0, 0, 0, 0)
            stack.enter_context(patch("builtins.open", side_effect=lambda *a, **k: io.BytesIO(costs)))
            game._snapshot_stock()
            world["changed"] = mutated
            results = []
            def order(fn, *args, **kwargs):
                try:
                    results.append(("ok", fn(*args, **kwargs)))
                except rg.RealGameError as exc:
                    results.append(("refused", str(exc)))
            order(game.trade, "wood", 5, player=1)
            order(game.build, "woodcutter", 10, 10, player=1)
            order(game.build, "woodcutter", 10, 10, player=2)
            order(game.build, "woodcutter", 20, 20, player=2)
            order(game.trade, "wood", 5, player=2)
            order(game.build, "woodcutter", 20, 20, player=2)
            order(game.recruit, "knight", 1, player=1)
            order(game.recruit, "knight", 1, player=1)
            order(game.recruit, "knight", 1, player=2)
            order(game.recruit, "knight", 1, player=2)
            order(game._own_building, 31, player=1)
            order(game._own_building, 31, player=2)
            order(game._own_army, [11], player=1)
            order(game._own_army, [11], player=2)
            return results

    def test_sequence_is_stable_and_seats_are_isolated(self):
        baseline = self.run_sequence(False)
        changed = self.run_sequence(True)
        self.assertEqual(changed, baseline)
        self.assertEqual([r[0] for r in baseline], [
            "ok", "ok", "refused", "refused", "ok", "ok", "ok",
            "refused", "ok", "refused", "ok", "refused", "ok", "refused"])
        self.assertIn("queued", baseline[2][1])
        self.assertIn("wood", baseline[3][1])
        self.assertIn("horse", baseline[7][1])
        self.assertIn("peasant", baseline[9][1])


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromModule(sys.modules[__name__])
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    if not result.wasSuccessful():
        sys.exit(1)
    print("Snapshot-backed checks: stock and trade; buy-then-build; shared queued tiles; "
          "per-seat stock, peasants and horses; building and unit ownership; refusal text")
    print("MVM-SNAPSHOT PASS")
