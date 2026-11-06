"""Oracle for the win-speed score (skirmish_win): a rush. Hire Arabian swordsmen at a mercenary post from every idle
peasant and send the whole army at the enemy lord every 200 ticks from the start (measured 2026-11-05: rushing beats
waiting; an attack after ~tick 2000 meets the grown enemy army and fails)."""
from crusader import Game, CrusaderError

g = Game.connect()
s = g.state()
kx, ky = next((b["x"], b["y"]) for b in s["buildings"] if b["type"] == "keep")
v = g.look(kx - 75, ky)  # the instruction: the Rat's castle lies about 75 tiles west
ex, ey = next(((b["x"], b["y"]) for b in g.state()["enemy"]["buildings"] if b["type"] == "keep"), v["center"])
post = False
while True:
    g.look(kx, ky)
    s = g.state()
    if s["ticks_left"] <= 0 or s["game_over"]:
        break
    if not post:
        try:
            g.build("mercenary_post", *g.find_sites("mercenary_post", 1, (kx + 17, ky))[0].values())
            post = True
        except (CrusaderError, IndexError):
            pass
    if s.get("idle_peasants", 0) > 0 and s["gold"] >= 80 and any(b["type"] == "mercenary_post" for b in s["buildings"]):
        try:
            g.recruit("arabian_swordsman", min(s["idle_peasants"], s["gold"] // 80))
        except CrusaderError:
            pass
    home = [u["id"] for u in s["units"] if u["owner"] == 1 and u["type"] != "lord"]
    try:
        if home:
            g.move(home, ex + 4, ey + 4)
        g.look(ex, ey)
        s = g.state()
        lord = next((l for l in s["enemy"]["lords"] if l.get("id")), None)
        army = [u["id"] for u in s["units"] if u["owner"] == 1 and u["type"] != "lord"]
        if lord and army:
            g.attack(army, lord["id"])
        g.advance(min(200, s["ticks_left"]))
    except CrusaderError:
        if g.state()["ticks_left"] <= 0:
            break
