"""Offline synthetic-state tests for SiegeBot decisions; no game is started."""
import copy
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "tools"), str(ROOT / "sdk")]
from mvm_bots import SiegeBot


class FakeGame:
    def __init__(self, state):
        self.current = state
        self.orders = []
        self.site_queries = []
        self.views = []

    def state(self):
        return copy.deepcopy(self.current)

    def look(self, x, y):
        self.views.append((x, y))
        return {}

    def find_sites(self, kind, limit=1, near=None):
        self.site_queries.append((kind, near))
        return [{"x": 30, "y": 40}]

    def __getattr__(self, name):
        def order(*args):
            self.orders.append((name, args))
        return order


def state(guild=True, units=(), walls=(), gold=1000, stone=20):
    buildings = [{"type": "keep", "x": 10, "y": 10}]
    if guild:
        buildings.append({"type": "engineers_guild"})
    return {"buildings": buildings, "units": list(units), "gold": gold,
            "idle_peasants": 10, "stock": {"stone": stone},
            "minimap": [[100, 100, 2]],
            "enemy": {"walls": list(walls), "buildings": []}}


def unit(ident, kind, **extra):
    return {"id": ident, "type": kind, "owner": 1, "x": 40, "y": 40, **extra}


def resolve(bot, ok=True):
    bot.resolved({"results": [{"ok": ok} for _ in bot.pending]})


