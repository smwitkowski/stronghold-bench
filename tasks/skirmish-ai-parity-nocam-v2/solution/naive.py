"""Naive reference for the win-speed score: the old points oracle. It razes the enemy's buildings nearest-first and goes
for the lord only at tick 2000 (12000 never reaches him with the on-screen view), so it wins later (it chases the game's points, not the win).
Oracle for skirmish-ai-real, using only the public SDK like an agent.

The score is the game's own skirmish score, which pays 100 points per building point razed (a granary or an armory is
10) on top of the troop value killed, and multiplies it all by 1.25 once the enemy lord is dead, which also ends the
match. So: feed the town (a granary takes in the starting bread; hovels for more peasants), hire Arabian swordsmen at
a mercenary post from every idle peasant, raze the enemy's buildings nearest-first with the whole army, and only then
kill the lord."""
import os
import sys

from crusader import Game, CrusaderError

DEBUG = os.environ.get("SK_DEBUG")
GO = int(os.environ.get("BOT_GO", "1600"))  # start razing at this tick
KILL = int(os.environ.get("BOT_KILL", "2000"))  # go for the lord by this tick even if buildings are left
g = Game.connect()
s = g.state()
kx, ky = next((b["x"], b["y"]) for b in s["buildings"] if b["type"] == "keep")
plan = [("mercenary_post", (kx + 17, ky)), ("granary", (kx + 6, ky + 6)), ("hovel", (kx - 6, ky + 6)),
        ("hovel", (kx - 2, ky + 9)), ("hovel", (kx - 8, ky + 12)), ("hovel", (kx + 2, ky + 12))]
while (s := g.state())["ticks_left"] > 0 and not s["game_over"]:
    while plan:
        kind, near = plan[0]
        try:
            g.build(kind, *g.find_sites(kind, 1, near)[0].values())
            plan.pop(0)
        except (CrusaderError, IndexError):
            break  # the wood is still on its way
    if any(b["type"] == "mercenary_post" for b in s["buildings"]) and s["idle_peasants"] > 0 and s["gold"] >= 80:
        try:
            g.recruit("arabian_swordsman", min(s["idle_peasants"], s["gold"] // 80, 50))
        except CrusaderError:
            pass
    army = [u for u in s["units"] if u["owner"] == 1 and u["type"] != "lord"]
    lord = next((l for l in s["enemy"]["lords"] if l["alive"]), None)
    targets = [b for b in s["enemy"]["buildings"] if b["type"] != "keep"]
    if army and s["tick"] >= GO:
        if targets and s["tick"] < KILL:
            cx, cy = sum(u["x"] for u in army) / len(army), sum(u["y"] for u in army) / len(army)
            b = min(targets, key=lambda b: (b["x"] - cx) ** 2 + (b["y"] - cy) ** 2)
            try:  # a unit can die while the call's cost runs
                g.attack_building([u["id"] for u in army], b["id"])
            except CrusaderError:
                pass
        elif lord:
            try:  # a unit can die while the call's cost runs
                g.attack([u["id"] for u in army], lord["id"])
            except CrusaderError:
                pass
    if DEBUG:
        print(s["tick"], "army", len(army), "gold", s["gold"], "idle", s["idle_peasants"], "enemy buildings", len(targets),
              "enemy soldiers", sum(1 for u in s["units"] if u["owner"] == 2 and u["type"] != "lord"),
              "score", s["game_score"]["score"], file=sys.stderr)
    try:
        g.advance(min(200, s["ticks_left"]))
    except CrusaderError:
        break  # the calls' cost used up the budget
