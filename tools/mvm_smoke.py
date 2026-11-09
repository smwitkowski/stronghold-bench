"""M0 mvm-spike checks (model vs model: player 2 driven through the game's own command path), dispatched from
tools/real_smoke.py. Run on the droplet from the repo root (docs/re-findings-mvm.md has the findings).

  python3 tools/real_smoke.py p2-aioff      player 2's AI switched off in-frame: 3 months with no commands, P2 builds and
                                           recruits nothing; the counterfactual (AI left on) builds
  python3 tools/real_smoke.py mvm-hook      bench-bridge's player hook: translateMultiplayerIDsIntoPlayerIDs (0x47EAF0) called
                                           in-frame maps 0xBE000002 -> 2, the real DirectPlay handle and 0xBE000009 -> the
                                           local player (the original path), in skirmish mode 99
  python3 tools/real_smoke.py p2-place      P2 places a granary (owner 2, P2's stock pays, P1's unchanged); an illegal spot is
                                           refused for P2 by checkPlacement(2, ...); untagged, the same spot is refused for P1
  python3 tools/real_smoke.py p2-tax        a tagged tax change moves P2's record, not P1's (untagged moves P1's)
  python3 tools/real_smoke.py p2-rations    the same for rations
  python3 tools/real_smoke.py p2-recruit    P2's mercenary post hires owner-2 Arabian swordsmen (untagged: not P2's)
  python3 tools/real_smoke.py p2-move       a P2 tribe (getAvailableTribeID(2)) walks; a P1 unit in the same bitset stays
  python3 tools/real_smoke.py p2-attack     P2 soldiers ordered at P1's lord hurt it (untagged order: they stay idle)
  python3 tools/real_smoke.py p2-siege      P2's engineers build a catapult tent; the catapult spawns with owner 2
  python3 tools/real_smoke.py both-same-tick  P1 and P2 place on the same tile at the same tick; prints the winner
  python3 tools/real_smoke.py p2-reads      real_game's per-player reads (read_state, gold, lord, army, own_buildings) for P1
                                           and P2: P1 byte-identical to the old read_state, P2 from P2's own record and units,
                                           a tagged P2 tax change moves only P2's read
  python3 tools/real_smoke.py mvm-determinism  rush bot on both sides for 18 months (both AIs off), 3 runs + 1 with think
                                           pauses: identical state hash every 200-tick slice (REPLAY-SAME)
  python3 tools/real_smoke.py mvm-symmetry  the rush bot as P1 vs nop and as P2 vs nop: months left at the enemy lord's
                                           death for both sides; ticks/s at the bench speed and real time at game speed 50
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import real_smoke as rs  # noqa: E402

g = rs.g
MONTH = 800
AI_ARRAY = 0x0191DE7C          # GameSynchronyState.currentAIArray int[9] (GSS+0x714); slot 2 = 0x0191DE84
FULL_ID = 0x0191DE10           # GameSynchronyState.currentPlayerFullIDArray int[9] (GSS+0x6A8); -1 = no human
PEASANT, LORD = 1, 55


def player_base(p):
    """Player p's PlayerData record (p1 = 0x0115F7EC, stride 0x39F4)."""
    return 0x0115BDF8 + p * g.STRIDE


def ai_off(pid, p=2):
    """Switch player p's AI off with in-frame writes at the mailbox point (never a host write mid-frame): the AI slot,
    the record's aiType (+0x2300), and currentPlayerFullIDArray[p] = p (player 1 holds 1 there; -1 = nobody). Without
    the last write the game counts p as gone and sets gameOver one tick later (mvm-spike, turn 1)."""
    g.ui_write(AI_ARRAY + 4 * p, 0, pid=pid)
    g.ui_write(player_base(p) + 0x2300, 0, pid=pid)
    g.ui_write(FULL_ID + 4 * p, p, pid=pid)


def adv(pid, n):
    """advance(n) that proves the game really ran n ticks and the match is still on (a game-over returns at once)."""
    t0 = g.i32(pid, g.TICK)
    g.advance(n, pid=pid)
    t1, over = g.i32(pid, g.TICK), g.i32(pid, g.GAME_OVER)
    if t1 != t0 + n or over:
        print(f"TICKS FAIL advance({n}) from {t0} reached {t1}, gameOver {over}")
        rs.subprocess.run(["docker", "rm", "-f", rs.CONTAINER], capture_output=True)
        sys.exit(1)


def skirmish(seed=1):
    """Cold container, the skirmish save (bench-skirmish-v1, Inches Apart vs the Rat) loaded and paused at its first tick."""
    rs.cold_container()
    game = g.Game(json.loads((ROOT / "bridge/scenarios/skirmish-ai-real.json").read_text()), seed=seed)
    return game.pid


