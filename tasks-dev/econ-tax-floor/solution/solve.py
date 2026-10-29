"""Oracle for econ-tax-floor: grow like the food oracle with no tax, then tax hard while popularity stays above the floor."""
from crusader import Game, CrusaderError

g = Game.connect()
TAX = {0: 1, 1: -2, 2: -4, 3: -6, 4: -8, 5: -12, 6: -16, 7: -20, 8: -24}  # popularity per month, from the docs
FARMS = ["hunters_post", "woodcutter", "dairy_farm", "woodcutter", "hunters_post", "woodcutter",
         "hunters_post", "woodcutter"]  # one of each food type first, wood to stop buying it


def try_build(kind):
    for site in g.find_sites(kind, limit=1):
        try:
            g.build(kind, site["x"], site["y"])
            return True
        except CrusaderError:
            pass
    return False


g.build("market", *g.find_sites("market", 1)[0].values())
chain = []
while True:
    s = g.state()
    if s["ticks_left"] == 0 or s["game_over"]:
        break
    if s["stock"]["wood"] < 150 and s["gold"] > 400:
        g.trade("wood", min(150, (s["gold"] - 300) // 4))
    while s["housing"] - s["population"] < 24 and try_build("hovel"):
        s = g.state()
    idle = s["idle_peasants"]
    while idle > 0:
        if FARMS:
            kind = FARMS.pop(0)
        elif not chain:
            chain = ["wheat_farm", "wheat_farm", "wheat_farm", "mill", "bakery", "bakery", "bakery"]
            kind = chain.pop(0)
        else:
            kind = chain.pop(0)
        if not try_build(kind):
            chain = []  # out of room for wheat: balance the chain, then fill what grass is left
            have = __import__("collections").Counter(b["type"] for b in g.state()["buildings"])
            if not ((have["bakery"] < have["wheat_farm"] and try_build("bakery"))
                    or (3 * have["mill"] < have["wheat_farm"] and try_build("mill"))
                    or try_build("apple_orchard") or try_build("dairy_farm")):
                break
        idle = g.state()["idle_peasants"]
    stock = sum(s["stock"][f] for f in ("apples", "cheese", "meat", "bread"))
    g.set_rations("double" if stock > 4 * s["population"] else "extra" if stock > 3 * s["population"] else "normal")
    if s["ticks_left"] <= 3 * 300:  # last three months: highest tax that keeps popularity above 40 at month end
        g.set_tax(max(lvl for lvl, pop in TAX.items() if s["popularity"] + pop + 11 >= 45))
    else:
        g.set_tax(-1 if s["gold"] > 600 else 0)
    g.advance(min(300, s["ticks_left"]))
