"""Naive reference bot for calibration (not an agent solution): two apple orchards and a hunter's post at the first
legal sites (panning around the keep when the view has none), then let the 36 months run (as econ-food-rate-real's
naive bot)."""
from crusader import Game, CrusaderError

g = Game.connect()
kx, ky = next((b["x"], b["y"]) for b in g.state()["buildings"] if b["type"] == "keep")
spots = [(kx, ky), (kx + 30, ky), (kx, ky + 30), (kx - 30, ky), (kx, ky - 30)]
cam = spots[0]  # the camera starts on the keep
for kind in ("apple_orchard", "apple_orchard", "hunters_post"):
    for x, y in spots:
        if (x, y) != cam:
            g.look(x, y)
            cam = (x, y)
        sites = g.find_sites(kind, 1)
        if sites:
            break
    try:
        if sites:
            g.build(kind, sites[0]["x"], sites[0]["y"])
            g.advance(40)
    except CrusaderError:
        pass  # can't afford it
while (s := g.state())["ticks_left"] > 0:
    g.advance(min(3000, s["ticks_left"]))