def p2_snapshot(pid, p=2):
    t = g.Terrain(pid)
    blds = {b["id"]: b["type"] for b in g.buildings(pid, t) if b["owner"] == p}
    soldiers = [u for u in g.units(pid) if u["owner"] == p and u["type"] in g.UNIT_NAMES and u["type"] != LORD]
    return blds, soldiers  # civilians (jesters, mothers... types 13, 57, 62) come and go on their own


def _aioff_run(off, months=3):
    pid = skirmish()
    if off:
        ai_off(pid)
    slot, ait = g.i32(pid, AI_ARRAY + 8), g.i32(pid, player_base(2) + 0x2300)
    adv(pid, 400)  # the save is at tick 252: the starting armies finish spawning (3 more spearmen) by ~tick 650
    b0, s0 = p2_snapshot(pid)
    adv(pid, months * MONTH)
    b1, s1 = p2_snapshot(pid)
    new_b = {k: v for k, v in b1.items() if k not in b0}
    new_s = len({u["uid"] for u in s1} - {u["uid"] for u in s0})
    over = g.i32(pid, g.GAME_OVER)
    rs.subprocess.run(["docker", "rm", "-f", rs.CONTAINER], capture_output=True)
    return {"slot": slot, "gameOver": over, "aiType": ait, "b0": len(b0), "new_buildings": len(new_b), "new_soldiers": new_s,
            "new_types": sorted(set(new_b.values()))}


def cmd_p2_aioff(a):
    off, on = _aioff_run(True), _aioff_run(False)
    ok = (off["slot"] == 0 and off["aiType"] == 0 and not off["gameOver"] and not on["gameOver"]
          and off["new_buildings"] == 0 and off["new_soldiers"] == 0 and on["new_buildings"] > 0)
    print(f"P2-AIOFF {'PASS' if ok else 'FAIL'} ai off {off}; counterfactual ai on {on}")
    sys.exit(0 if ok else 1)


# ---- player-2 commands (each on the skirmish save with P2's AI off, so only our commands move P2)

STOCK = 0x0115FCBC                 # player 1's stock int32[] (wood 2, stone 4, gold 15); player p at + (p-1)*STRIDE
WOOD, STONE, GOLD = 2, 4, 15
COST_GOODS = (2, 4, 6, 7)          # wood, stone, iron, pitch: what buildingCosts charges besides gold
SPEARS = 19
PLAYER_BARRACKS = 0x0115F7EC + 0x15C  # player 1's barracks id (player record +0x15C); rec() moves it to player p


def rec(p, addr):
    """A player-1 record address moved to player p."""
    return addr + (p - 1) * g.STRIDE


def stock(pid, p):
    return [g.i32(pid, rec(p, STOCK) + 4 * i) for i in range(25)]


def q(kind, *params, pid, player):
    """One game command for `player` through the mailbox (1 = untagged, today's path)."""
    g.queue_command(kind, *params, pid=pid, player=player)


def p2_start(settle=400):
    """Skirmish save, P2's AI off, then `settle` ticks so the starting goods have reached both stockpiles."""
    pid = skirmish()
    ai_off(pid)
    if settle:
        adv(pid, settle)
    return pid


def keep_of(pid, p):
    return next(b for b in g.buildings(pid, g.Terrain(pid)) if b["owner"] == p and b["type"] == "keep")


def site_for(pid, name, p, near, r=14, taken=()):
    """First spot by distance from `near` that the game's own check accepts for player p."""
    cx, cy = near
    spots = sorted(((x, y) for x in range(cx - r, cx + r + 1) for y in range(cy - r, cy + r + 1)),
                   key=lambda t: abs(t[0] - cx) + abs(t[1] - cy))
    for x, y in spots:
        if (x, y) not in taken and g.game_refuses(name, x, y, pid, player=p) is None:
            return x, y
    return None


def new_buildings(pid, before):
    return [b for b in g.buildings(pid, g.Terrain(pid)) if b["id"] not in before]


def done(name, ok, msg):
    print(f"{name} {'PASS' if ok else 'FAIL'} {msg}")
    rs.subprocess.run(["docker", "rm", "-f", rs.CONTAINER], capture_output=True)
    sys.exit(0 if ok else 1)


