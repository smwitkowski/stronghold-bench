"""Live map measurement for M1. No game is started by importing this module.

Stone's terrain encoding is not established by real_game; report it as unknown,
not as zero. Path lengths are conservative four-neighbour paths over tiles that
Terrain.free considers buildable, ignoring transient units but blocking buildings.
"""
from collections import deque
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "bridge"))
import real_game as g


def measure(terrain, building_records, side=None):
    side = g.MAP_SIDE if side is None else side
    keeps = {}
    for player in (1, 2):
        records = [b for b in building_records if b["owner"] == player and b["type"] == "keep"]
        if len(records) != 1:
            raise ValueError(f"expected one keep for player {player}, got {len(records)}")
        bid = records[0]["id"]
        tiles = {(x, y) for y in range(side) for x in range(side)
                 if (i := terrain.tile(x, y)) is not None and terrain.building[i] == bid}
        if not tiles:
            raise ValueError(f"keep {bid} has no terrain footprint")
        keeps[player] = tiles
    centers = {p: (sum(x for x, _ in ts) / len(ts), sum(y for _, y in ts) / len(ts))
               for p, ts in keeps.items()}
    # Fit the supported grid symmetries to the actual footprint centres.
    transforms = {
        "point": lambda x, y: (side - 1 - x, side - 1 - y),
        "vertical-axis": lambda x, y: (side - 1 - x, y),
        "horizontal-axis": lambda x, y: (x, side - 1 - y),
        "diagonal-axis": lambda x, y: (y, x),
        "anti-diagonal-axis": lambda x, y: (side - 1 - y, side - 1 - x),
    }
    def fit(transform):
        x, y = transform(*centers[1]); a, b = centers[2]
        return (x-a)**2 + (y-b)**2
    mirror = min(transforms, key=lambda name: fit(transforms[name]))
    transform = transforms[mirror]
    # Match the bridge map() rendering, including building types.
    names = {b["id"]: b["type"] for b in building_records}
    def tile_signature(x, y):
        if terrain.tile(x, y) is None:
            return None
        i = terrain.tile(x, y)
        logic = terrain.logic[i]
        return (terrain.char(x, y, names), bool(logic & g.L_TREES), bool(logic & g.L_IRON),
                bool(logic & g.L_FARMLAND), bool(terrain.logic2[i] & g.FARMABLE))
    mismatch = sum(tile_signature(x, y) != tile_signature(*transform(x, y))
                   for y in range(side) for x in range(side))
    counts = {}
    for p, (cx, cy) in centers.items():
        counts[p] = {}
        for radius in (30, 50):
            n = {"wood": 0, "stone": None, "iron": 0, "farmland": 0, "farmable": 0, "water": 0, "passable": 0, "oasis": None}
            for y in range(side):
                for x in range(side):
                    if (x-cx)**2 + (y-cy)**2 > radius**2:
                        continue
                    i = terrain.tile(x, y)
                    if i is None:
                        continue
                    lg = terrain.logic[i]
                    n["wood"] += bool(lg & g.L_TREES)
                    n["iron"] += bool(lg & g.L_IRON)
                    n["farmland"] += bool(lg & g.L_FARMLAND)
                    n["farmable"] += bool(terrain.logic2[i] & g.FARMABLE)
                    n["water"] += not bool(lg & g.L_LAND)
                    n["passable"] += bool(lg & g.L_LAND) and not bool(lg & (g.L_BLOCKED | g.L_WALL)) and not terrain.building[i]
            counts[p][radius] = n
    def passable(x, y):
        i = terrain.tile(x, y)
        if i is None:
            return False
        lg = terrain.logic[i]
        return bool(lg & g.L_LAND) and not lg & (g.L_BLOCKED | g.L_WALL) and not terrain.building[i]
    def distance(src, dst):
        # Start/end just outside each footprint; the keeps themselves are blocked.
        def neighbors(x, y):
            return ((x+1,y), (x-1,y), (x,y+1), (x,y-1))
        starts = {q for t in keeps[src] for q in neighbors(*t) if passable(*q)}
        ends = {q for t in keeps[dst] for q in neighbors(*t) if passable(*q)}
        queue = deque((q, 0) for q in starts); seen = set(starts)
        while queue:
            (x, y), d = queue.popleft()
            if (x, y) in ends:
                return d
            for q in neighbors(x, y):
                if q not in seen and passable(*q):
                    seen.add(q); queue.append((q, d+1))
        return None
    return {"keep_centers": centers, "mirror": mirror, "mirror_fit_distance": fit(transform)**0.5,
            "mismatch_fraction": mismatch / (side * side),
            "mismatch_definition": "rendered terrain/building plus raw tree, iron, farmland and farmable flags",
            "resources": counts,
            "path_length": {"1_to_2": distance(1, 2), "2_to_1": distance(2, 1)},
            "path_definition": "4-neighbor conservative buildable terrain, excluding units; between passable tiles adjacent to keeps",
            "resource_definitions": "wood=L_TREES; iron=L_IRON; farmland=L_FARMLAND; farmable=FARMABLE logic2; water=not L_LAND; passable=land excluding blocked, walls and buildings (units ignored); stone=unknown; oasis=unknown"}


