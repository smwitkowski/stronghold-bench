"""Oracle for econ-food-rate-parity-nocam (the econ-food-rate-real oracle; calls cost game time here), using only the public SDK like an agent.

The save starts with a small town whose spare peasants sit idle. The oracle puts them to work at once on
food (orchards, dairy farms, hunters), keeps enough woodcutters for a steady wood supply, adds a wheat ->
mill -> bakery chain, and keeps housing ahead of the population so new peasants keep arriving. Rations
stay normal: food eaten never lowers food delivered, but extra rations would drain the granary."""
from crusader import Game, CrusaderError

g = Game.connect()
OPENING = ["apple_orchard", "dairy_farm", "hunters_post", "woodcutter", "apple_orchard", "dairy_farm",
           "woodcutter", "apple_orchard", "hovel", "dairy_farm", "woodcutter", "apple_orchard", "hovel"]
CYCLE = ["apple_orchard", "woodcutter", "dairy_farm", "hovel", "apple_orchard", "wheat_farm", "mill",
         "bakery", "woodcutter", "dairy_farm", "hovel", "apple_orchard", "wheat_farm", "bakery"]


def try_build(kind):
    sites = g.find_sites(kind, 1)
    if not sites:
        return True  # no room for it: skip
    try:
        g.build(kind, sites[0]["x"], sites[0]["y"])
        return True
    except CrusaderError:
        return False  # can't afford it yet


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
    try:
        g.advance(min(400, g.state()["ticks_left"]))
    except CrusaderError:
        break  # the calls' cost used up the budget
