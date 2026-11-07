"""G5b spike probe: where does a raw kind-26 (crenellated wall) line change tiles? Not a smoke."""
import os, sys
os.environ["CRUSADER_CONTAINER"] = "g5b-p1"
sys.path[:0] = ["tools", "bridge"]
import defence_smoke as d
g, es = d.g, d.es

game = d._game(d.SKIRMISH, name="g5b-p1")
p = game.pid
d._supply(game, buy=(("stone", 30),), stockpiles=3)
keep = es._keep(p)
a, b = d._free_line(p, [keep["x"] - 8, keep["y"] + 26], n=8)
game.build_wall(*a, *b)
g.advance(10, pid=p)
far_a, far_b = d._free_line(p, [keep["x"] + 10, keep["y"] + 34], n=6, avoid={(x, a[1] + e) for x in range(a[0] - 2, b[0] + 3) for e in range(-3, 4)})


def show(tag, y, x0, x1):
    t = g.Terrain(p)
    print(tag, [(x, y, hex(t.logic[t.tile(x, y)] & 0x7FFFFFFF), t.height[t.tile(x, y)]) for x in range(x0, x1 + 1)], flush=True)


def kind26(tag, x1, y1, x2, y2):
    s0 = game._stock()["stone"]
    g.queue_command(g.PLACE_WALL, x1, y1, x2, y2, 26, 60, pid=p)
    g.advance(10, pid=p)
    print(tag, "stone", s0 - game._stock()["stone"], flush=True)


show("wall row", a[1], a[0], b[0])
show("beside row before", a[1] + 1, a[0], b[0])
kind26("over wall", a[0], a[1], a[0] + 3, a[1])
show("wall row after over", a[1], a[0], b[0])
kind26("beside wall", a[0], a[1] + 1, b[0], a[1] + 1)
show("beside row after", a[1] + 1, a[0], b[0])
kind26("far open ground", *far_a, *far_b)
show("far row after", far_a[1], far_a[0], far_b[0])
os.system("docker rm -f g5b-p1 >/dev/null 2>&1")
