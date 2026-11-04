"""Naive reference bot for calibration (not an agent solution): put two apple orchards and a hunter's
post at the first legal sites, then just let the 36 months run. No woodcutters, housing, or tax and
ration changes. (A first version that kept adding orchards and hovels every month walled in its own
granary: deliveries stopped at month 10 and the town starved, scoring below the idle town.)"""
from crusader import Game, CrusaderError

g = Game.connect()
for kind in ("apple_orchard", "apple_orchard", "hunters_post"):
    sites = g.find_sites(kind, 1)
    try:
        if sites:
            g.build(kind, sites[0]["x"], sites[0]["y"])
            g.advance(40)
    except CrusaderError:
        pass  # can't afford it
while (s := g.state())["ticks_left"] > 0:
    try:
        g.advance(min(3000, g.state()["ticks_left"]))
    except CrusaderError:
        break  # the calls' cost used up the budget
