"""Oracle for econ-food-rate-parity: the econ-food-rate-real oracle played through the camera. Builds go where the
camera looks; when the view has no room for the next building, it pans to the next spot around the keep. Every call
costs game time here, so it looks only when the current view is full."""
from crusader import Game, CrusaderError

g = Game.connect()
OPENING = ["apple_orchard", "dairy_farm", "hunters_post", "woodcutter", "apple_orchard", "dairy_farm",
           "woodcutter", "apple_orchard", "hovel", "dairy_farm", "woodcutter", "apple_orchard", "hovel"]
CYCLE = ["apple_orchard", "woodcutter", "dairy_farm", "hovel", "apple_orchard", "wheat_farm", "mill",
         "bakery", "woodcutter", "dairy_farm", "hovel", "apple_orchard", "wheat_farm", "bakery"]
s = g.state()
kx, ky = next((b["x"], b["y"]) for b in s["buildings"] if b["type"] == "keep")
SPOTS = [(kx, ky)] + [(kx + dx, ky + dy) for dx, dy in ((30, 0), (0, 30), (-30, 0), (0, -30),
                                                        (30, 30), (-30, 30), (30, -30), (-30, -30))]
at = [0]  # index into SPOTS of where the camera is (the game starts it on the keep)


def try_build(kind):
    for i in [(at[0] + k) % len(SPOTS) for k in range(len(SPOTS))]:  # from the current spot, each spot once
        if i != at[0]:
            g.look(*SPOTS[i])
            at[0] = i
        sites = g.find_sites(kind, 1)
        if sites:
            try:
                g.build(kind, sites[0]["x"], sites[0]["y"])
                return True
            except CrusaderError:
                return False  # can't afford it yet
    return True  # no room anywhere: skip it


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
        break  # the calls used up the budget
