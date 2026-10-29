"""Naive reference bot for calibration (not an agent solution): once a month, build an apple orchard and
a hovel if it can afford them. No woodcutters, no other food, no tax or ration changes."""
from crusader import Game, CrusaderError

g = Game.connect()
while (s := g.state())["ticks_left"] > 0 and not s["game_over"]:
    for kind in ("apple_orchard", "hovel"):
        sites = g.find_sites(kind, 1)
        try:
            if sites:
                g.build(kind, sites[0]["x"], sites[0]["y"])
        except CrusaderError:
            pass  # can't afford it
    g.advance(min(800, s["ticks_left"]))
