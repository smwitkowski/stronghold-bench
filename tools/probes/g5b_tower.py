"""G5b spike probe: path regions of a round tower's top, a wall joined to it and stairs onto the wall. Not a smoke."""
import os, struct, sys
os.environ["CRUSADER_CONTAINER"] = "g5b-p2"
sys.path[:0] = ["tools", "bridge"]
import defence_smoke as d
g, es = d.g, d.es

game = d._game(d.SKIRMISH, name="g5b-p2")
p = game.pid
d._supply(game, buy=(("stone", 40), ("wood", 10)), stockpiles=3)
keep = es._keep(p)
eng = d._army(game, {30: 2})[30]
s0 = game.find_sites("round_tower", 1, [keep["x"] + 14, keep["y"] + 10])[0]
game.build("round_tower", s0["x"], s0["y"])
g.advance(900, pid=p)
tx, ty = s0["x"], s0["y"]


def reg(x, y):
    t = g.Terrain(p)
    i = t.tile(x, y)
    with open(f"/proc/{p}/mem", "rb") as m:
        m.seek(g.PATH_REGION + 2 * i)
        r = struct.unpack("<h", m.read(2))[0]
    return (x, y, r, hex(t.logic[i] & 0x7FFFFFFF), t.height[i], t.building[i])


print("tower", s0, "top", [reg(tx + k, ty + k) for k in range(6)], flush=True)
print("east column", [reg(tx + 5, ty + k) for k in range(6)], [reg(tx + 6, ty + k) for k in range(6)], flush=True)
results = {}
for wy in range(ty + 2, ty + 5):
    r = es._try(lambda: game.build_wall(tx + 6, wy, tx + 10, wy))
    results[wy] = r[0]
    if r[0] == "accepted":
        break
g.advance(5, pid=p)
print("wall", wy, results, [reg(x, wy) for x in range(tx + 5, tx + 11)], flush=True)
st = None
for sx in (tx + 9, tx + 8, tx + 10):
    for sgn in (1, -1):
        r = es._try(lambda: game.build_wall(sx, wy + sgn, sx, wy + 6 * sgn, kind="stairs"))
        if r[0] == "accepted":
            st = (sx, sgn)
            break
    if st:
        break
g.advance(600, pid=p)
print("stairs", st, [reg(st[0], wy + k * st[1]) for k in range(1, 8)] if st else None, flush=True)
game.build("mangonel", tx + 3, ty + 3)
g.advance(60, pid=p)
e = next(u for u in g.units(p) if u["owner"] == 1 and u["type"] == 41)
print("engine", e, "at", reg(e["x"], e["y"]), "engineer", [reg(u["x"], u["y"]) for u in g.units(p) if u["id"] in eng], flush=True)
print("reachable", game._reachable(eng[0], e["id"]), flush=True)
print("man", es._try(lambda: game.man(eng, e["id"])), flush=True)
g.advance(1500, pid=p)
print("crew", struct.unpack_from("<h", d.es_blob(p, e["id"]), g.U_CREW)[0],
      [(u["x"], u["y"]) for u in g.units(p) if u["id"] in eng], flush=True)
os.system("docker rm -f g5b-p2 >/dev/null 2>&1")
