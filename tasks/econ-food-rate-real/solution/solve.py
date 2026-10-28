"""Oracle for econ-food-rate-real, using only the public SDK like an agent.

Wood is the binding resource early (Castle Builder starts with 50 and no gold), so it opens with
woodcutters, then adds the quickest food (hunters, orchards), a wheat-mill-bakery chain, and keeps
housing just ahead of the population so every peasant has a job."""
from crusader import Game, CrusaderError

g = Game.connect()
FOOD = ("apples", "cheese", "meat", "bread")
OPENING = ["woodcutter"] * 4 + ["hunters_post", "apple_orchard", "hunters_post", "hovel", "woodcutter",
                                 "apple_orchard", "wheat_farm", "mill", "bakery", "woodcutter", "hovel"]
CYCLE = ["apple_orchard", "woodcutter", "hunters_post", "apple_orchard", "hovel", "wheat_farm", "bakery",
         "woodcutter", "dairy_farm"]


def try_build(kind):
    sites = g.find_sites(kind, 1)
    if not sites:
        return True  # no room for it: skip
    try:
        g.build(kind, sites[0]["x"], sites[0]["y"])
        return True
    except CrusaderError:
        return False  # can't afford it yet


g.set_tax(0)
queue, cycle = list(OPENING), 0
while (s := g.state())["ticks_left"] > 0 and not s["game_over"]:
    if s["housing"] - s["population"] < 4:
        try_build("hovel")
    while True:
        if not queue:
            queue.append(CYCLE[cycle % len(CYCLE)])
            cycle += 1
        if not try_build(queue[0]):
            break
        queue.pop(0)
    food = sum(s["stock"][f] for f in FOOD)
    g.set_rations("extra" if food > 3 * max(s["population"], 1) else "normal")
    g.advance(min(200, s["ticks_left"]))