def cmd_p2_place(a):
    pid = p2_start()
    k2 = keep_of(pid, 2)
    gr = next(b for b in g.buildings(pid, g.Terrain(pid)) if b["owner"] == 2 and b["type"] == "granary")
    site = site_for(pid, "granary", 2, (gr["x"], gr["y"]), r=8)  # a new granary must touch one (game reason 7)
    if not site:
        done("P2-PLACE", False, f"no spot near P2's keep {k2} accepted for P2")
    kind, size = g.BUILDINGS["granary"]
    bt = 19
    with open(f"/proc/{pid}/mem", "rb") as mem:
        mem.seek(g.COSTS + bt * 20)
        cost = rs.struct.unpack("<5i", mem.read(20))  # wood, stone, iron, pitch, gold
    # counterfactual first: the same spot, untagged (player 1): the game refuses it for P1 and places nothing
    p1_refused = g.game_refuses("granary", *site, pid, player=1)
    ids0 = {b["id"] for b in g.buildings(pid, g.Terrain(pid))}
    q(g.PLACE_BUILDING, site[0], site[1], kind, size, 15, 0, pid=pid, player=1)
    adv(pid, 5)
    cf_new = new_buildings(pid, ids0)
    s1a, s2a = stock(pid, 1), stock(pid, 2)
    q(g.PLACE_BUILDING, site[0], site[1], kind, size, 15, 0, pid=pid, player=2)
    adv(pid, 5)
    s1b, s2b = stock(pid, 1), stock(pid, 2)
    new = new_buildings(pid, ids0)
    placed = [b for b in new if b["type"] == "granary" and (b["x"], b["y"]) == site]
    paid = tuple(s2a[i] - s2b[i] for i in COST_GOODS)  # gold moves with tax income on its own; the granary costs none
    # illegal: on top of P2's own keep, refused for P2 by the game's check, and nothing placed
    illegal = g.game_refuses("granary", k2["x"], k2["y"], pid, player=2)
    ids1 = {b["id"] for b in g.buildings(pid, g.Terrain(pid))}
    q(g.PLACE_BUILDING, k2["x"], k2["y"], kind, size, 15, 0, pid=pid, player=2)
    adv(pid, 5)
    ill_new = new_buildings(pid, ids1)
    p1_same = [s1a[i] for i in COST_GOODS] == [s1b[i] for i in COST_GOODS]
    ok = (len(placed) == 1 and placed[0]["owner"] == 2 and paid == tuple(cost[:4]) and cost[4] == 0 and p1_same
          and illegal is not None and not ill_new and p1_refused is not None and not cf_new)
    done("P2-PLACE", ok, f"site {site} placed {placed} paid (wood, stone, iron, pitch) {paid} cost {cost}; P1's "
         f"wood/stone/iron/pitch unchanged {p1_same}; illegal on P2's keep refused for P2 reason {illegal}, placed {ill_new}; counterfactual untagged: "
         f"P1 check {p1_refused}, placed {cf_new}")


def _record_cmd(name, kind, off_name, a):
    pid = p2_start(settle=0)
    addr = getattr(g, off_name)
    v1, v2 = g.i32(pid, rec(1, addr)), g.i32(pid, rec(2, addr))
    new = 0 if v2 != 0 and v1 != 0 else 1
    q(kind, new, pid=pid, player=2)
    adv(pid, 5)  # a queued command runs a tick or two after it is queued
    t1, t2 = g.i32(pid, rec(1, addr)), g.i32(pid, rec(2, addr))
    q(kind, new, pid=pid, player=1)  # counterfactual: untagged moves P1
    adv(pid, 5)
    c1, c2 = g.i32(pid, rec(1, addr)), g.i32(pid, rec(2, addr))
    ok = t2 == new != v2 and t1 == v1 and c1 == new and c2 == t2
    done(name, ok, f"P1/P2 before {v1}/{v2}; tagged P2 -> {new}: {t1}/{t2}; counterfactual untagged -> {new}: {c1}/{c2}")


def cmd_p2_tax(a):
    _record_cmd("P2-TAX", g.CHANGE_TAXES, "TAXES", a)


def cmd_p2_rations(a):
    _record_cmd("P2-RATIONS", g.CHANGE_RATIONS, "RATIONS", a)


def p2_post(pid):
    """A mercenary post for P2 near its keep (2-tile clear border like the barracks), placed by a tagged command."""
    k2 = keep_of(pid, 2)
    site = site_for(pid, "mercenary_post", 2, (k2["x"] + 8, k2["y"]), r=16)
    kind, size = g.BUILDINGS["mercenary_post"]
    q(g.PLACE_BUILDING, site[0], site[1], kind, size, 15, 0, pid=pid, player=2)
    adv(pid, 20)
    post = g.i32(pid, rec(2, g.MERC_POST_ID))
    print(f"P2 mercenary post at {site}: id {post}")
    return post


