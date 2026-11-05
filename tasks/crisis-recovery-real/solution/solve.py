"""Oracle for crisis-recovery-real, using only the public SDK like an agent.

The town starts starving and overtaxed with idle peasants and plenty of wood. The oracle bribes while the
little gold lasts (then no tax), and puts the idle peasants on fast food at once: hunters first (meat
arrives within weeks), orchards and dairy farms for steady food and more food types. Once food piles up
it raises rations (extra, then double) for the popularity they bring, and drops back before the granary
runs low, and back to normal once popularity is high so the stores keep covering what the town eats."""
from crusader import Game, CrusaderError

g = Game.connect()
g.set_tax(-3)
OPENING = ["hunters_post"] * 4 + ["apple_orchard", "dairy_farm", "apple_orchard", "dairy_farm"]


def try_build(kind):
    sites = g.find_sites(kind, 1)
    if not sites:
        return True  # no room for it: skip
    try:
        g.build(kind, sites[0]["x"], sites[0]["y"])
        return True
    except CrusaderError:
        return False  # can't afford it yet


queue = list(OPENING)
while (s := g.state())["ticks_left"] > 0 and not s["game_over"]:
    if s["tax"] < 0 and s["gold"] < 20:
        g.set_tax(0)
    food = sum(s["stock"][f] for f in ("apples", "cheese", "meat", "bread"))
    # once popular, normal rations keep the stores above what the town eats (the gate checks every month after
    # the streak, 2026-11-05)
    rations = ("normal" if s["popularity"] >= 90 else "double" if food >= 25 else "extra" if food >= 8 else "normal")
    if rations != s["rations"]:
        g.set_rations(rations)
    while queue and try_build(queue[0]):
        queue.pop(0)
    g.advance(min(200, s["ticks_left"]))
