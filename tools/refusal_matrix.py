"""G7 refusal matrix (plan R21, section 4.3a): for every command G1-G6 added (the level >= 2 commands bridge/server.py
registers), one call the UI refuses must raise CrusaderError and one the UI allows must be accepted, both on the same
save (trail-3-v4, which offers levels 2-6). Setup goes through the SDK where a human could do it; the few setup writes
(an enemy-owned wall line and moat, a damaged tower, an ally's goods request) are printed as SETUP-WRITE lines.
Prints REFUSALS PASS n/n. Run on the droplet: python3 tools/parity_check.py --refusals"""
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import real_smoke as rs  # noqa: E402
from crusader import CrusaderError  # noqa: E402

g = rs.g
TASK = "trail-3-v4"
ENEMY = 3  # a Caliph; player 2 (Lionheart) is our ally on trail-3


def level_commands():
    """(name, level) for every command registered only at sdk_level >= 2; move's waypoints form counts as G2's."""
    src = (ROOT / "bridge/server.py").read_text()
    out, level = [], 0
    for line in src.splitlines():
        m = re.match(r"if LEVEL >= (\d+)", line)
        if m:
            level = int(m.group(1))
        elif line and not line[0].isspace() and not line.startswith(("@", "#")):
            level = 0  # any other top-level line, "else:" included, ends the block
        m = re.match(r"    def (\w+)\(", line)
        if m and level >= 2:
            out.append(("move waypoints" if m.group(1) == "move" else m.group(1), level))
    return out


def outcome(call):
    try:
        return "accepted", call()
    except CrusaderError as e:
        return "refused", str(e)


def judge(name, refused, allowed, by_design=False):
    """A row passes when the refused call raises and the allowed one is accepted (by_design: both must raise)."""
    r, a = outcome(refused), outcome(allowed)
    ok = r[0] == "refused" and (a[0] == "refused" if by_design else a[0] == "accepted")
    print(f"  row {name}: refused-call {r[0]} ({str(r[1])[:90]}) | allowed-call {a[0]} ({str(a[1])[:90]})", flush=True)
    return name, ok, r, a, by_design


