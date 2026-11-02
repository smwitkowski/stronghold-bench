"""Naive reference for skirmish-ai-real: hire Arabian swordsmen at a mercenary post whenever a peasant is idle (no food
store, no extra housing), and send whatever army there is at the enemy lord every 200 ticks."""
from crusader import Game, CrusaderError

g = Game.connect()
s = g.state()
kx, ky = next((b["x"], b["y"]) for b in s["buildings"] if b["type"] == "keep")
post = False
while (s := g.state())["ticks_left"] > 0 and not s["game_over"]:
    if not post:
        try:
            g.build("mercenary_post", *g.find_sites("mercenary_post", 1, (kx + 17, ky))[0].values())
            post = True
        except (CrusaderError, IndexError):
            pass
    if s["idle_peasants"] > 0 and s["gold"] >= 80 and any(b["type"] == "mercenary_post" for b in s["buildings"]):
        try:
            g.recruit("arabian_swordsman", min(s["idle_peasants"], s["gold"] // 80))
        except CrusaderError:
            pass
    lord = next((l for l in s["enemy"]["lords"] if l["alive"]), None)
    army = [u["id"] for u in s["units"] if u["owner"] == 1 and u["type"] != "lord"]
    if lord and army:
        try:  # a unit can die while the call's cost runs
            g.attack(army, lord["id"])
        except CrusaderError:
            pass
    try:
        g.advance(min(200, s["ticks_left"]))
    except CrusaderError:
        break  # the calls' cost used up the budget
