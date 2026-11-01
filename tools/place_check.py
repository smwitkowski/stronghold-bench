"""Does the game's own placement check (real_game.game_refuses) predict what the game builds? Run on the droplet, as root:

  python3 tools/place_check.py [--save bench-skirmish-v1] [--n 30]

For barracks, mercenary posts and granaries: spots the bridge's terrain check accepts (near the keep, where agents
build, and anywhere on the map), the game's verdict on each, then the build itself; prints the confusion matrix and
the reason codes seen. PASS when every verdict matches what the game did.
"""
import argparse
import collections
import os
import random
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "bridge"))
import real_game as g  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("--save", default="bench-skirmish-v1")
ap.add_argument("--n", type=int, default=30)
ap.add_argument("--types", default="barracks,mercenary_post,granary")
a = ap.parse_args()

name = os.environ.get("BENCH_SIDE", "rg-place")
os.environ["CRUSADER_CONTAINER"] = g.CONTAINER = name
subprocess.run(["docker", "rm", "-f", name], capture_output=True)
cid = subprocess.run(["docker", "run", "-d", "--name", name, "crusader-base:1.41"], check=True, capture_output=True,
                     text=True).stdout.strip()
os.environ["BENCH_CONTAINER_ID"] = cid
try:
    pid = g.load_save(a.save, seed=1)
    g.advance(1, pid)
    rng = random.Random(1)
    t = g.Terrain(pid)
    keep = next(b for b in g.buildings(pid, t) if b["type"] == "keep" and b["owner"] == 1)
    matrix, reasons = collections.Counter(), collections.Counter()
    for building in a.types.split(","):
        size = g.BUILDINGS[building][1]
        near = t.find_sites(building, 4 * a.n, (keep["x"] + 3, keep["y"] + 3))[::4]
        anywhere = [(x, y) for x, y in ((rng.randrange(400), rng.randrange(400)) for _ in range(20000))
                    if t.site_error(building, x, y) is None]
        spots = [(s["x"], s["y"]) for s in near][: a.n // 2] + anywhere[: a.n - min(len(near), a.n // 2)]
        for x, y in spots:
            t = g.Terrain(pid)
            if t.site_error(building, x, y) is not None:  # an earlier build took the spot
                continue
            verdict = g.game_refuses(building, x, y, pid)
            for good in ("wood", "stone", "gold"):  # test only, right before the build: the game recounts the stock
                g.write_i32(pid, g.STOCK + 4 * g.GOODS[good], 500)  # from the stores once time moves
            g.build(building, x, y, pid)
            g.advance(2, pid)
            t = g.Terrain(pid)
            i = t.tile(x, y)
            built = t.building[i] > 0
            matrix[(building, "game check ok" if verdict is None else "game check refused",
                    "built" if built else "dropped")] += 1
            if verdict is not None:
                reasons[(building, g.place_reason(verdict))] += 1
            if (verdict is None) != built:
                print(f"MISMATCH {building} ({x},{y}) verdict {verdict} built {built}")
    for k, n in sorted(matrix.items()):
        print(*k, n)
    for k, n in sorted(reasons.items()):
        print("reason", *k, n)
    bad = sum(n for (b, v, r), n in matrix.items() if (v == "game check ok") != (r == "built"))
    print(f"PLACE-CHECK {'PASS' if not bad else 'FAIL'} {sum(matrix.values()) - bad}/{sum(matrix.values())} predicted")
    sys.exit(1 if bad else 0)
finally:
    subprocess.run(["docker", "rm", "-f", name], capture_output=True)
