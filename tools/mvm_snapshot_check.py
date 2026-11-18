#!/usr/bin/env python3
"""Offline checks of the MVM terrain snapshot; not a full determinism proof."""
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from bridge import real_game as rg


class BuildingInfoWorkerChecks(unittest.TestCase):
    def test_worker_gate_uses_record_not_building_kind(self):
        import struct
        game = rg.Game.__new__(rg.Game)
        game.pid = 123
        game.finished = game.rt_runout = False
        game.game_over = None
        game._check_buildings = lambda: [
            {"id": 1, "type": "barracks", "owner": 1},
            {"id": 2, "type": "woodcutter", "owner": 1},
        ]
        game._game_text = lambda group, index: f"{group}:{index}"
        records = {i: bytearray(rg.BUILDING_SIZE) for i in (1, 2)}
        for record in records.values():
            struct.pack_into("<h", record, 0xE6, 5)
            struct.pack_into("<h", record, 0x1AC, 1)
        base = rg.BUILDINGS_BASE - 0x14
        def read(pid, address, size):
            building_id, offset = divmod(address - base, rg.BUILDING_SIZE)
            return records[building_id][offset:offset + size]
        with patch.object(rg, "read_bytes", side_effect=read):
            for value in (0, 1):
                for record in records.values():
                    struct.pack_into("<h", record, 0x2D0, value)
                for building_id in records:
                    self.assertNotIn("worker", game.building_info(building_id))
            struct.pack_into("<h", records[2], 0x1B0, 1)
            self.assertEqual(game.building_info(2)["worker"], "18:3")
            struct.pack_into("<h", records[1], 0x1B0, 1)
            self.assertEqual(game.building_info(1)["worker"], "18:3")


class AttackSelectionChecks(unittest.TestCase):
    def make_game(self, own, target, player=1):
        game = rg.Game.__new__(rg.Game)
        game.pid, game._mvm_paused, game.mission = 123, True, False
        game.finished = game.rt_runout = False
        game.game_over = None
        game.allies = []
        game.unit_names = {u["type"]: str(u["type"]) for u in own + [target]}
        game._units_snapshot = own + [target]
        game._check_budget = lambda: None
        game._select = lambda ids, seat: (tuple(ids), seat)
        game.commands, game.notes = [], []
        game._queue_command = lambda *args, **kw: game.commands.append((args, kw))
        game._note_order = lambda *args, **kw: game.notes.append((args, kw))
        return game

    @staticmethod
    def unit(id, kind, owner, x=0, y=0, hp=100):
        return {"id": id, "type": kind, "owner": owner, "x": x, "y": y, "hp": hp, "uid": id + 1000}

    def test_thresholds_at_boundary_and_over_for_both_seats(self):
        # Integer coordinate pairs exactly on each squared threshold.
        points = {22: (54, 0), 23: (54, 0), 70: (54, 0), 74: (54, 0),
                  77: (54, 0), 39: (75, 0), 40: (85, 0), 61: (85, 0),
                  41: (70, 0), 72: (22, 0), 76: (11, 0)}
        for seat in (1, 2):
            for kind, (x, y) in points.items():
                for dx, expected in ((0, "attack"), (1, "move")):
                    with self.subTest(seat=seat, kind=kind, dx=dx):
                        own = [self.unit(1, kind, seat)]
                        target = self.unit(9, 22, 3-seat, x+dx, y)
                        game = self.make_game(own, target, seat)
                        result = game.attack([1], target_id=9, player=seat)
                        self.assertEqual(result["queued"], expected)
                        command, kwargs = game.commands[0]
                        self.assertEqual(kwargs["player"], seat)
                        if expected == "move":
                            self.assertEqual(command, (rg.MOVE, ((1,), seat), x+dx, y, 0, 1))
                            self.assertEqual(game.notes[0][0][:2], ("move", {"x": x+dx, "y": y}))
                        else:
                            self.assertEqual(command, (rg.ATTACK, ((1,), seat), 4, 9, 1009))

    def test_non_mvm_far_stays_attack(self):
        own = [self.unit(1, 22, 1)]
        target = self.unit(9, 22, 2, 55)
        game = self.make_game(own, target)
        del game._mvm_paused
        with patch.object(rg, "units", return_value=own + [target]):
            result = game.attack([1], target_id=9)
        self.assertEqual(result["queued"], "attack")
        self.assertEqual(game.commands[0][0], (rg.ATTACK, ((1,), 1), 4, 9, 1009))

    def test_priority_lowest_id_dead_and_unlisted_threshold(self):
        target = self.unit(99, 22, 2, 100, 0)
        own = [self.unit(5, 22, 1, 100), self.unit(3, 22, 1, 0),
               self.unit(2, 76, 1, 100), self.unit(1, 22, 1, 100, hp=0)]
        game = self.make_game(own, target)
        self.assertEqual(game.attack([5, 2, 1, 3], target_id=99)["queued"], "move")
        # Type 38 outranks 23 but has no threshold; preserve attack.
        own = [self.unit(1, 23, 1), self.unit(2, 38, 1)]
        game = self.make_game(own, target)
        self.assertEqual(game.attack([1, 2], target_id=99)["queued"], "attack")

    def test_mission_move_replaces_previous_order(self):
        own = [self.unit(1, 22, 1)]
        target = self.unit(9, 22, 2, 55)
        game = self.make_game(own, target)
        game.mission, game.start_tick = True, 0
        game._orders = [{"last": {1: (0, 0, 100)}}]
        game._note_order = rg.Game._note_order.__get__(game)
        with patch.object(rg, "units", return_value=own + [target]), \
             patch.object(rg, "i32", return_value=3):
            self.assertEqual(game.attack([1], target_id=9)["queued"], "move")
        self.assertEqual(len(game._orders), 1)
        self.assertEqual(game._orders[0]["cmd"], "move")
        self.assertEqual(game._orders[0]["target"], {"x": 55, "y": 0})

    def test_snapshot_and_building_path(self):
        own = [self.unit(1, 22, 1)]
        target = self.unit(9, 22, 2, 55)
        game = self.make_game(own, target)
        game._buildings_snapshot = [{"id": 7, "owner": 2, "uid": 700, "hp": 500}]
        with patch.object(rg, "units", side_effect=AssertionError("read live units")), \
             patch.object(rg, "buildings", side_effect=AssertionError("read live buildings")):
            self.assertEqual(game.attack([1], target_id=9)["queued"], "move")
            result = game.attack([1], building_id=7)
        self.assertEqual(result["queued"], "attack")
        self.assertEqual(game.commands[-1][0], (rg.ATTACK, ((1,), 1), 9, 7, 700))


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


