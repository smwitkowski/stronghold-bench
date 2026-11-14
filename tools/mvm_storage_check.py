#!/usr/bin/env python3
"""Offline checks for MVM market destination storage guards."""
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from bridge import real_game as rg


class StorageChecks(unittest.TestCase):
    def game(self, paused=True):
        game = rg.Game.__new__(rg.Game)
        game.pid, game.realtime, game._mvm_paused = 1, False, paused
        game.finished = game.rt_runout = False
        game.game_over = None
        game._check_budget = lambda: None
        game._reserved = {}
        game._stock_snapshot = {1: {good: 1000 for good in rg.GOODS}}
        game._base_buildings_snapshot = []
        game._pending = []
        game._deferred_effects = []
        game._mvm_trade_pending = []
        return game

    def test_all_goods_require_owned_starting_storage(self):
        for storage, goods in (("stockpile", rg.STORE_GOODS), ("armory", rg.WEAPON_GOODS),
                               ("granary", rg.FOODS)):
            for good in goods:
                with self.subTest(storage=storage, good=good), patch.object(rg, "i32", return_value=1):
                    game = self.game()
                    game._base_buildings_snapshot = [{"owner": 2, "type": storage}]
                    game._pending = [(storage, 1, 1, 1)]
                    with self.assertRaisesRegex(rg.RealGameError, f"build a {storage} first"):
                        game.trade(good, 5)
                    self.assertEqual(game._deferred_effects, [])
                    self.assertEqual(game._reserved, {})
                    game._base_buildings_snapshot.append({"owner": 1, "type": storage})
                    self.assertEqual(game.trade(good, 5)["queued"], "buy")

    def test_sells_and_non_mvm_buys_are_unchanged(self):
        for good in ("wood", "bows", "bread"):
            with self.subTest(good=good), patch.object(rg, "i32", return_value=1):
                game = self.game()
                self.assertEqual(game.trade(good, -50)["queued"], "sell")
                game = self.game(False)
                with patch.object(rg, "queue_command"):
                    self.assertEqual(game.trade(good, 5)["queued"], "buy")


if __name__ == "__main__":
    unittest.main()
