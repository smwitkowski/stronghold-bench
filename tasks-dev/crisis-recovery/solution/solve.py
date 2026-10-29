"""Oracle for crisis-recovery: stop the tax, buy food, plant fast, bribe until the town is happy."""
from crusader import Game, CrusaderError

g = Game.connect()


def try_build(kind):
    for site in g.find_sites(kind, limit=1):
        try:
            g.build(kind, site["x"], site["y"])
            return True
        except CrusaderError:
            pass
    return False


g.set_tax(0)
try_build("market")
for kind in ["hunters_post", "dairy_farm", "apple_orchard", "apple_orchard"]:
    try_build(kind)
while True:
    s = g.state()
    if s["ticks_left"] == 0 or s["game_over"]:
        break
    need = s["population"] * 1.5
    food = {f: s["stock"][f] for f in ("apples", "cheese", "meat", "bread")}
    short = int(need - sum(food.values())) + 5
    if short > 0:  # buy the cheapest variety we lack, else apples
        g.trade("apples", min(short, max(0, s["gold"] - 60) // 8) or 1) if s["gold"] >= 8 else None
    s = g.state()
    if s["stock"]["wood"] < 10 and s["gold"] > 100:
        g.trade("wood", 10)
    while s["idle_peasants"] > 0 and (try_build("apple_orchard") or try_build("hunters_post")):
        s = g.state()
    stock = sum(s["stock"][f] for f in ("apples", "cheese", "meat", "bread"))
    g.set_rations("extra" if stock >= 1.5 * s["population"] + 5 else "normal")
    g.set_tax(-2 if s["popularity"] < 50 and s["gold"] > 0.8 * s["population"] + 50 else 0)
    g.advance(300)
