"""Offline regression for referee site searches beyond the legacy probe cap."""
import sys
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bridge"))
import real_game as rg


def main():
    terrain = rg.Terrain.__new__(rg.Terrain)
    n = rg.MAP_SIDE ** 2
    terrain.row_start = [y * rg.MAP_SIDE for y in range(rg.MAP_SIDE)]
    terrain.row_lo = terrain.row_start[:]
    terrain.row_hi = [start + rg.MAP_SIDE for start in terrain.row_start]
    terrain.logic = [rg.L_LAND] * n
    terrain.logic2 = [0] * n
    terrain.building = [0] * n
    terrain.unit = [0] * n
    terrain.height = [0] * n

    def search(**kwargs):
        calls = []
        def accept(x, y):
            calls.append((x, y))
            return len(calls) == 11
        diagnostics = {}
        sites = terrain.find_sites("hovel", limit=1, near=(200, 200), accept=accept,
                                   diagnostics=diagnostics, **kwargs)
        return sites, calls, diagnostics

    legacy, calls, diag = search()
    assert not legacy and len(calls) == 10 and diag["probe_limit_reached"]
    unlimited, calls, diag = search(probe_limit=None)
    assert unlimited == [{"x": calls[10][0], "y": calls[10][1]}]
    assert len(calls) == 11 and not diag["probe_limit_reached"]
    limited, calls, diag = search(probe_limit=3)
    assert not limited and len(calls) == 3 and diag["probe_limit_reached"]

    game = rg.Game.__new__(rg.Game)
    game.building_names = {"hovel"}
    game.level = 1
    game.menu = False
    game.pid = 1
    game._check = lambda condition, message: None if condition else (_ for _ in ()).throw(AssertionError(message))
    game._taken = lambda: set()
    game._home = lambda player: (200, 200)
    with patch.object(rg, "Terrain", return_value=terrain), patch.object(rg, "game_refuses", return_value=None):
        assert game.find_sites("hovel", limit=1, player=2, probe_limit=None)
    print("MVM-SITE PASS: legacy cap, unlimited search, finite cap, and Game forwarding")


if __name__ == "__main__":
    main()
