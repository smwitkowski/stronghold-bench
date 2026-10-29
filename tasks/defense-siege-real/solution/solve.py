"""Oracle for defense-siege-real, using only the public SDK like an agent.

Soldiers are limited by idle peasants, so free the workers first: demolish the woodcutters and hunters' posts (their
workers go back to the campfire; the orchards keep the town fed). Then recruit every idle peasant as soon as one is
there (archers while there are bows, then spearmen), buy bows and spears at the market to keep the armory stocked,
and let the soldiers defend around the barracks and the keep on their own: in tests, attack orders pulled them apart
and the attackers' macemen reached the lord."""
import os
import sys

from crusader import Game, CrusaderError

DEBUG = os.environ.get("SIEGE_DEBUG")
g = Game.connect()
for b in g.state()["buildings"]:
    if b["type"] in ("woodcutter", "hunters_post"):
        g.demolish(b["id"])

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
    for weapon in ("bows", "spears"):
        if s["stock"][weapon] < 5 and s["gold"] >= 400:
            try:
                g.trade(weapon, 10)
            except CrusaderError:
                pass
    if DEBUG:
        mine = sum(1 for u in s["units"] if u["owner"] == 1 and u["type"] != "lord")
        print(s["tick"], "army", mine, "idle", s["idle_peasants"], "gold", s["gold"], file=sys.stderr)
    g.advance(min(100, s["ticks_left"]))