def hire(pid, p, n, unit="arabian_swordsman", post=None, player=None):
    post = post or g.i32(pid, rec(p, g.MERC_POST_ID))
    for _ in range(n):
        q(g.RECRUIT, g.UNIT_TYPE[unit], post, pid=pid, player=p if player is None else player)


def soldiers(pid, p, kind="arabian_swordsman"):
    return [u for u in g.units(pid) if u["owner"] == p and u["type"] == g.UNIT_TYPE[kind]]


def cmd_p2_recruit(a):
    pid = p2_start()
    post = p2_post(pid)
    if post <= 0:
        done("P2-RECRUIT", False, "P2 has no mercenary post")
    g2 = stock(pid, 2)[GOLD]
    hire(pid, 2, 1, post=post, player=1)  # counterfactual: untagged, P2's post id -> not P2's unit
    adv(pid, 200)
    cf = len(soldiers(pid, 2))
    g2 = stock(pid, 2)[GOLD]
    hire(pid, 2, 3, post=post)
    adv(pid, 5)  # the game takes the gold when the command runs; tax income lands only at week/month edges
    paid = g2 - stock(pid, 2)[GOLD]
    adv(pid, 300)
    got = soldiers(pid, 2)
    merc_ok = cf == 0 and len(got) == 3 and paid == 3 * g.MERCENARIES["arabian_swordsman"]
    barracks = _p2_barracks_recruit(pid)
    done("P2-RECRUIT", merc_ok and barracks["ok"], f"mercenary post {post}; P2 swordsmen {len(got)} owners "
         f"{sorted({u['owner'] for u in got})} gold paid {paid}; counterfactual untagged hire -> P2 swordsmen {cf} | "
         f"barracks {barracks}")


def _p2_barracks_recruit(pid):
    """P2's barracks path, every step a P2-tagged command: buy stone and spears at the market price (GCT 38; the game
    has no market check), place an armory and a barracks, recruit spearmen there (GCT 31 type 24, barracks id at player
    +0x15C). Counterfactual: the same recruit untagged with P2's barracks id gives P2 no spearman."""
    k2 = keep_of(pid, 2)
    for _ in range(4):
        q(g.BUY_OR_SELL, 0, STONE, pid=pid, player=2)  # a lot of 5
    adv(pid, 20)
    taken = []
    for name, near in (("armory", (k2["x"] - 6, k2["y"] + 8)), ("barracks", (k2["x"] + 6, k2["y"] + 10))):
        site = site_for(pid, name, 2, near, r=16, taken=taken)
        if not site:
            return {"ok": False, "why": f"no {name} site for P2"}
        taken += [(site[0] + dx, site[1] + dy) for dx in range(-6, 7) for dy in range(-6, 7)]
        kind, size = g.BUILDINGS[name]
        q(g.PLACE_BUILDING, site[0], site[1], kind, size, 15, 0, pid=pid, player=2)
        adv(pid, 20)
    bar = g.i32(pid, rec(2, PLAYER_BARRACKS))
    q(g.BUY_OR_SELL, 0, SPEARS, pid=pid, player=2)
    adv(pid, 20)
    spears = stock(pid, 2)[SPEARS]
    before = {u["uid"] for u in soldiers(pid, 2, "spearman")}
    q(g.RECRUIT, g.UNIT_TYPE["spearman"], bar, pid=pid, player=1)  # counterfactual: untagged
    adv(pid, 200)
    cf = len({u["uid"] for u in soldiers(pid, 2, "spearman")} - before)
    before = {u["uid"] for u in soldiers(pid, 2, "spearman")}
    for _ in range(3):
        q(g.RECRUIT, g.UNIT_TYPE["spearman"], bar, pid=pid, player=2)
    adv(pid, 300)
    new = [u for u in soldiers(pid, 2, "spearman") if u["uid"] not in before]
    spent = spears - stock(pid, 2)[SPEARS]
    return {"ok": bar > 0 and cf == 0 and len(new) == 3 and spent == 3, "barracks id": bar, "spears bought": spears,
            "new P2 spearmen": len(new), "owners": sorted({u["owner"] for u in new}), "spears used": spent,
            "counterfactual untagged recruit -> P2 spearmen": cf}


def p2_army(pid, n=3):
    post = p2_post(pid)
    hire(pid, 2, n, post=post)
    adv(pid, 400)
    return soldiers(pid, 2)


def select_for(pid, ids, p):
    return g.select(ids, pid=pid, player=p)


