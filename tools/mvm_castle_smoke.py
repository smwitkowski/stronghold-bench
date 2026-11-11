"""mvm-castle-two-seat: live checks that castle commands work for both referee seats (docs/re-findings-mvm.md, F1 castle
audit). Each command runs in a real referee match on mvm-ltn-v2 (sdk_level 5), issued with player 2's token, and is
checked in the game's memory (host-side reads of that container's game), against the same command for player 1 (the
counterfactual) and a case the game or the referee refuses. Run through tools/real_smoke.py with isolated names:

  BENCH_SIDE=cas1r CRUSADER_CONTAINER=cas1 BENCH_IMAGE=crusader-base:castle python3 tools/real_smoke.py mvm-castle-slice

Each prints `<NAME> PASS|FAIL`.
"""
import collections
import json
import struct
import sys

import real_game as g
from mvm_more_smokes import _refused, _run, _turn

SCEN = "mvm-ltn-v2"


def _st(p):
    return p.state()


def cmd_mvm_castle_probe(a):
    """Diagnostic (prints only): does a dog cage of either seat fill with war dogs (type 67), and from where."""
    def check(players, test):
        settle(players, 2)
        keeps = [keep(p.state()) for p in players]
        for s, p in enumerate(players, 1):
            k = keeps[s - 1]
            p.build("dog_cage", *site(p, "dog_cage", (k["x"], k["y"] + 10)))
        print("cages", [r.get("results") for r in _turn(players, 200)])
        pid = g.game_pid()
        cages = {s: next(b for b in p.state()["buildings"] if b["type"] == "dog_cage") for s, p in enumerate(players, 1)}
        for k in range(20):
            _turn(players, 200)
            dogs = [(u["id"], u["owner"], u["x"], u["y"]) for u in g.units(pid) if u["type"] == DOG]
            types = collections.Counter((u["owner"], u["type"]) for u in g.units(pid))
            print(f"t{k} held {[cage_dogs(c['id']) for c in cages.values()]} dogs {dogs} units {sorted(types.items())}")
        test("probe", True)
    _run("MVM-CASTLE-PROBE", check, "mvm-rush-v3")


# ---- helpers (host-side reads of the referee container's game; BENCH_CONTAINER_ID is set by _run)

def keep(st):
    return next(b for b in st["buildings"] if b["type"] == "keep")


def free_line(near, n=5, avoid=(), step=1, extra=()):
    """A horizontal run of n free tiles (free neighbours too, and the `extra` offsets from its start) near `near`,
    scanning away from the map middle first."""
    t = g.Terrain(g.game_pid())
    ok = lambda x, y: t.tile(x, y) is not None and t.free(t.tile(x, y)) and (x, y) not in avoid
    for dy in range(0, 40):
        for dx in sorted(range(-20, 21), key=abs):
            x, y = near[0] + step * dx, near[1] + dy
            if all(ok(x + k, y + e) for k in range(-1, n + 1) for e in (-1, 0, 1)) and all(ok(x + a, y + b) for a, b in extra):
                return (x, y), (x + n - 1, y)
    raise RuntimeError(f"no free line near {near}")


def tiles(a, b):
    return [(x, a[1]) for x in range(a[0], b[0] + 1)] if a[1] == b[1] else [(a[0], y) for y in range(a[1], b[1] + 1)]


def wall_at(xy):
    """(wall bit, stairs bit, owner) of tile xy, read from the game's tile layers."""
    pid = g.game_pid()
    t = g.Terrain(pid)
    i = t.tile(*xy)
    owner = (g.read_bytes(pid, g.TMS + g.WALL_OWNER + i, 1)[0] & 7) + 1
    return bool(t.logic[i] & g.L_WALL), bool(t.logic[i] & g.L_STAIRS), owner


def walls(line):
    return [wall_at(xy) for xy in tiles(*line)]


def refused(entry, why=""):
    """Refused for its own reason, never the order cap."""
    e = str(entry.get("error", ""))
    return entry.get("ok") is False and "cap" not in e and why in e


def res(result, i=0):
    rs = result.get("results", [])
    return rs[i] if i < len(rs) else {}


def stone(p):
    return p.state()["stock"]["stone"]


def site(p, name, near):
    s = p.find_sites(name, limit=1, near=[near[0], near[1]])
    return (s[0]["x"], s[0]["y"]) if s else None


def new_of(p, before, kind):
    return [b for b in p.state()["buildings"] if b["id"] not in before and b["type"] == kind]


def settle(players, turns=4):
    """The starting goods are still being carried to the stockpiles for a few hundred ticks (stone moves by one or two);
    let that finish before measuring costs."""
    for _ in range(turns):
        _turn(players, 200)


def run_both(label, check, scen=SCEN):
    """Both seats in turn: seat n does the thing, the other seat's state is checked unchanged (the counterfactual is the
    same command from the other token)."""
    _run(label, check, scen)


def cmd_mvm_castle_slice(a):
    """Early slice: build_wall and a lookout tower for seat 2, then the same for seat 1 (counterfactual), in one referee
    match. Checks the game's wall layer and owner byte, each seat's stone, and refused cases (enemy half, a tile not free)."""
    def check(players, test):
        settle(players)
        sts = [p.state() for p in players]
        keeps = [keep(s) for s in sts]
        drops = {}
        for n in (2, 1):
            me, other = players[n - 1], players[2 - n]
            k, ok_ = keeps[n - 1], keeps[2 - n]
            line = free_line((k["x"] - 10, k["y"] + 8), n=20)
            s0, so0 = stone(me), stone(other)
            me.build_wall(*line[0], *line[1], kind="wall")
            enemy_line = free_line((ok_["x"] - 6, ok_["y"] + 6))
            me.build_wall(*enemy_line[0], *enemy_line[1], kind="wall")
            me.build_wall(k["x"], k["y"], k["x"] + 2, k["y"], kind="wall")  # over its own keep: not free
            out = _turn(players, 50)[n - 1]
            test(f"p{n}-wall-ok", res(out, 0).get("ok") is True, str(res(out, 0)))
            r = res(out, 0).get("result", {})
            test(f"p{n}-enemy-half-refused", res(out, 1).get("ok") is False and "own half" in str(res(out, 1)), str(res(out, 1)))
            test(f"p{n}-not-free-refused", res(out, 2).get("ok") is False, str(res(out, 2)))
            w = walls(line)
            test(f"p{n}-wall-owner", all(x[0] and x[2] == n for x in w), f"{line}: {w}")
            ew = walls(enemy_line)
            test(f"p{n}-enemy-line-empty", not any(x[0] for x in ew), f"{enemy_line}: {ew}")
            s1, so1 = stone(me), stone(other)
            # the game takes the stone when the line is laid; the record's count then comes back up by a stone or so a few
            # ticks later (both seats alike, see re-findings-mvm.md), so compare the seats, not the reply
            drops[n] = s0 - s1
            test(f"p{n}-stone-own", s0 - s1 >= -r.get("stone", 0) - 2 > 0, f"stone {s0} -> {s1}, reply {r.get('stone')}")
            test(f"p{n}-stone-other-same", so0 == so1, f"other seat stone {so0} -> {so1}")
            # lookout tower on its own half
            spot = site(me, "lookout_tower", (k["x"] + 8, k["y"] - 8))
            test(f"p{n}-tower-site", spot is not None, str(spot))
            before = {b["id"] for b in me.state()["buildings"]}
            obefore = {b["id"] for b in other.state()["buildings"]}
            s0, so0 = stone(me), stone(other)
            me.build("lookout_tower", *spot)
            out = _turn(players, 50)[n - 1]
            test(f"p{n}-tower-ok", res(out).get("ok") is True, str(res(out)))
            tw = new_of(me, before, "lookout_tower")
            pid = g.game_pid()
            owners = [b["owner"] for b in g.buildings(pid, g.Terrain(pid), BT5) if b["type"] == "lookout_tower"
                      and (b["x"], b["y"]) == spot]
            test(f"p{n}-tower-owner", len(tw) == 1 and owners == [n], f"new {tw} game owners {owners}")
            s1, so1 = stone(me), stone(other)
            test(f"p{n}-tower-stone", s1 < s0 and so1 == so0, f"own stone {s0} -> {s1}, other {so0} -> {so1}")
            test(f"p{n}-other-no-tower", not new_of(other, obefore, "lookout_tower"), "")
        test("same-wall-charge", drops[1] == drops[2], f"20-tile line: seat 2 paid {drops[2]}, seat 1 {drops[1]}")
    run_both("MVM-CASTLE-SLICE", check)


