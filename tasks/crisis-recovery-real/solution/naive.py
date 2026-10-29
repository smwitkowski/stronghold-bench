"""Naive reference bot for calibration (not an agent solution): switch to a small bribe (-1) for good, put up the oracle's
opening food buildings (four hunters' posts, two orchards, two dairy farms) at the first legal sites, then
let the 18 months run. No ration changes, no further building.
Sanity runs of simpler bots never recovered (raw 0, the same as the idle town): tax 0, -1 or -3 with only
two hunters' posts and an orchard, and tax 0 with these eight buildings, all left popularity below 50 and
the town at 4 peasants."""
from crusader import Game, CrusaderError

g = Game.connect()
g.set_tax(-1)
for kind in ["hunters_post"] * 4 + ["apple_orchard", "dairy_farm", "apple_orchard", "dairy_farm"]:
    sites = g.find_sites(kind, 1)
    try:
        if sites:
            g.build(kind, sites[0]["x"], sites[0]["y"])
            g.advance(40)
    except CrusaderError:
        pass  # can't afford it
while (s := g.state())["ticks_left"] > 0:
    g.advance(min(3000, s["ticks_left"]))