def cmd_p2_move(a):
    """Distance to the target, not "moved at all": new recruits still walk to their spots and lords wander home."""
    pid = p2_start()
    mine = p2_army(pid)
    adv(pid, 400)  # recruits settle
    p1u = next(u for u in g.units(pid) if u["owner"] == 1 and u["type"] == g.UNIT_TYPE["spearman"])
    ids = [u["id"] for u in mine]
    tx, ty = mine[0]["x"] + 15, mine[0]["y"]
    dist = lambda: sum(abs(u["x"] - tx) + abs(u["y"] - ty) for u in g.units(pid) if u["id"] in ids)  # noqa: E731
    where = lambda i: next((u["x"], u["y"]) for u in g.units(pid) if u["id"] == i)  # noqa: E731
    # counterfactual: the same select + move untagged (P1's tribe): the owner filter drops P2's units
    d0 = dist()
    tribe1 = select_for(pid, ids, 1)  # (the P1 spearman stays out: P1's own tribe would walk it)
    q(g.MOVE, tribe1, tx, ty, 0, 1, pid=pid, player=1)
    adv(pid, 300)
    d_cf, p1_cf = dist(), where(p1u["id"])
    tribe2 = select_for(pid, ids + [p1u["id"]], 2)
    p1_before = where(p1u["id"])
    q(g.MOVE, tribe2, tx, ty, 0, 1, pid=pid, player=2)
    adv(pid, 400)
    d1, p1_after = dist(), where(p1u["id"])
    ok = d1 <= d0 // 3 and d_cf >= d0 - 3 and p1_after == p1_before and tribe2 > 0
    done("P2-MOVE", ok, f"P2 tribe {tribe2} (untagged tribe {tribe1}); P2 units' distance to {(tx, ty)}: {d0}, after the "
         f"untagged order {d_cf}, after P2's tagged order {d1}; P1 spearman {p1u['id']} in the bitset {p1_before} -> "
         f"{p1_after} (untagged order left it at {p1_cf})")


def cmd_p2_attack(a):
    pid = p2_start()
    mine = p2_army(pid, 5)
    ids = [u["id"] for u in mine]
    lid, luid = g.i32(pid, g.LORD_ID), g.i32(pid, g.LORD_UID)
    hp = lambda: next((u["hp"] for u in g.units(pid) if u["id"] == lid), 0)  # noqa: E731
    h0 = hp()
    tribe1 = select_for(pid, ids, 1)  # counterfactual: untagged attack order on P1's own lord
    q(36, tribe1, 4, lid, luid, 0, pid=pid, player=1)
    adv(pid, 1200)
    h_cf = hp()
    tribe2 = select_for(pid, ids, 2)
    q(36, tribe2, 4, lid, luid, 0, pid=pid, player=2)
    g.advance(2400, pid=pid)  # the lord may die: the game ends the match
    h1 = hp()
    ok = h_cf == h0 and h1 < h0
    done("P2-ATTACK", ok, f"P1 lord {lid} hp {h0}; after untagged order (1200 ticks) {h_cf}; after P2's tagged attack "
         f"(2400 ticks) {h1}")


def cmd_p2_siege(a):
    pid = p2_start()
    for _ in range(2):
        q(g.RECRUIT, 30, 0, pid=pid, player=2)  # engineers (the game needs no guild; the bridge checks one later)
    adv(pid, 300)
    eng = [u["id"] for u in g.units(pid) if u["owner"] == 2 and u["type"] == 30]
    k2 = keep_of(pid, 2)
    g.BUILDINGS.setdefault("catapult_tent", (190, 3))
    site = site_for(pid, "catapult_tent", 2, (k2["x"] + 10, k2["y"] + 4), r=16)
    tribe = select_for(pid, eng, 2)
    g0 = stock(pid, 2)[GOLD]
    q(g.PLACE_BUILDING, site[0], site[1], 190, 3, 15, tribe, pid=pid, player=2)
    adv(pid, 5)  # the tent's 150 gold goes on the tick it is placed; tax income lands later
    paid = g0 - stock(pid, 2)[GOLD]
    adv(pid, 900)
    cats = [u for u in g.units(pid) if u["type"] == 39]
    ok = len(eng) == 2 and any(u["owner"] == 2 for u in cats) and not any(u["owner"] == 1 for u in cats) and paid == 150
    done("P2-SIEGE", ok, f"P2 engineers {eng} tribe {tribe} tent at {site}; catapults {[(u['id'], u['owner']) for u in cats]}; "
         f"P2 gold paid {paid}")


