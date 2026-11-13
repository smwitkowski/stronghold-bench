#!/usr/bin/env python3
"""Exercise the ring smoke against a small synthetic terrain, without a game."""
import contextlib
import io
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "sdk"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bridge"))
from types import SimpleNamespace
from unittest.mock import patch

import mvm_siege_smoke as smoke

SIDE = 25
LAND, WALL, BLOCKED = 1, 2, 4
logic = [LAND] * (SIDE * SIDE)
building = [0] * (SIDE * SIDE)
owners = bytearray(SIDE * SIDE)

def tile(x, y):
    return y * SIDE + x if 0 <= x < SIDE and 0 <= y < SIDE else None

class Terrain:
    def __init__(self, pid):
        self.logic, self.building = logic, building
    tile = staticmethod(tile)

class Bot:
    def __init__(self, seat):
        self.seat = seat
        self.ring_done = True
        self.ring_baseline_open = True
        self.ring_inside = self.ring_outside = {}
        self.walls, self.error = 48, None
        self._plan = {"bounds": (5, 5, 19, 19), "towers": [(8, 4), (15, 4)], "gate": (10, 17)}
    def step(self, player):
        pass
    def resolved(self, result):
        pass
    @staticmethod
    def _line(a, b):
        dx = (b[0] > a[0]) - (b[0] < a[0])
        dy = (b[1] > a[1]) - (b[1] < a[1])
        return [(a[0] + n * dx, a[1] + n * dy) for n in range(max(abs(b[0]-a[0]), abs(b[1]-a[1]))+1)]

class Player:
    def __init__(self):
        self.deleted = []
    def state(self):
        return {"buildings": [{"id": 11, "type": "lookout_tower", "x": 8, "y": 4},
                              {"id": 12, "type": "lookout_tower", "x": 15, "y": 4},
                              {"id": 13, "type": "gatehouse", "x": 10, "y": 17}]}
    def delete_wall(self, x, y):
        logic[tile(x, y)] &= ~WALL
        self.deleted.append({"ok": True})

def turn(players, ticks):
    results = [{"results": p.deleted[:]} for p in players]
    for p in players:
        p.deleted.clear()
    return results

for a, b in [((5, 5), (19, 5)), ((5, 19), (19, 19)),
             ((5, 5), (5, 19)), ((19, 5), (19, 19))]:
    for x, y in Bot._line(a, b):
        logic[tile(x, y)] |= WALL
# Objects overlap wall flags, specifically testing filler classification order.
for x in range(8, 11):
    building[tile(x, 5)] = 11
for x in range(15, 18):
    building[tile(x, 5)] = 12
for x in range(10, 15):
    building[tile(x, 19)] = 13
# All walls belong to seat 1; only its assertions are checked in this fixture.
g = SimpleNamespace(Terrain=Terrain, game_pid=lambda: 1, read_bytes=lambda *args: owners,
                    TMS=0, WALL_OWNER=0, N_TILES=len(logic), L_LAND=LAND, L_WALL=WALL, L_BLOCKED=BLOCKED)
checks = {}
def check(name, condition, detail):
    checks[name] = (condition, detail)
output = io.StringIO()
with patch.object(smoke, "Castle2Bot", Bot), patch.object(smoke, "_turn", turn), \
     patch.object(smoke, "_ring", lambda p, b: {"ring_closed": True}), contextlib.redirect_stdout(output):
    smoke._check([Player(), Player()], check, g)
assert checks["p1-ring-objects"][0], checks["p1-ring-objects"]
assert checks["p1-wall-section"][0], checks["p1-wall-section"]
assert "perimeter fillers={'lookout_tower': 6, 'gatehouse': 5}" in checks["p1-ring-objects"][1]
assert all(f"p1-candidate-rejection side={side}" in output.getvalue() for side in ("top", "bottom"))
assert "building:" in output.getvalue()
print("MVM-SIEGE-SMOKE-OFFLINE PASS")
