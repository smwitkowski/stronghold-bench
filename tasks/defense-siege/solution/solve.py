"""Oracle for defense-siege: archers on the towers nearest the gate focus the enemy archers,
spearmen wait behind the gate."""
import math

from crusader import Game

g = Game.connect()
rows = g.map().splitlines()
gate = next((x, y) for y, r in enumerate(rows) for x, c in enumerate(r) if c == "D")
towers = sorted(((x, y) for y, r in enumerate(rows) for x, c in enumerate(r) if c == "T"),
                key=lambda t: (t[0] - gate[0]) ** 2 + (t[1] - gate[1]) ** 2)
archers = g.recruit("archer", 24)
post = {}
for i in range(0, len(archers), 4):
    g.move(archers[i:i + 4], *towers[i // 4])
    post.update({a: towers[i // 4] for a in archers[i:i + 4]})
g.move(g.recruit("spearman", 20), gate[0] - 2, gate[1])

while not (s := g.state())["game_over"] and s["ticks_left"]:
    if any(e["type"] == "siege_defeated" for e in g.events()):
        break
    red_archers = [u for u in s["units"] if u["owner"] == "red" and u["type"] == "archer"]
    for u in s["units"]:
        if u["id"] not in post:
            continue
        px, py = post[u["id"]]
        in_range = [r for r in red_archers if math.hypot(r["x"] - px, r["y"] - py) <= 11]
        if in_range:
            g.attack([u["id"]], min(in_range, key=lambda r: math.hypot(r["x"] - px, r["y"] - py))["id"])
        elif u["target"]:
            g.move([u["id"]], px, py)
    g.advance(10 if s["tick"] >= 1800 else 1800 - s["tick"])
