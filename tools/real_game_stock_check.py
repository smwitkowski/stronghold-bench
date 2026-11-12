#!/usr/bin/env python3
"""Offline regression checks for real-game stock accounting; no game process needed."""
import io
import struct
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from bridge import real_game as rg


class StockChecks(unittest.TestCase):
    def setUp(self):
        self.live = {1: {"wood": 10, "stone": 10, "gold": 100, "iron": 4, "pitch": 3},
                     2: {"wood": 20, "stone": 20, "gold": 200, "iron": 5, "pitch": 6}}
        self.game = rg.Game.__new__(rg.Game)
        g = self.game
        g.pid, g.realtime, g._reserved = 42, None, {}
        g.finished = g.rt_runout = False
        g.game_over = None
        g.level, g.menu = 5, False
        g.decorations, g.building_names = {}, ["woodcutter"]
        g._pending, g._pending_demolish, g._pending_walls = [], [], []
        reader = patch.object(rg, "read_state", side_effect=lambda pid, player=1: {"stock": self.live[player]})
        reader.start()
        self.addCleanup(reader.stop)
        g._check_budget = lambda: None
        self.i32 = patch.object(rg, "i32", return_value=1)
        self.i32.start()
        self.addCleanup(self.i32.stop)
        self.peasants = {1: 10, 2: 10}
        peasants = patch.object(rg, "idle_peasants", side_effect=lambda pid, player=1: self.peasants[player])
        peasants.start()
        self.addCleanup(peasants.stop)
        g._snapshot_stock()

    def test_snapshot_is_per_seat_and_frozen(self):
        self.live[1]["gold"] = 1
        self.live[2]["wood"] = 2
        self.assertEqual(self.game._check_stock(1)["gold"], 100)
        self.assertEqual(self.game._check_stock(2)["wood"], 20)
        self.game._reserve_stock(1, gold=30)
        self.assertEqual(self.game._available_stock(1)["gold"], 70)
        self.assertEqual(self.game._available_stock(2)["gold"], 200)

    def test_buys_reserve_gold_and_credit_purchased_goods(self):
        g = self.game
        with patch.object(rg, "queue_command") as queue:
            g.trade("wood", 10, player=1)
            self.assertEqual(queue.call_count, 2)
            self.assertEqual(g._available_stock(1)["gold"], 98)
            self.assertEqual(g._available_stock(1)["wood"], 20)
            self.assertEqual(g._available_stock(2)["gold"], 200)
            self.assertEqual(g._available_stock(2)["wood"], 20)

    def test_buy_stone_then_build_uses_credit_once(self):
        g = self.game
        costs = struct.pack("<5i", 0, 15, 0, 0, 0)
        class CostFile(io.BytesIO):
            def seek(self, *args): return 0
        class Terrain:
            def __init__(self, pid): pass
            def site_error(self, *args): return None
        with patch.object(rg, "Terrain", Terrain), patch.object(rg, "game_refuses", return_value=None), \
             patch("builtins.open", side_effect=lambda *args, **kwargs: CostFile(costs)), \
             patch.object(rg, "build") as build, patch.object(rg, "queue_command"):
            g.trade("stone", 5)
            self.assertEqual(g._available_stock(1)["stone"], 15)
            self.assertEqual(g._available_stock(2)["stone"], 20)
            g.build("woodcutter", 1, 1)
            self.assertEqual(g._available_stock(1)["stone"], 0)
            with self.assertRaises(rg.RealGameError):
                g.build("woodcutter", 2, 2)
            self.assertEqual(build.call_count, 1)

    def test_buy_bows_then_recruit_uses_credit_once(self):
        g = self.game
        self.live[1]["bows"] = self.live[2]["bows"] = 0
        g._snapshot_stock()
        goods_addr = rg.RECRUIT_GOODS + 16 * (rg.UNIT_TYPE["archer"] - 22)
        def read(pid, addr):
            if goods_addr <= addr < goods_addr + 16:
                return rg.GOODS["bows"] if addr == goods_addr else 0
            return 1
        with patch.object(rg, "i32", side_effect=read), patch.object(rg, "idle_peasants", return_value=10), \
             patch.object(rg, "queue_command") as queue:
            g.trade("bows", 5)
            self.assertEqual(g._available_stock(2)["bows"], 0)
            g.recruit("archer", 5)
            with self.assertRaises(rg.RealGameError):
                g.recruit("archer")
            self.assertEqual(queue.call_count, 6)

    def test_sell_proceeds_fund_buy_without_leaking_to_other_seat(self):
        g = self.game
        self.live[1]["gold"] = self.live[2]["gold"] = 0
        g._snapshot_stock()
        with patch.object(rg, "queue_command") as queue:
            g.trade("wood", -5, player=1)
            self.assertEqual(g._available_stock(1)["gold"], 1)
            self.assertEqual(g._available_stock(1)["wood"], 5)
            with self.assertRaises(rg.RealGameError):
                g.trade("stone", 5, player=2)
            g.trade("stone", 5, player=1)
            with self.assertRaises(rg.RealGameError):
                g.trade("stone", 5, player=1)
            self.assertEqual(queue.call_count, 2)

    def test_trade_credits_reset_on_resolve(self):
        g = self.game
        with patch.object(rg, "queue_command"):
            g.trade("stone", 5)
            g.trade("wood", -5)
            self.assertEqual(g._available_stock(1)["stone"], 15)
            g._resolve_pending()
            self.assertEqual(g._available_stock(1), self.live[1])
            self.assertEqual(g._available_stock(2), self.live[2])

    def test_realtime_trade_does_not_credit_queued_goods_or_proceeds(self):
        g = self.game
        g.realtime = {"speed": 40}
        with patch.object(rg, "queue_command"):
            g.trade("stone", 5)
            g.trade("wood", -5)
            self.assertEqual(g._available_stock(1), self.live[1])
            self.assertEqual(g._available_stock(2), self.live[2])

    def test_build_reserves_all_level_five_costs_and_rejects_overspend(self):
        g = self.game
        costs = struct.pack("<5i", 6, 3, 2, 1, 8)
        class CostFile(io.BytesIO):
            def seek(self, *args):
                return 0
        class Terrain:
            def __init__(self, pid): pass
            def site_error(self, *args): return None
        with patch.object(rg, "Terrain", Terrain), patch.object(rg, "game_refuses", return_value=None), \
             patch("builtins.open", side_effect=lambda *args, **kwargs: CostFile(costs)), \
             patch.object(rg, "build") as build:
            g.build("woodcutter", 10, 10, player=1)
            self.assertEqual(g._available_stock(1), {"wood": 4, "stone": 7, "gold": 92, "iron": 2, "pitch": 2})
            with self.assertRaises(rg.RealGameError):
                g.build("woodcutter", 20, 20, player=1)
            self.assertEqual(build.call_count, 1)
            self.assertEqual(g._available_stock(2)["wood"], 20)

    def test_two_buys_ignore_live_mutation(self):
        def run(changed):
            g = self.game
            g._reserved = {}
            self.live[1]["gold"] = 100
            g._snapshot_stock()
            with patch.object(rg, "queue_command"):
                g.trade("wood", 500)
                if changed:
                    self.live[1]["gold"] = 0
                with self.assertRaises(rg.RealGameError) as error:
                    g.trade("wood", 5)
            return str(error.exception)
        self.assertEqual(run(False), "5 wood cost 1 gold (1 per 5); you have 0 not yet spent")
        self.assertEqual(run(True), run(False))

    def test_build_and_buy_share_gold_reservation_in_both_orders(self):
        g = self.game
        costs = struct.pack("<5i", 0, 0, 0, 0, 60)
        class CostFile(io.BytesIO):
            def seek(self, *args): return 0
        class Terrain:
            def __init__(self, pid): pass
            def site_error(self, *args): return None
        with patch.object(rg, "Terrain", Terrain), patch.object(rg, "game_refuses", return_value=None), \
             patch("builtins.open", side_effect=lambda *args, **kwargs: CostFile(costs)), \
             patch.object(rg, "build"), patch.object(rg, "queue_command"):
            g.build("woodcutter", 1, 1)
            with self.assertRaises(rg.RealGameError) as error:
                g.trade("wood", 205)
            self.assertEqual(str(error.exception), "205 wood cost 41 gold (1 per 5); you have 40 not yet spent")
            g._reserved, g._pending = {}, []
            g.trade("wood", 205)
            with self.assertRaises(rg.RealGameError) as error:
                g.build("woodcutter", 2, 2)
            self.assertEqual(str(error.exception), "woodcutter needs 0 wood, 0 stone, 60 gold; have 215, 10, 59")

    def test_two_builds_report_wood_and_gold_refusal(self):
        g = self.game
        costs = struct.pack("<5i", 6, 0, 0, 0, 60)
        class CostFile(io.BytesIO):
            def seek(self, *args): return 0
        class Terrain:
            def __init__(self, pid): pass
            def site_error(self, *args): return None
        with patch.object(rg, "Terrain", Terrain), patch.object(rg, "game_refuses", return_value=None), \
             patch("builtins.open", side_effect=lambda *args, **kwargs: CostFile(costs)), patch.object(rg, "build"):
            g.build("woodcutter", 1, 1)
            with self.assertRaises(rg.RealGameError) as error:
                g.build("woodcutter", 2, 2)
            self.assertEqual(str(error.exception), "woodcutter needs 6 wood, 0 stone, 60 gold; have 4, 10, 40")

    def test_wall_stone_shares_reservations_and_carry(self):
        g = self.game
        self.live[1]["stone"] = 3
        g._snapshot_stock()
        g.wall_kinds = rg.G5_WALL_KINDS
        class Terrain:
            def __init__(self, pid): self.logic = [0] * 100
            def tile(self, x, y): return x + y * 10
            def free(self, i): return True
        with patch.object(rg, "Terrain", Terrain), patch.object(rg, "queue_command"):
            g._reserve_stock(1, stone=1)
            g.build_wall(0, 0, 0, 0)
            self.assertEqual(g._available_stock()["stone"], 2)
            g.build_wall(1, 0, 1, 0)
            self.assertEqual(g._available_stock()["stone"], 1)
            with self.assertRaises(rg.RealGameError) as error:
                g.build_wall(2, 0, 4, 0)
            self.assertEqual(str(error.exception), "3 tiles of wall cost 1.5 stone; you have 0.5")

    def test_resolve_clears_reservations_and_refreshes_both_snapshots(self):
        g = self.game
        g._reserve_stock(1, gold=20)
        self.live[1]["gold"] = 75
        self.live[2]["wood"] = 12
        g._resolve_pending()
        self.assertEqual(g._reserved, {})
        self.assertEqual(g._available_stock(1)["gold"], 75)
        self.assertEqual(g._available_stock(2)["wood"], 12)

    def test_realtime_reads_live_stock_and_build_reservation_is_noop(self):
        g = self.game
        g.realtime = {"speed": 40}
        g._reserved = {1: {"gold": 90}}
        self.live[1]["gold"] = 25
        self.assertEqual(g._available_stock(1)["gold"], 25)
        g._reserve_stock(1, gold=5)
        self.assertEqual(g._reserved[1]["gold"], 90)
        self.live[1]["gold"] = 15
        self.assertEqual(g._check_stock(1)["gold"], 15)

    def test_recruit_peasants_use_pause_snapshot_and_seat_reservations(self):
        g = self.game
        self.peasants.update({1: 2, 2: 2})
        g._snapshot_stock()
        def read(pid, addr):
            if rg.RECRUIT_GOODS <= addr < rg.RECRUIT_GOODS + 16 * 100:
                return 0
            return 1
        with patch.object(rg, "i32", side_effect=read), patch.object(rg, "queue_command") as queue:
            g.recruit("archer", 1, player=1)
            self.peasants[1] = 0  # The engine may already have consumed the queued peasant.
            g.recruit("archer", 1, player=1)
            with self.assertRaisesRegex(rg.RealGameError, "you have 0 not yet used"):
                g.recruit("archer", 1, player=1)
            g.recruit("archer", 2, player=2)
            self.assertEqual(queue.call_count, 4)

    def test_knight_horses_use_pause_snapshot_and_seat_reservations(self):
        g = self.game
        horses = {1: 2, 2: 1}
        def read(pid, addr):
            for player in (1, 2):
                if addr == rg.HORSES + rg.STRIDE * (player - 1):
                    return horses[player]
            if rg.RECRUIT_GOODS <= addr < rg.RECRUIT_GOODS + 16 * 100:
                return 0
            return 1
        with patch.object(rg, "i32", side_effect=read), patch.object(rg, "queue_command") as queue:
            g._snapshot_stock()
            g.recruit("knight", player=1)
            horses[1] = 0
            g.recruit("knight", player=1)
            with self.assertRaisesRegex(rg.RealGameError, "you have 0 not yet used"):
                g.recruit("knight", player=1)
            g.recruit("knight", player=2)
            self.assertEqual(queue.call_count, 3)

    def test_second_recruit_error_is_independent_of_live_peasant_consumption(self):
        g = self.game
        def read(pid, addr):
            if rg.RECRUIT_GOODS <= addr < rg.RECRUIT_GOODS + 16 * 100:
                return 0
            return 1
        with patch.object(rg, "i32", side_effect=read), patch.object(rg, "queue_command") as queue:
            for unit in ("archer", "slave", "engineer"):
                outcomes = []
                for consumed in (False, True):
                    g._reserved = {}
                    self.peasants[1] = 1
                    g._snapshot_stock()
                    first = g.recruit(unit)
                    if consumed:
                        self.peasants[1] = 0
                    before = queue.call_count
                    with self.assertRaises(rg.RealGameError) as error:
                        g.recruit(unit)
                    outcomes.append((first, str(error.exception), queue.call_count - before))
                self.assertEqual(outcomes[0], outcomes[1], unit)
                self.assertEqual(outcomes[0][1],
                                 "each recruit needs an idle peasant at the campfire; you have 0 not yet used")
                self.assertEqual(outcomes[0][2], 0)

    def test_second_knight_error_is_independent_of_live_horse_consumption(self):
        g = self.game
        horses = {1: 1, 2: 1}
        def read(pid, addr):
            for player in (1, 2):
                if addr == rg.HORSES + rg.STRIDE * (player - 1):
                    return horses[player]
            if rg.RECRUIT_GOODS <= addr < rg.RECRUIT_GOODS + 16 * 100:
                return 0
            return 1
        outcomes = []
        with patch.object(rg, "i32", side_effect=read), patch.object(rg, "queue_command") as queue:
            for consumed in (False, True):
                g._reserved = {}
                horses[1] = 1
                g._snapshot_stock()
                first = g.recruit("knight")
                if consumed:
                    horses[1] = 0
                before = queue.call_count
                with self.assertRaises(rg.RealGameError) as error:
                    g.recruit("knight")
                outcomes.append((first, str(error.exception), queue.call_count - before))
        self.assertEqual(outcomes[0], outcomes[1])
        self.assertEqual(outcomes[0][1], "each knight needs a horse from your stables; you have 0 not yet used")
        self.assertEqual(outcomes[0][2], 0)

    def test_realtime_recruit_checks_live_peasants_and_horses(self):
        g = self.game
        horses = {1: 1, 2: 1}
        def read(pid, addr):
            for player in (1, 2):
                if addr == rg.HORSES + rg.STRIDE * (player - 1):
                    return horses[player]
            if rg.RECRUIT_GOODS <= addr < rg.RECRUIT_GOODS + 16 * 100:
                return 0
            return 1
        g.realtime = {"speed": 40}
        with patch.object(rg, "i32", side_effect=read), patch.object(rg, "queue_command") as queue:
            self.peasants[1] = 0
            with self.assertRaises(rg.RealGameError) as error:
                g.recruit("archer")
            self.assertEqual(str(error.exception),
                             "each recruit needs an idle peasant at the campfire; you have 0 not yet used")
            self.peasants[1] = 2
            horses[1] = 0
            with self.assertRaises(rg.RealGameError) as error:
                g.recruit("knight")
            self.assertEqual(str(error.exception), "each knight needs a horse from your stables; you have 0 not yet used")
            horses[1] = 1
            g.recruit("knight")
            self.assertEqual(queue.call_count, 1)

    def test_resolve_refreshes_peasant_and_horse_snapshots(self):
        g = self.game
        horses = {1: 3, 2: 4}
        def read(pid, addr):
            for player in (1, 2):
                if addr == rg.HORSES + rg.STRIDE * (player - 1):
                    return horses[player]
            return 1
        with patch.object(rg, "i32", side_effect=read):
            g._snapshot_stock()
            g._reserve_stock(1, peasants=1, horses=1)
            self.peasants.update({1: 5, 2: 6})
            horses.update({1: 7, 2: 8})
            g._resolve_pending()
            self.assertEqual(g._reserved, {})
            self.assertEqual([g._check_peasants(p) for p in (1, 2)], [5, 6])
            self.assertEqual([g._check_horses(p) for p in (1, 2)], [7, 8])

    def test_realtime_peasants_and_horses_read_live(self):
        g = self.game
        g.realtime = {"speed": 40}
        with patch.object(rg, "i32", return_value=4):
            self.peasants[1] = 3
            self.assertEqual(g._check_peasants(1), 3)
            self.assertEqual(g._check_horses(1), 4)
        with patch.object(rg, "i32", return_value=2):
            self.peasants[1] = 1
            self.assertEqual(g._check_peasants(1), 1)
            self.assertEqual(g._check_horses(1), 2)

    def test_realtime_resolve_clears_promises(self):
        g = self.game
        g.realtime = {"speed": 40}
        g._reserved = {1: {"gold": 10}}
        g._rt_seen = ([], [], [])
        g._rt_resolve()
        self.assertEqual(g._reserved, {})


if __name__ == "__main__":
    result = unittest.main(exit=False).result
    if not result.wasSuccessful():
        sys.exit(1)
    print("REAL-GAME-STOCK PASS")
