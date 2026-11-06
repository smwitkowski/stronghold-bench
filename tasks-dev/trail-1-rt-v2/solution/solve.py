"""Reactive real-time bot for trail-1-rt (the winnability check): hovels and a mercenary post, assassins (fast; the
slow swordsmen lost 40% on the way) for every idle peasant, the army held at home until it is big (or can grow no more),
then sent at Sultan Abdul all together (at 25, 1 of 3 trials stalled at 39% hp); later recruits follow in groups of REINFORCE. A failing attack falls back home
to regroup. Our lord is never ordered. It reads the state about every 100 ticks and
keeps running until the game ends the mission or the budget is spent."""
import time

from crusader import Game, CrusaderError

UNIT, LAUNCH, REINFORCE, RETREAT = "assassin", 50, 8, 0.3  # fall back when under 30% of the launch size are left
ARCHER_EVERY = 4  # every 4th recruit an Arabian archer (75 gold), to shoot the fire throwers that stopped the assassins
g = Game.connect()
s = g.state()
kx, ky = next((b["x"], b["y"]) for b in s["buildings"] if b["type"] == "keep")
home = (kx + 10, ky + 4)


def say(*a):
    print(f"[{time.strftime('%H:%M:%S')} tick {s['tick']}]", *a, flush=True)


def build(kind, near, n=1):
    for _ in range(n):
        try:
            g.build(kind, *g.find_sites(kind, 1, near)[0].values())
        except (CrusaderError, IndexError):
            pass


build("mercenary_post", (kx + 17, ky))
build("hovel", (kx - 8, ky + 8), 10)
launched, last_hp, sent, full_hp = 0, None, set(), None
while (s := g.state())["ticks_left"] > 0 and not s["game_over"]:
    if s["idle_peasants"] and s["gold"] >= 60 and any(b["type"] == "mercenary_post" for b in s["buildings"]):
        hired = sum(1 for u in s["units"] if u["owner"] == 1 and u["type"] != "lord")
        unit, cost = ("arabian_archer", 75) if hired % ARCHER_EVERY == ARCHER_EVERY - 1 else (UNIT, 60)
        try:
            g.recruit(unit, 1 if unit == "arabian_archer" else min(s["idle_peasants"], s["gold"] // cost, ARCHER_EVERY - 1 - hired % ARCHER_EVERY))
        except CrusaderError:
            pass
    army = [u["id"] for u in s["units"] if u["owner"] == 1 and u["type"] != "lord"]
    lord = next((l for l in s["enemy"]["lords"] if l["alive"]), None)
    stuck = s["gold"] < 60 and not s["idle_peasants"]  # the army can grow no more
    if launched and not army and s["gold"] < 60:  # nothing left to fight with: stop (the run-out plays the rest)
        say("no army and no gold left; stopping")
        break
    try:
        if not launched and lord and (len(army) >= LAUNCH or (stuck and len(army) >= 10)):
            launched = len(army)
            say(f"attack with {launched}, gold {s['gold']}, Sultan hp {lord.get('hp')}")
        full_hp = full_hp or (lord and lord.get("hp"))
        fresh = [u for u in army if u not in sent]
        if launched and lord and army:
            if len(army) < RETREAT * launched and lord.get("hp", 0) > 0.3 * full_hp:
                say(f"fall back with {len(army)}, Sultan hp {lord.get('hp')}")
                g.move(army, *home)
                launched, sent = 0, set()
            else:
                group = [u for u in army if u in sent] + (fresh if len(fresh) >= REINFORCE or stuck else [])
                if len(group) > len(sent & set(army)):
                    say(f"{len(group) - len(sent & set(army))} more join the attack")
                sent = set(group)
                g.attack(group, lord["id"])
                if len(fresh) < REINFORCE and fresh and not stuck:
                    g.move(fresh, *home)
        elif army and not launched:
            g.move(army, *home)
        if launched and not sent:
            sent = set(army)
    except CrusaderError as e:
        say("refused:", e)
    if lord and lord.get("hp") != last_hp:
        last_hp = lord.get("hp")
        say(f"Sultan hp {last_hp}, army {len(army)}")
    try:
        g.advance(min(100, s["ticks_left"]))
    except CrusaderError as e:  # the game ended the mission while we waited
        say("advance:", e)
        break
say("done:", g.state()["game_over"])
