"""Offline regression for referee wall visibility and scenario level gating."""
import json
import sys
from pathlib import Path
from unittest.mock import patch, mock_open

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "bridge"))
import mvm_view as view


class Terrain:
    # keep, stockpile, tower, gatehouse, plain wall, stairs, own wall
    logic = [0x102, 0x502, 0x500, 0x500, 0x100, 0x100 | view.L_STAIRS, 0x100, 0x100]
    building = [0, 1, 2, 3, 0, 0, 0, 4]

    def tile(self, x, y):
        return x if y == 0 and 0 <= x < len(self.logic) else None


camera = view.Camera({(0, 0): (0, 0)}, {(0, 0): (0, 0)}, (0, 0))
camera.region = {0: (0, 7)}
owners = bytes([1, 1, 1, 1, 1, 1, 0, 1])
assert camera.walls(Terrain(), owners, 1) == [[4, 0, 2, "wall"], [5, 0, 2, "stairs"]]

class Game:
    pid = 1
    unit_names = {}
    bt_names = {}

    def state(self, player):
        return {}


scenarios = [(path.name, json.loads(path.read_text()).get("sdk_level", 1))
             for path in sorted((ROOT / "bridge/scenarios").glob("*.json"))]
assert scenarios
with patch.object(view, "Terrain", return_value=Terrain()), patch.object(view, "units", return_value=[]), \
        patch.object(view, "buildings", return_value=[]), patch("builtins.open", mock_open(read_data=owners)):
    for name, level in scenarios:
        game = Game()
        game.level = level
        result = view.game_state(game, 1, camera)
        assert ("walls" in result["enemy"]) == (level >= 5), name
        print(f"{name} sdk_level={level} walls={level >= 5}")
print("MVM-WALLS PASS")
