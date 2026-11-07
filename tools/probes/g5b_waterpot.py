"""G5b spike probe: what does a water pot do? New units, their types and states. Not a smoke."""
import os, sys
os.environ["CRUSADER_CONTAINER"] = "g5b-p3"
sys.path[:0] = ["tools", "bridge"]
import defence_smoke as d
g, es = d.g, d.es

game = d._game(d.SKIRMISH, name="g5b-p3")
p = game.pid
d._supply(game, buy=(("wood", 10),), stockpiles=1)
g.advance(400, pid=p)
keep = es._keep(p)
before = {u["id"]: u["type"] for u in g.units(p)}
pot = d._built(game, "water_pot", [keep["x"] + 10, keep["y"] + 14], ticks=50)
print("pot", pot, flush=True)
for k in range(6):
    g.advance(400, pid=p)
    new = [(u["id"], u["type"], u["owner"], u["x"], u["y"], d.struct.unpack_from("<h", d.es_blob(p, u["id"]), 0x2C0)[0])
           for u in g.units(p) if u["id"] not in before or before[u["id"]] != u["type"]]
    print("tick", 400 * (k + 1), "new/changed units", new, flush=True)
os.system("docker rm -f g5b-p3 >/dev/null 2>&1")
