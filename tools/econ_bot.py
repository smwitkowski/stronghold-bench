"""Economy bot for multi-lord trail missions, the way the human walkthroughs play them. Public SDK only, like an agent.
Woodcutters feed fletchers (bows) and poleturners (spears); a barracks turns them into archers (12 gold) and spearmen
(8 gold) instead of 60-80 gold mercenaries. Apple orchards and a granary feed the town and hovels house it, so
peasants keep arriving to be recruited. The army waits at home until it has `muster` soldiers after tick `go`, then
attacks the enemy lord nearest the keep, all together, every `every` ticks.
  BOT_PARAMS='{"muster": 60}' CRUSADER_URL=... python3 tools/econ_bot.py
  python3 tools/econ_bot.py --params"""
import json
import os
import sys

PARAMS = {  # name: (low, high, integer?)
    "go": (0, 12000, True),       # earliest attack tick
    "muster": (5, 200, True),     # soldiers at home needed before an attack
    "every": (50, 800, True),     # ticks between orders
    "woodcutters": (2, 10, True),
    "orchards": (1, 6, True),
    "hovels": (2, 16, True),
    "fletchers": (0, 4, True),
    "poleturners": (0, 4, True),
    "archers": (0.0, 1.0, False),  # share of recruits that are archers when both weapons are in stock
    "buy": (0, 2000, True),       # gold above this buys weapons at the market (bows and spears)
    "home": (0, 30, True),        # soldiers kept at home as a guard
}
DEFAULTS = {"go": 2400, "muster": 60, "every": 200, "woodcutters": 6, "orchards": 3, "hovels": 8, "fletchers": 2,
            "poleturners": 2, "archers": 0.5, "buy": 400, "home": 0}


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
    near = (kx, ky)
    plan = (["granary", "market", "armory"] + ["woodcutter"] * 2 + ["apple_orchard"] + ["hovel"] * 2 + ["barracks"]
            + ["woodcutter"] * (p["woodcutters"] - 2) + ["apple_orchard"] * (p["orchards"] - 1)
            + ["fletcher"] * p["fletchers"] + ["poleturner"] * p["poleturners"] + ["hovel"] * (p["hovels"] - 2))
    plan = [k for k in plan if k]

    def try_(f, *a):
        try:
            f(*a)
            return True
        except CrusaderError:
            return False

    recruited, why = 0, ""
    while (s := g.state())["ticks_left"] > 0 and not s["game_over"]:
        has = {b["type"] for b in s["buildings"]}
        stock = s["stock"]
        # the build queue, in order; buy wood (or stone for the barracks) at the market when short
        while plan:
            kind = plan[0]
            sites = []
            try:
                sites = g.find_sites(kind, 10, near)  # the game's own check runs on 10x limit candidates
            except CrusaderError as e:
                why = f"find_sites: {e}"
            else:
                why = f"no site" if not sites else ""
            if not sites:
                plan.pop(0)  # nowhere to put it: skip it
                continue
            try:
                g.build(kind, *sites[0].values())
                plan.pop(0)
                continue
            except CrusaderError as e:
                why = f"build: {e}"
            if "market" in has:
                if kind == "barracks" and stock.get("stone", 0) < 15:
                    try_(g.trade, "stone", 20)
                elif stock.get("wood", 0) < 25 and s["gold"] > 150:
                    try_(g.trade, "wood", 20)
            break
        if "market" in has:
            food = sum(stock.get(f, 0) for f in ("apples", "bread", "cheese", "meat"))
            if "granary" in has and food < s["population"] and s["gold"] > 100:
                try_(g.trade, "apples", 10)
            if s["gold"] > p["buy"] and "armory" in has:
                try_(g.trade, "bows" if recruited % 2 else "spears", 5)
        if "barracks" in has and s["idle_peasants"] > 0:
            bows, spears = stock.get("bows", 0), stock.get("spears", 0)
            n = min(s["idle_peasants"], 50)
            n_arch = min(bows, round(n * p["archers"]) if spears else n, s["gold"] // 12)
            n_spear = min(spears, n - n_arch, (s["gold"] - 12 * n_arch) // 8)
            for unit, k in (("archer", n_arch), ("spearman", n_spear)):
                if k > 0 and try_(g.recruit, unit, k):
                    recruited += k
        army = [u for u in s["units"] if u["owner"] == 1 and u["type"] != "lord" and u["hp"] > 0]
        athome = sorted((u for u in army if (u["x"] - kx) ** 2 + (u["y"] - ky) ** 2 <= 40 ** 2),
                        key=lambda u: (u["x"] - kx) ** 2 + (u["y"] - ky) ** 2)
        alive = [l for l in s["enemy"]["lords"] if l["alive"]]
        if alive and s["tick"] >= p["go"]:
            lord = min(alive, key=lambda l: (l["x"] - kx) ** 2 + (l["y"] - ky) ** 2)
            away = [u for u in army if u not in athome]
            go = athome[p["home"]:] if len(athome) - p["home"] >= p["muster"] else []
            ids = [u["id"] for u in away + go]
            if ids:
                try_(g.attack, ids, lord["id"])
        if os.environ.get("BOT_DEBUG") and s["tick"] % 800 < p["every"]:
            print(s["tick"], "plan", plan[:3], why if plan else "", "idle", s["idle_peasants"], "housing", s["housing"], "stock",
                  {k: v for k, v in stock.items() if v and k != "gold"}, "has", sorted(has), file=sys.stderr, flush=True)
        g.advance(min(p["every"], s["ticks_left"]))


if __name__ == "__main__":
    if sys.argv[1:] == ["--params"]:
        print(f"PARAMS {len(PARAMS)}: " + ", ".join(f"{k} [{lo}, {hi}] default {DEFAULTS[k]}" for k, (lo, hi, _) in PARAMS.items()))
    else:
        play(clamp(json.loads(os.environ.get("BOT_PARAMS", "{}"))))
