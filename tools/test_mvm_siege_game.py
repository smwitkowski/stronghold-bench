"""Offline regression tests for player-specific siege/economy bridge paths."""
import io
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from bridge import real_game as real


class SiegeGameTest(unittest.TestCase):
    def setUp(self):
        self.game = real.Game.__new__(real.Game)
        self.game.pid = 123
        self.game.realtime = True
        self.game._check_budget = lambda: None
        self.game.finished = False
        self.game.rt_runout = False
        self.game.game_over = False
        self.game.engine_names = {next(iter(real.AMMO_ENGINES)): "catapult"}
        self.game._stock = lambda player=1: {"stone": 20 + player, "meat": player,
                                                 "cheese": player, "bread": player, "apples": player}

    def test_ammo_ownership_and_tag(self):
        kind = next(iter(real.AMMO_ENGINES))
        engine = {"id": 7, "owner": 2, "type": kind}
        with patch.object(real, "units", return_value=[engine]), patch.object(real, "queue_command") as queue:
            self.game.buy_ammo(7, player=2)
            queue.assert_called_once_with(real.BUY_AMMO, 7, pid=123, player=2)
            with self.assertRaises(real.RealGameError):
                self.game.buy_ammo(7, player=1)

    def test_food_flag_is_player_specific(self):
        granaries = [{"owner": 2, "type": "granary"}]
        mem = io.BytesIO(b"\0" * (real.FOOD_BANNED + real.STRIDE + 16))
        with patch.object(real, "Terrain"), patch.object(real, "buildings", return_value=granaries), \
             patch.object(real, "i32", return_value=0), patch("builtins.open", return_value=mem), \
             patch.object(real, "ui_write") as write:
            self.game.set_food_allowed("bread", False, player=2)
            write.assert_called_once_with(real.FOOD_BANNED + real.STRIDE + 2 * real.FOOD_SLOT["bread"],
                                          1, size=2, pid=123)
            with self.assertRaises(real.RealGameError):
                self.game.set_food_allowed("bread", False, player=1)

    def test_report_uses_player_stock_and_record(self):
        self.game._rec = lambda offset, p=1: p * 100 + offset
        self.assertEqual(self.game.report("food", player=2)["bread"], 2)
        self.assertEqual(self.game.report("fear", player=2)["good_things"], 200 + 0x212C)
        self.assertEqual(self.game.report("fear")["good_things"], 100 + 0x212C)

    def test_pending_siege_seat_survives_until_refusal(self):
        game = self.game
        game.menu = False
        game._pending = []
        game._pending_walls = []
        game._pending_demolish = []
        game.bt_names = {}
        game._engineers = lambda ids, player=1: self.assertEqual(player, 2)
        game._stock = lambda player=1: {"wood": 500, "stone": 500, "gold": 500}
        game._emit = lambda *args, **kwargs: None
        terrain = SimpleNamespace(site_error=lambda *args: None, tile=lambda *args: 0, building=[0])
        memory = io.BytesIO(b"\0" * (real.COSTS + 10000))
        with patch.object(real, "Terrain", return_value=terrain), patch.object(real, "game_refuses", return_value=None) as refuses, \
             patch.object(real, "select", return_value=4), patch.object(real, "queue_command"), \
             patch.object(real, "buildings", return_value=[]), patch("builtins.open", return_value=memory):
            game.build_siege([9], "catapult", 10, 11, player=2)
            self.assertEqual(game._pending, [("catapult", 10, 11, 2)])
            self.assertIn((10, 11), game._taken())
            game._resolve_pending()
            self.assertEqual(refuses.call_args.kwargs["player"], 2)
            self.assertEqual(game._pending, [])


if __name__ == "__main__":
    unittest.main()
