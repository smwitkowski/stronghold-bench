"""Naive reference bot for calibration (not an agent solution): recruit every idle peasant with the weapons already in
the armory (archers, then spearmen) and leave the soldiers where they appear. No trade, no demolishing, no orders."""
from crusader import Game, CrusaderError

g = Game.connect()
while (s := g.state())["ticks_left"] > 0:
    idle = s["idle_peasants"]
    for unit, weapon in (("archer", "bows"), ("spearman", "spears")):
        n = min(idle, s["stock"][weapon], 50)
        if n > 0:
            try:
                g.recruit(unit, n)
                idle -= n
            except CrusaderError:
                pass
    g.advance(min(100, s["ticks_left"]))
