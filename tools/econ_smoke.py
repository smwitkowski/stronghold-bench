"""G4 economy and upkeep smokes (sdk_level 4; docs/re-findings-economy.md), run through tools/real_smoke.py:

  python3 tools/real_smoke.py oxchain | pitch | repair | sleep | workshop | foodban | goodbad | fear | econ-refuse
  python3 tools/real_smoke.py econ4 --replay
  python3 tools/real_smoke.py uitap --action build_ox_tether|build_pitch_rig|repair|sleep|workshop|food_ban|goodbad

Each prints `<NAME> PASS|FAIL` and compares against a counterfactual run (same save, same seed, without the thing).
"Delivered" goods are stock gained in runs where nothing spends that good (no building or recruiting with it).
"""
import json
import os
import struct
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

if len(sys.argv) > 3 and sys.argv[1] == "_one":  # a child run: its own container, named before the modules read it
    os.environ["CRUSADER_CONTAINER"] = sys.argv[3]
import real_smoke as rs
import real_game as g

SKIRMISH, ECON, TAX, SIEGE, TRAIL2 = "skirmish-ai-real-v4", "econ-food-rate-real", "econ-tax-floor-real", "defense-siege-real", "trail-2-v2"
QUARRY_SPOT = (220, 152)  # stone 40 tiles north of our keep on bench-skirmish-v1 (the game's own check accepts it)
MARSH_SPOT = (202, 274)  # marsh on trail-2 (the only kind of tile the game accepts a pitch rig on: reason 6 elsewhere)
OX = 9  # the ox tether's ox (UT_QUARRYOX)


def _game(scen, seed=1, name=None, **extra):
    """The bridge's Game at sdk_level 4 on its own cold container (host side)."""
    if name:
        os.environ["CRUSADER_CONTAINER"] = rs.CONTAINER = name
    return rs._host_game(scen, seed=seed, sdk_level=4, **extra)


def _parallel(fn, args):
    """Run fn(*arg) for each arg in its own process (own container), results in order."""
    def one(i_arg):
        i, arg = i_arg
        name = f"{os.environ.get('CRUSADER_CONTAINER', 'g4')}-{i}"
        r = subprocess.run([sys.executable, __file__, "_one", fn.__name__, name, json.dumps(arg)], capture_output=True, text=True)
        subprocess.run(["docker", "rm", "-f", name], capture_output=True)
        lines = [ln for ln in r.stdout.splitlines() if ln.startswith("RESULT ")]
        if not lines:
            raise RuntimeError(f"{fn.__name__}{arg} failed: {r.stdout[-800:]} {r.stderr[-1500:]}")
        return json.loads(lines[-1][7:])
    with ThreadPoolExecutor(len(args)) as ex:
        return list(ex.map(one, enumerate(args)))


def _adv(game, n):
    """Game.advance takes at most 3000 ticks at a time."""
    while n > 0:
        game.advance(min(n, 800))
        n -= min(n, 800)


def _keep(p):
    return next(b for b in g.buildings(p, g.Terrain(p)) if b["owner"] == 1 and b["type"] == "keep")


def _own(game, kind):
    return [b for b in g.buildings(game.pid, g.Terrain(game.pid), game.bt_names) if b["owner"] == 1 and b["type"] == kind]


def _try(fn):
    try:
        return "accepted", fn()
    except g.RealGameError as e:
        return "refused", str(e)


def _short(p, addr):
    with open(f"/proc/{p}/mem", "rb") as mem:
        mem.seek(addr)
        return struct.unpack("<h", mem.read(2))[0]


def _byte(p, addr):
    with open(f"/proc/{p}/mem", "rb") as mem:
        mem.seek(addr)
        return mem.read(1)[0]


def _hp(p, bid):
    with open(f"/proc/{p}/mem", "rb") as mem:
        mem.seek(g.BUILDINGS_BASE + bid * g.BUILDING_SIZE + g.B_HP)
        return struct.unpack("<hh", mem.read(4))


# ---- OXCHAIN: a quarry's stone reaches the stockpile only with an ox tether
def ox_run(tether):
    game = _game(SKIRMISH)
    p = game.pid
    game.advance(100)
    t = g.Terrain(p)
    spot = next((x, y) for y in range(QUARRY_SPOT[1] - 6, QUARRY_SPOT[1] + 10) for x in range(QUARRY_SPOT[0] - 8, QUARRY_SPOT[0] + 12)
                if t.site_error("quarry", x, y, set()) is None and g.game_refuses("quarry", x, y, p) is None)
    out = {"spot": spot, "quarry": game.build("quarry", *spot)}
    game.advance(20)
    if tether:
        site = game.find_sites("ox_tether", 1, [spot[0] + 3, spot[1] + 8])[0]
        out["tether"] = game.build("ox_tether", site["x"], site["y"])
    stone0 = game._stock()["stone"]
    series = []
    for _ in range(13):  # the ox's first round trip from this quarry lands at about tick 4300 (live)
        game.advance(400)
        series.append(game._stock()["stone"] - stone0)
    oxen = [u for u in g.units(p) if u["owner"] == 1 and u["type"] == OX]
    out.update(stone=series, oxen=len(oxen), tethers=len(_own(game, "ox_tether")), quarries=len(_own(game, "quarry")))
    return out


def cmd_oxchain(a):
    with_t, without = _parallel(ox_run, [[True], [False]])
    ok = (with_t["quarries"] == without["quarries"] == 1 and with_t["tethers"] == 1 and with_t["oxen"] >= 1
          and with_t["stone"][-1] - with_t["stone"][0] > 0 and without["stone"][-1] == without["stone"][0] and without["oxen"] == 0)
    print(f"OXCHAIN {'PASS' if ok else 'FAIL'} quarry at {with_t['spot']} (skirmish save, 5200 ticks; the start's own goods land "
          f"in the first 400): with a tether stone gained {with_t['stone']} (quarry stone from the 1st sample: "
          f"{with_t['stone'][-1] - with_t['stone'][0]}) (oxen {with_t['oxen']}, tether {with_t.get('tether')}) | no tether {without['stone']} ({without['stone'][-1] - without['stone'][0]}) "
          f"(oxen {without['oxen']})")
    sys.exit(0 if ok else 1)


# ---- PITCH: a pitch rig on marsh delivers pitch; the game refuses one off marsh
def pitch_run(rig):
    game = _game(TRAIL2)
    p = game.pid
    out = {}
    # trail-2's stockpiles have no room for a new good (the rig's panel: "Worker: Awaiting store space"): one more
    # stockpile next to them, in both arms
    sp = _own(game, "stockpile")[0]
    site = game.find_sites("stockpile", 1, [sp["x"] - 3, sp["y"] + 6])[0]
    out["stockpile"] = game.build("stockpile", site["x"], site["y"])
    game.advance(20)
    if rig:
        keep = _keep(p)
        dry = game.find_sites("hovel", 1, [keep["x"] + 14, keep["y"] - 10])[0]  # a free 4x4 spot of ordinary ground
        out["off_marsh"] = _try(lambda: game.build("pitch_rig", dry["x"], dry["y"]))
        out["rig"] = _try(lambda: game.build("pitch_rig", *MARSH_SPOT))
    pitch0 = game._stock()["pitch"]
    series = []
    for _ in range(20):  # the rig is ~110 tiles from trail-2's stockpiles: the worker's first load takes a long walk
        if game.game_over or game.match_over:
            break
        _adv(game, 800)
        series.append(game._stock()["pitch"] - pitch0)
        if len(series) == 1:
            out["rigs"] = len(_own(game, "pitch_rig"))  # counted once placed (trail-2's enemy may burn it later)
    out["rigs_at_end"] = len(_own(game, "pitch_rig"))
    out["game_over"] = game.game_over
    out.update(pitch=series)
    return out


