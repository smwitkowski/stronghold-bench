"""Naive reference for the win-speed score: the old points oracle. It razes the enemy's buildings nearest-first and goes
for the lord only at tick 2000 (12000 never reaches him with the on-screen view), so it wins later (it chases the game's points, not the win).
Oracle for skirmish-ai-parity: the skirmish-ai-real plan (feed the town, hire Arabian swordsmen from every idle
peasant, raze the enemy's buildings nearest-first, then kill the lord) played through the camera.

Each round it looks at home (build, hire, send the soldiers there to the front) and then at the front (order the
soldiers it sees to attack the nearest enemy building in view, or the lord once none are left or time is short). Enemy
buildings seen anywhere are remembered; a remembered one that is gone when the camera looks there is forgotten."""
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
known = {}  # enemy building id -> (type, x, y)
front = (kx - 75, ky)  # the instruction: the Rat's castle lies about 75 tiles west


def see(s):
    """Remember the enemy buildings in view; forget remembered ones in view that are gone."""
    rows = {y: (a, b) for y, a, b in s["view"]["rows"]}
    shown = {b["id"] for b in s["enemy"]["buildings"]}
    for i, (_, x, y) in list(known.items()):
        a, b = rows.get(y, (1, 0))
        if a <= x <= b and i not in shown:
            del known[i]
    known.update({b["id"]: (b["type"], b["x"], b["y"]) for b in s["enemy"]["buildings"]})


spots = {}  # front -> an open tile near it to march to (a building's own tile is not a place to stand)


def open_near(x, y):
    if (x, y) not in spots:
        rows = g.map(x - 12, y - 12, x + 12, y + 12).splitlines()
        cells = [(abs(c - 12) + abs(r - 12), x - 12 + c, y - 12 + r)
                 for r, row in enumerate(rows) for c, ch in enumerate(row) if ch in ".,"]
        spots[(x, y)] = min(cells)[1:] if cells else (x, y)
    return spots[(x, y)]


g.look(*front)
see(g.state())
keep = next(((x, y) for t, x, y in known.values() if t == "keep"), front)
while True:
    try:
        g.look(kx, ky)
        s = g.state()
        if s["ticks_left"] <= 0 or s["game_over"]:
            break
        see(s)
        while plan:
            kind, near = plan[0]
            try:
                g.build(kind, *g.find_sites(kind, 1, near)[0].values())
                plan.pop(0)
            except (CrusaderError, IndexError):
                break  # the wood is still on its way
        if any(b["type"] == "mercenary_post" for b in s["buildings"]) and s.get("idle_peasants", 0) > 0 and s["gold"] >= 80:
            try:
                g.recruit("arabian_swordsman", min(s["idle_peasants"], s["gold"] // 80, 50))
            except CrusaderError:
                pass
        home = [u["id"] for u in s["units"] if u["owner"] == 1 and u["type"] != "lord"]
        if s["tick"] >= GO:
            targets = [(x, y) for t, x, y in known.values() if t != "keep"]
            if targets and s["tick"] < KILL:
                front = min(targets, key=lambda p: (p[0] - front[0]) ** 2 + (p[1] - front[1]) ** 2)
            else:
                front = keep
            if home:
                g.move(home, *open_near(*front))
            g.look(*front)
            s = g.state()
            see(s)
            army = [u for u in s["units"] if u["owner"] == 1 and u["type"] != "lord"]
            here = [b for b in s["enemy"]["buildings"] if b["type"] != "keep"]
            lord = next((l for l in s["enemy"]["lords"] if l.get("id")), None)
            if army:
                cx, cy = sum(u["x"] for u in army) / len(army), sum(u["y"] for u in army) / len(army)
                if here and s["tick"] < KILL:
                    b = min(here, key=lambda b: (b["x"] - cx) ** 2 + (b["y"] - cy) ** 2)
                    g.attack_building([u["id"] for u in army], b["id"])
                    front = (b["x"], b["y"])
                elif lord:
                    g.attack([u["id"] for u in army], lord["id"])
        if DEBUG:
            print(s["tick"], "home", len(home), "known", len(known), "front", front, "gold", s["gold"],
                  "idle", s.get("idle_peasants"), "plan", len(plan), file=sys.stderr)
        g.advance(min(200, g.state()["ticks_left"]))
    except CrusaderError:
        s = g.state()
        if s["ticks_left"] <= 0 or s["game_over"]:
            break