def _contest(first):
    """Both players place the same building on one tile that the game accepts for both, queued while paused (the same
    tick), `first` queued in the earlier frame. Returns (winner, spot, placed, same tick)."""
    pid = p2_start()
    k1, k2 = keep_of(pid, 1), keep_of(pid, 2)
    cx, cy = (k1["x"] + k2["x"]) // 2, (k1["y"] + k2["y"]) // 2
    both = None
    for r in range(0, 40):
        for x, y in ((x, y) for x in range(cx - r, cx + r + 1) for y in (cy - r, cy + r)):
            if g.game_refuses("hovel", x, y, pid, player=1) is None and g.game_refuses("hovel", x, y, pid, player=2) is None:
                both = (x, y)
                break
        if both:
            break
    if not both:
        done("BOTH-SAME-TICK", False, f"no spot near {(cx, cy)} the game accepts a hovel on for both players")
    kind, size = g.BUILDINGS["hovel"]
    ids0 = {b["id"] for b in g.buildings(pid, g.Terrain(pid))}
    t0 = g.i32(pid, g.TICK)
    for p in (first, 3 - first):
        q(g.PLACE_BUILDING, both[0], both[1], kind, size, 15, 0, pid=pid, player=p)
    same = g.i32(pid, g.TICK) == t0
    adv(pid, 5)
    new = [b for b in new_buildings(pid, ids0) if (b["x"], b["y"]) == both]
    rs.subprocess.run(["docker", "rm", "-f", rs.CONTAINER], capture_output=True)
    return (new[0]["owner"] if len(new) == 1 else None), both, new, same


def cmd_both_same_tick(a):
    """Recommendations 1.1 expected player 1 to win (processWaitingCommands sorts by player id). Run both queue orders."""
    w21, spot, new21, s21 = _contest(2)
    w12, _, new12, s12 = _contest(1)
    ok = s21 and s12 and w21 in (1, 2) and w12 in (1, 2)
    rule = ("queue-first" if (w21, w12) == (2, 1) else f"player-{w21}" if w21 == w12 else "mixed")
    print(f"BOTH-SAME-TICK {'PASS' if ok else 'FAIL'} winner={rule} hovel at {spot}: P2 queued first -> owner {w21}; "
          f"P1 queued first -> owner {w12} (both queued while paused, same tick {s21 and s12}); placed {new21} / {new12}")
    sys.exit(0 if ok else 1)


def _old_read_state(pid):
    """bridge/real_game.read_state before mvm-spike (commit f76e6ee), verbatim, for the byte-identical check."""
    with open(f"/proc/{pid}/mem", "rb") as mem:
        def rd(addr):
            mem.seek(addr)
            return int.from_bytes(mem.read(4), "little", signed=True)
        return {"tick": rd(g.TICK), "paused": bool(rd(g.PAUSED)), "month": rd(g.MONTH), "year": rd(g.YEAR),
                "tax": rd(g.TAXES), "rations": rd(g.RATIONS), "popularity": rd(g.POPULARITY_X100) / 100,
                "population": rd(g.POPULATION), "housing": rd(g.HOUSING),
                "stock": {k: rd(g.STOCK + 4 * i) for k, i in g.GOODS.items()}}


def cmd_p2_reads(a):
    pid = p2_start()
    p2_army(pid, 2)  # P2 hires 2 swordsmen so its army differs from its starting one
    rows, ok = [], True
    old, new1 = json.dumps(_old_read_state(pid)), json.dumps(g.read_state(pid))
    same1 = old == new1 == json.dumps(g.read_state(pid, player=1))
    rows.append(f"P1 read_state byte-identical to the old code {same1}")
    us = g.units(pid)
    for p in (1, 2):
        st = g.read_state(pid, player=p)
        raw_stock = stock(pid, p)
        lord_u = next(u for u in us if u["owner"] == p and u["type"] == LORD)
        lo = g.lord(pid, p)
        arm = sorted(u["id"] for u in g.army(pid, p))
        want_arm = sorted(u["id"] for u in us if u["owner"] == p and u["type"] in g.UNIT_NAMES and u["type"] != LORD)
        blds = g.own_buildings(pid, p)
        keep = keep_of(pid, p)
        checks = {"stock": [st["stock"][k] for k in g.GOODS] == [raw_stock[i] for i in g.GOODS.values()],
                  "gold": g.gold(pid, p) == raw_stock[GOLD] == st["stock"]["gold"],
                  "tax": st["tax"] == g.i32(pid, rec(p, g.TAXES)),
                  "popularity": st["popularity"] == g.i32(pid, rec(p, g.POPULARITY_X100)) / 100,
                  "lord": lo is not None and lo["id"] == lord_u["id"] and lo["uid"] == lord_u["uid"] and lo["alive"],
                  "army": arm == want_arm and len(arm) > 0,
                  "buildings": all(b["owner"] == p for b in blds) and any(b["id"] == keep["id"] for b in blds)}
        ok &= all(checks.values())
        rows.append(f"P{p} {checks} tax {st['tax']} pop {st['popularity']} gold {g.gold(pid, p)} lord {lo and lo['id']} "
                    f"army {len(arm)} buildings {len(blds)}")
    t1, t2 = g.read_state(pid, 1)["tax"], g.read_state(pid, 2)["tax"]
    q(g.CHANGE_TAXES, 0 if t2 else 1, pid=pid, player=2)
    adv(pid, 5)
    u1, u2 = g.read_state(pid, 1)["tax"], g.read_state(pid, 2)["tax"]
    moved = u2 != t2 and u1 == t1
    distinct = g.lord(pid, 1)["id"] != g.lord(pid, 2)["id"]
    ok = ok and same1 and moved and distinct
    rows.append(f"tagged P2 tax change: P1 {t1}->{u1}, P2 {t2}->{u2}; lords distinct {distinct}")
    done("P2-READS", ok, " | ".join(rows))