def pitch_try(scen, x, y, ticks=16000):
    """Approach log for PITCH: a rig at (x, y) on scen; pitch gained, and the rig worker's states (unit 10, +0x2C0)."""
    game = _game(scen)
    p = game.pid
    res = _try(lambda: game.build("pitch_rig", x, y))
    p0, states, series = game._stock()["pitch"], set(), []
    for _ in range(ticks // 800):
        if game.game_over or game.match_over:
            break
        _adv(game, 800)
        for u in g.units(p):
            if u["owner"] == 1 and u["type"] == 10:
                states.add(_short(p, g.UNITS + u["id"] * g.UNIT_SIZE + 0x2C0))
        series.append(game._stock()["pitch"] - p0)
    return {"scen": scen, "spot": [x, y], "res": res[0], "pitch": series, "worker_states": sorted(states), "over": game.game_over}


def cmd_pitch(a):
    rig, none = _parallel(pitch_run, [[True], [False]])
    ok = (rig["rig"][0] == "accepted" and rig["rigs"] >= 1 and none["rigs"] == 0 and rig["off_marsh"][0] == "refused" and "6" in rig["off_marsh"][1]
          and rig["pitch"][-1] > 0 and none["pitch"][-1] == 0)
    print(f"PITCH {'PASS' if ok else 'FAIL'} trail-2 marsh {MARSH_SPOT}: rig {rig['rig']} (rigs of yours once placed: {rig['rigs']} vs {none['rigs']}; at the end {rig['rigs_at_end']}) -> pitch delivered {rig['pitch']} | "
          f"no rig {none['pitch']} | off marsh: {rig['off_marsh']} | extra stockpile both arms {rig['stockpile']} | game over {rig['game_over']}, {none['game_over']}; trail-2, 16000 ticks")
    sys.exit(0 if ok else 1)


# ---- REPAIR: the game's own price and hp; refused with an enemy inside the game's radius
def _tower(game):
    """One of your towers or gatehouses (the panels with a Repair button); a lookout tower is built if there is none."""
    own = [b for b in g.buildings(game.pid, g.Terrain(game.pid), game.bt_names) if b["owner"] == 1 and b["type"] in g.REPAIRABLE]
    if not own:
        keep = _keep(game.pid)
        site = game.find_sites("lookout_tower", 1, [keep["x"] + 10, keep["y"] + 10])[0]
        game.build("lookout_tower", site["x"], site["y"])
        game.advance(600)
        own = [b for b in g.buildings(game.pid, g.Terrain(game.pid), game.bt_names) if b["owner"] == 1 and b["type"] in g.REPAIRABLE]
    return own[0]


def repair_run(do):
    game = _game(SIEGE)
    p = game.pid
    game.advance(50)
    hov = _tower(game)
    g.ui_write(g.BUILDINGS_BASE + hov["id"] * g.BUILDING_SIZE + g.B_HP, hov["max_hp"] * 3 // 4, size=2, pid=p)  # setup: damage
    game.advance(2)
    hp0 = _hp(p, hov["id"])
    with open(f"/proc/{p}/mem", "rb") as mem:
        mem.seek(g.COSTS + g.BT_OF[hov["type"]] * 20)
        row = struct.unpack("<5i", mem.read(20))
    dmg = hp0[1] - hp0[0]
    want = [max(1, dmg * c // hp0[1]) if c else 0 for c in row[:2]]
    stock0 = game._stock()
    res = _try(lambda: game.repair(hov["id"])) if do else None
    game.advance(10)
    stock1 = game._stock()
    return {"building": hov["id"], "hp_before": hp0, "hp_after": _hp(p, hov["id"]), "res": res, "formula": want,
            "charged": [stock0["wood"] - stock1["wood"], stock0["stone"] - stock1["stone"]]}


def radius_run():
    """The invasion walks in: sample the SDK's answer for a damaged tower against the nearest enemy's distance, then show
    the raw command repairs with the enemy near (the game has no such check; the UI does)."""
    game = _game(SIEGE)
    p = game.pid
    hov = _tower(game)
    with open(f"/proc/{p}/mem", "rb") as mem:
        mem.seek(g.BUILDINGS_BASE + hov["id"] * g.BUILDING_SIZE + 0xEE)
        bx, by = struct.unpack("<hh", mem.read(4))
    radius = 30 if g.i32(p, g.AI_MATCH) == 0 else 15
    samples, raw = [], None
    while game.tick < 9000:
        game.advance(25)
        enemies = [u for u in g.units(p) if u["owner"] not in (0, 1) and u["hp"] > 0]
        if not enemies:
            continue
        d2 = min((u["x"] - bx) ** 2 + (u["y"] - by) ** 2 for u in enemies)
        if d2 > (radius + 12) ** 2:
            continue
        g.ui_write(g.BUILDINGS_BASE + hov["id"] * g.BUILDING_SIZE + g.B_HP, hov["max_hp"] - 25, size=2, pid=p)  # 1 stone
        verdict = _try(lambda: game.repair(hov["id"]))
        samples.append([game.tick, round(d2 ** 0.5, 2), verdict[0]])
        if verdict[0] == "accepted":
            game.advance(2)
        elif raw is None and d2 < (radius - 3) ** 2:  # the game itself, with the enemy near
            wood = game._stock()["wood"]
            g.queue_command(g.REPAIR, hov["id"], 1, 0, hov["uid"], pid=p)
            game.advance(2)
            raw = {"tick": game.tick, "dist": round(d2 ** 0.5, 2), "hp": _hp(p, hov["id"]), "wood": [wood, game._stock()["wood"]]}
        if len(samples) > 60 or (raw and any(s[2] == "refused" for s in samples) and samples[-1][1] < radius - 8):
            break
    return {"radius": radius, "ai_match": g.i32(p, g.AI_MATCH), "building": [bx, by], "samples": samples, "raw": raw}


def cmd_repair(a):
    rep, ctl, rad = _parallel(lambda_runner, [["repair_run", True], ["repair_run", False], ["radius_run"]])
    r = rad["radius"]
    inside = [s for s in rad["samples"] if s[1] < r]
    outside = [s for s in rad["samples"] if s[1] >= r]
    # the game's list lags a unit's position by a tick or two: judge the edge by the samples within 2 tiles of it
    edge_in = [s for s in inside if s[1] >= r - 2]
    edge_out = [s for s in outside if s[1] < r + 2]
    ok = (rep["res"][0] == "accepted" and rep["res"][1]["wood"] == rep["formula"][0] and rep["res"][1]["stone"] == rep["formula"][1]
          and rep["charged"] == rep["formula"] and rep["hp_after"][0] == rep["hp_after"][1] > rep["hp_before"][0]
          and ctl["hp_after"][0] == ctl["hp_before"][0] < ctl["hp_after"][1]
          and inside and outside and all(s[2] == "refused" for s in inside if s[1] < r - 2)
          and all(s[2] == "accepted" for s in outside if s[1] >= r + 2) and rad["raw"] and rad["raw"]["hp"][0] == rad["raw"]["hp"][1])
    print(f"REPAIR {'PASS' if ok else 'FAIL'} tower hp {rep['hp_before']} -> {rep['hp_after']} for {rep['res'][1] if rep['res'][0] == 'accepted' else rep['res']} "
          f"(game price 0x410320 = cost-table formula {rep['formula']}; stock charged {rep['charged']}) | no repair: hp "
          f"{ctl['hp_before']} -> {ctl['hp_after']} | radius {r} (0x191DD80 = {rad['ai_match']}): inside {len(inside)} samples "
          f"{sorted({s[2] for s in inside})}, outside {len(outside)} {sorted({s[2] for s in outside})}, at the edge in {edge_in[:4]} "
          f"out {edge_out[:4]} | raw GCT 68 with the enemy at {rad['raw'] and rad['raw']['dist']} tiles: {rad['raw']}")
    sys.exit(0 if ok else 1)


def lambda_runner(name, *args):
    return globals()[name](*args)


# ---- SLEEP: a sleeping woodcutter delivers no wood; waking it resumes deliveries
def sleep_run(sleep):
    game = _game(ECON)
    p = game.pid
    wc = _own(game, "woodcutter")
    flag = lambda: _byte(p, g.ASLEEP + g.BT_OF["woodcutter"])
    out = {"woodcutters": len(wc), "flag0": flag()}
    if sleep:
        out["res"] = game.set_building_active(wc[0]["id"], False)
    game.advance(5)
    out["flag"] = flag()
    w0 = game._stock()["wood"]
    _adv(game, 1600)
    out["asleep_2m"] = game._stock()["wood"] - w0
    if sleep:
        out["wake"] = game.set_building_active(wc[0]["id"], True)
    game.advance(5)
    out["flag_after"] = flag()
    w1 = game._stock()["wood"]
    _adv(game, 8000)  # woken workers come back from the campfire first: the first load lands ~7 months later (live)
    out["woken_10m"] = game._stock()["wood"] - w1
    return out


def cmd_sleep(a):
    asleep, awake = _parallel(sleep_run, [[True], [False]])
    ok = (asleep["flag"] == 1 and asleep["asleep_2m"] == 0 and awake["asleep_2m"] > 0 and asleep["flag_after"] == 0
          and asleep["woken_10m"] > 0 and awake["flag"] == awake["flag_after"] == 0)
    print(f"SLEEP {'PASS' if ok else 'FAIL'} {asleep['woodcutters']} woodcutters, type flag {asleep['flag0']} at load: put to sleep "
          f"(flag {asleep['flag']}) wood delivered {asleep['asleep_2m']} in 2 months; woken (flag {asleep['flag_after']}) "
          f"{asleep['woken_10m']} the next 10 | awake control {awake['asleep_2m']}, {awake['woken_10m']}")
    sys.exit(0 if ok else 1)


# ---- WORKSHOP: after the switch a fletcher delivers crossbows; the control keeps making bows
def workshop_run(switch):
    game = _game(ECON)
    p = game.pid
    g.ui_write(g.STOCK + 4 * g.GOODS["gold"], 2000, pid=p)  # setup: gold for the armory and the fletcher (both arms)
    keep = _keep(p)
    out = {}
    for name in ("armory", "fletcher"):
        site = game.find_sites(name, 1, [keep["x"] + 6, keep["y"] + 12])[0]
        out[name] = game.build(name, site["x"], site["y"])
        game.advance(20)
    fl = _own(game, "fletcher")[0]
    game.advance(50)
    with open(f"/proc/{p}/mem", "rb") as mem:
        mem.seek(g.BUILDINGS_BASE + fl["id"] * g.BUILDING_SIZE + 0x290)
        out["product_before"] = struct.unpack("<h", mem.read(2))[0]
    if switch:
        out["res"] = game.set_workshop_product(fl["id"], "crossbows")
    s0 = game._stock()
    _adv(game, 8000)  # a fletcher's first crossbow lands about 9 months after it is placed (live, econ save)
    s1 = game._stock()
    with open(f"/proc/{p}/mem", "rb") as mem:
        mem.seek(g.BUILDINGS_BASE + fl["id"] * g.BUILDING_SIZE + 0x290)
        out["product_after"] = struct.unpack("<h", mem.read(2))[0]
    out.update(bows=s1["bows"] - s0["bows"], crossbows=s1["crossbows"] - s0["crossbows"], last_weapon=g.i32(p, g.LAST_WEAPON))
    return out


def cmd_workshop(a):
    sw, ctl = _parallel(workshop_run, [[True], [False]])
    ok = sw["crossbows"] > 0 and sw["bows"] == 0 and ctl["bows"] > 0 and ctl["crossbows"] == 0 and sw["product_after"] == 18
    print(f"WORKSHOP {'PASS' if ok else 'FAIL'} fletcher switched to crossbows (product {sw['product_before']} -> "
          f"{sw['product_after']}, UI note +0x10 = {sw['last_weapon']}): delivered crossbows {sw['crossbows']}, bows {sw['bows']} "
          f"| unswitched: bows {ctl['bows']}, crossbows {ctl['crossbows']} (product {ctl['product_after']}); 10 months")
    sys.exit(0 if ok else 1)


# ---- FOODBAN: banned apples are not eaten while in stock; the month identity closes
def food_run(ban):
    game = _game(TAX)
    p = game.pid
    if ban:
        game.set_food_allowed("apples", False)
    months = []
    for _ in range(2):
        s0, d0, e0 = game._stock(), g.delivered(p), g.eaten(p)
        game.advance(800)
        s1, d1, e1 = game._stock(), g.delivered(p), g.eaten(p)
        months.append({f: {"stock": [s0[f], s1[f]], "delivered": d1[f] - d0[f], "eaten": e1[f] - e0[f]} for f in g.FOODS})
    return {"months": months, "banned": [_short(p, g.FOOD_BANNED + 2 * i) for i in range(4)]}


def cmd_foodban(a):
    ban, ctl = _parallel(food_run, [[True], [False]])
    identity = all(m[f]["stock"][1] - m[f]["stock"][0] == m[f]["delivered"] - m[f]["eaten"]
                   for run in (ban, ctl) for m in run["months"] for f in g.FOODS)
    apples_ban = [m["apples"] for m in ban["months"]]
    apples_ctl = [m["apples"] for m in ctl["months"]]
    ok = (identity and all(m["eaten"] == 0 and min(m["stock"]) > 0 for m in apples_ban) and all(m["eaten"] > 0 for m in apples_ctl)
          and ban["banned"][g.FOOD_SLOT["apples"]] == 1 and sum(ban["banned"]) == 1)
    others = {f: [m[f]["eaten"] for m in ban["months"]] for f in g.FOODS if f != "apples"}
    print(f"FOODBAN {'PASS' if ok else 'FAIL'} apples banned (flags {ban['banned']}): apples {apples_ban}; other foods eaten "
          f"{others} | not banned: apples {apples_ctl} | identity stock change == delivered - eaten in every month and food: {identity}")
    sys.exit(0 if ok else 1)


# ---- GOODBAD: every good and bad thing on the town menu through build()
GOOD = ("maypole", "dancing_bear", "small_garden", "medium_garden", "large_garden", "statue", "shrine")
BAD = ("gallows", "cess_pit", "stocks", "burning_stake", "dungeon", "stretching_rack", "gibbet", "chopping_block", "dunking_stool")
FLAGS = ("flag_1", "flag_2", "flag_3", "flag_4")
GOOD_N, BAD_N, FEAR_LEVEL, FEAR_POP = g.PLAYER + 0x2130, g.PLAYER + 0x212C, g.PLAYER + 0x2134, g.PLAYER + 0x2118  # live: a good
# thing adds 1 at +0x2130, a bad thing at +0x212C (OSHC had them the other way round)


def _fear(p):
    return {"good": g.i32(p, GOOD_N), "bad": g.i32(p, BAD_N), "level": g.i32(p, FEAR_LEVEL), "pop_term": g.i32(p, FEAR_POP)}


def goodbad_run():
    game = _game(SKIRMISH)
    p = game.pid
    game.advance(500)  # the start's goods (stone for the tower) are in
    g.ui_write(g.STOCK + 4 * g.GOODS["gold"], 5000, pid=p)  # setup: gold for every item
    game.advance(50)  # let the treasury settle after the write before measuring charges
    keep = _keep(p)
    rows = []
    for name in GOOD + BAD:
        site = game.find_sites(name, 1, [keep["x"] + 4, keep["y"] + 14])[0]
        bt = g.BT_OF[name]
        with open(f"/proc/{p}/mem", "rb") as mem:
            mem.seek(g.COSTS + bt * 20)
            gold_cost = struct.unpack("<5i", mem.read(20))[4]
        f0, gold0 = _fear(p), game._stock()["gold"]
        game.build(name, site["x"], site["y"])
        game.advance(1)  # charged on the tick it is placed (keep the window short: other income lands on its own ticks)
        gold1 = game._stock()["gold"]
        game.advance(59)
        t = g.Terrain(p)
        bid = t.building[t.tile(site["x"], site["y"])]
        with open(f"/proc/{p}/mem", "rb") as mem:
            mem.seek(g.BUILDINGS_BASE + bid * g.BUILDING_SIZE + g.B_TYPE)
            got_bt, _, owner = struct.unpack("<hhh", mem.read(6))
        f1 = _fear(p)
        rows.append({"name": name, "kind": "good" if name in GOOD else "bad", "bt": got_bt, "want_bt": bt, "owner": owner,
                     "gold": gold0 - gold1, "cost": gold_cost, "good": f1["good"] - f0["good"], "bad": f1["bad"] - f0["bad"]})
    # flags and heads go on top of a tower
    site = game.find_sites("lookout_tower", 1, [keep["x"] + 10, keep["y"] + 10])[0]
    game.build("lookout_tower", site["x"], site["y"])
    game.advance(600)
    tops = [(site["x"] + dx, site["y"] + dy) for dx in range(3) for dy in range(3)]
    t = g.Terrain(p)
    mark = lambda xy: _short(p, g.TMS + 0x301C80 + 2 * t.tile(*xy)) & 0x1000  # the UI refuses a top with this bit set
    for name in FLAGS + ("heads",):
        f0, gold0 = _fear(p), game._stock()["gold"]
        res, spot, before = None, None, None
        for xy in tops:
            m0 = mark(xy)  # read before the build: the queued decoration can land before the next memory read
            res = _try(lambda: game.build(name, *xy))
            if res[0] == "accepted":
                spot, before = xy, m0
                tops.remove(xy)
                break
        game.advance(60)
        f1 = _fear(p)
        again = _try(lambda: game.build(name, *spot)) if spot else None
        rows.append({"name": name, "kind": "bad" if name == "heads" else "good", "res": res[0], "spot": spot,
                     "mark": [before, mark(spot) if spot else None], "again": again and again[0],
                     "gold": gold0 - game._stock()["gold"], "good": f1["good"] - f0["good"], "bad": f1["bad"] - f0["bad"]})
    rs._ui_shot("g4-goodbad") if False else None
    return {"rows": rows, "fear": _fear(p)}


def cmd_goodbad(a):
    (r,) = _parallel(goodbad_run, [[]])
    ok, out = True, []
    for row in r["rows"]:
        if "bt" in row:
            good = row["bt"] == row["want_bt"] and row["owner"] == 1 and row["gold"] == row["cost"] > 0 and row[row["kind"]] > 0
        else:  # a decoration: placed (its top's mark set, a second one there refused), free, and not counted (as the UI's)
            good = (row["res"] == "accepted" and row["mark"] == [0, 0x1000] and row["again"] == "refused"
                    and row["gold"] == 0 and row["good"] == 0 and row["bad"] == 0)
        ok &= good
        out.append(f"{row['name']} {'ok' if good else 'BAD'} {dict((k, v) for k, v in row.items() if k != 'name')}")
    print(f"GOODBAD {'PASS' if ok else 'FAIL'} {len(r['rows'])} items, fear now {r['fear']} | " + " | ".join(out))
    sys.exit(0 if ok else 1)


# ---- FEAR: bad things lower the fear level and its popularity term, and workers produce more
def fear_run(bad):
    game = _game(ECON)
    p = game.pid
    g.ui_write(g.STOCK + 4 * g.GOODS["gold"], 3000, pid=p)  # setup: same gold in both arms
    keep = _keep(p)
    placed = []
    if bad:
        for k in range(12):
            name = BAD[k % len(BAD)]
            site = game.find_sites(name, 1, [keep["x"] - 12, keep["y"] - 4])[0]
            game.build(name, site["x"], site["y"])
            placed.append(name)
            game.advance(5)
    game.advance(400)
    f0 = _fear(p)
    s0, d0 = game._stock(), g.delivered(p)
    workers = {k: len([u for u in g.units(p) if u["owner"] == 1 and u["type"] == t]) for k, t in (("woodcutters", 3), ("farmers", 13))}
    _adv(game, 3200)
    s1, d1 = game._stock(), g.delivered(p)
    return {"placed": len(placed), "fear_start": f0, "fear_end": _fear(p), "workers": workers, "pop": g.i32(p, g.POPULATION),
            "wood": s1["wood"] - s0["wood"], "apples": d1["apples"] - d0["apples"]}


def cmd_fear(a):
    bad, ctl = _parallel(fear_run, [[True], [False]])
    per = lambda r: (r["wood"] / max(1, r["workers"]["woodcutters"]), r["apples"] / max(1, r["workers"]["farmers"]))
    pb, pc = per(bad), per(ctl)
    ok = (bad["fear_end"]["level"] < 0 and bad["fear_end"]["pop_term"] < 0 and ctl["fear_end"]["level"] == 0
          and bad["workers"] == ctl["workers"] and pb[0] >= pc[0] and pb[1] >= pc[1] and sum(pb) > sum(pc))
    print(f"FEAR {'PASS' if ok else 'FAIL'} {bad['placed']} bad things for a town of {bad['pop']}: fear {bad['fear_end']} | none: "
          f"{ctl['fear_end']} | 4 months per worker (wood/woodcutter, apples/farmer): bad things {tuple(round(x, 2) for x in pb)} "
          f"vs none {tuple(round(x, 2) for x in pc)}; workers {bad['workers']} vs {ctl['workers']}")
    sys.exit(0 if ok else 1)


# ---- ECON-REFUSE: the UI's refusals, and none the game lacks
def refuse_run():
    game = _game("skirmish-ai-real-v5")
    p = game.pid
    game.advance(500)
    g.ui_write(g.STOCK + 4 * g.GOODS["gold"], 3000, pid=p)  # setup: gold for the buildings below
    keep = _keep(p)
    for name in ("fletcher", "granary"):
        if not _own(game, name):
            site = game.find_sites(name, 1, [keep["x"] + 6, keep["y"] + 14])[0]
            game.build(name, site["x"], site["y"])
            game.advance(30)
    tower = _tower(game)
    fl = _own(game, "fletcher")[0]
    enemy_b = next(b for b in g.buildings(p, g.Terrain(p), game.bt_names) if b["owner"] not in (0, 1))
    other = next(b for b in g.buildings(p, g.Terrain(p), game.bt_names) if b["owner"] == 1 and b["type"] not in g.REPAIRABLE and b["type"] != "keep")
    rows = []

    def want(label, fn, text):
        got = _try(fn)
        rows.append([label, got[0] == "refused" and text in got[1], got[1] if got[0] == "refused" else got])

    want("repair an enemy building", lambda: game.repair(enemy_b["id"]), "no building of yours")
    want(f"repair a {other['type']} (no repair button)", lambda: game.repair(other["id"]), "no repair button")
    want("repair an undamaged tower", lambda: game.repair(tower["id"]), "not damaged")
    want("sleep an enemy building", lambda: game.set_building_active(enemy_b["id"], False), "no building of yours")
    want("sleep the keep", lambda: game.set_building_active(keep["id"], False), "cannot be put to sleep")
    want("sleep with active='no'", lambda: game.set_building_active(fl["id"], "no"), "true or false")
    want(f"product of a {other['type']}", lambda: game.set_workshop_product(other["id"], "bows"), "not a fletcher")
    want("a fletcher making pikes", lambda: game.set_workshop_product(fl["id"], "pikes"), "makes bows or crossbows")
    g.ui_write(g.WEAPON_UI[18], 0, pid=p)  # setup: a map whose panel has no crossbow button (the UI's flag off)
    want("crossbows where the map has no crossbow button", lambda: game.set_workshop_product(fl["id"], "crossbows"), "does not let you make")
    g.queue_command(g.PRODUCT, fl["id"], 18, fl["uid"], pid=p)  # the raw command does not check the flag
    game.advance(3)
    with open(f"/proc/{p}/mem", "rb") as mem:
        mem.seek(g.BUILDINGS_BASE + fl["id"] * g.BUILDING_SIZE + 0x290)
        raw_product = struct.unpack("<h", mem.read(2))[0]
    rows.append(["raw GCT 33 with the crossbow button off: the game switches the product anyway (18 = crossbows)", True, raw_product])
    g.ui_write(g.WEAPON_UI[18], 1, pid=p)
    want("food 'rocks'", lambda: game.set_food_allowed("rocks", False), "food must be one of")
    want("food allowed='yes'", lambda: game.set_food_allowed("apples", "yes"), "true or false")
    want("a flag on open ground", lambda: game.build("flag_1", keep["x"] + 12, keep["y"] + 20), "on top of one of your")
    enemy_keep = next(b for b in g.buildings(p, g.Terrain(p)) if b["owner"] not in (0, 1) and b["type"] == "keep")
    want("heads on the enemy's keep", lambda: game.build("heads", enemy_keep["x"] + 3, enemy_keep["y"] + 3), "on top of one of your")
    # the enemy-near radius in a match against a computer lord (0x191DD80 != 0): one of the enemy's own soldiers is put at a
    # known distance from the damaged tower by an in-frame position write on paused frames (no tick runs; put back after),
    # and the SDK (the game's 0x4A15B0 with the UI's radius) is compared with the same function asked with 15 and 30
    with open(f"/proc/{p}/mem", "rb") as mem:
        mem.seek(g.BUILDINGS_BASE + tower["id"] * g.BUILDING_SIZE + 0xEE)
        bx, by = struct.unpack("<hh", mem.read(4))
    foe = next(u for u in g.units(p) if u["owner"] not in (0, 1) and u["type"] in (22, 24, 26) and u["hp"] > 0)
    g.ui_write(g.BUILDINGS_BASE + tower["id"] * g.BUILDING_SIZE + g.B_HP, tower["max_hp"] - 20, size=2, pid=p)
    samples = []
    for dx in (9, 22):
        for off, v in ((g.U_X, bx + dx), (g.U_Y, by)):
            g.ui_write(g.UNITS + foe["id"] * g.UNIT_SIZE + off, v, size=2, pid=p)
        game.advance(5)  # the game's per-tile byte map (0x21AEC98) that 0x4A15B0 reads first is kept by its ticks
        u = next(x for x in g.units(p) if x["id"] == foe["id"])
        d = round(((u["x"] - bx) ** 2 + (u["y"] - by) ** 2) ** 0.5, 1)
        r15 = g.game_call(g.ENEMY_NEAR, 0x012BB8C8, 1, bx, by, 15, pid=p)
        r30 = g.game_call(g.ENEMY_NEAR, 0x012BB8C8, 1, bx, by, 30, pid=p)
        samples.append([d, r15, r30, _try(lambda: game.repair(tower["id"]))[0]])
    for off, v in ((g.U_X, foe["x"]), (g.U_Y, foe["y"])):
        g.ui_write(g.UNITS + foe["id"] * g.UNIT_SIZE + off, v, size=2, pid=p)
    return {"rows": rows, "ai_match": g.i32(p, g.AI_MATCH), "samples": samples}


def parity_refuse_run():
    import parity
    rs.cold_container()
    pg = parity.ParityGame(json.loads((rs.ROOT / "bridge/scenarios/skirmish-ai-real-v5.json").read_text()), seed=1)
    p = pg.pid
    pg.advance(500)
    keep = _keep(p)
    site = pg.find_sites("granary", 1, [keep["x"] + 6, keep["y"] + 14])[0]
    g.build("granary", site["x"], site["y"], p)  # setup (raw): a granary, so only the camera rule can refuse the food toggle
    pg.advance(30)
    own = [b for b in g.buildings(p, g.Terrain(p), pg.bt_names) if b["owner"] == 1]
    tower = own[0]  # the camera rule is checked before anything else
    far = next(b for b in g.buildings(p, g.Terrain(p), pg.bt_names) if b["owner"] not in (0, 1))
    pg.look(far["x"], far["y"])  # the camera on the enemy: none of your buildings on screen
    rows = []
    for label, fn in (("repair", lambda: pg.repair(tower["id"])), ("set_building_active", lambda: pg.set_building_active(own[0]["id"], False)),
                      ("set_workshop_product", lambda: pg.set_workshop_product(own[0]["id"], "bows")),
                      ("set_food_allowed", lambda: pg.set_food_allowed("apples", False)),
                      ("build flag_1", lambda: pg.build("flag_1", tower["x"], tower["y"]))):
        got = _try(fn)
        rows.append([f"parity: {label} off screen", got[0] == "refused" and "on screen" in got[1], got[1] if got[0] == "refused" else got])
    return {"rows": rows}


def cmd_econ_refuse(a):
    r, pr = _parallel(lambda_runner, [["refuse_run"], ["parity_refuse_run"]])
    sm = r["samples"]  # [distance, game r=15, game r=30, SDK]
    radius_ok = (len(sm) == 2 and sm[0][0] < 15 and sm[0][1] == 1 and sm[0][3] == "refused"
                 and 15 < sm[1][0] < 30 and sm[1][1] == 0 and sm[1][2] == 1 and sm[1][3] == "accepted")
    rows = r["rows"] + pr["rows"] + [[f"AI match (0x191DD80 = {r['ai_match']}): an enemy at [distance, game(15), game(30), SDK] "
                                      f"{sm}: the UI's radius here is 15, not 30", radius_ok, ""]]
    ok = all(v for _, v, _ in rows)
    print(f"ECON-REFUSE {'PASS' if ok else 'FAIL'} " + " | ".join(f"{l}: {'ok' if v else 'BAD'} {x}" for l, v, x in rows))
    sys.exit(0 if ok else 1)


# ---- econ4 --replay: a level-4 run through the HTTP bridge that uses G4's commands, replayed to the same months
def _econ4_session(sdk):
    sdk.advance(500)
    keep = next(b for b in sdk.state()["buildings"] if b["type"] == "keep")
    for name in ("granary", "armory", "fletcher", "maypole", "gallows", "ox_tether"):
        for s_ in sdk.find_sites(name, 3, [keep["x"] + 6, keep["y"] + 14]):
            try:
                sdk.build(name, s_["x"], s_["y"])
                break
            except Exception:
                continue
        sdk.advance(30)
    fl = next(b for b in sdk.state()["buildings"] if b["type"] == "fletcher")
    sdk.set_workshop_product(fl["id"], "crossbows")
    sdk.set_food_allowed("meat", False)
    tether = next(b for b in sdk.state()["buildings"] if b["type"] == "ox_tether")
    sdk.set_building_active(tether["id"], False)
    sdk.advance(800)
    sdk.set_building_active(tether["id"], True)
    sdk.set_food_allowed("meat", True)
    sdk.advance(1600)


def cmd_econ4(a):
    if not a.replay:
        rs.fail("econ4: use --replay")
    task = "skirmish-ai-real-v5"
    sdk = rs.fresh_bridge(task, seed=1)
    _econ4_session(sdk)
    rs.finish_run()
    out = rs.side_log()
    Path("/root/g4").mkdir(exist_ok=True)
    Path("/root/g4/econ4-log.jsonl").write_text("".join(json.dumps(e, sort_keys=True) + "\n" for e in out))
    ok_cmds = [e for e in out if e["kind"] == "command" and e["ok"]]
    used = sorted({e["cmd"] for e in ok_cmds})
    builds = sorted({e["args"].get("building") for e in ok_cmds if e["cmd"] == "build"})
    print(f"logged run: accepted commands {used}; builds {builds}", flush=True)
    sdk = rs.fresh_bridge(task, seed=1)
    for e in ok_cmds:
        sdk._call(e["cmd"], **e["args"])
    rs.finish_run()
    log = rs.side_log()
    subprocess.run(["docker", "rm", "-f", rs.SIDE], capture_output=True)
    months = [{k: v for k, v in e.items() if k not in ("prev", "mac")} for e in log if e["kind"] == "event" and e["type"] == "month_end"]
    ends = [{k: v for k, v in e.items() if k not in ("prev", "mac", "seq")} for e in log if e["kind"] == "event" and e["type"] == "match_end"]
    Path("/root/g4/econ4-replay.json").write_text(json.dumps(months) + "\n")
    Path("/root/g4/econ4-replay.json.events").write_text(json.dumps(ends) + "\n")
    r = subprocess.run([sys.executable, str(rs.ROOT / "tools/film.py"), "compare", "/root/g4/econ4-log.jsonl", "/root/g4/econ4-replay.json"],
                       capture_output=True, text=True)
    print(r.stdout.strip() or r.stderr[-500:])
    new = {"set_workshop_product", "set_food_allowed", "set_building_active", "repair"} & set(used)
    sys.exit(r.returncode or (0 if len(new) >= 3 and "ox_tether" in builds else 1))


# ---- UI taps (plan §4 rule 1): the real UI once, then the SDK, same tuple (or the same write for the granary)
INDUSTRY, TOWN, BAD_PAGE, GOOD_PAGE = (184, 748), (257, 748), (603, 668), (603, 703)
ICONS = {"ox_tether": (INDUSTRY, None, (355, 668)), "pitch_rig": (INDUSTRY, None, (500, 693)),
         "maypole": (TOWN, GOOD_PAGE, (202, 678)), "dancing_bear": (TOWN, GOOD_PAGE, (252, 708)),
         "small_garden": (TOWN, GOOD_PAGE, (292, 660)), "large_garden": (TOWN, GOOD_PAGE, (360, 673)),
         "medium_garden": (TOWN, GOOD_PAGE, (337, 710)), "statue": (TOWN, GOOD_PAGE, (415, 698)),
         "shrine": (TOWN, GOOD_PAGE, (452, 673)), "flag_2": (TOWN, GOOD_PAGE, (485, 718)), "flag_3": (TOWN, GOOD_PAGE, (515, 683)),
         "flag_4": (TOWN, GOOD_PAGE, (560, 674)), "flag_1": (TOWN, GOOD_PAGE, (596, 704)),
         "gallows": (TOWN, BAD_PAGE, (192, 661)), "cess_pit": (TOWN, BAD_PAGE, (247, 673)), "stocks": (TOWN, BAD_PAGE, (275, 710)),
         "heads": (TOWN, BAD_PAGE, (297, 675)), "burning_stake": (TOWN, BAD_PAGE, (335, 698)), "dungeon": (TOWN, BAD_PAGE, (382, 675)),
         "stretching_rack": (TOWN, BAD_PAGE, (442, 708)), "gibbet": (TOWN, BAD_PAGE, (500, 671)),
         "chopping_block": (TOWN, BAD_PAGE, (545, 673)), "dunking_stool": (TOWN, BAD_PAGE, (590, 703))}
REPAIR_BTN, SLEEP_BTN, WEAPON_BTN = (502, 648), (640, 648), {"bows": (527, 713), "crossbows": (580, 713)}
FOOD_PAGE, FOOD_ICON = (596, 748), {"meat": (310, 693), "cheese": (385, 693), "bread": (467, 697), "apples": (546, 695)}
SEL_MAPPER = 0x01FE7AEC  # the build mapper the UI has selected (memscan, live)


def _ui_game(scen):
    # the UI's clicks run real-time ticks (ui_clock), so a long tap session would spend a scored task's tick budget
    return rs.ui_game(scen, sdk_level=4, tick_budget=10 ** 7)


def _draw(p, every):
    """bench-bridge's draw-every slot: 1 while the UI is clicked, rarely while the bridge only reads and probes (find_sites
    probes the game frame by frame, and a drawn frame is slow)."""
    import re
    g.write_i32(p, int(re.findall(r"draw every at 0x([0-9A-F]+)", g._ucp_log(p))[-1], 16), every)


def _taps(p, n0, types=None):
    _, taps = g.ui_taps(p, n0)
    return [tuple(t) for _, t, r in taps if r < 0x00600000 and (types is None or t[0] in types)]


def _open(game, view, b):
    n = g.BUILDINGS[b["type"]][1] if b["type"] in g.BUILDINGS else 3
    for tx, ty in ((b["x"] + n // 2, b["y"] + n // 2), (b["x"] + n - 1, b["y"] + n - 1)):
        view.center(tx, ty)
        cx, cy = view.px(tx, ty)
        for dx, dy in ((0, -12), (0, -20), (0, -40), (32, -20), (-32, -20), (0, 0), (64, -30), (-64, -30), (0, -70)):
            rs._press(cx + dx, cy + dy, 3)
            rs._press(cx + dx, cy + dy)
            time.sleep(0.4)
            if g.i32(game.pid, rs.SELECTED_BUILDING) == b["id"] and g.i32(game.pid, rs.PANEL):
                return True
    return False


def _bt_at(p, x, y):
    t = g.Terrain(p)
    bid = t.building[t.tile(x, y)]
    with open(f"/proc/{p}/mem", "rb") as mem:
        mem.seek(g.BUILDINGS_BASE + bid * g.BUILDING_SIZE + g.B_TYPE)
        bt, _, owner, uid = struct.unpack("<hhhi", mem.read(10))
    return bid, bt, owner, uid


def _ui_place(game, view, name, near):
    """Place `name` from its menu icon at a free site near `near` (top-left from the UI's own tuple); then demolish it and
    place the same through the SDK at that tile. Returns (UI tuple, SDK tuple, note)."""
    p = game.pid
    tab, page, icon = ICONS[name]
    # a known marsh spot for the rig (find_sites would probe the game tile by tile for the rare marsh, every frame drawn)
    _draw(p, 1000)
    site = {"x": MARSH_SPOT[0], "y": MARSH_SPOT[1]} if name == "pitch_rig" else game.find_sites(name, 1, near)[0]
    _draw(p, 1)
    print(f"[{name}] site {site}", flush=True)
    n = g.BUILDINGS[name][1]
    view.center(site["x"] + n // 2, site["y"] + n // 2)
    n0, _ = g.ui_taps(p)
    for dx, dy in ((0, 0), (-1, 0), (0, -1), (1, 0), (0, 1), (-1, -1), (1, 1)):  # the hovered tile anchors the footprint
        rs.ui_clock(game, True)
        time.sleep(0.3)
        rs._press(*tab)
        if page:
            rs._press(*page)
        rs._press(*icon)
        sel = g.i32(p, SEL_MAPPER)
        rs._xdo("mousemove", *view.px(site["x"] + n // 2 + dx, site["y"] + n // 2 + dy), "sleep", 0.6)
        rs._xdo("mousedown", 1, "sleep", 0.3, "mouseup", 1, "sleep", 0.8)
        rs._press(400, 300, 3)
        rs.ui_clock(game, False)
        ui = _taps(p, n0, {g.PLACE_BUILDING})
        print(f"[{name}] hover {dx},{dy}: selected {sel}, UI {ui}", flush=True)
        if ui:
            break
    if len(ui) != 1:
        return ui, [], f"selected mapper {sel}; the UI queued {_taps(p, n0)}"
    x, y = ui[0][1], ui[0][2]
    _draw(p, 1000)
    g.advance(5, pid=p)
    bid, bt, owner, uid = _bt_at(p, x + n // 2, y + n // 2)
    g.demolish(bid, uid, p)
    g.advance(5, pid=p)
    print(f"[{name}] UI's building {bid} BT {bt} demolished; SDK build at ({x},{y})", flush=True)
    st, _ = rs.sdk_tap(game, lambda: game.build(name, x, y))
    st = [tuple(t) for t in st if t[0] == g.PLACE_BUILDING]
    g.advance(5, pid=p)
    _, bt2, owner2, _ = _bt_at(p, x + n // 2, y + n // 2)
    _draw(p, 1)
    return ui, st, f"UI {name} BT {bt} owner {owner}; SDK's BT {bt2} owner {owner2}"


def _uitap_place(names, scen, near_of):
    game = _ui_game(scen)
    p = game.pid
    g.ui_write(g.STOCK + 4 * g.GOODS["gold"], 6000, pid=p)  # setup: gold for every item (the UI refuses what you cannot pay)
    g.advance(500, pid=p)
    view = rs._View(p)
    out = []
    for name in names:
        ui, st, note = _ui_place(game, view, name, near_of(p, name))
        same_bt = "BT" in note and note.split("BT ")[1].split()[0] == note.split("BT ")[2].split()[0]
        # the mapper can differ by the UI's rotation state (same BuildingType, size and cost); everything else must match
        key = lambda t: (t[0], t[1], t[2], t[4], t[5], t[6])
        ok = len(ui) == len(st) == 1 and key(ui[0]) == key(st[0]) and same_bt
        out.append((name, ok, ui, st, note))
    return game, out


def _uitap_decorations(game, names):
    """Flags and heads clicked onto a lookout tower's top in the UI, then the SDK's build() at the same tile."""
    p = game.pid
    keep = _keep(p)
    _draw(p, 1000)
    towers = []  # a fresh lookout tower per two decorations (the UI's clicks reach the first tops of a new tower)
    for k in range((len(names) + 1) // 2):
        t_site = game.find_sites("lookout_tower", 1, [keep["x"] + 10 + 6 * k, keep["y"] + 10])[0]
        game.build("lookout_tower", t_site["x"], t_site["y"])
        g.advance(5, pid=p)
        towers.append(t_site)
    g.advance(700, pid=p)
    _draw(p, 1)
    view = rs._View(p)
    out = []
    for k, name in enumerate(names):
        site = towers[k // 2]
        view.center(site["x"] + 1, site["y"] + 1)
        tab, page, icon = ICONS[name]
        rs.ui_clock(game, True)
        rs._press(*tab)
        rs._press(*page)
        rs._xdo("mousemove", *icon, "sleep", 1.0)
        rs._ui_shot(f"g4-tip-{name}", "300x40+100+620")  # its tooltip names it
        rs._press(400, 300, 3)
        rs.ui_clock(game, False)
        got = []
        f0 = _fear(p)
        would = {}  # what the SDK would queue at each top tile of every tower, computed before the click
        tops = sorted(((t["x"] + a, t["y"] + b) for t in towers for a in range(3) for b in range(3)),
                      key=lambda xy: (abs(xy[0] - site["x"] - 1) + abs(xy[1] - site["y"] - 1)))  # this pair's tower first
        for xy in tops:
            r = _try(lambda: game._decorate(name, *xy, queue=False))
            if r[0] == "accepted":
                would[xy] = r[1]
        # click onto each top tile that is still free (the ones the SDK would take), a little above it (the tower's height)
        for (tx, ty), dy in [(xy, dy) for xy in would for dy in (-30, -38, -22, -46)]:
            cx, cy = view.px(tx, ty)
            dx = 0
            n0, _ = g.ui_taps(p)
            rs.ui_clock(game, True)
            time.sleep(0.3)
            rs._press(*tab)
            rs._press(*page)
            rs._press(*icon)
            rs._xdo("mousemove", cx + dx, cy + dy, "sleep", 0.6)
            rs._xdo("mousedown", 1, "sleep", 0.3, "mouseup", 1, "sleep", 0.8)
            rs._press(400, 300, 3)
            rs.ui_clock(game, False)
            got = _taps(p, n0, {g.DECORATE})
            if got:
                break
        if not got:
            out.append((name, False, [], [], "the UI queued no decoration"))
            continue
        x, y = got[0][2] // 8, got[0][3] // 8
        g.advance(10, pid=p)
        f1 = _fear(p)
        ui_mark = _short(p, g.TMS + 0x301C80 + 2 * g.Terrain(p).tile(x, y)) & 0x1000
        # the SDK at the next free top tile of the same tower (the UI's tile now carries the UI's decoration)
        free = [xy for xy in tops if g.game_call(g.TOP_HEIGHT, g.TMS, g.Terrain(p).tile(*xy), 1, pid=p) >= 0
                and not _short(p, g.TMS + 0x301C80 + 2 * g.Terrain(p).tile(*xy)) & 0x1000]
        sdk_refused_there = _try(lambda: game.build(name, x, y))[0]
        st, _ = rs.sdk_tap(game, lambda: game.build(name, *free[0])) if free else ([], None)
        st = [tuple(t) for t in st if t[0] == g.DECORATE]
        sdk_ok = bool(free) and len(st) == 1 and st[0][:6] == tuple(would.get(free[0], ()))[:6]  # heads' p5 is re-rolled
        key = (lambda t: tuple(t)[:6]) if name == "heads" else tuple  # heads' p5: the UI's cosmetic variant, re-rolled by clicks
        ok = (x, y) in would and key(got[0]) == key(would[(x, y)]) and sdk_ok and bool(ui_mark) and sdk_refused_there == "refused"
        out.append((name, ok, got, st, f"SDK would queue at ({x},{y}) {would.get((x, y))}; UI tile marked {ui_mark}, the SDK "
                                       f"refused there afterwards {sdk_refused_there == 'refused'}, SDK placed at {free[:1]}; "
                                       f"good/bad counts after the UI's {f1['good'] - f0['good']}/{f1['bad'] - f0['bad']}"))
        g.advance(20, pid=p)
    return out


def _uitap_panel(action):
    if action == "repair":
        game = _ui_game(SKIRMISH)
        p = game.pid
        game.advance(500)
        b = _tower(game)
        hp = b["max_hp"] - 30
        g.ui_write(g.BUILDINGS_BASE + b["id"] * g.BUILDING_SIZE + g.B_HP, hp, size=2, pid=p)  # setup: damage (both arms)
        game.advance(2)
        view = rs._View(p)
        rs.ui_clock(game, True)
        opened = _open(game, view, b)
        n0, _ = g.ui_taps(p)
        rs._press(*REPAIR_BTN)
        time.sleep(0.5)
        rs.ui_clock(game, False)
        ui = _taps(p, n0, {g.REPAIR})
        game.advance(5)
        hp_ui = _hp(p, b["id"])
        g.ui_write(g.BUILDINGS_BASE + b["id"] * g.BUILDING_SIZE + g.B_HP, hp, size=2, pid=p)
        game.advance(2)
        st, _ = rs.sdk_tap(game, lambda: game.repair(b["id"]))
        game.advance(5)
        return ui, [tuple(t) for t in st], f"panel open {opened}; {b['type']} hp {hp} -> UI {hp_ui}, SDK {_hp(p, b['id'])}"
    game = _ui_game(ECON)
    p = game.pid
    view = rs._View(p)
    if action == "food_ban":
        gr = _own(game, "granary")[0]
        rs.ui_clock(game, True)
        opened = _open(game, view, gr)
        rs._press(*FOOD_PAGE)
        ui_slots, ui_cmds = {}, []
        for food, xy in FOOD_ICON.items():
            before = [_short(p, g.FOOD_BANNED + 2 * i) for i in range(4)]
            n0, _ = g.ui_taps(p)
            rs._press(*xy)
            time.sleep(0.4)
            after = [_short(p, g.FOOD_BANNED + 2 * i) for i in range(4)]
            ui_cmds += _taps(p, n0)
            ui_slots[food] = [i for i in range(4) if before[i] != after[i]]
            rs._press(*xy)  # and back
            time.sleep(0.4)
        rs.ui_clock(game, False)
        sdk_slots, sdk_cmds = {}, []
        for food in FOOD_ICON:
            before = [_short(p, g.FOOD_BANNED + 2 * i) for i in range(4)]
            n0, _ = g.ui_taps(p)
            game.set_food_allowed(food, False)
            after = [_short(p, g.FOOD_BANNED + 2 * i) for i in range(4)]
            sdk_cmds += _taps(p, n0) + [tuple(t) for _, t, r in g.ui_taps(p, n0)[1]]
            sdk_slots[food] = [i for i in range(4) if before[i] != after[i]]
            game.set_food_allowed(food, True)
        return ui_slots, sdk_slots, f"panel open {opened}; game commands queued: UI {ui_cmds}, SDK {sdk_cmds}"
    g.ui_write(g.STOCK + 4 * g.GOODS["gold"], 2000, pid=p)
    keep = _keep(p)
    site = game.find_sites("fletcher", 1, [keep["x"] + 6, keep["y"] + 12])[0]
    game.build("fletcher", site["x"], site["y"])
    game.advance(100)
    fl = _own(game, "fletcher")[0]
    rs.ui_clock(game, True)
    opened = _open(game, view, fl)
    n0, _ = g.ui_taps(p)
    for _ in range(3):  # a press can be missed under load: wait for the UI's command in the ring, press again if none
        rs._press(*(SLEEP_BTN if action == "sleep" else WEAPON_BTN["crossbows"]))
        deadline = time.time() + 5
        while time.time() < deadline and not _taps(p, n0, {g.SLEEP, g.PRODUCT}):
            time.sleep(0.2)
        if _taps(p, n0, {g.SLEEP, g.PRODUCT}):
            break
    rs.ui_clock(game, False)
    ui = _taps(p, n0, {g.SLEEP, g.PRODUCT})
    game.advance(3)
    note = f"panel open {opened}"
    if action == "sleep":  # the UI put fletchers to sleep; the SDK wakes them with the same button (a toggle)
        note += f"; type flag after the UI {_byte(p, g.ASLEEP + 12)}"
        st, _ = rs.sdk_tap(game, lambda: game.set_building_active(fl["id"], True))
        game.advance(3)
        note += f", after the SDK {_byte(p, g.ASLEEP + 12)}"
    else:
        ui_note = g.i32(p, g.LAST_WEAPON)
        g.ui_write(g.LAST_WEAPON, 17, pid=p)
        st, _ = rs.sdk_tap(game, lambda: game.set_workshop_product(fl["id"], "crossbows"))
        game.advance(3)
        note += f"; player +0x10 after the UI {ui_note}, after the SDK {g.i32(p, g.LAST_WEAPON)}"
    return ui, [tuple(t) for t in st if t[0] in (g.SLEEP, g.PRODUCT)], note


def cmd_uitap(a):
    act = a.action
    if act in ("build_ox_tether", "build_pitch_rig"):
        name = act[6:]
        scen = ECON if name == "ox_tether" else TRAIL2
        near = (lambda p, n: [_keep(p)["x"] - 6, _keep(p)["y"] + 12]) if name == "ox_tether" else (lambda p, n: list(MARSH_SPOT))
        _, rows = _uitap_place([name], scen, near)
        (name, ok, ui, st, note), = rows
        print(f"UITAP {'PASS' if ok else 'FAIL'} {act}: UI {ui} SDK {st}; {note}")
        sys.exit(0 if ok else 1)
    if act == "goodbad":
        near = lambda p, n: [_keep(p)["x"] + 4, _keep(p)["y"] + 16]
        game, rows = _uitap_place(GOOD + BAD, SKIRMISH, near)
        rows += _uitap_decorations(game, FLAGS + ("heads",))
        n_ok = sum(ok for _, ok, *_ in rows)
        rs._ui_shot("g4-uitap-goodbad")
        print(f"UITAP {'PASS' if n_ok == len(rows) else 'FAIL'} goodbad {n_ok}/{len(rows)}: " + " | ".join(
            f"{n} {'ok' if ok else 'BAD'} UI {ui} SDK {st} ({note})" for n, ok, ui, st, note in rows))
        sys.exit(0 if n_ok == len(rows) else 1)
    ui, st, note = _uitap_panel(act)
    if act == "food_ban":
        ok = all(len(ui[f]) == 1 and ui[f] == st[f] == [g.FOOD_SLOT[f]] for f in FOOD_ICON) and "SDK []" in note and "UI []" in note
    elif act == "sleep":
        ok = len(ui) == len(st) == 1 and ui[0][:2] == st[0][:2] == (g.SLEEP, 12)
    else:
        ok = len(ui) == len(st) == 1 and ui[0][:4] == st[0][:4]
    print(f"UITAP {'PASS' if ok else 'FAIL'} {act}: UI {ui} SDK {st}; {note}")
    sys.exit(0 if ok else 1)


if __name__ == "__main__" and len(sys.argv) > 1 and sys.argv[1] == "_one":
    fn_name, args = sys.argv[2], json.loads(sys.argv[4])
    res = globals()[fn_name](*args)
    print("RESULT " + json.dumps(res), flush=True)