def lines_for(players, keeps, n=10, dy=8):
    """A free horizontal line per seat in its own half (west of its keep, south a little)."""
    return {s: free_line((keeps[s - 1]["x"] - 10, keeps[s - 1]["y"] + dy), n=n) for s in (1, 2)}


def cmd_mvm_castle_walls(a):
    """Walls for both seats in the same turns (seat 1 is seat 2's counterfactual): a stone wall, stairs off it, a
    crenellated line beside it, a low wall, delete_wall on an own tile; refused: stairs next to no own wall, delete_wall
    on the other seat's wall, a line in the other half."""
    def check(players, test):
        settle(players)
        keeps = [keep(p.state()) for p in players]
        base = lines_for(players, keeps)
        low = {s: free_line((keeps[s - 1]["x"] + 4, keeps[s - 1]["y"] + 14), n=6, avoid=set(tiles(*base[s]))) for s in (1, 2)}
        for s, p in enumerate(players, 1):
            p.build_wall(*base[s][0], *base[s][1], kind="wall")
        _turn(players, 20)
        for s, p in enumerate(players, 1):
            (x0, y), (x1, _) = base[s]
            o = base[3 - s]
            p.build_wall(x0 + 2, y + 1, x0 + 2, y + 3, kind="stairs")            # 0 stairs off its own wall
            p.build_wall(x0, y - 1, x1, y - 1, kind="crenel")                   # 1 crenels beside it
            p.build_wall(*low[s][0], *low[s][1], kind="low_wall")               # 2 low wall
            p.delete_wall(x1, y)                                                # 3 delete its own wall end
            p.delete_wall(o[0][0] + 1, o[0][1])                                 # 4 the other seat's wall: refused
            p.build_wall(low[s][0][0], low[s][0][1] + 3, low[s][0][0], low[s][0][1] + 5, kind="stairs")  # 5 no wall
            p.build_wall(o[0][0], o[0][1] + 6, o[0][0] + 3, o[0][1] + 6, kind="wall")  # 6 other half
        outs = _turn(players, 200)  # the order cap scales with the turn: 12 orders for 200 ticks
        for s in (1, 2):
            out = outs[s - 1]
            (x0, y), (x1, _) = base[s]
            o = base[3 - s]
            names = ["stairs", "crenel", "low", "delete-own"]
            for i, nm in enumerate(names):
                test(f"p{s}-{nm}-ok", res(out, i).get("ok") is True, str(res(out, i)))
            test(f"p{s}-delete-enemy-refused", refused(res(out, 4)), str(res(out, 4)))
            test(f"p{s}-stairs-no-wall-refused", refused(res(out, 5), "stairs"), str(res(out, 5)))
            test(f"p{s}-other-half-refused", refused(res(out, 6), "own half"), str(res(out, 6)))
            st = [wall_at((x0 + 2, y + k)) for k in (1, 2, 3)]
            test(f"p{s}-stairs-owner", all(w[1] and w[2] == s for w in st), str(st))
            cr = walls(((x0, y - 1), (x1, y - 1)))
            test(f"p{s}-crenel-owner", all(w[0] and w[2] == s for w in cr), str(cr))
            lw = walls(low[s])
            test(f"p{s}-low-owner", all(w[0] and w[2] == s for w in lw), str(lw))
            test(f"p{s}-deleted", not wall_at((x1, y))[0] and wall_at((x1 - 1, y))[0], f"{wall_at((x1, y))} {wall_at((x1 - 1, y))}")
            ow = wall_at((o[0][0] + 1, o[0][1]))
            test(f"p{s}-enemy-wall-kept", ow[0] and ow[2] == 3 - s, str(ow))
        # stone and quarter-stone carry, one seat at a time (seat 2 first; the other seat's stock and carry are the
        # counterfactual): a 3-tile low wall (3 quarters, so the carry moves) then a 5-tile stone wall (10 quarters).
        # The carry is exact; the stock record comes back up by a stone or two after a lay, so the drop has slack 2.
        pid = g.game_pid()
        carry = lambda s: g.i32(pid, g.HALF_STONE + g.STRIDE * (s - 1))
        for s in (2, 1):
            me, o = players[s - 1], 3 - s
            k = keeps[s - 1]
            for j, (kind, n, q) in enumerate((("low_wall", 3, 1), ("wall", 5, 2))):
                line = free_line((k["x"] - 12, k["y"] + 22 + 4 * j), n=n)
                s0, c0, so0, co0 = stone(me), carry(s), stone(players[o - 1]), carry(o)
                me.build_wall(*line[0], *line[1], kind=kind)
                out = _turn(players, 50)[s - 1]
                s1, c1, so1, co1 = stone(me), carry(s), stone(players[o - 1]), carry(o)
                want = c0 + q * n
                test(f"p{s}-{kind}-charge", res(out).get("ok") is True and c1 == want & 3 and want >> 2 >= s0 - s1 >= (want >> 2) - 2
                     and res(out).get("result", {}).get("stone") == -(want >> 2),
                     f"{n} tiles: stone {s0} -> {s1}, carry {c0} -> {c1}, {want} quarters; reply {res(out)}")
                test(f"p{s}-{kind}-other-seat-same", (so1, co1) == (so0, co0), f"seat {o} stone {so0} -> {so1}, carry {co0} -> {co1}")
                test(f"p{s}-{kind}-charge-owner", all(w[0] and w[2] == s for w in walls(line)), str(walls(line)))
    run_both("MVM-CASTLE-WALLS", check)


GOODS4 = ("wood", "stone", "iron", "pitch")
BT5 = {**g.BT_NAMES, **g.G2_BT, **g.G4_BT, **g.G5_BT}  # what a level-5 Game reads (drawbridge, pits, cages...)
TOWERS = ("perimeter_tower", "defense_turret", "square_tower", "round_tower")
GATES = ("gatehouse", "gatehouse_turned", "large_gatehouse", "large_gatehouse_turned")
TRAPS = ("killing_pit", "dog_cage", "pitch_ditch", "oil_smelter")


def cost(name):
    wood, stone_, iron, pitch, gold = (g.i32(g.game_pid(), g.COSTS + g.BT_OF[name] * 20 + 4 * k) for k in range(5))
    return {"wood": wood, "stone": stone_, "iron": iron, "pitch": pitch, "gold": gold}


def game_owner(kind, xy):
    """Owners of the game's buildings at xy (any type: a turned gatehouse reads back under its own building type)."""
    pid = g.game_pid()
    return [b["owner"] for b in g.buildings(pid, g.Terrain(pid), BT5) if (b["x"], b["y"]) == tuple(xy)]


def db_spot(gate):
    """A drawbridge spot in front of the gatehouse at `gate`, by the game's own side check (what build() runs)."""
    pid = g.game_pid()
    for r in range(1, 8):
        for dx in range(-r, r + 1):
            for dy in range(-r, r + 1):
                if max(abs(dx), abs(dy)) != r:
                    continue
                x, y = gate[0] + dx, gate[1] + dy
                g.game_call(g.DRAWBRIDGE_SIDE, g.TMS, x, y, pid=pid)
                if g.i32(pid, g.DB_REFUSED) == 0:
                    return x, y
    return None


def goods(p):
    st = p.state()["stock"]
    return {k: st[k] for k in GOODS4}


