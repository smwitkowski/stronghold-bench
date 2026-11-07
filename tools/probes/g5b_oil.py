"""G5b spike probe: when does a waiting engineer on oil duty get a pot? Not a smoke."""
import os, struct, sys
os.environ["CRUSADER_CONTAINER"] = "g5b-p4"
sys.path[:0] = ["tools", "bridge"]
import defence_smoke as d
g, es = d.g, d.es

game = d._game(d.SKIRMISH, name="g5b-p4")
p = game.pid
d._supply(game)
keep = es._keep(p)
eng = d._army(game, {30: 3})[30]
sm = d._built(game, "oil_smelter", [keep["x"] + 8, keep["y"] + 14], ticks=600)
game.oil_duty(eng, sm["id"])
f = lambda i: tuple(struct.unpack_from("<h", d.es_blob(p, i), o)[0] for o in (0x2C0, 0x2A0, 0x388))
B = lambda off: g.i32(p, 0xF98520 + sm["id"] * 0x32C + off) & 0xFFFF
for k in range(30):
    g.advance(300, pid=p)
    print("t", 300 * (k + 1), "stock", B(0x150), "slot", B(0x2B4), "phase", B(0x12C), {i: f(i) for i in eng},
          "pitch", game._stock()["pitch"], flush=True)
    c = [i for i in eng if game._carries_oil(i) and f(i)[0] == 9]
    if c:
        u = next(u for u in g.units(p) if u["id"] == c[0])
        print("pour", es._try(lambda: game.pour_oil(c[:1], u["x"] + 4, u["y"] + 4)), flush=True)
        for j in range(6):
            g.advance(100, pid=p)
            w = next(u for u in g.units(p) if u["id"] == c[0])
            print("p", (w["x"], w["y"]), f(c[0]), flush=True)
        break
os.system("docker rm -f g5b-p4 >/dev/null 2>&1")
