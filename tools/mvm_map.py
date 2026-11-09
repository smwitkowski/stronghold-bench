#!/usr/bin/env python3
"""Measure a paused game's public 400x400 SDK map; use --self-check offline.

Keep centres are supplied explicitly: map() cannot reliably identify both keeps.
Counts describe visible map characters, not hidden terrain below buildings. The
bridge renders trees, stone and iron as the same ^, so their counts are unknown.
Paths are four-neighbour estimates on visible terrain, not game pathfinding.
"""
import argparse
from collections import deque
import json
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "sdk"))
from crusader import Game


def parse_grid(raw):
    rows = raw.split("\n")
    if len(rows) != 400 or any(len(row) != 400 for row in rows):
        raise ValueError("expected a complete 400x400 map, including spaces")
    return rows


def transforms(n):
    return {"point": lambda x, y: (n - 1 - x, n - 1 - y),
            "vertical_axis": lambda x, y: (n - 1 - x, y),
            "horizontal_axis": lambda x, y: (x, n - 1 - y)}


def measure(rows, keep1, keep2, radius):
    n = len(rows)
    if not n or any(len(row) != n for row in rows):
        raise ValueError("map must be square")
    if not math.isfinite(radius) or radius < 0:
        raise ValueError("radius must be a finite nonnegative number")
    for x, y in (keep1, keep2):
        if not (0 <= x < n and 0 <= y < n):
            raise ValueError("keep coordinates outside map")
    choices = transforms(n)
    # Fit to both keep positions. Ties retain the stated point-first order.
    name = min(choices, key=lambda k: sum((a-b)**2 for a, b in zip(choices[k](*keep1), keep2)))
    transform = choices[name]
    mismatches = sum(rows[y][x] != rows[ty][tx]
                     for y in range(n) for x in range(n)
                     for tx, ty in [transform(x, y)])

    def resources(keep):
        counts = {"wood": None, "stone": None, "iron": None, "farmland": 0, "oasis": 0}
        for y in range(n):
            for x in range(n):
                if (x-keep[0])**2 + (y-keep[1])**2 <= radius**2:
                    c = rows[y][x]
                    if c == "f": counts["farmland"] += 1
                    if c == ",": counts["oasis"] += 1
        return counts

    def bfs(start, end):
        # Both keep centres are allowed as endpoints even if building tiles.
        queue = deque([(start, 0)])
        seen = {start}
        while queue:
            (x, y), distance = queue.popleft()
            if (x, y) == end:
                return distance
            for nx, ny in ((x+1,y),(x-1,y),(x,y+1),(x,y-1)):
                p = (nx, ny)
                if (0 <= nx < n and 0 <= ny < n and p not in seen
                        and (p == end or rows[ny][nx] in ".,f")):
                    seen.add(p)
                    queue.append((p, distance+1))
        return None

    return {"mirror": name, "keep_fit_squared_error": sum((a-b)**2 for a,b in zip(transform(*keep1), keep2)),
            "mismatch_fraction": mismatches / (n*n), "radius": radius,
            "resources": {"keep1": resources(keep1), "keep2": resources(keep2)},
            "bfs_steps": {"keep1_to_keep2": bfs(keep1, keep2), "keep2_to_keep1": bfs(keep2, keep1)},
            "assumptions": ["Mismatch compares rendered characters, including buildings and off-map spaces.",
                            "Resources under buildings are hidden; ^ conflates trees, stone, iron and other obstacles.",
                            "f is farmland; comma is farmable ground (oasis proxy); categories are visible-only.",
                            "BFS uses four directions and only . , f tiles plus endpoint centres; it is not game pathfinding."]}


def self_check():
    rows = [".....", ".f,f.", "..^..", ".f,f.", "....."]
    result = measure(rows, (0, 0), (4, 4), 2)
    assert result["mirror"] == "point" and result["mismatch_fraction"] == 0
    assert result["bfs_steps"] == {"keep1_to_keep2": 8, "keep2_to_keep1": 8}
    assert result["resources"]["keep1"]["farmland"] == 1
    assert result["resources"]["keep1"]["iron"] is None
    changed = rows.copy(); changed[0] = "^...."
    assert measure(changed, (0, 0), (4, 4), 2)["mismatch_fraction"] == 2/25
    blocked = [".....", "^^^^^", ".....", ".....", "....."]
    assert measure(blocked, (0, 0), (4, 4), 1)["bfs_steps"]["keep1_to_keep2"] is None
    assert measure(rows, (0, 1), (4, 1), 1)["mirror"] == "vertical_axis"
    print("MVM-MAP-SELF-CHECK PASS")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--self-check", action="store_true")
    parser.add_argument("--url", help="bridge URL (or CRUSADER_URL)")
    parser.add_argument("--keep1", nargs=2, type=int, metavar=("X", "Y"))
    parser.add_argument("--keep2", nargs=2, type=int, metavar=("X", "Y"))
    parser.add_argument("--radius", type=float, default=50)
    args = parser.parse_args()
    if args.self_check:
        self_check(); return
    if args.keep1 is None or args.keep2 is None:
        parser.error("--keep1 and --keep2 centres are required")
    grid = parse_grid(Game.connect(url=args.url).map())
    print(json.dumps(measure(grid, tuple(args.keep1), tuple(args.keep2), args.radius), indent=2))


if __name__ == "__main__":
    main()