class TradeGranaryChecks(unittest.TestCase):
    def test_food_buy_requires_owned_starting_granary_in_mvm_only(self):
        game = rg.Game.__new__(rg.Game)
        game.pid, game.realtime, game._mvm_paused = 1, False, True
        game.finished = game.rt_runout = False
        game.game_over = None
        game._check_budget = lambda: None
        game._reserved = {}
        game._stock_snapshot = {1: {"gold": 1000, "bread": 10}}
        game._base_buildings_snapshot = [{"owner": 2, "type": "granary"}]
        game._pending = [("granary", 1, 1, 1)]
        game._deferred_effects = []
        game._mvm_trade_pending = []
        with patch.object(rg, "i32", return_value=1):
            with self.assertRaisesRegex(rg.RealGameError, "queued this turn counts from next turn"):
                game.trade("bread", 5, player=1)
            self.assertEqual(game._deferred_effects, [])
            game._base_buildings_snapshot.append({"owner": 1, "type": "granary"})
            self.assertEqual(game.trade("bread", 5, player=1)["queued"], "buy")
            game._mvm_paused = False
            with patch.object(rg, "queue_command"):
                self.assertEqual(game.trade("bread", 5, player=1)["queued"], "buy")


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

    def test_v2_wall_blocker_ownership_and_queue(self):
        self.game.view_version = 2
        self.game.finished = self.game.rt_runout = False
        self.game.game_over = None
        self.game.wall_kinds = {"wall": 25}
        self.game._check_budget = lambda: None
        self.game._terrain_snapshot = self.terrain
        self.game._wall_owner = lambda i: 1 if i == self.terrain.tile(20, 20) else 2
        self.game._pending = []
        for x, expected in ((20, "your own wall"), (21, "a wall")):
            self.terrain.logic[self.terrain.tile(x, 20)] = rg.L_WALL
            with self.assertRaisesRegex(rg.RealGameError, expected):
                self.game.build_wall(x, 20, x, 20)
        self.game._pending_walls = [("wall", [(22, 20)], 1)]
        with self.assertRaisesRegex(rg.RealGameError, "a wall line queued this turn"):
            self.game.build_wall(22, 20, 22, 20)
        self.game._pending_walls = []
        self.game._pending = [("hovel", 23, 20, 1)]
        with self.assertRaisesRegex(rg.RealGameError, "a queued hovel"):
            self.game.build_wall(23, 20, 23, 20)

    def test_post_and_hovels_have_no_provisional_clearance(self):
        taken = self.game._taken("hovel")
        for x in (235, 239):
            self.assertIsNone(self.terrain.site_error("hovel", x, 190, taken))
        self.assertIn("queued mercenary_post", self.terrain.site_error("hovel", 235, 184, taken))

    def test_find_sites_uses_footprint_only(self):
        self.game._pending = [("hovel", 235, 184, 1)]
        taken = self.game._taken("barracks")
        sites = self.terrain.find_sites("barracks", limit=1, near=(235, 190), taken=taken)
        self.assertEqual(sites, [{"x": 235, "y": 190}])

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
                      dict(id=32, uid=132, owner=2, type="woodcutter", hp=100),
                      dict(id=33, uid=133, owner=1, type="stockpile", hp=100),
                      dict(id=34, uid=134, owner=2, type="stockpile", hp=100)]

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
        game._mvm_trade_pending = []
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