def main():
    side = os.environ.get("BENCH_SIDE") or "g7-rf"
    rs.SIDE = side
    want = level_commands()
    # counterfactual of the checker itself: a row whose "refused" call is accepted must fail
    cf = judge("counterfactual", lambda: {"queued": "x"}, lambda: {"queued": "y"})
    print(f"COUNTERFACTUAL a row whose refusal is removed -> {'FAIL (as it must)' if not cf[1] else 'PASS (checker broken)'}")
    sdk = rs.fresh_bridge(TASK)
    p = g.game_pid()
    rows = []
    adv = lambda n: sdk.advance(n)
    st = sdk.state
    s = st()
    keep = next(b for b in s["buildings"] if b["type"] == "keep")
    kx, ky = keep["x"], keep["y"]
    mine = lambda t: [u["id"] for u in st()["units"] if u["owner"] == 1 and u["type"] == t]
    foe = next(u["id"] for u in s["units"] if u["owner"] == ENEMY and u["type"] != "lord")
    lord = mine("lord")[0]
    # before any granary: the granary's food toggles are refused (the panel is not there)
    no_granary = outcome(lambda: sdk.set_food_allowed("apples", False))

    def site(b, near=(kx, ky)):
        found = sdk.find_sites(b, 1, near)
        if not found:
            raise SystemExit(f"REFUSALS FAIL setup: no site for {b} near {near}")
        f = found[0]
        return (f["x"], f["y"]) if isinstance(f, dict) else (int(f[0]), int(f[1]))

    def put(b, near=(kx, ky)):
        x, y = site(b, near)
        sdk.build(b, x, y)
        adv(5)
        return next(o["id"] for o in st()["buildings"] if o["type"] == b and (o["x"], o["y"]) == (x, y))

    def wait(cond, step=200, most=12000, what="condition"):
        for k in range(most // step):
            v = cond()
            if v:
                return v
            adv(step)
            if k % 10 == 9:
                print(f"  waiting for {what}: tick {st()['tick']}", flush=True)
        v = cond()
        if not v:
            raise SystemExit(f"REFUSALS FAIL setup: {what} not reached in {most} ticks")
        return v

    put("market")
    for _ in range(4):  # the start's four stockpile tiles are full: room for the goods bought next
        put("stockpile", (kx + 9, ky + 3))
    for good, q in (("stone", 100), ("iron", 20), ("pitch", 20), ("wood", 100)):
        sdk.trade(good, q)
        adv(10)
    print("stock after buying", {k: v for k, v in st()["stock"].items() if v}, flush=True)
    granary = put("granary")
    for _ in range(4):
        put("hovel", (kx + 12, ky + 12))
    wc = put("woodcutter", (kx + 25, ky))
    fl = put("fletcher", (kx + 15, ky - 10))
    put("dairy_farm", (kx + 30, ky + 20))
    put("engineers_guild", (kx - 15, ky + 10))
    put("tunnelers_guild", (kx - 15, ky - 10))
    smelter = put("oil_smelter", (kx - 20, ky + 20))
    tower = put("lookout_tower", (kx + 10, ky - 20))
    gate = put("gatehouse", (kx - 30, ky))
    adv(400)
    for unit, n in (("engineer", 8), ("laddermen", 1), ("tunneler", 1)):
        wait(lambda: st().get("idle_peasants", 0) >= n, what=f"{n} idle peasants for {unit}")
        sdk.recruit(unit, n)
        adv(100)
    eng = wait(lambda: len(mine("engineer")) >= 8 and mine("engineer"), what="8 engineers")
    lad = wait(lambda: mine("laddermen"), what="laddermen")
    tun = wait(lambda: mine("tunneler"), what="a tunneler")
    arch = mine("archer")

    # ---- G2: the unit panel
    w1, w2 = [kx - 8, ky + 14], [kx - 12, ky + 14]
    rows.append(judge("set_stance", lambda: sdk.set_stance([foe], "defensive"), lambda: sdk.set_stance(arch[:1], "defensive")))
    rows.append(judge("stop", lambda: sdk.stop([foe]), lambda: sdk.stop(arch[:1])))
    rows.append(judge("patrol", lambda: sdk.patrol([foe], [w1, w2]), lambda: sdk.patrol(arch[:1], [w1, w2])))
    rows.append(judge("attack_ground", lambda: sdk.attack_ground([lord], *w1), lambda: sdk.attack_ground(arch[:1], *w1)))
    rows.append(judge("move waypoints", lambda: sdk.move([foe], *w1, waypoints=[w2]), lambda: sdk.move(arch[:1], *w1, waypoints=[w2])))
    adv(20)

    # ---- walls: one of ours, one written over to the enemy (setup write, as G3b's ladder smoke)
    def free_line(y0, x0, n):
        t = g.Terrain(p)
        for y in range(y0, y0 + 40):
            if all(t.tile(x, y + d) is not None and t.free(t.tile(x, y + d)) for x in range(x0, x0 + n) for d in (-1, 0, 1)):
                return y
        raise SystemExit("REFUSALS FAIL setup: no free wall line")
    yo = free_line(ky + 25, kx - 10, 5)
    sdk.build_wall(kx - 10, yo, kx - 6, yo)
    ye = free_line(yo + 6, kx - 10, 5)
    sdk.build_wall(kx - 10, ye, kx - 6, ye)
    adv(10)
    t = g.Terrain(p)
    for x in range(kx - 10, kx - 5):
        i = t.tile(x, ye)
        with open(f"/proc/{p}/mem", "rb") as mem:
            mem.seek(g.TMS + g.WALL_OWNER + i)
            b = mem.read(1)[0]
        g.ui_write(g.TMS + g.WALL_OWNER + i, (b & ~7) | (ENEMY - 1), 1, pid=p)
    print(f"SETUP-WRITE wall line ({kx - 10}..{kx - 6},{ye}) owner byte -> player {ENEMY} (TileMapState +WALL_OWNER, in-frame)")
    adv(2)
    rows.append(judge("attack_wall", lambda: sdk.attack_wall(arch[1:2], kx - 8, yo), lambda: sdk.attack_wall(arch[1:2], kx - 8, ye)))
    rows.append(judge("set_ladder", lambda: sdk.set_ladder(arch[:1], kx - 8, ye), lambda: sdk.set_ladder(lad[:1], kx - 8, ye)))
    rows.append(judge("delete_wall", lambda: sdk.delete_wall(kx - 9, ye), lambda: sdk.delete_wall(kx - 10, yo)))

    # ---- G3: siege engines (a catapult from two engineers; its builders crew it)
    cx, cy = site("hovel", (kx - 5, ky + 40))
    rows.append(judge("build_siege", lambda: sdk.build_siege(arch[:1], "catapult", cx, cy),
                      lambda: sdk.build_siege(eng[:2], "catapult", cx, cy)))
    cat = wait(lambda: mine("catapult"), step=200, most=8000, what="the catapult")[0]
    def crew(uid):
        with open(f"/proc/{p}/mem", "rb") as mem:
            mem.seek(g.UNITS + uid * g.UNIT_SIZE + g.U_CREW)
            return int.from_bytes(mem.read(2), "little", signed=True)
    wait(lambda: crew(cat) >= 2, step=100, most=4000, what="the catapult crewed")
    man_full = outcome(lambda: sdk.man(eng[2:4], cat))
    unman_ok = outcome(lambda: sdk.unman(cat))
    adv(40)
    rows.append(judge("unman", lambda: sdk.unman(cat), lambda: unman_ok[1] if unman_ok[0] == "accepted" else (_ for _ in ()).throw(CrusaderError(unman_ok[1]))))
    cow_nocrew = outcome(lambda: sdk.throw_cow(cat, kx - 5, ky + 60))
    rows.append(judge("man", lambda: (_ for _ in ()).throw(CrusaderError(man_full[1])) if man_full[0] == "refused" else man_full[1],
                      lambda: sdk.man(eng[2:4], cat)))
    rows.append(judge("buy_ammo", lambda: sdk.buy_ammo(arch[0]), lambda: sdk.buy_ammo(cat)))
    wait(lambda: g.i32(p, g.COWS) > 0, step=400, most=16000, what="a cow from the dairy farm")
    rows.append(judge("throw_cow", lambda: (_ for _ in ()).throw(CrusaderError(cow_nocrew[1])) if cow_nocrew[0] == "refused" else cow_nocrew[1],
                      lambda: sdk.throw_cow(cat, kx - 5, ky + 60)))
    spots = [(f["x"], f["y"]) if isinstance(f, dict) else tuple(f) for f in sdk.find_sites("hovel", 30, (kx - 30, ky + 30))]
    tx, ty = next(((x, y) for x, y in spots if g.game_refuses("tunnel", x, y, p) is None), (None, None))
    rows.append(judge("dig_tunnel", lambda: sdk.dig_tunnel(arch[:1], tx, ty), lambda: sdk.dig_tunnel(tun[:1], tx, ty)))

    # ---- G4: economy and upkeep
    rep_undamaged = outcome(lambda: sdk.repair(tower))
    with open(f"/proc/{p}/mem", "rb") as mem:
        mem.seek(g.BUILDINGS_BASE + tower * g.BUILDING_SIZE + g.B_HP)
        full = int.from_bytes(mem.read(2), "little")
    g.ui_write(g.BUILDINGS_BASE + tower * g.BUILDING_SIZE + g.B_HP, full * 3 // 4, size=2, pid=p)
    print(f"SETUP-WRITE lookout tower {tower} hp -> 3/4 (building +B_HP, in-frame), as G4's repair smoke")
    adv(2)
    rows.append(judge("repair", lambda: (_ for _ in ()).throw(CrusaderError(rep_undamaged[1])) if rep_undamaged[0] == "refused" else rep_undamaged[1],
                      lambda: sdk.repair(tower)))
    rows.append(judge("set_building_active", lambda: sdk.set_building_active(keep["id"], False), lambda: sdk.set_building_active(wc, False)))
    rows.append(judge("set_workshop_product", lambda: sdk.set_workshop_product(wc, "crossbows"), lambda: sdk.set_workshop_product(fl, "crossbows")))
    rows.append(judge("set_food_allowed", lambda: (_ for _ in ()).throw(CrusaderError(no_granary[1])) if no_granary[0] == "refused" else no_granary[1],
                      lambda: sdk.set_food_allowed("apples", False)))

    # ---- G5: castle defences
    rows.append(judge("set_gate", lambda: sdk.set_gate(wc, False), lambda: sdk.set_gate(gate, False)))
    my = free_line(ye + 6, kx - 10, 6)
    rows.append(judge("plan_moat", lambda: sdk.plan_moat(kx - 10, my, kx - 5, my + 3), lambda: sdk.plan_moat(kx - 10, my, kx - 5, my)))
    adv(30)
    t = g.Terrain(p)
    planned = [x for x in range(kx - 10, kx - 4) if t.logic[t.tile(x, my)] & g.L_MOAT_PLAN]
    print(f"moat plan tiles at y {my}: x {planned}", flush=True)
    if not planned:
        raise SystemExit("REFUSALS FAIL setup: plan_moat marked no tile")
    rows.append(judge("dig_moat", lambda: sdk.dig_moat(eng[6:8], kx - 10, my + 4), lambda: sdk.dig_moat(eng[6:8], planned[0], my)))
    def dug():
        t = g.Terrain(p)
        return [x for x in planned if t.logic[t.tile(x, my)] & g.L_MOAT and not t.logic[t.tile(x, my)] & g.L_MOAT_PLAN]
    got = wait(dug, step=200, most=16000, what="a moat tile dug")
    print(f"dug moat tiles x {got} at y {my}", flush=True)
    t = g.Terrain(p)
    handed = {t.tile(x, my) for x in got}
    for k in range(g.i32(p, g.MOAT_COUNT)):
        if g.i32(p, g.MOAT_LIST + k * g.MOAT_REC) in handed:
            g.ui_write(g.MOAT_LIST + k * g.MOAT_REC + 0xC, ENEMY, 1, pid=p)
    print(f"SETUP-WRITE dug moat tiles {got} at y {my}: moat-list owner -> player {ENEMY} (in-frame), as G5b's moat-fill smoke")
    adv(2)
    rows.append(judge("fill_moat", lambda: sdk.fill_moat(eng[6:8], kx - 10, my + 4), lambda: sdk.fill_moat(eng[6:8], got[0], my)))
    # G5's brazier post (defence_smoke._brazier_post) through the SDK: a 6-tile wall with stairs off it, a brazier on its
    # second tile, an archer on the wall beside it, pitch ditches 5 tiles off the wall
    wy = free_line(my + 6, kx - 10, 6)
    sdk.build_wall(kx - 10, wy, kx - 5, wy)
    adv(3)
    sside = 0
    for sx in (kx - 6, kx - 7, kx - 5):
        for sg in (1, -1):
            if outcome(lambda: sdk.build_wall(sx, wy + sg, sx, wy + 6 * sg, kind="stairs"))[0] == "accepted":
                sside = sg
                break
        if sside:
            break
    sdk.build("brazier", kx - 9, wy)
    adv(600)
    sdk.move(arch[:1], kx - 8, wy)
    adv(900)
    a0 = next((u for u in st()["units"] if u["id"] == arch[0]), None)
    bz = [(b["id"], b["x"], b["y"]) for b in st()["buildings"] if b["type"] == "brazier"]
    print(f"brazier post: braziers {bz}; archer {arch[0]} at {a0 and (a0['x'], a0['y'])} (wanted ({kx - 8},{wy}))", flush=True)
    pits = []
    for x in range(kx - 12, kx - 1, 3):
        if outcome(lambda: sdk.build("pitch_ditch", x, wy - 5 * (sside or 1)))[0] == "accepted":
            pits.append((x, wy - 5 * (sside or 1)))
    adv(30)
    print(f"brazier post: wall y {wy}, stairs side {sside}, pitch tiles {pits}", flush=True)
    if not pits:
        raise SystemExit("REFUSALS FAIL setup: no pitch ditch placed")
    px, py = pits[0]
    rows.append(judge("light_pitch", lambda: sdk.light_pitch(arch[:1], px + 40, py), lambda: sdk.light_pitch(arch[:1], px, py)))
    rows.append(judge("oil_duty", lambda: sdk.oil_duty(arch[:1], smelter), lambda: sdk.oil_duty(eng[4:6], smelter)))
    rows.append(judge("pour_oil", lambda: sdk.pour_oil(arch[:1], kx, ky + 5), lambda: sdk.pour_oil(eng[4:6], kx, ky + 5), by_design=True))

    # ---- G6: allies and information
    rows.append(judge("ally_order", lambda: sdk.ally_order(2, "attack", 2), lambda: sdk.ally_order(2, "attack", ENEMY)))
    rows.append(judge("ally_send_goods", lambda: sdk.ally_send_goods(2, "wood", 5000), lambda: sdk.ally_send_goods(2, "wood", 5)))
    # the ally AI's willingness (the game's own check, 0x... ALLY_WILLING) moves with the game; ask it which good it gives now
    willing = next((gd for gd in ("wood", "stone", "apples", "bread", "cheese", "meat", "wheat", "flour", "hops", "ale", "iron", "pitch")
                    if g.game_call(g.ALLY_WILLING, g.AI_PERSONALITIES, 2, g.GOODS[gd], 5, pid=p) != 0), "wood")
    print(f"the ally would give 5 {willing} now (game's willingness check)", flush=True)
    rows.append(judge("ally_request_goods", lambda: sdk.ally_request_goods(2, "wood", 5000), lambda: sdk.ally_request_goods(2, willing, 5)))
    no_req = outcome(lambda: sdk.ally_answer(2, True))
    at = 2 * (1 * g.REQ_STRIDE + 2)
    g.ui_write(g.REQ_GOOD + at, g.GOODS["wood"], size=2, pid=p)
    g.ui_write(g.REQ_QTY + at, 5, size=2, pid=p)
    print("SETUP-WRITE the ally's goods request of us (5 wood) into the Allies panel slot (in-frame), as G6's answer taps")
    adv(2)
    rows.append(judge("ally_answer", lambda: (_ for _ in ()).throw(CrusaderError(no_req[1])) if no_req[0] == "refused" else no_req[1],
                      lambda: sdk.ally_answer(2, True)))
    rows.append(judge("report", lambda: sdk.report("bogus"), lambda: sdk.report("popularity")))
    enemy_b = next(b["id"] for b in st()["enemy"]["buildings"])
    rows.append(judge("building_info", lambda: sdk.building_info(enemy_b), lambda: sdk.building_info(wc)))
    # disband last: it loses a soldier
    rows.append(judge("disband", lambda: sdk.disband([lord]), lambda: sdk.disband(arch[-1:])))

    subprocess.run(["docker", "rm", "-f", side], capture_output=True)
    got = {r[0] for r in rows}
    missing = [n for n, _ in want if n not in got]
    for name, ok, r, a, by_design in rows:
        print(f"{'ok  ' if ok else 'FAIL'} {name}: UI-refused -> {r[0]} ({str(r[1])[:110]}) | "
              f"{'UI-refused too (by design)' if by_design else 'UI-allowed'} -> {a[0]} ({str(a[1])[:110]})")
    n_ok = sum(1 for r in rows if r[1] and r[0] in {w for w, _ in want})
    ok = not missing and n_ok == len(want)
    print(f"REFUSALS {'PASS' if ok else 'FAIL'} {n_ok}/{len(want)}" + (f" missing rows: {missing}" if missing else ""))
    return 0 if ok else 1
