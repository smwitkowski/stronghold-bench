#!/usr/bin/env python3
"""Offline regression for paused MVM equal-start setup dispatch."""
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from bridge import real_game as rg
from bridge.mvm_setup import equalize_start, SETTLE_TICKS


class EqualStartChecks(unittest.TestCase):
    def test_setup_effects_settle_before_pause_snapshot(self):
        game = rg.Game.__new__(rg.Game)
        game.pid, game.realtime, game._mvm_paused = 1, False, True
        game._deferred_effects, game.start_tick, game.bt_names = [], 100, {}
        world = {"buildings": [{"owner": 2, "type": "granary"},
                               {"owner": 2, "type": "apple_orchard"}],
                 "units": [{"id": 1, "owner": 1, "type": 1},
                           {"id": 2, "owner": 2, "type": 2}], "orders": [], "calls": []}
        class Real:
            UNIT_NAMES = {1: "archer", 2: "spearman"}
            POPULARITY_X100, STRIDE = 100, 10
            Terrain = staticmethod(lambda pid: object())
            read_state = staticmethod(lambda pid, player: {"tax": 0, "popularity": 50})
            units = staticmethod(lambda pid: list(world["units"]))
            buildings = staticmethod(lambda *args: list(world["buildings"]))
            set_tax = staticmethod(lambda *args, **kwargs: None)
            ui_write = staticmethod(lambda *args, **kwargs: None)
            @staticmethod
            def advance(ticks, pid):
                world["calls"].append("advance")
                for kind, payload, player in world["orders"]:
                    if kind == "build":
                        world["buildings"].append({"owner": player, "type": payload})
                    else:
                        world["units"][:] = [u for u in world["units"] if u["id"] not in payload]
        def dispatch(kind, payload, player):
            world["calls"].append(kind)
            world["orders"].append((kind, payload, player))
        game.find_sites = lambda kind, limit, near, player: [{"x": 1, "y": 1}]
        game.build = lambda kind, x, y, player: game._effect(dispatch, "build", kind, player)
        game.disband = lambda ids, player: game._effect(dispatch, "disband", ids, player)
        game._resolve_pending = lambda: None
        game._stock = lambda player: {"gold": 2000}
        with patch.object(rg, "Terrain", Real.Terrain), \
             patch.object(rg, "units", Real.units), \
             patch.object(rg, "buildings", Real.buildings), \
             patch.object(rg, "idle_peasants", return_value=0), \
             patch.object(rg, "i32", return_value=0):
            result = equalize_start(game, Real, {1: (0, 0), 2: (5, 5)})
            # server.Referee snapshots immediately after equalize_start returns.
            game._snapshot_stock()
        self.assertEqual(world["calls"], ["build", "build", "disband", "disband", "advance"])
        self.assertEqual(game.start_tick, 100 + SETTLE_TICKS)
        self.assertEqual(result["after"][1]["buildings"], ["apple_orchard", "granary"])
        self.assertEqual(game._units_snapshot, [])
        self.assertEqual(sorted(b["type"] for b in game._buildings_snapshot if b["owner"] == 1),
                         ["apple_orchard", "granary"])
        self.assertEqual(game._deferred_effects, [])


if __name__ == "__main__":
    unittest.main()
