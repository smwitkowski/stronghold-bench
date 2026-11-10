"""Survey skirmish maps for model-vs-model play, and author a save on one (droplet, root).

  CRUSADER_CONTAINER=<own name> python3 tools/mvm_map_survey.py survey "Map A" "Map B" ...
  CRUSADER_CONTAINER=<own name> python3 tools/mvm_map_survey.py author "Map" --name bench-mvm-<slug>-v1

Each map starts fresh from the game's skirmish setup with one CPU lord in slot 2; that AI is switched off at the first
tick (the referee's three writes), so neither seat makes an opening, and the game runs SETTLE ticks while the lords,
starting troops and goods arrive. Then: are both seats equal (troops, stock, buildings), and how fair is the map
(tools/mvm_map.py: symmetry fit, keep-to-keep path both ways, resources within 30 and 50 tiles of each keep).
"""
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if os.environ.get("CRUSADER_CONTAINER", "sc") in {"sc", "rg", "peek8", "g5walls"}:
    raise SystemExit("set CRUSADER_CONTAINER to a container name of your own")
sys.path.insert(0, str(ROOT / "tools"))
import real_smoke as rs  # noqa: E402
import mvm_map  # noqa: E402
g = rs.g
SETTLE = 450


def start(map_name):
    rs.cold_container()
    pid = g.start_skirmish(map_name=map_name, ai="rat")
    g.ui_write(0x0191DE7C + 8, 0, pid=pid)  # the referee's AI-off writes (bridge/server.py)
    g.ui_write(0x0115BDF8 + 2 * g.STRIDE + 0x2300, 0, pid=pid)
    g.ui_write(0x0191DE10 + 8, 2, pid=pid)
    g.advance(SETTLE, pid)
    return pid


def seats(pid):
    out = {}
    names = {**g.BT_NAMES, **g.G2_BT}
    bs = g.buildings(pid, g.Terrain(pid), names)
    for p in (1, 2):
        st = g.read_state(pid, player=p)
        units = {}
        for u in g.units(pid):
            if u["owner"] == p:
                k = g.UNIT_NAMES.get(u["type"], "other")
                units[k] = units.get(k, 0) + 1
        out[p] = {"units": units, "stock": {k: v for k, v in st["stock"].items() if v},
                  "buildings": sorted(b["type"] for b in bs if b["owner"] == p), "tax": st["tax"] - 3,
                  "popularity": st["popularity"], "population": st["population"]}
    return out


def survey(maps):
    for name in maps:
        try:
            pid = start(name)
            t = g.Terrain(pid)
            m = mvm_map.measure(t, g.buildings(pid, t))
            s = seats(pid)
            r = m["resources"]
            keeps = {b["owner"]: (b["x"], b["y"]) for b in g.buildings(pid, t) if b["type"] == "keep" and b["owner"] in (1, 2)}
            half = {p: {"wood": 0, "iron": 0, "farmland": 0, "farmable": 0, "land": 0} for p in (1, 2)}
            for y in range(g.MAP_SIDE):  # each seat's whole half (the referee's build-half rule)
                for x in range(g.MAP_SIDE):
                    i = t.tile(x, y)
                    if i is None or not t.logic[i] & g.L_LAND:
                        continue
                    d = {p: (x - keeps[p][0]) ** 2 + (y - keeps[p][1]) ** 2 for p in (1, 2)}
                    p = 1 if d[1] < d[2] else 2 if d[2] < d[1] else None
                    if p:
                        lg, h = t.logic[i], half[p]
                        h["land"] += 1
                        h["wood"] += bool(lg & g.L_TREES)
                        h["iron"] += bool(lg & g.L_IRON)
                        h["farmland"] += bool(lg & g.L_FARMLAND)
                        h["farmable"] += bool(t.logic2[i] & g.FARMABLE)
            row = {"map": name, "equal_start": s[1] == s[2], "seats": s, "mirror": m["mirror"], "half": half,
                   "mismatch": round(m["mismatch_fraction"], 4), "path": m["path_length"],
                   "r30": {p: r[p][30] for p in (1, 2)} if 30 in r[1] else {p: r[str(p)]["30"] for p in (1, 2)},
                   "r50": {p: r[p][50] for p in (1, 2)} if 50 in r[1] else {p: r[str(p)]["50"] for p in (1, 2)}}
        except Exception as exc:  # a map with no second keep, or one the list does not hold
            row = {"map": name, "error": f"{type(exc).__name__}: {exc}"[:300]}
        print("SURVEY " + json.dumps(row, sort_keys=True, default=str), flush=True)
    subprocess.run(["docker", "rm", "-f", rs.CONTAINER], capture_output=True)


def author(name, save):
    pid = start(name)
    g.save_game(save, pid)
    g.advance(1, pid)
    src = f"{g.SAVES_DIR}/{save}.sav"
    g.wait_for(lambda: rs.in_game("test", "-s", src).returncode == 0, 30, "save file")
    import time
    time.sleep(2)
    dest = ROOT / f"bridge/saves/{save}.sav"
    subprocess.run(["docker", "cp", f"{rs.CONTAINER}:{src}", str(dest)], check=True)
    digest = rs.sha(dest)
    (ROOT / f"bridge/saves/{save}.sav.sha256").write_text(f"{digest}  bridge/saves/{save}.sav\n")
    print(f"AUTHORED {save} map {name!r} at tick {g.i32(pid, g.TICK)} sha256 {digest}")
    subprocess.run(["docker", "rm", "-f", rs.CONTAINER], capture_output=True)


if __name__ == "__main__":
    if sys.argv[1] == "survey":
        survey(sys.argv[2:])
    elif sys.argv[1] == "author":
        author(sys.argv[2], sys.argv[sys.argv.index("--name") + 1])
