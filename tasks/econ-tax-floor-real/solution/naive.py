"""Naive reference bot for calibration (not an agent solution): drop the tax to the lowest level (+1) for good and
let the 24 months run. No building, no ration changes."""
from crusader import Game

g = Game.connect()
g.set_tax(1)
while (s := g.state())["ticks_left"] > 0:
    g.advance(min(3000, s["ticks_left"]))