def supply(players, names, test):
    """Each seat builds a market and buys what `names` need beyond its stock (lots of 5), the same for both seats."""
    keeps = [keep(p.state()) for p in players]
    for s, p in enumerate(players, 1):
        k = keeps[s - 1]
        p.build("market", *site(p, "market", (k["x"], k["y"] + 10)))
    _turn(players, 200)
    # bought goods need free stockpile room (the starting piles are full): three more stockpiles next to one
    for _ in range(3):
        for p in players:
            sp = [b for b in p.state()["buildings"] if b["type"] == "stockpile"][-1]
            p.build("stockpile", *site(p, "stockpile", (sp["x"], sp["y"])))
        _turn(players, 50)
    need = {k: sum(cost(n)[k] for n in names) for k in GOODS4}
    have = goods(players[0])
    buys = {k: -(-(need[k] - have[k] + 10) // 5) * 5 for k in GOODS4 if need[k] and need[k] + 10 > have[k]}
    for p in players:
        for k, q in buys.items():
            p.trade(k, q)
    outs = _turn(players, 200)
    for s in (1, 2):
        test(f"p{s}-bought", all(e.get("ok") for e in outs[s - 1].get("results", [])), f"{buys}: {outs[s - 1].get('results')}")
    _turn(players, 200)
    return keeps


def place_each(players, names, keeps, test, spot_of=None):
    """One building per turn for both seats (seat 1 is seat 2's counterfactual): accepted, placed with the game's owner
    byte = the seat, the other seat's buildings and goods unchanged by it, and both seats charged the same."""
    placed = {1: {}, 2: {}}
    for i, name in enumerate(names):
        g0 = [goods(p) for p in players]
        spots = {}
        for s, p in enumerate(players, 1):
            k = keeps[s - 1]
            away = 1 if k["x"] > 200 else -1  # away from the map's middle: seat 1's keep is east, seat 2's west
            spots[s] = spot_of(s, name) if spot_of else site(p, name, (k["x"] + away * (6 + 3 * (i % 4)), k["y"] - 14 + 9 * (i // 4)))
            p.build(name, *spots[s])
        outs = _turn(players, 200)
        g1 = [goods(p) for p in players]
        for s in (1, 2):
            ok = res(outs[s - 1]).get("ok") is True
            test(f"p{s}-{name}-ok", ok, f"at {spots[s]}: {res(outs[s - 1])}")
            test(f"p{s}-{name}-owner", game_owner(name, spots[s]) == [s], f"game owners at {spots[s]}: {game_owner(name, spots[s])}")
            placed[s][name] = spots[s]
        paid = [{k: g0[s][k] - g1[s][k] for k in GOODS4} for s in (0, 1)]
        test(f"{name}-same-cost", paid[0] == paid[1] and any(paid[0].values()) == any(cost(name)[k] for k in GOODS4),
             f"seat 1 paid {paid[0]}, seat 2 {paid[1]}, table {cost(name)}")
    return placed


def cmd_mvm_castle_buildings(a):
    """Towers, gatehouses (both orientations, both sizes), a drawbridge in front of a gatehouse, braziers on an own wall
    top, for both seats; refused: a tower in the other half, a drawbridge in front of the other seat's
    gatehouse, a brazier on the other seat's wall, a mounted engine (not in referee matches yet, either seat)."""
    def check(players, test):
        settle(players, 2)
        keeps = supply(players, TOWERS + GATES, test)
        placed = place_each(players, ["gatehouse"], keeps, test)  # first, so nothing else stands in front of its gate
        # drawbridge in front of each seat's small gatehouse: (gx, gy+5) south of it (re-findings-defences.md), or the
        # other fronts; the bridge's build() runs the game's side check (0x4FA2D0) and refuses the rest
        cands = lambda gx, gy: [(gx + d, gy + 5) for d in range(3)] + [(gx + d, gy - 1) for d in range(3)] + \
            [(gx + 5, gy + d) for d in range(3)] + [(gx - 1, gy + d) for d in range(3)]
        db = {}
        g0 = [goods(p) for p in players]
        for s, p in enumerate(players, 1):
            for xy in cands(*placed[s]["gatehouse"]):
                p.build("drawbridge", *xy)
        outs = _turn(players, 200)
        g1 = [goods(p) for p in players]
        for s in (1, 2):
            ok = [xy for i, xy in enumerate(cands(*placed[s]["gatehouse"])) if res(outs[s - 1], i).get("ok")]
            db[s] = ok[0] if ok else None
            test(f"p{s}-drawbridge-ok", len(ok) == 1, f"gatehouse {placed[s]['gatehouse']}, accepted {ok}; "
                 f"{sorted(set(str(e.get('error')) for e in outs[s - 1].get('results', [])))}")
            pid = g.game_pid()
            near = [(b["x"], b["y"], b["owner"]) for b in g.buildings(pid, g.Terrain(pid), BT5) if b["type"] == "drawbridge"
                    and db[s] and abs(b["x"] - db[s][0]) <= 4 and abs(b["y"] - db[s][1]) <= 4]
            every = [(b["type"], b["x"], b["y"], b["owner"]) for b in g.buildings(pid, g.Terrain(pid), BT5)
                     if db[s] and abs(b["x"] - db[s][0]) <= 6 and abs(b["y"] - db[s][1]) <= 6]
            test(f"p{s}-drawbridge-owner", [o for *_, o in near] == [s], f"game drawbridges near {db[s]}: {near}; all {every}")
        test("drawbridge-same-cost", g0[0]["wood"] - g1[0]["wood"] == g0[1]["wood"] - g1[1]["wood"] == cost("drawbridge")["wood"],
             f"wood {g0[0]['wood']}->{g1[0]['wood']} / {g0[1]['wood']}->{g1[1]['wood']}")
        place_each(players, TOWERS + GATES[1:], keeps, test)
        # wall tops: brazier and flag, then refusals
        base = lines_for(players, keeps, n=6, dy=16)
        for s, p in enumerate(players, 1):
            p.build_wall(*base[s][0], *base[s][1], kind="wall")
        _turn(players, 200)  # the line's stone settles before the brazier's (nil) charge is read
        b0 = [p.state()["stock"] for p in players]
        for s, p in enumerate(players, 1):
            (x0, y), o = base[s][0], base[3 - s][0]
            ok_ = keeps[2 - s]
            p.build("brazier", x0 + 1, y)                                        # 0
            p.build("brazier", x0 + 4, y)                                        # 1 a second one on the wall
            p.build("brazier", o[0] + 1, o[1])                                   # 2 other seat's wall
            p.build("perimeter_tower", *site(players[2 - s], "perimeter_tower", (ok_["x"], ok_["y"] + 12)))  # 3 other half
            p.build("drawbridge", *(db[3 - s] or (0, 0)))                       # 4 other seat's gate
            p.build("mangonel", x0 + 2, y)                                       # 5 mounted engine
        outs = _turn(players, 200)
        for s in (1, 2):
            out = outs[s - 1]
            test(f"p{s}-brazier-ok", res(out, 0).get("ok") is True, str(res(out, 0)))
            test(f"p{s}-brazier2-ok", res(out, 1).get("ok") is True, str(res(out, 1)))
            test(f"p{s}-enemy-brazier-refused", refused(res(out, 2)), str(res(out, 2)))
            test(f"p{s}-enemy-half-tower-refused", refused(res(out, 3), "own half"), str(res(out, 3)))
            test(f"p{s}-enemy-drawbridge-refused", refused(res(out, 4)), str(res(out, 4)))
            test(f"p{s}-mangonel-refused", refused(res(out, 5), "both seats"), str(res(out, 5)))
            # a brazier is a fire effect (kind 14), not a building: no owner field of its own; it is the seat's by
            # standing on the seat's wall (owner byte), and it costs nothing (re-findings-defences: brazier 0)
            (x0, y) = base[s][0]
            fx = [(x0 + d, y) for d in (1, 4) if fire_near((x0 + d, y))]
            test(f"p{s}-braziers-on-own-wall", len(fx) == 2 and all(wall_at(xy)[2] == s for xy in fx),
                 f"kind-14 entities at {fx} on walls {[wall_at(xy) for xy in fx]}; {kind14()}")
            b1 = players[s - 1].state()["stock"]
            test(f"p{s}-brazier-free", all(b1[k] == b0[s - 1][k] for k in ("wood", "iron", "pitch", "gold")),
                 f"{ {k: (b0[s - 1][k], b1[k]) for k in ('wood', 'stone', 'iron', 'pitch', 'gold')} }")
        # the brazier now holds the spot: a second one there is refused for its seat
        for s, p in enumerate(players, 1):
            p.build("brazier", base[s][0][0] + 1, base[s][0][1])
        outs = _turn(players, 50)
        for s in (1, 2):
            test(f"p{s}-brazier-spot-taken", refused(res(outs[s - 1])), str(res(outs[s - 1])))
    # the skirmish save: on the Love Thy Neighbour save the market's buy does nothing for either seat (re-findings-mvm.md)
    run_both("MVM-CASTLE-BUILDINGS", check, "mvm-rush-v3")


STANCE_STORE, TRIBE_STRIDE, TRIBES = 0x01667F78 + 0x2E0, 0x334, 1250  # TribesState: stance short per tribe


def stances():
    blob = g.read_bytes(g.game_pid(), STANCE_STORE, TRIBES * TRIBE_STRIDE)
    return [int.from_bytes(blob[t * TRIBE_STRIDE:t * TRIBE_STRIDE + 2], "little", signed=True) for t in range(TRIBES)]


def tribe_field(ids, tribe):
    """Offsets in the unit record where every unit of `ids` holds `tribe` as a short (the unit's tribe link)."""
    pid = g.game_pid()
    hits = None
    for i in ids:
        rec = g.read_bytes(pid, g.UNITS + i * g.UNIT_SIZE, g.UNIT_SIZE)
        offs = {o for o in range(0, g.UNIT_SIZE - 1, 2) if int.from_bytes(rec[o:o + 2], "little") == tribe}
        hits = offs if hits is None else hits & offs
    return sorted(hits or ())


def live(ids):
    by = {u["id"]: u for u in g.units(g.game_pid())}
    return [by.get(i) for i in ids]


def cmd_mvm_castle_units(a):
    """set_stance, stop, patrol, disband for both seats: seat 2 acts first with seat 1 idle, then seat 1 (the
    counterfactual), each read in the game (stance store, positions, unit types); refused: the other seat's units, the lord."""
    def check(players, test):
        settle(players, 2)
        pid = g.game_pid()
        army = {s: sorted(u["id"] for u in g.units(pid) if u["owner"] == s and u["type"] == 24) for s in (1, 2)}  # spearmen
        lords = {s: next(u["id"] for u in g.units(pid) if u["owner"] == s and u["type"] == 55) for s in (1, 2)}
        test("armies", all(len(army[s]) >= 7 for s in (1, 2)), str(army))
        stance_of = {2: "aggressive", 1: "defensive"}  # a new tribe's store reads 0 (stand ground)
        for s in (2, 1):
            me, o = players[s - 1], 3 - s
            A, B, C, D = army[s][0:2], army[s][2:4], army[s][4:6], army[s][6:7]
            k = keep(me.state())
            away = 1 if k["x"] > 200 else -1
            # stance (seat s only this turn): exactly one tribe's stance changes, to this seat's value, linked to A
            before = stances()
            me.set_stance(A, stance_of[s])
            me.set_stance(army[o][:1], "aggressive")                    # 1 the other seat's soldier: refused
            me.disband([lords[s]])                                      # 2 its lord: refused
            me.move(B, k["x"] + away * 6, k["y"] + 6)                   # 3 B walks off
            me.patrol(C, [[k["x"] + away * 4, k["y"] + 10], [k["x"] + away * 14, k["y"] + 10]])  # 4
            others0 = live(army[o])
            out = _turn(players, 200)[s - 1]
            for i, nm in ((0, "stance"), (3, "move"), (4, "patrol")):
                test(f"p{s}-{nm}-ok", res(out, i).get("ok") is True, str(res(out, i)))
            test(f"p{s}-foreign-refused", refused(res(out, 1), "not one of your"), str(res(out, 1)))
            test(f"p{s}-lord-disband-refused", refused(res(out, 2), "lord"), str(res(out, 2)))
            after = stances()
            changed = [(t, before[t], after[t]) for t in range(TRIBES) if before[t] != after[t]]
            want = {"aggressive": 2, "defensive": 1}[stance_of[s]]
            link = tribe_field(A, changed[0][0]) if len(changed) == 1 else []
            test(f"p{s}-stance-store", len(changed) == 1 and changed[0][2] == want and link,
                 f"changed tribes {changed}; unit-record offsets holding that tribe for {A}: {link}")
            # stop B mid-walk (sent about 30 tiles off, stopped 50 ticks later): they hold their tiles while C keeps patrolling
            # a buildable tile, so walkable: a fixed spot 30 tiles south never got seat 2's pair moving on this map
            far = site(me, "woodcutter", (k["x"] + away * 6, k["y"] + 30))
            b_start = live(B)
            me.move(B, *far)
            _turn(players, 50)
            b_moving = live(B)
            me.stop(B)
            out = _turn(players, 20)[s - 1]
            test(f"p{s}-stop-ok", res(out).get("ok") is True, str(res(out)))
            b0 = live(B)
            c_seen = set()
            for _ in range(6):
                _turn(players, 100)
                c_seen |= {(u["x"], u["y"]) for u in live(C) if u}
            b1 = live(B)
            test(f"p{s}-stopped", [(u["x"], u["y"]) for u in b0] == [(u["x"], u["y"]) for u in b1]
                 and all(abs(u["y"] - far[1]) > 10 for u in b1) and b1 != b_start,
                 f"to {far}: from {[(u['x'], u['y']) for u in b_start]} walking {[(u['x'], u['y']) for u in b_moving]} stop {[(u['x'], u['y']) for u in b0]} later {[(u['x'], u['y']) for u in b1]}")
            xs = sorted(x for x, _ in c_seen)
            span = (xs[0], xs[-1]) if xs else None
            test(f"p{s}-patrol-walks", span and span[1] - span[0] >= 7, f"patrol x span {span} (markers 10 tiles apart)")
            # disband D: the same unit id becomes a peasant (type 1) of this seat
            me.disband(D)
            out = _turn(players, 50)[s - 1]
            d = live(D)[0]
            test(f"p{s}-disband", res(out).get("ok") is True and d and d["type"] == 1 and d["owner"] == s, f"{res(out)} unit {d}")
            others1 = live(army[o])
            test(f"p{s}-other-seat-untouched", [(u["type"], u["owner"]) for u in others1 if u] == [(u["type"], u["owner"]) for u in others0 if u],
                 f"other seat's soldiers before {[(u['type'], u['owner']) for u in others0 if u]} after {[(u['type'], u['owner']) for u in others1 if u]}")
    run_both("MVM-CASTLE-UNITS", check, "mvm-rush-v3")


def gate_phase(bid):
    return g.read_bytes(g.game_pid(), g.BUILDINGS_BASE + bid * g.BUILDING_SIZE + g.GATE_PHASE, 1)[0]


def moat_entries(xys):
    """{(x, y): (owner, kind)} from the game's moat list (kind 1 plan, 2 dug) for these tiles."""
    pid = g.game_pid()
    t = g.Terrain(pid)
    want = {t.tile(*xy): xy for xy in xys}
    n = min(g.i32(pid, g.MOAT_COUNT), 16000)
    blob = g.read_bytes(pid, g.MOAT_LIST, g.MOAT_REC * n)
    out = {}
    for k in range(n):
        tile = int.from_bytes(blob[k * g.MOAT_REC:k * g.MOAT_REC + 4], "little", signed=True)
        if tile in want and blob[k * g.MOAT_REC + 0xC]:
            out[want[tile]] = (blob[k * g.MOAT_REC + 0xC], blob[k * g.MOAT_REC + 0xE])
    return out


def logic(xy):
    t = g.Terrain(g.game_pid())
    return t.logic[t.tile(*xy)]


def cmd_mvm_castle_gates_moats(a):
    """set_gate on each seat's own gatehouse (seat 2 first, seat 1 still open: the counterfactual), the other seat's gate
    refused; plan_moat and dig_moat by each seat in its own half (moat list owner = the seat, plan then dug), the other
    half refused; then each seat's spearmen fill the OTHER seat's dug moat (the game's rule: only an enemy's), while
    fill_moat on its own moat is refused."""
    def check(players, test):
        settle(players, 2)
        pid = g.game_pid()
        keeps = [keep(p.state()) for p in players]
        away = {s: 1 if keeps[s - 1]["x"] > 200 else -1 for s in (1, 2)}
        for s, p in enumerate(players, 1):
            k = keeps[s - 1]
            p.build("gatehouse", *site(p, "gatehouse", (k["x"] + away[s] * 8, k["y"] - 12)))
        _turn(players, 50)
        gates = {s: next(b["id"] for b in g.buildings(pid, g.Terrain(pid), BT5) if b["owner"] == s and b["type"] == "gatehouse")
                 for s in (1, 2)}
        test("gates", all(gate_phase(gates[s]) == 0 for s in (1, 2)), f"ids {gates}, phases {[gate_phase(gates[s]) for s in (1, 2)]}")
        last = lambda s: g.i32(pid, g.LAST_GATE + g.STRIDE * (s - 1))
        for s in (2, 1):
            p, o = players[s - 1], 3 - s
            l0 = last(o)
            p.set_gate(gates[s], False)
            p.set_gate(gates[o], False)                                  # the other seat's gate: refused
            out = _turn(players, 100)[s - 1]
            test(f"p{s}-close-ok", res(out, 0).get("ok") is True, str(res(out, 0)))
            test(f"p{s}-foreign-gate-refused", refused(res(out, 1), "of yours"), str(res(out, 1)))
            test(f"p{s}-closed", gate_phase(gates[s]) in (1, 2), f"phase {gate_phase(gates[s])} (1 closing, 2 closed)")
            test(f"p{s}-other-gate-open", gate_phase(gates[o]) == (2 if s == 1 else 0), f"other seat's gate phase {gate_phase(gates[o])}")
            test(f"p{s}-last-gate-own", last(s) == g.GATE_CLOSED and last(o) == l0, f"last gate notes: seat {s} {last(s)}, seat {o} {last(o)} (was {l0})")
        players[1].set_gate(gates[2], True)
        out = _turn(players, 200)[1]
        test("p2-open-again", res(out).get("ok") is True and gate_phase(gates[2]) in (3, 0) and gate_phase(gates[1]) == 2,
             f"seat 2 phase {gate_phase(gates[2])}, seat 1 phase {gate_phase(gates[1])}")
        # moats: a 3-tile plan per seat, dug by 4 spearmen
        army = {s: sorted(u["id"] for u in g.units(pid) if u["owner"] == s and u["type"] == 24) for s in (1, 2)}
        moat = {s: free_line((keeps[s - 1]["x"] + away[s] * 12, keeps[s - 1]["y"] + 18), n=3) for s in (1, 2)}
        tl = {s: tiles(*moat[s]) for s in (1, 2)}
        for s, p in enumerate(players, 1):
            o = 3 - s
            p.plan_moat(*moat[s][0], *moat[s][1])
            p.plan_moat(*moat[o][0], moat[o][1][0], moat[o][1][1] + 4)   # other half: refused
        outs = _turn(players, 50)
        for s in (1, 2):
            test(f"p{s}-plan-ok", res(outs[s - 1], 0).get("ok") is True, str(res(outs[s - 1], 0)))
            test(f"p{s}-plan-other-half-refused", refused(res(outs[s - 1], 1), "own half"), str(res(outs[s - 1], 1)))
            e = moat_entries(tl[s])
            test(f"p{s}-plan-entries", len(e) == 3 and all(v == (s, 1) for v in e.values())
                 and all(logic(xy) & g.L_MOAT_PLAN for xy in tl[s]), f"(owner, kind) {e}")
        for s, p in enumerate(players, 1):
            p.dig_moat(army[s][:4], *tl[s][1])
            p.dig_moat(army[s][4:5], *tl[3 - s][1])                       # the other seat's plan: refused
        outs = _turn(players, 200)
        for s in (1, 2):
            test(f"p{s}-dig-ok", res(outs[s - 1], 0).get("ok") is True, str(res(outs[s - 1], 0)))
            test(f"p{s}-dig-other-refused", refused(res(outs[s - 1], 1), "own half"), str(res(outs[s - 1], 1)))
        dug = lambda s: all(logic(xy) & g.L_MOAT and not logic(xy) & g.L_MOAT_PLAN for xy in tl[s])
        ticks = 200
        while ticks < 12000 and not (dug(1) and dug(2)):
            _turn(players, 200)
            ticks += 200
        for s in (1, 2):
            e = moat_entries(tl[s])
            test(f"p{s}-dug", dug(s) and all(v == (s, 2) for v in e.values()), f"after {ticks} ticks: (owner, kind) {e}")
        # diggers home, then each seat fills the other's moat with its other spearmen; its own: refused
        for s, p in enumerate(players, 1):
            p.move(army[s][:4], keeps[s - 1]["x"] + away[s] * 3, keeps[s - 1]["y"] - 4)
            p.fill_moat(army[s][4:7], *tl[3 - s][1])
            p.fill_moat(army[s][:2], *tl[s][1])                           # its own moat: refused
        outs = _turn(players, 200)
        for s in (1, 2):
            test(f"p{s}-fill-ok", res(outs[s - 1], 1).get("ok") is True, str(res(outs[s - 1], 1)))
            test(f"p{s}-fill-own-refused", refused(res(outs[s - 1], 2), "fill"), str(res(outs[s - 1], 2)))
        filled = lambda s: not any(logic(xy) & g.L_MOAT for xy in tl[s])
        ticks = 200
        while ticks < 16000 and not (filled(1) and filled(2)):
            _turn(players, 200)
            ticks += 200
        for s in (1, 2):
            test(f"p{s}-moat-filled-by-other", filled(s), f"seat {s}'s moat after {ticks} ticks: {[hex(logic(xy)) for xy in tl[s]]}")
        gate_ring(players, keeps, army, test)
    run_both("MVM-CASTLE-GATES-MOATS", check, "mvm-rush-v3")


def gate_ring(players, keeps, army, test):
    """A closed gate stops its own seat's units (G5 GATE, re-findings-defences "Gates"): each seat rings a clear 13x9 area
    with stone wall, a new small gatehouse in its south side, and walks 3 spearmen inside; seat 2 closes its gate, seat 1
    leaves its open (the counterfactual); both groups are then ordered to a point 8 tiles south of the gate."""
    pid = g.game_pid()
    for s, p in enumerate(players, 1):  # the moat fillers stand in the other half: home first (no building near an enemy)
        p.move([i for i in army[s] if live([i])[0]], keeps[s - 1]["x"], keeps[s - 1]["y"] - 6)
    for _ in range(6):
        _turn(players, 200)
    box = [(a, b) for a in range(13) for b in range(-9, 12)]
    region = {s: free_line((keeps[s - 1]["x"] - 6, keeps[s - 1]["y"] + 24), n=13, extra=box)[0] for s in (1, 2)}
    gh = {}
    for s, p in enumerate(players, 1):
        x0, y = region[s]
        p.build("gatehouse", x0 + 4, y - 2)  # tiles x0+4..x0+8, y-2..y+2: its middle row is the ring's south side
    outs = _turn(players, 50)
    for s in (1, 2):
        x0, y = region[s]
        gh[s] = next((b for b in g.buildings(pid, g.Terrain(pid), BT5) if b["type"] == "gatehouse" and (b["x"], b["y"]) == (x0 + 4, y - 2)
                      and b["owner"] == s), None)
        test(f"p{s}-ring-gate-ok", res(outs[s - 1]).get("ok") is True and gh[s] is not None, f"{res(outs[s - 1])} {gh[s]}")
    if not all(gh.values()):
        return
    ring = {}
    for s, p in enumerate(players, 1):
        gx, gy = gh[s]["x"], gh[s]["y"]
        row = gy + 2
        x0, x1, y0 = gx - 4, gx + 8, row - 9
        ring[s] = (x0, y0, x1, row)
        for a, b in (((x0, row), (gx - 1, row)), ((gx + 5, row), (x1, row)), ((x0, y0), (x1, y0)),
                     ((x0, y0 + 1), (x0, row - 1)), ((x1, y0 + 1), (x1, row - 1))):
            p.build_wall(*a, *b, kind="wall")
    outs = _turn(players, 200)  # 5 orders: the cap is 3 per 50 ticks
    for s in (1, 2):
        x0, y0, x1, row = ring[s]
        t = g.Terrain(pid)
        edge = [(x, y_) for x in range(x0, x1 + 1) for y_ in (y0, row)] + [(x, y_) for x in (x0, x1) for y_ in range(y0, row)]
        gaps = [xy for xy in edge if not t.logic[t.tile(*xy)] & g.L_WALL and t.building[t.tile(*xy)] != gh[s]["id"]]
        test(f"p{s}-ring-closed", all(res(outs[s - 1], i).get("ok") for i in range(5)) and not gaps,
             f"{[res(outs[s - 1], i).get('ok') or res(outs[s - 1], i) for i in range(5)]} gaps {gaps}")
    spears = {s: [i for i in army[s][:3] if live([i])[0]] for s in (1, 2)}
    for s, p in enumerate(players, 1):
        p.move(spears[s], gh[s]["x"] + 2, ring[s][1] + 3)
    for _ in range(5):
        _turn(players, 200)
    inside = lambda s: sum(ring[s][0] < u["x"] < ring[s][2] and ring[s][1] < u["y"] < ring[s][3] for u in live(spears[s]) if u)
    in0 = {s: inside(s) for s in (1, 2)}
    players[1].set_gate(gh[2]["id"], False)
    out = _turn(players, 200)[1]
    _turn(players, 100)
    phase = {s: gate_phase(gh[s]["id"]) for s in (1, 2)}
    test("p2-ring-gate-closed", res(out).get("ok") is True and phase == {1: 0, 2: 2}, f"{res(out)} phases {phase}")
    for s, p in enumerate(players, 1):
        p.move(spears[s], gh[s]["x"] + 2, gh[s]["y"] + 13)
    for _ in range(8):
        _turn(players, 200)
    out_n = {s: sum(u["y"] > ring[s][3] + 2 for u in live(spears[s]) if u) for s in (1, 2)}
    test("p2-units-stopped-by-own-gate", in0[2] == len(spears[2]) == 3 and out_n[2] == 0,
         f"seat 2: {in0[2]}/{len(spears[2])} inside, {out_n[2]} got out; at {[(u['x'], u['y']) for u in live(spears[2]) if u]}")
    test("p1-units-through-open-gate", in0[1] == len(spears[1]) == 3 and out_n[1] == 3,
         f"seat 1: {in0[1]}/{len(spears[1])} inside, {out_n[1]} got out; at {[(u['x'], u['y']) for u in live(spears[1]) if u]}")


def fire_spots():
    """The game's pitch-ditch list (G5b): {(x, y): (owner, state, index)}; state 0/1 armed, 2 lit, 3 burning."""
    pid, size = g.game_pid(), g.FIRE_SPOT_SIZE
    n = min(g.i32(pid, g.PITCH_COUNT), 4000)
    blob = g.read_bytes(pid, g.FIRE_SPOTS, n * size)
    out = {}
    for k in range(1, n):
        _, owner, x, y = struct.unpack_from("<ihhh", blob, k * size)
        if owner:
            out[(x, y)] = (owner, struct.unpack_from("<H", blob, k * size + 0xC)[0], k)
    return out


def campfire(k, r=14):
    """The lit fire by a keep (entity kind 14 in state 2, what light_pitch's brazier test 0x401A50 accepts), nearest it."""
    pid = g.game_pid()
    n = min(g.i32(pid, g.ENTITIES + 4), 20000)
    blob = g.read_bytes(pid, g.ENTITIES, (n + 1) * 0xE8)
    fires = []
    for i in range(1, n):
        st, kind = struct.unpack_from("<hh", blob, i * 0xE8 + 0x3C)
        x, y = struct.unpack_from("<hh", blob, i * 0xE8 + 0x58)
        if kind == 14 and st == 2 and max(abs(x - k["x"]), abs(y - k["y"])) <= r:
            fires.append((max(abs(x - k["x"]), abs(y - k["y"])), x, y))
    return min(fires)[1:] if fires else None


def fire_near(xy, r=1):
    """A kind-14 fire entity (any state) within r tiles of xy."""
    pid = g.game_pid()
    n = min(g.i32(pid, g.ENTITIES + 4), 20000)
    blob = g.read_bytes(pid, g.ENTITIES, (n + 1) * 0xE8)
    for i in range(1, n):
        if struct.unpack_from("<h", blob, i * 0xE8 + 0x3E)[0] == 14:
            x, y = struct.unpack_from("<hh", blob, i * 0xE8 + 0x58)
            if max(abs(x - xy[0]), abs(y - xy[1])) <= r:
                return True
    return False


def kind14():
    pid = g.game_pid()
    n = min(g.i32(pid, g.ENTITIES + 4), 20000)
    blob = g.read_bytes(pid, g.ENTITIES, (n + 1) * 0xE8)
    out = []
    for i in range(1, n):
        st, kind = struct.unpack_from("<hh", blob, i * 0xE8 + 0x3C)
        if kind == 14:
            out.append((st,) + struct.unpack_from("<hh", blob, i * 0xE8 + 0x58))
    return out[:40], n


def unit_short(uid, off):
    return struct.unpack("<h", g.read_bytes(g.game_pid(), g.UNITS + uid * g.UNIT_SIZE + off, 2))[0]


ENG_STATE = 0x2C0  # an engineer on oil duty waits at the smelter in state 9 (G5b)


def cmd_mvm_castle_fire_traps(a):
    """Traps and fire for both seats: killing pits, a dog cage, an oil smelter (owner and cost), pitch ditches (the game's
    pitch list owner), light_pitch by Arabian archers at the seat's own keep fire (the ditch's state goes lit/burning while
    the other seat's stays armed), oil_duty by engineers at the seat's own smelter (state 9) while the other seat's stay
    idle; refused: traps in the other half, lighting or manning the other seat's, pour_oil for both seats."""
    def check(players, test):
        settle(players, 2)
        keeps = supply(players, TRAPS + ("mercenary_post", "engineers_guild"), test)
        place_each(players, ["mercenary_post", "engineers_guild", "oil_smelter", "killing_pit", "dog_cage"], keeps, test)
        # a brazier post per seat (no keep fire on this map: no lit kind-14 entity): a 6-tile wall, stairs off it, a
        # brazier on it; pitch ditches 4-5 tiles north of it, plus a killing pit and a ditch in the other half (refused)
        ditches = ((0, -4), (2, -4), (4, -4), (1, -5), (3, -5), (5, -5), (-2, -4), (6, -4))
        room = [(a, b) for a in range(1, 4) for b in range(1, 10)] + list(ditches)  # stairs and their foot, the ditches
        post = {s: free_line((keeps[s - 1]["x"] - 10, keeps[s - 1]["y"] + 8), n=6, extra=room) for s in (1, 2)}
        for s, p in enumerate(players, 1):
            p.build_wall(*post[s][0], *post[s][1], kind="wall")
        _turn(players, 20)
        for s, p in enumerate(players, 1):
            (x0, y), _ = post[s]
            p.build_wall(x0 + 2, y + 1, x0 + 2, y + 6, kind="stairs")  # 6 steps reach a wall top (3 do not: G5's post)
            p.build("brazier", x0 + 1, y)
        outs = _turn(players, 200)
        for s in (1, 2):
            test(f"p{s}-post-ok", all(res(outs[s - 1], i).get("ok") for i in (0, 1)), f"{res(outs[s - 1], 0)} {res(outs[s - 1], 1)}")
        _turn(players, 200)
        fires = {s: campfire({"x": post[s][0][0] + 1, "y": post[s][0][1]}, r=2) for s in (1, 2)}
        test("braziers-lit", all(fires.values()), f"{fires}; kind-14 entities {kind14()}")
        if not all(fires.values()):
            return
        tried = {1: [], 2: []}
        d0 = [goods(p) for p in players]
        for s, p in enumerate(players, 1):
            (x0, y), _ = post[s]
            for dx, dy in ditches:
                p.build("pitch_ditch", x0 + dx, y + dy)
                tried[s].append((x0 + dx, y + dy))
            ok = keeps[2 - s]
            p.build("killing_pit", ok["x"] + 6, ok["y"] + 6)
            p.build("pitch_ditch", ok["x"] + 6, ok["y"] + 8)
        outs = _turn(players, 200)
        spots = fire_spots()
        d1 = [goods(p) for p in players]
        ditch = {}
        for s in (1, 2):
            mine = [xy for xy in tried[s] if spots.get(xy, (0,))[0] == s]
            test(f"p{s}-pitch-owner", mine, f"accepted {[res(outs[s - 1], i).get('ok') for i in range(8)]}; own list tiles {mine}")
            # the game charges a fraction of the table's 1 pitch per ditch (7 ditches took 2 pitch for each seat in the
            # first run), so the check is: pitch taken from the seat's own stock, the same for both seats
            paid = {k: d0[s - 1][k] - d1[s - 1][k] for k in ("wood", "iron", "pitch")}
            test(f"p{s}-pitch-paid", paid["pitch"] > 0 and not paid["wood"] and not paid["iron"], f"{len(mine)} ditches paid {paid}")
            ditch[s] = (mine, paid)
        test("pitch-same-cost", len(ditch[1][0]) == len(ditch[2][0]) and ditch[1][1] == ditch[2][1],
             f"seat 1 {len(ditch[1][0])} ditches paid {ditch[1][1]}, seat 2 {len(ditch[2][0])} paid {ditch[2][1]}")
        for s in (1, 2):
            mine = ditch[s][0]
            ditch[s] = mine[0] if mine else tried[s][0]
            test(f"p{s}-pit-other-half-refused", refused(res(outs[s - 1], 8), "own half"), str(res(outs[s - 1], 8)))
            test(f"p{s}-ditch-other-half-refused", refused(res(outs[s - 1], 9), "own half"), str(res(outs[s - 1], 9)))
        # 2 Arabian archers and 3 engineers per seat; the archers stand at their keep fire
        for p in players:
            p.recruit("arabian_archer", 2)
            p.recruit("engineer", 3)
        outs = _turn(players, 200)
        for s in (1, 2):
            test(f"p{s}-recruits-ok", all(res(outs[s - 1], i).get("ok") for i in (0, 1)), f"{res(outs[s - 1], 0)} {res(outs[s - 1], 1)}")
        for _ in range(4):
            _turn(players, 200)
        pid = g.game_pid()
        arch = {s: [u["id"] for u in g.units(pid) if u["owner"] == s and u["type"] == 70] for s in (1, 2)}
        eng = {s: [u["id"] for u in g.units(pid) if u["owner"] == s and u["type"] == 30] for s in (1, 2)}
        test("units", all(len(arch[s]) >= 2 and len(eng[s]) >= 3 for s in (1, 2)), f"archers {arch} engineers {eng}")
        trail = {1: [], 2: []}
        for attempt in range(2):  # onto the wall beside the brazier, sent again once if not up there yet
            for s, p in enumerate(players, 1):
                (x0, y), _ = post[s]
                if attempt == 0 or not all(unit_short(i, g.U_HEIGHT_A) >= 90 for i in arch[s]):
                    p.move(arch[s][:1], x0, y)
                    p.move(arch[s][1:], x0 + 4, y)
            outs = _turn(players, 200)
            if attempt == 0:
                for s in (1, 2):
                    test(f"p{s}-archers-move-ok", res(outs[s - 1], 0).get("ok"), str(res(outs[s - 1], 0)))
            for _ in range(2):
                _turn(players, 200)
                for s in (1, 2):
                    trail[s].append([(u["x"], u["y"], unit_short(u["id"], g.U_HEIGHT_A)) for u in live(arch[s]) if u])
        for s in (1, 2):
            test(f"p{s}-archers-on-wall", all(h >= 90 for *_, h in trail[s][-1]), f"trail {trail[s]}")
        smelter = {s: next(b["id"] for b in p.state()["buildings"] if b["type"] == "oil_smelter") for s, p in enumerate(players, 1)}
        for s in (2, 1):  # seat 2 first: seat 1's ditch and engineers are its counterfactual
            me, o = players[s - 1], 3 - s
            me.light_pitch(arch[s], *ditch[s])                    # 0
            me.light_pitch(arch[s], *ditch[o])                    # 1 the other seat's ditch: refused
            me.oil_duty(eng[s], smelter[s])                       # 2
            me.oil_duty(eng[s], smelter[o])                       # 3 the other seat's smelter: refused
            me.pour_oil(eng[s], *ditch[s])                        # 4 refused for both seats
            out = _turn(players, 200)[s - 1]
            spots = fire_spots()
            where = [(u["x"], u["y"], unit_short(u["id"], g.U_HEIGHT_A) + unit_short(u["id"], g.U_HEIGHT_B)) for u in live(arch[s]) if u]
            for i, nm in ((0, "light"), (2, "oil-duty")):
                test(f"p{s}-{nm}-ok", res(out, i).get("ok") is True, f"{res(out, i)} archers {where} brazier {fires[s]}")
            test(f"p{s}-foreign-ditch-refused", refused(res(out, 1), "no pitch ditch of yours"), str(res(out, 1)))
            test(f"p{s}-foreign-smelter-refused", refused(res(out, 3), "of yours"), str(res(out, 3)))
            test(f"p{s}-pour-refused", refused(res(out, 4), "pot") or refused(res(out, 4), "not available"), str(res(out, 4)))
            test(f"p{s}-ditch-lit", spots.get(ditch[s], (0, 0))[1] in (2, 3), f"own ditch {ditch[s]}: {spots.get(ditch[s])}")
            if s == 2:
                test("p1-ditch-unlit-meanwhile", spots.get(ditch[1], (0, 0))[1] <= 1, f"seat 1's ditch {ditch[1]}: {spots.get(ditch[1])}")
            waiting = {t: [unit_short(i, ENG_STATE) for i in eng[t]] for t in (1, 2)}
            _turn(players, 200)
            waiting2 = {t: [unit_short(i, ENG_STATE) for i in eng[t]] for t in (1, 2)}
            test(f"p{s}-oil-duty-state", 9 in waiting[s] + waiting2[s], f"engineer states {waiting[s]} then {waiting2[s]}")
            if s == 2:
                test("p1-engineers-idle-meanwhile", 9 not in waiting[1] + waiting2[1], f"seat 1's engineers {waiting[1]} {waiting2[1]}")
    # the trap effects get a match of their own (wood, ground and soldiers untouched by the rest), which must pass first
    _run("MVM-CASTLE-TRAP-EFFECTS", lambda players, test: trap_effects(players, [keep(p.state()) for p in players], test), "mvm-rush-v3")
    run_both("MVM-CASTLE-FIRE-TRAPS", check, "mvm-rush-v3")


def hp_of(ids, before=None):
    """Hit points by id; a unit gone since `before` counts as 0 (killed)."""
    by = {u["id"]: u["hp"] for u in g.units(g.game_pid())}
    return {i: by.get(i, 0) for i in (before or ids)}


DOG, CAGE_DOGS = 67, 0x19A  # war dog unit type; dogs a cage holds (short at building +0x19A), re-findings-defences "Dogs"


def cage_dogs(bid):
    return struct.unpack("<h", g.read_bytes(g.game_pid(), g.BUILDINGS_BASE + bid * g.BUILDING_SIZE + CAGE_DOGS, 2))[0]


def trap_effects(players, keeps, test):
    """Seat 2's killing pits and dog cage against seat 1's spearmen. Pits: three are sent onto tiles of a row of 8 pits (6+
    tiles inside seat 2's half), three onto the clear row 8 tiles south (the counterfactual); hp lost on the pit row (a pit
    kills: 10000 to 0, both seats alike in the probe), none on the clear row. Dogs: both seats build a dog cage; each puts
    4 war dogs (type 67) in front of it, which stay while no enemy is near. The clear-row three then walk to 3 tiles from
    seat 2's cage; whether the dogs come out is printed, not asserted: in no run of either seat did they (held count +0x19A
    stays 0, re-findings-mvm "F1 castle audit")."""
    k1, k2 = keeps
    mid = (k1["x"] + k2["x"]) // 2
    east = {(x, y) for x in range(mid - 6, mid + 40) for y in range(k2["y"] - 30, k2["y"] + 50)}
    clear = [(a, 8) for a in range(0, 8)] + [(a, -6) for a in range(0, 6)]
    (x0, y0), _ = free_line((mid - 18, k2["y"]), n=8, avoid=east, extra=clear)
    p1, p2 = players
    for x in range(x0, x0 + 8):
        p2.build("killing_pit", x, y0)
    out = _turn(players, 200)[1]
    test("p2-pit-row-ok", all(res(out, i).get("ok") for i in range(8)), str([res(out, i).get("ok") or res(out, i) for i in range(8)]))
    pid = g.game_pid()
    sp = sorted(u["id"] for u in g.units(pid) if u["owner"] == 1 and u["type"] == 24)
    A, B = sp[:3], sp[3:6]
    p1.move(A, x0 + 14, y0)
    p1.move(B, x0 + 14, y0 + 8)
    moves = [res(o_, i) for o_ in _turn(players, 200)[:1] for i in (0, 1)]
    at = lambda ids, xy: all(u and max(abs(u["x"] - xy[0]), abs(u["y"] - xy[1])) <= 3 for u in live(ids))
    for _ in range(14):  # walk over from seat 1's keep (the ford near the middle is slow)
        if at(A, (x0 + 14, y0)) and at(B, (x0 + 14, y0 + 8)):
            break
        _turn(players, 200)
    staged = live(A + B)
    h0 = hp_of(A + B)
    # a pit hits a unit that stands on it (three walked the whole row and lost 2 hp; ones that stopped on it died), and
    # a group of 3 sent to a tile stands at it and at (-1,-1), (+1,-1): so send each group to the tile under its row's
    # middle and two of the three stand on the row
    p1.move(A, x0 + 3, y0 + 1)
    p1.move(B, x0 + 3, y0 + 9)
    moves += [res(_turn(players, 200)[0], i) for i in (0, 1)]
    for _ in range(6):
        if at(B, (x0 + 3, y0 + 9)) and any(not u or u["hp"] == 0 for u in live(A)):
            break
        _turn(players, 200)
    staged += live(A + B)
    h1 = hp_of(A + B, h0)
    lost = {n: sum(h0[i] - h1[i] for i in grp) for n, grp in (("pits", A), ("clear", B))}
    test("p2-pits-hurt-invaders", lost["pits"] >= 10000 and lost["clear"] == 0,
         f"moves {[m.get('ok') or m for m in moves]}; staged then after {[(u['x'], u['y']) for u in staged if u]}; pit row {(x0, y0)}..{(x0 + 7, y0)}; hp {h0} -> {h1}; lost {lost}")
    # dogs: a cage north of the row (the clear-row spearmen stand 14 tiles off it)
    p2.build("dog_cage", *site(p2, "dog_cage", (x0 + 12, y0 + 14)))  # south-east of the clear-row spearmen
    p1.build("dog_cage", *site(p1, "dog_cage", (k1["x"], k1["y"] + 10)))
    out = _turn(players, 200)
    test("cages-ok", res(out[1]).get("ok") is True and res(out[0]).get("ok") is True, str([res(o) for o in out]))
    cage = next(b for b in p2.state()["buildings"] if b["type"] == "dog_cage" and abs(b["x"] - (x0 + 12)) <= 8)
    cage1 = next(b for b in p1.state()["buildings"] if b["type"] == "dog_cage")
    # a new cage puts its 4 war dogs (type 67, owner byte 0 while caged, both seats alike) on the tile in front of it
    dogs = lambda c=cage, r=12: {u["id"]: (u["x"], u["y"]) for u in g.units(pid) if u["type"] == DOG
                                 and max(abs(u["x"] - c["x"]), abs(u["y"] - c["y"])) <= r}
    caged = dogs()
    caged1 = dogs(cage1, 6)
    near = {s: len(dogs(c, 4)) for s, c in ((1, cage1), (2, cage))}
    test("cages-4-dogs-both-seats", near == {1: 4, 2: 4} and cage_dogs(cage["id"]) == cage_dogs(cage1["id"]),
         f"dogs within 4 tiles {near}; held {cage_dogs(cage1['id'])}, {cage_dogs(cage['id'])}")
    _turn(players, 200)
    still = dogs()
    still1 = dogs(cage1, 6)
    hb = hp_of(B)
    p1.move([i for i in B if h1[i] > 0], cage["x"] - 3, cage["y"])
    for _ in range(3):
        _turn(players, 100)
    after = dogs()
    moved = [i for i in caged if i not in after or max(abs(after[i][0] - caged[i][0]), abs(after[i][1] - caged[i][1])) >= 2]
    bit = sum(hb[i] - h for i, h in hp_of(B, hb).items())
    test("p2-cage-dogs-stay-unprovoked", len(caged) == 4 and still == caged,
         f"released toward seat 1 at 3 tiles: {len(moved)} dogs moved >= 2 tiles, seat 1's spearmen lost {bit} hp; "
         f"cage {cage['id']} at {cage['x'], cage['y']}: dogs {caged}, 200 ticks later with seat 1 far {still}, after seat 1 "
         f"came near {after}; seat 1 now {[(u['x'], u['y'], u['hp']) for u in live(B) if u]}")
    after1 = dogs(cage1, 6)
    test("p1-cage-dogs-stay-unprovoked", len(caged1) == 4 and still1 == caged1 == after1,
         f"cage {cage1['id']} at {cage1['x'], cage1['y']}: dogs {caged1}, 200 ticks later {still1}, 300 more {after1}")


def cmd_mvm_castle_view(a):
    """What each seat sees of the other's castle (sdk_level 5): state()['enemy']['walls'] lists the other seat's wall
    tiles with their owner only while the camera covers them, and its towers join state()['enemy']['buildings'] the
    same way; a seat's own walls are never listed as enemy walls."""
    def check(players, test):
        settle(players, 2)
        keeps = [keep(p.state()) for p in players]
        line = lines_for(players, keeps)
        spot = {}
        for s, p in enumerate(players, 1):
            k = keeps[s - 1]
            p.build_wall(*line[s][0], *line[s][1], kind="wall")
            spot[s] = site(p, "lookout_tower", (k["x"] + 8, k["y"] - 8))
            p.build("lookout_tower", *spot[s])
        outs = _turn(players, 200)
        for s in (1, 2):
            test(f"p{s}-built", all(res(outs[s - 1], i).get("ok") for i in (0, 1)), f"{res(outs[s - 1], 0)} {res(outs[s - 1], 1)}")
        _turn(players, 200)
        for s in (1, 2):
            me, o = players[s - 1], 3 - s
            theirs = set(tiles(*line[o]))
            me.look(keeps[s - 1]["x"], keeps[s - 1]["y"])  # at home: the other castle is off screen
            st = me.state()
            w = st["enemy"].get("walls")
            towers = [b for b in st["enemy"]["buildings"] if b["type"] == "lookout_tower"]
            test(f"p{s}-home-no-enemy-walls", w is not None and not any((x, y) in theirs for x, y, *_ in w) and not towers,
                 f"walls {w} towers {towers}")
            test(f"p{s}-own-walls-not-enemy", not any(own == s for _, _, own, _ in w or []), str(w))
            me.look(*line[o][0])
            st = me.state()
            w = st["enemy"].get("walls") or []
            seen = {(x, y): own for x, y, own, _ in w}
            test(f"p{s}-sees-enemy-wall", all(seen.get(xy) == o for xy in theirs), f"line {line[o]} listed {sorted(seen.items())[:12]}")
            me.look(*spot[o])
            towers = [b for b in me.state()["enemy"]["buildings"] if b["type"] == "lookout_tower"]
            test(f"p{s}-sees-enemy-tower", [(b["x"], b["y"], b["owner"]) for b in towers] == [(*spot[o], o)], str(towers))
    run_both("MVM-CASTLE-VIEW", check, "mvm-rush-v3")