class RefereeDroppedBuildChecks(QueuedFootprintChecks):
    """Run a referee slice with real pending resolution and a fake game map."""

    def run_turn(self, orders, placed, wall_tiles=(), occupants=None, preexisting=(), trade_tables=None):
        import ast
        import hashlib
        import threading
        import time
        import types

        tree = ast.parse((Path(__file__).resolve().parents[1] / "bridge/server.py").read_text())
        cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "MatchReferee")
        ns = {}
        exec(compile(ast.Module(body=[cls], type_ignores=[]), "server.py", "exec"), ns)
        referee = ns["MatchReferee"].__new__(ns["MatchReferee"])
        terrain = self.terrain
        class FakeGame(rg.Game):
            tick = 0
        game = FakeGame.__new__(FakeGame)
        game._mvm_paused = True
        game.pid, game.tick, game.budget = 123, 0, 100
        game.bt_names = {}
        game.events, game._pending, game._pending_walls, game._pending_demolish = [], [], [], []
        game._reserved, game._toggle_overlay = {}, {}
        game.game_over = game.match_over = None
        game.finished = game.rt_runout = False
        game.level, game.menu, game.decorations = 2, False, []
        game.building_names = list(rg.BUILDINGS)
        game._buildings_snapshot = list(preexisting)
        game._base_buildings_snapshot = [dict(owner=player, type="stockpile") for player in (1, 2)]
        game._snapshot_stock = lambda: setattr(game, "_buildings_snapshot", list(occupants) if game.tick == 1 else list(preexisting))
        game._check_budget = lambda: None
        game._stock_snapshot = {1: {"gold": 1000, "wood": 100}, 2: {"gold": 1000, "wood": 100}}
        game.realtime = False
        game._deferred_effects = []
        game._check_terrain = lambda: terrain
        game._available_stock = lambda player: dict(wood=1000, stone=1000, gold=1000)
        game._reserve_stock = lambda *a, **kw: None
        game._effect = lambda *a, **kw: None
        def wall(building, x, y, x2, y2, player):
            line = [(xx, y) for xx in range(x, x2 + 1)]
            game._pending_walls.append((building, line, player))
            return {"building": building, "x": x, "y": y, "x2": x2, "y2": y2}
        game.build_wall = wall
        game.flush_deferred_effects = lambda: None
        def run_tick(ticks):
            game.tick += ticks
            if game.tick == 1:
                for x, y in placed:
                    record = next((b for b in occupants if (b["x"], b["y"]) == (x, y)), None)
                    terrain.building[terrain.tile(x, y)] = record["id"] if record else 1
                for x, y in wall_tiles:
                    terrain.logic[terrain.tile(x, y)] |= rg.L_WALL
            elif game.tick == 2:
                # A placed structure can disappear later without being dropped.
                for x, y in placed:
                    terrain.building[terrain.tile(x, y)] = 0
        game._run = run_tick
        if occupants is None:
            occupants = [dict(id=i + 1, uid=i + 101, owner=player, type=args["building"],
                              x=args["x"], y=args["y"])
                         for i, (player, cmd, args) in enumerate(orders)
                         if cmd == "build" and (args["x"], args["y"]) in placed]
        class Log:
            def __init__(self):
                self.entries, self.events = [], []
            def write(self, kind, **data):
                self.entries.append((kind, data))
                if kind == "event":
                    self.events.append(data)
        log = Log()
        def flush():
            for event in game.events:
                log.write("event", **event)
            game.events.clear()
        ns.update(game=game, log=log, flush=flush, seed=0, hashlib=hashlib, time=time,
                  match_order_cap=lambda ticks: 100)
        referee.slice, referee.queues = 0, {1: [], 2: []}
        for player, cmd, args in orders:
            referee.queues[player].append((cmd, args, 1))
        referee.hints, referee.timeouts = {1: 2, 2: 2}, {1: 0, 2: 0}
        referee.ai_seat, referee.over, referee.results = None, None, {}
        referee.cameras, referee.full_hp = {1: None, 2: None}, {1: {}, 2: {}}
        referee._validate_build_half = referee._validate_peace = referee._validate_target = lambda *a: None
        referee._observation = lambda p: {}
        referee._alerts = lambda old, now: []
        referee._match_result = lambda: None
        referee.condition = threading.Condition()
        with patch.dict(sys.modules, {"real_game": rg}):
            from bridge import parity
            with patch.dict(sys.modules, {"parity": parity}):
                from bridge import mvm_view
        if trade_tables is None:
            trade_tables = [([0] * 288, [0] * 288, [0] * 288)] * 2
        with patch.dict(sys.modules, {"real_game": rg, "mvm_view": mvm_view}), \
             patch.object(rg, "Terrain", return_value=terrain), \
             patch.object(rg, "buildings", side_effect=lambda *a, **kw: occupants if game.tick == 1 else []), \
             patch.object(rg, "units", return_value=[]), \
             patch.object(rg, "i32", return_value=1), \
             patch.object(rg, "trade_counters", side_effect=trade_tables), \
             patch.object(rg, "game_refuses", return_value=None), \
             patch("builtins.open", side_effect=lambda *a, **kw: __import__("io").BytesIO(
                 b"\0" * (rg.COSTS + (max(rg.BT_OF.values()) + 1) * 20))):
            with referee.condition:
                referee._resolve()
        self.assertIsNone(referee.over)
        return referee.results, log.entries

    def test_dropped_build_is_reported_to_own_seat_and_deterministic(self):
        orders = [(1, "build", {"building": "hovel", "x": 20, "y": 20}),
                  (1, "build", {"building": "hovel", "x": 30, "y": 20}),
                  (2, "build", {"building": "hovel", "x": 40, "y": 20})]
        first = self.run_turn(orders, {(20, 20), (40, 20)})
        self.assertEqual(first, self.run_turn(orders, {(20, 20), (40, 20)}))
        results, entries = first
        own = results[(0, 1)]["results"]
        self.assertTrue(own[0]["ok"])
        self.assertFalse(own[1]["ok"])
        self.assertIn("the game did not place it", own[1]["error"])
        self.assertTrue(results[(0, 2)]["results"][0]["ok"])
        self.assertTrue(any(e.get("type") == "build_refused" for e in results[(0, 1)]["events"]))
        self.assertFalse(any(e.get("type") == "build_refused" for e in results[(0, 2)]["events"]))
        commands = [data for kind, data in entries if kind == "command"]
        self.assertEqual(sum(not entry["result"]["ok"] for entry in commands), 1)
        dropped = next(entry for entry in commands if not entry["result"]["ok"])
        self.assertEqual(dropped["result"], own[1])
        command_positions = [i for i, (kind, _) in enumerate(entries) if kind == "command"]
        event_positions = [i for i, (kind, _) in enumerate(entries) if kind == "event"]
        self.assertLess(max(command_positions), min(event_positions))

    def test_undelivered_trade_is_private_and_updates_result(self):
        for player in (1, 2):
            with self.subTest(player=player):
                self.setUp()
                orders = [(player, "build", {"building": "hovel", "x": 20, "y": 20}),
                          (player, "trade", {"good": "wood", "qty": 10}),
                          (3 - player, "build", {"building": "hovel", "x": 40, "y": 20})]
                first = self.run_turn(orders, {(20, 20), (40, 20)})
                self.setUp()
                self.assertEqual(first, self.run_turn(orders, {(20, 20), (40, 20)}))
                results, entries = first
                own = results[(0, player)]["results"]
                self.assertTrue(own[0]["ok"])
                result = own[1]
                self.assertFalse(result["ok"])
                self.assertEqual(result["error"], "the game did not complete this trade: 0 of 2 lots")
                self.assertEqual((result["completed"], result["lots"]), (0, 2))
                self.assertTrue(results[(0, 3 - player)]["results"][0]["ok"])
                events = [e for e in results[(0, player)]["events"] if e["type"] == "trade_refused"]
                self.assertEqual(len(events), 1)
                self.assertEqual((events[0]["good"], events[0]["qty"], events[0]["completed"]), ("wood", 10, 0))
                self.assertFalse(any(e["type"] == "trade_refused" for e in results[(0, 3 - player)]["events"]))
                commands = [data for kind, data in entries if kind == "command"]
                self.assertEqual([entry["result"] for entry in commands].count(result), 1)

    def test_sale_quantity_updates_referee_results(self):
        index = 32 + rg.GOODS["wood"]
        def tables(receipts, sold):
            before = [[0] * 288 for _ in range(3)]
            after = [[0] * 288 for _ in range(3)]
            before[1][index] = before[2][index] = 0xffffffff
            after[1][index] = (0xffffffff + receipts) & 0xffffffff
            after[2][index] = (0xffffffff + sold) & 0xffffffff
            return [before, after]
        for sold in (20, 10):
            with self.subTest(sold=sold):
                self.setUp()
                results, entries = self.run_turn([(1, "trade", {"good": "wood", "qty": -20})], set(),
                                                 trade_tables=tables(1, sold))
                result = results[(0, 1)]["results"][0]
                self.assertEqual(result["ok"], sold == 20)
                if sold == 20:
                    self.assertEqual(result["result"]["sold"], 20)
                else:
                    self.assertEqual(result["sold_qty"], 10)
                self.assertEqual(next(data["result"] for kind, data in entries if kind == "command"), result)
        self.setUp()
        orders = [(1, "trade", {"good": "wood", "qty": -20}), (1, "trade", {"good": "wood", "qty": -10})]
        results, _ = self.run_turn(orders, set(), trade_tables=tables(2, 30))
        for result in results[(0, 1)]["results"]:
            self.assertFalse(result["ok"])
            self.assertIn("cannot be attributed", result["error"])
            self.assertNotIn("sold_qty", result)

    def test_origin_occupant_must_match_placed_building(self):
        for player in (1, 2):
            for case in ("empty", "wrong_owner", "wrong_type", "preexisting", "match"):
                with self.subTest(player=player, case=case):
                    self.setUp()
                    order = [(player, "build", {"building": "hovel", "x": 20, "y": 20})]
                    record = dict(id=1, uid=101, owner=player, type="hovel", x=20, y=20)
                    if case == "wrong_owner":
                        record["owner"] = 3 - player
                    elif case == "wrong_type":
                        record["type"] = "woodcutter"
                    occupants = [] if case == "empty" else [record]
                    placed = set() if case == "empty" else {(20, 20)}
                    results, _ = self.run_turn(order, placed, occupants=occupants,
                                               preexisting=occupants if case == "preexisting" else ())
                    result = results[(0, player)]["results"][0]
                    self.assertEqual(result["ok"], case == "match")
                    if case != "match":
                        self.assertIn("the game did not place it", result["error"])

    def test_overlapping_orders_cannot_claim_same_new_building(self):
        for player in (1, 2):
            with self.subTest(player=player):
                self.setUp()
                first = ("hovel", 20, 20, player)
                second = ("hovel", 24, 20, player)
                record = dict(id=1, uid=101, owner=player, type="hovel", x=24, y=20)
                self.terrain.building[self.terrain.tile(23, 20)] = 1
                self.terrain.building[self.terrain.tile(24, 20)] = 1
                game = self.game
                game.pid, game.bt_names = 123, {}
                game._pending = [first, second]
                game._pending_demolish = []
                game._mvm_pending_orders = {id(first): 0, id(second): 1}
                game._toggle_overlay, game._buildings_snapshot = {}, []
                game._snapshot_stock = lambda: setattr(game, "_buildings_snapshot", [record])
                events = []
                game._emit = lambda kind, **kw: events.append((kind, kw))
                with patch.object(rg, "Terrain", return_value=self.terrain), \
                     patch.object(rg, "buildings", return_value=[record]), \
                     patch.object(rg, "game_refuses", return_value=None):
                    game._resolve_pending()
                self.assertEqual(len(events), 1)
                self.assertEqual(events[0][0], "build_refused")
                self.assertEqual(events[0][1]["_order"], 0)

    def test_siege_pending_keeps_origin_occupancy_check(self):
        for occupied in (False, True):
            with self.subTest(occupied=occupied):
                self.setUp()
                pending = ("catapult", 20, 20, 1)
                game = self.game
                game.pid, game.bt_names = 123, {}
                game._pending = [pending]
                game._pending_demolish = []
                game._mvm_pending_orders = {id(pending): 0}
                game._toggle_overlay, game._buildings_snapshot = {}, []
                game._snapshot_stock = lambda: None
                self.terrain.building[self.terrain.tile(20, 20)] = int(occupied)
                events = []
                game._emit = lambda kind, **kw: events.append((kind, kw))
                with patch.object(rg, "Terrain", return_value=self.terrain), \
                     patch.object(rg, "buildings", return_value=[]), \
                     patch.object(rg, "game_refuses", return_value=None):
                    game._resolve_pending()
                self.assertEqual(len(events), 0 if occupied else 1)
                if events:
                    self.assertEqual(events[0][0], "build_refused")

    def test_type_alias_and_non_origin_footprint_tile_are_accepted(self):
        for player in (1, 2):
            with self.subTest(player=player):
                self.setUp()
                order = [(player, "build", {"building": "gatehouse", "x": 20, "y": 20})]
                occupants = [dict(id=1, uid=101, owner=player, type="gatehouse_turned", x=21, y=20)]
                results, _ = self.run_turn(order, {(21, 20)}, occupants=occupants)
                self.assertTrue(results[(0, player)]["results"][0]["ok"])

    def test_post_and_hovels_accepted_then_reported(self):
        orders = [(1, "build", {"building": kind, "x": x, "y": y}) for kind, x, y in
                  [("mercenary_post", 235, 184), ("hovel", 235, 190), ("hovel", 239, 190)]]
        results, _ = self.run_turn(orders, set())
        for result in results[(0, 1)]["results"]:
            self.assertFalse(result["ok"])
            self.assertIn("the game did not place it", result["error"])

    def test_partial_wall(self):
        orders = [(1, "build", {"building": "hovel", "x": 20, "y": 20}),
                  (1, "build_wall", {"building": "wall", "x": 50, "y": 50, "x2": 52, "y2": 50}),
                  (2, "build", {"building": "hovel", "x": 30, "y": 20}),
                  (2, "build_wall", {"building": "wall", "x": 60, "y": 50, "x2": 62, "y2": 50})]
        results, _ = self.run_turn(orders, {(20, 20)},
                                   {(50, 50), (51, 50), (60, 50), (61, 50), (62, 50)})
        self.assertTrue(results[(0, 1)]["results"][0]["ok"])
        self.assertFalse(results[(0, 2)]["results"][0]["ok"])
        self.assertTrue(results[(0, 2)]["results"][1]["ok"])
        result = results[(0, 1)]["results"][1]
        self.assertFalse(result["ok"])
        self.assertIn("the game did not place it", result["error"])
        self.assertEqual((result["built"], result["tiles"]), (2, 3))
        self.assertEqual(result["result"]["building"], "wall")


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromModule(sys.modules[__name__])
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    if not result.wasSuccessful():
        sys.exit(1)
    print("Snapshot-backed checks: stock and trade; buy-then-build; shared queued tiles; "
          "per-seat stock, peasants and horses; building and unit ownership; refusal text")
    print("no-granary food buy refused")
    print("MVM-SNAPSHOT PASS")