# ---- two-player rush bot (the ladder's mercenary Arabian-swordsman rush, tasks/skirmish-ai-real-v7/solution/solve.py, on
# raw per-player commands): a mercenary post 17 tiles from the keep on the side away from the enemy, hire from every idle
# peasant, send the whole army at the enemy lord every 200 ticks.

CAP = 18 * MONTH


class Rush:
    def __init__(self, pid, p):
        self.pid, self.p, self.e = pid, p, 3 - p
        self.post = False

    def step(self, think=None):
        pid, p = self.pid, self.p
        if not self.post:
            k, ke = keep_of(pid, p), keep_of(pid, self.e)
            away = 1 if k["x"] >= ke["x"] else -1
            site = site_for(pid, "mercenary_post", p, (k["x"] + 17 * away, k["y"]), r=8)
            if site:
                kind, size = g.BUILDINGS["mercenary_post"]
                think and think()
                q(g.PLACE_BUILDING, site[0], site[1], kind, size, 15, 0, pid=pid, player=p)
                self.post = True
        post = g.i32(pid, rec(p, g.MERC_POST_ID))
        idle, gold = g.idle_peasants(pid, p), stock(pid, p)[GOLD]
        if post > 0 and idle > 0 and gold >= 80:
            for _ in range(min(idle, gold // 80)):
                think and think()
                q(g.RECRUIT, g.UNIT_TYPE["arabian_swordsman"], post, pid=pid, player=p)
        lid, luid = g.i32(pid, rec(self.e, g.LORD_ID)), g.i32(pid, rec(self.e, g.LORD_UID))
        army = [u["id"] for u in g.units(pid) if u["owner"] == p and u["type"] not in (PEASANT, LORD)]
        if lid > 0 and g.lord_alive(pid, luid, player=self.e) and army:
            think and think()
            tribe = select_for(pid, army, p)
            q(36, tribe, 4, lid, luid, 0, pid=pid, player=p)


def fingerprint(pid):
    import hashlib
    us = sorted((u["id"], u["type"], u["owner"], u["uid"], u["x"], u["y"], u["hp"]) for u in g.units(pid))
    return hashlib.sha256(repr((g.i32(pid, g.TICK), us, stock(pid, 1), stock(pid, 2))).encode()).hexdigest()[:16]


def match(sides=(1, 2), seed=1, think=None):
    """One match on the skirmish save, both AIs off (P1 has none), the rush bot playing `sides`: per-slice hashes,
    the end tick (gameOver or the 18-month cap) and the dead lord's player."""
    pid = skirmish(seed)
    ai_off(pid)
    t0 = g.i32(pid, g.TICK)
    bots = [Rush(pid, p) for p in sides]
    hashes, rng = [], __import__("random").Random(seed)
    sleeper = (lambda: __import__("time").sleep(rng.choice((0, 0, 0.05, 0.3)))) if think else None
    t1 = __import__("time").time()
    while g.i32(pid, g.TICK) - t0 < CAP and not g.i32(pid, g.GAME_OVER):
        for b in bots:
            b.step(sleeper)
        g.advance(200, pid=pid)
        hashes.append(fingerprint(pid))
    wall = __import__("time").time() - t1
    end = g.i32(pid, g.TICK) - t0
    dead = [p for p in (1, 2) if not g.lord_alive(pid, g.i32(pid, rec(p, g.LORD_UID)), player=p)]
    rs.subprocess.run(["docker", "rm", "-f", rs.CONTAINER], capture_output=True)
    return {"hashes": hashes, "end": end, "dead": dead, "months_left": round((CAP - end) / MONTH, 3),
            "tps": round(end / wall, 1)}


def cmd_mvm_determinism(a):
    runs = [match() for _ in range(3)]
    think = match(think=True)
    same = all(r["hashes"] == runs[0]["hashes"] for r in runs[1:])
    same_think = think["hashes"] == runs[0]["hashes"]
    ok = same and same_think and len(runs[0]["hashes"]) > 0
    print(f"{'REPLAY-SAME' if same else 'REPLAY-DIFFERS'}; think run {'same' if same_think else 'DIFFERS'}")
    print(f"MVM-DETERMINISM {'PASS' if ok else 'FAIL'} {sum(r['hashes'] == runs[0]['hashes'] for r in runs)}/3 "
          f"slices {len(runs[0]['hashes'])} end tick {[r['end'] for r in runs]} dead lords {[r['dead'] for r in runs]} "
          f"last hash {[r['hashes'][-1] for r in runs + [think]]}")
    sys.exit(0 if ok else 1)


def tps_at_speed(speed=50, secs=20):
    """Real-time ticks/s at a game speed, as a human match runs: every frame drawn (BENCH_DRAW_EVERY=1 at load), the
    one-tick cap undone and the speed written (real_smoke.ui_clock)."""
    import os
    import time
    os.environ["BENCH_DRAW_EVERY"] = "1"
    try:
        rs.cold_container()
        game = g.Game(json.loads((ROOT / "bridge/scenarios/skirmish-ai-real.json").read_text()), seed=1)
    finally:
        del os.environ["BENCH_DRAW_EVERY"]
    t0, w0 = g.i32(game.pid, g.TICK), time.time()
    rs.ui_clock(game, True, speed=speed)
    time.sleep(secs)
    rs.ui_clock(game, False)
    rate = (g.i32(game.pid, g.TICK) - t0) / (time.time() - w0)
    rs.subprocess.run(["docker", "rm", "-f", rs.CONTAINER], capture_output=True)
    return round(rate, 1)


def cmd_mvm_symmetry(a):
    p1, p2 = match(sides=(1,)), match(sides=(2,))
    tps50 = tps_at_speed(50)
    ok = p1["dead"] == [2] and p2["dead"] == [1]
    print(f"MVM-SYMMETRY {'PASS' if ok else 'FAIL'} p1={p1['months_left']} p2={p2['months_left']} tps={p1['tps']} "
          f"tps_speed50={tps50} | P1 bot vs nop end {p1['end']} dead {p1['dead']}; P2 bot vs nop end {p2['end']} "
          f"dead {p2['dead']}; bench ticks/s {p1['tps']}/{p2['tps']}")
    sys.exit(0 if ok else 1)


TRANSLATE, GSS, DPLAYX, LOCAL, MODE = 0x0047EAF0, 0x0191D768, 0x0191DE0C, 0x01A275DC, 0x0191DD80


def cmd_mvm_hook(a):
    pid = skirmish()
    hooked = "player hook at 0x" in g._ucp_log(pid)
    mode, local, handle = g.i32(pid, MODE), g.i32(pid, LOCAL), g.i32(pid, DPLAYX)
    got = {hex(s & 0xFFFFFFFF): g.game_call(TRANSLATE, GSS, s, pid=pid)
           for s in (0xBE000002 - 2**32, 0xBE000001 - 2**32, 0xBE000008 - 2**32, handle, 0xBE000009 - 2**32, 0)}
    want = {hex(0xBE000002): 2, hex(0xBE000001): 1, hex(0xBE000008): 8, hex(handle & 0xFFFFFFFF): local,
            hex(0xBE000009): local, hex(0): local}
    ok = hooked and mode == 99 and local == 1 and got == want
    done("MVM-HOOK", ok, f"hook logged {hooked}; mode {mode} local player {local} DPLAYX handle {handle:#x}; "
         f"translate(sender) {got} want {want}")


MVM_CMDS = {"mvm-hook": cmd_mvm_hook, "p2-reads": cmd_p2_reads, "mvm-determinism": cmd_mvm_determinism, "mvm-symmetry": cmd_mvm_symmetry, "p2-aioff": cmd_p2_aioff, "p2-place": cmd_p2_place, "p2-tax": cmd_p2_tax, "p2-rations": cmd_p2_rations,
            "p2-recruit": cmd_p2_recruit, "p2-move": cmd_p2_move, "p2-attack": cmd_p2_attack, "p2-siege": cmd_p2_siege,
            "both-same-tick": cmd_both_same_tick}