def mvm_map():
    """Cold live smoke; caller must configure dedicated container names."""
    import os
    import mvm_smoke
    import real_smoke as rs
    container = os.environ.get("CRUSADER_CONTAINER")
    if not os.environ.get("BENCH_SIDE") or not container:
        print("MVM-MAP FAIL BENCH_SIDE and CRUSADER_CONTAINER must be set")
        return 1
    if (container == os.environ["BENCH_SIDE"] or container in {"sc", "rg", "peek8", "g5walls"} or container != rs.CONTAINER
            or os.environ["BENCH_SIDE"] in {"sc", "rg", "peek8", "g5walls"}):
        print("MVM-MAP FAIL CRUSADER_CONTAINER must name a dedicated non-protected container")
        return 1
    cid = None
    try:
        cid = rs.subprocess.run(["docker", "run", "-d", "--name", container, rs.IMAGE],
                                check=True, capture_output=True, text=True).stdout.strip()
        os.environ["BENCH_CONTAINER_ID"] = cid
        game = g.Game(json.loads((ROOT / "bridge/scenarios/skirmish-ai-real.json").read_text()), seed=1)
        pid = game.pid
        terrain = g.Terrain(pid)
        result = measure(terrain, g.buildings(pid, terrain))
        print("MVM-MAP measurement", json.dumps(result, sort_keys=True))
        print("MVM-MAP PASS supported classifications measured; stone and oasis unknown")
        return 0
    except Exception as exc:
        print(f"MVM-MAP FAIL {type(exc).__name__}: {exc}")
        return 1
    finally:
        if cid:
            rs.subprocess.run(["docker", "rm", "-f", cid], capture_output=True)


def _self_test():
    class Synthetic:
        def __init__(self):
            self.logic = [g.L_LAND] * 49
            self.logic2 = [0] * 49
            self.building = [0] * 49
            self.building[8] = 1
            self.building[40] = 2
            self.logic[9] |= g.L_TREES
            self.logic[10] |= g.L_IRON | g.L_FARMLAND
            self.logic2[11] = g.FARMABLE
        def tile(self, x, y):
            return y * 7 + x if 0 <= x < 7 and 0 <= y < 7 else None
        def char(self, x, y, names):
            i = self.tile(x, y)
            return names[self.building[i]] if self.building[i] else str(self.logic[i]) + ":" + str(self.logic2[i])
    t = Synthetic()
    records = [{"id": 1, "owner": 1, "type": "keep"}, {"id": 2, "owner": 2, "type": "keep"}]
    result = measure(t, records, 7)
    assert result["mirror"] == "point" and result["mirror_fit_distance"] == 0
    assert result["mismatch_fraction"] > 0
    assert result["resources"][1][30] == {"wood": 1, "stone": None, "iron": 1, "farmland": 1, "farmable": 1, "water": 0, "passable": 45, "oasis": None}
    assert result["path_length"]["1_to_2"] == result["path_length"]["2_to_1"]
    assert result["path_length"]["1_to_2"] is not None
    t.logic = [0] * 49
    assert measure(t, records, 7)["path_length"] == {"1_to_2": None, "2_to_1": None}
    try:
        measure(t, records[:1], 7)
    except ValueError:
        pass
    else:
        raise AssertionError("missing keep accepted")
    print("MVM-MAP-OFFLINE PASS")


if __name__ == "__main__":
    if sys.argv[1:] == ["--self-test"]:
        _self_test()
    else:
        raise SystemExit("Use --self-test, or run the registered live smoke")