class SiegeBotTest(unittest.TestCase):
    def test_opening_and_recruitment_are_bounded(self):
        bot = SiegeBot(1)
        game = FakeGame(state(guild=False))
        bot.step(game)
        self.assertEqual(game.orders, [("set_tax", (1,)),
                                       ("build", ("engineers_guild", 30, 40))])
        resolve(bot)
        game.orders.clear()
        game.current = state(units=[unit(1, "engineer")])
        game.current["idle_peasants"] = 1
        bot.step(game)
        self.assertEqual(game.orders, [("recruit", ("engineer", 1))])

    def test_builder_pairs_and_failed_execution_retry(self):
        engineers = [unit(i, "engineer") for i in range(1, 5)]
        bot, game = SiegeBot(1), FakeGame(state(units=engineers))
        bot.turn = 1
        bot.step(game)
        self.assertEqual(game.orders, [("build_siege", ([1, 2], "catapult", 30, 40))])
        resolve(bot, False)
        game.orders.clear()
        bot.step(game)
        self.assertEqual(game.orders[0][1][0], [1, 2])
        resolve(bot)
        game.orders.clear()
        bot.step(game)
        self.assertEqual(game.orders[0][1][0], [3, 4])
        resolve(bot)
        game.orders.clear()
        bot.step(game)
        self.assertFalse(any(name == "build_siege" for name, _ in game.orders))

    def test_wall_target_ammo_and_breach(self):
        bot = SiegeBot(1)
        bot.turn = 1
        engine = unit(9, "catapult", ammo=5, x=90, y=100)
        game = FakeGame(state(units=[engine], walls=[[101, 100, 2, "wall"], [104, 100, 2, "wall"]]))
        bot.step(game)
        self.assertIn(("attack_wall", ([9], 101, 100)), game.orders)
        self.assertEqual((bot.engines, bot.engines_fired), (1, 0))
        resolve(bot)
        game.orders.clear()
        game.current["units"][0]["ammo"] = 0
        game.current["enemy"]["walls"] = []
        bot.step(game)
        self.assertIn(("buy_ammo", (9,)), game.orders)
        self.assertIn(("build", ("mercenary_post", 30, 40)), game.orders)
        self.assertEqual((bot.engines, bot.engines_fired), (1, 1))

    def test_gatehouse_priority_disappearance_and_breach_move(self):
        bot = SiegeBot(1)
        bot.turn = 1
        game = FakeGame(state(units=[unit(9, "catapult", x=90, y=100), unit(10, "arabian_swordsman")],
                              walls=[[101, 100, 2, "wall"]]))
        game.current["buildings"].append({"type": "mercenary_post"})
        game.current["enemy"]["buildings"] = [{"id": 42, "type": "gatehouse", "x": 102, "y": 100}]
        bot.step(game)
        self.assertIn(("attack_building", ([9], 42)), game.orders)
        self.assertFalse(any(name == "attack_wall" for name, _ in game.orders))
        resolve(bot)
        game.orders.clear()
        game.current["enemy"]["buildings"] = []
        bot.step(game)
        self.assertEqual(game.views[-1], (102, 100))
        self.assertIn(("move", ([10], 102, 100)), game.orders)

    def test_failed_engine_command_is_retried(self):
        bot = SiegeBot(1)
        bot.turn = 1
        game = FakeGame(state(units=[unit(9, "catapult", x=90, y=100)]))
        game.current["idle_peasants"] = 0
        game.current["enemy"]["buildings"] = [{"id": 42, "type": "gatehouse", "x": 102, "y": 100}]
        bot.step(game)
        self.assertEqual(game.orders, [("attack_building", ([9], 42))])
        resolve(bot, False)
        game.orders.clear()
        bot.step(game)
        self.assertEqual(game.orders, [("attack_building", ([9], 42))])

    def test_far_engine_moves_then_attacks_in_range(self):
        bot = SiegeBot(1)
        bot.turn = 1
        game = FakeGame(state(units=[unit(9, "catapult", ammo=5)],
                              walls=[[101, 100, 2, "wall"]]))
        game.current["idle_peasants"] = 0
        bot.step(game)
        moves = [args for name, args in game.orders if name == "move"]
        self.assertEqual(len(moves), 1)
        self.assertEqual(moves[0][0], [9])
        self.assertFalse(any(name == "attack_wall" for name, _ in game.orders))
        x, y = moves[0][1:]
        distance = ((x - 101)**2 + (y - 100)**2) ** 0.5
        self.assertGreaterEqual(distance, 22)
        self.assertLessEqual(distance, 25)
        self.assertLess(x, 101)
        self.assertLess(y, 100)
        resolve(bot)
        game.orders.clear()
        game.current["units"][0].update(x=80, y=100)
        bot.step(game)
        self.assertIn(("attack_wall", ([9], 101, 100)), game.orders)
        resolve(bot)
        game.orders.clear()
        bot.step(game)
        self.assertFalse(any(name == "attack_wall" for name, _ in game.orders),
                         "reissuing a continuing attack can reset firing progress")

    def test_stalled_engine_eventually_retries_move(self):
        bot = SiegeBot(1)
        bot.turn = 1
        game = FakeGame(state(units=[unit(9, "catapult", ammo=5)],
                              walls=[[101, 100, 2, "wall"]]))
        game.current["idle_peasants"] = 0
        bot.step(game)
        first = [order for order in game.orders if order[0] == "move"]
        self.assertEqual(len(first), 1)
        resolve(bot)
        retry_turns = []
        for turn in range(1, 21):
            game.orders.clear()
            bot.step(game)
            if any(name == "move" for name, _ in game.orders):
                retry_turns.append(turn)
            resolve(bot)
        self.assertTrue(retry_turns, "stationary engine must eventually receive another move")
        previous = 0
        for turn in retry_turns:
            self.assertGreaterEqual(turn - previous, 3)
            previous = turn

    def test_enemy_units_not_controlled_and_low_resources_not_spent(self):
        bot = SiegeBot(1)
        bot.turn = 1
        foreign = {**unit(8, "catapult", ammo=0), "owner": 2}
        game = FakeGame(state(units=[foreign, unit(1, "engineer"), unit(2, "engineer")], gold=149, stone=0))
        bot.step(game)
        self.assertFalse(any(name in ("build_siege", "attack_wall", "buy_ammo") for name, _ in game.orders))
        self.assertEqual(bot.engines, 0)


if __name__ == "__main__":
    unittest.main()
