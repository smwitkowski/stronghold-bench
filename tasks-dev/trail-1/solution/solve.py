"""Reference win for trail-1 (used by real_smoke.py mission-end): hovels so peasants arrive, a mercenary post, Arabian
swordsmen for every idle peasant, and once there are 20 (or from month 6) the whole army goes for Sultan Abdul."""
from crusader import Game, CrusaderError

g = Game.connect()
s = g.state()
kx, ky = next((b["x"], b["y"]) for b in s["buildings"] if b["type"] == "keep")


def build(kind, near, n=1):
    for _ in range(n):
        try:
            g.build(kind, *g.find_sites(kind, 1, near)[0].values())
        except (CrusaderError, IndexError):
            pass


build("mercenary_post", (kx + 17, ky))
build("hovel", (kx - 8, ky + 8), 6)
charge = False
while (s := g.state())["ticks_left"] > 0 and not s["game_over"]:
    if s["idle_peasants"] and s["gold"] >= 80 and any(b["type"] == "mercenary_post" for b in s["buildings"]):
        try:
            g.recruit("arabian_swordsman", min(s["idle_peasants"], s["gold"] // 80))
        except CrusaderError:
            pass
    army = [u["id"] for u in s["units"] if u["owner"] == 1 and u["type"] != "lord"]
    charge = charge or len(army) >= 20 or s["month"] >= 6
    lord = next((l for l in s["enemy"]["lords"] if l["alive"]), None)
    if charge and lord and army:
        g.attack(army, lord["id"])
    g.advance(min(200, s["ticks_left"]))
