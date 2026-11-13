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
        snapshots = []
        def terrain(pid):
            value = {"version": len(snapshots)}
            snapshots.append(value)
            return value
        with patch.object(rg, "Terrain", side_effect=terrain), \
             patch.object(rg, "idle_peasants", return_value=1), \
             patch.object(rg, "i32", return_value=1):
            game._snapshot_stock()
            first = game._check_terrain()
            self.assertIs(game._check_terrain(), first)
            self.assertEqual(len(snapshots), 1)
            game._snapshot_stock()
            self.assertIsNot(game._check_terrain(), first)
            game._mvm_paused = False
            self.assertIsNot(game._check_terrain(), game._check_terrain())


if __name__ == "__main__":
    unittest.main()
