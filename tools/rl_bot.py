"""Parametric skirmish bot for the learning experiment (goal ladder-and-learning). Public SDK only, like an agent.
Parameters come from the BOT_PARAMS env var (JSON); missing ones take DEFAULTS. Each parameter has a range in PARAMS.
  python3 tools/rl_bot.py --params        list the parameters
  BOT_PARAMS='{"go": 400}' CRUSADER_URL=... python3 tools/rl_bot.py   play one game (as a task solution does)
Plan: feed the town (granary + `hovels` hovels), hire mercenaries from idle peasants (a share `archers` of Arabian
archers, the rest Arabian swordsmen) while gold >= `reserve`, keep `home` soldiers at home, and from tick `go` send the
rest at the enemy lord every `every` ticks once at least `muster` are ready. `tax` is set once at the start."""
import json
import os
import sys

PARAMS = {  # name: (low, high, integer?)
    "go": (0, 3000, True),        # tick of the first attack
    "muster": (1, 40, True),      # soldiers needed before an attack is sent
    "every": (50, 800, True),     # ticks between orders
    "archers": (0.0, 0.6, False), # share of hires that are Arabian archers
    "assassins": (0.0, 1.0, False),  # share of hires that are assassins (hidden until they strike; trail-1-rt bot)
    "hovels": (0, 6, True),       # hovels built for more peasants
    "home": (0, 10, True),        # soldiers kept at home as a guard
    "reserve": (0, 400, True),    # gold kept back from hiring
    "lord": (0, 1, True),         # 1: your own lord joins the attacks (his death scores 0)
    "tax": (0, 4, True),          # tax level set at the start (SDK -3..8; 0 = no tax, 1..4 = light to heavy)
    "target": (0, 1, True),       # 0: the first enemy lord listed; 1: the enemy lord nearest your keep (missions with several)
    "waves": (0, 1, True),        # 1: after the first attack, send only soldiers still near your keep, `muster` at a time
    "fire": (0.0, 1.0, False),    # share of hires that are fire throwers (strong against massed spearmen)
    "slaves": (0.0, 1.0, False),  # share of hires that are slaves, sent to burn the target lord's buildings (not his keep)
}
DEFAULTS = {"go": 400, "muster": 1, "every": 200, "archers": 0.0, "assassins": 0.0, "hovels": 4, "home": 0, "reserve": 0, "lord": 0, "tax": 0, "target": 0, "waves": 0, "fire": 0.0, "slaves": 0.0}


def clamp(p):
    out = {}
    for k, (lo, hi, integer) in PARAMS.items():
        v = min(hi, max(lo, float(p.get(k, DEFAULTS[k]))))
        out[k] = int(round(v)) if integer else round(v, 3)
    return out


def play(p):
    from crusader import Game, CrusaderError
    g = Game.connect()
    s = g.state()
    kx, ky = next((b["x"], b["y"]) for b in s["buildings"] if b["type"] == "keep")
    spots = [(kx - 6, ky + 6), (kx - 2, ky + 9), (kx - 8, ky + 12), (kx + 2, ky + 12), (kx - 12, ky + 8), (kx + 6, ky + 14)]
    plan = [("mercenary_post", (kx + 17, ky)), ("granary", (kx + 6, ky + 6))] + [("hovel", xy) for xy in spots[:p["hovels"]]]
    if p["tax"]:
        try:
            g.set_tax(p["tax"])
        except CrusaderError:
            pass
    hired, sent, last = 0, set(), None
    while (s := g.state())["ticks_left"] > 0 and not s["game_over"]:
        while plan:
            kind, near = plan[0]
            try:
                g.build(kind, *g.find_sites(kind, 1, near)[0].values())
                plan.pop(0)
            except (CrusaderError, IndexError):
                break  # wood still on its way
        if any(b["type"] == "mercenary_post" for b in s["buildings"]) and s["idle_peasants"] > 0:
            n = min(s["idle_peasants"], max(0, s["gold"] - p["reserve"]) // 80, 50)
            if n > 0:
                share = lambda q: round((hired + n) * q) - round(hired * q)
                n_ass = share(p["assassins"])
                n_arch = min(n - n_ass, share(p["archers"]))
                n_fire = min(n - n_ass - n_arch, share(p["fire"]))
                n_slave = min(n - n_ass - n_arch - n_fire, share(p["slaves"]))
                for unit, k in (("assassin", n_ass), ("arabian_archer", n_arch), ("fire_thrower", n_fire), ("slave", n_slave),
                                ("arabian_swordsman", n - n_ass - n_arch - n_fire - n_slave)):
                    if k > 0:
                        try:
                            g.recruit(unit, k)
                            hired += k
                        except CrusaderError:
                            pass
        slaves = [u["id"] for u in s["units"] if u["owner"] == 1 and u["type"] == "slave"]
        army = sorted((u for u in s["units"] if u["owner"] == 1 and u["type"] not in ("lord", "slave") and u["hp"] > 0),
                      key=lambda u: (u["x"] - kx) ** 2 + (u["y"] - ky) ** 2)
        attackers = army[p["home"]:] + ([u for u in s["units"] if u["owner"] == 1 and u["type"] == "lord"] if p["lord"] else [])
        alive = [l for l in s["enemy"]["lords"] if l["alive"]]
        lord = (min(alive, key=lambda l: (l["x"] - kx) ** 2 + (l["y"] - ky) ** 2) if p["target"] and alive and "x" in alive[0]
                else alive[0] if alive else None)
        if lord and lord["id"] != last:  # a new target (the last one died): everyone gets the new order
            sent, last = set(), lord["id"]
        if p["waves"] and sent:  # later waves: only soldiers still at home (the rest already have their orders)
            attackers = [u for u in attackers if (u["x"] - kx) ** 2 + (u["y"] - ky) ** 2 <= 30 ** 2 and u["id"] not in sent]
        burn = [b for b in s["enemy"]["buildings"] if lord and b["owner"] == lord["owner"] and b["type"] not in ("keep", "stockpile")]
        if slaves and burn and s["tick"] >= p["go"]:  # slaves torch the target's economy: the building nearest his keep first
            try:
                g.attack_building(slaves, min(burn, key=lambda b: (b["x"] - lord["x"]) ** 2 + (b["y"] - lord["y"]) ** 2)["id"])
            except CrusaderError:
                pass
        if lord and s["tick"] >= p["go"] and len(attackers) >= p["muster"]:
            try:
                g.attack([u["id"] for u in attackers], lord["id"])
                sent.update(u["id"] for u in attackers)
            except CrusaderError:
                pass
        g.advance(min(p["every"], s["ticks_left"]))


if __name__ == "__main__":
    if sys.argv[1:] == ["--params"]:
        print(f"PARAMS {len(PARAMS)}: " + ", ".join(f"{k} [{lo}, {hi}] default {DEFAULTS[k]}" for k, (lo, hi, _) in PARAMS.items()))
    else:
        play(clamp(json.loads(os.environ.get("BOT_PARAMS", "{}"))))
