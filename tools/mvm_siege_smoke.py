"""Live castle2 ring counterfactual, run through real_smoke on an isolated container."""
import os
import subprocess
import time
import urllib.error
import urllib.request

from mvm_match_smoke import TOKENS
from mvm_more_smokes import _turn
from mvm_bots import Castle2Bot


def _ring(player, bot):
    return player._call("mvm_diagnostics", action="ring", inside=bot.ring_inside, outside=bot.ring_outside)


def _check(players, test, g):
    bots = [Castle2Bot(1), Castle2Bot(2)]
    turns = 0
    for turns in range(1, 201):
        for bot, player in zip(bots, players):
            bot.step(player)
        results = _turn(players, 200)
        for bot, result in zip(bots, results):
            bot.resolved(result)
        if any(result.get("match_over") for result in results):
            break
        if all(bot.ring_done for bot in bots):
            break
    for seat, bot in enumerate(bots, 1):
        test(f"p{seat}-baseline-open", bot.ring_baseline_open is True,
             f"pre-build diagnostic reachable: {bot.ring_baseline_open}")
        test(f"p{seat}-ring-built", bot.ring_done,
             f"after {turns} turns; walls={bot.walls}; error={bot.error}")
    if not all(bot.ring_done for bot in bots):
        return
    before = [_ring(p, bot) for p, bot in zip(players, bots)]
    for seat, result in enumerate(before, 1):
        test(f"p{seat}-ring-closed", result.get("ring_closed") is True, str(result))
    if not all(result.get("ring_closed") is True for result in before):
        return
    for seat, bot in enumerate(bots, 1):
        left, top, right, bottom = bot._plan["bounds"]
        terrain = g.Terrain(g.game_pid())
        owners = g.read_bytes(g.game_pid(), g.TMS + g.WALL_OWNER, g.N_TILES)

        def corridor_reasons(t, line, allow_own_walls):
            reasons = []
            for xy in line:
                i = t.tile(*xy)
                if i is None:
                    reasons.append((xy, "outside-map"))
                    continue
                logic = t.logic[i]
                wall = bool(logic & g.L_WALL)
                if wall and (not allow_own_walls or (owners[i] & 7) + 1 != seat):
                    reasons.append((xy, "foreign-or-uncleared-wall"))
                # Own wall tiles carry no L_LAND bit (ring4.log); deletion clears them.
                if not wall and not logic & g.L_LAND:
                    reasons.append((xy, "not-land"))
                if t.building[i]:
                    reasons.append((xy, f"building:{t.building[i]}"))
                if not wall and logic & g.L_BLOCKED:
                    reasons.append((xy, "blocked"))
            return reasons

        def corridor(t, line, allow_own_walls):
            return not corridor_reasons(t, line, allow_own_walls)

        # Validate each perimeter cell against actual wall ownership or the
        # IDs of the planned tower and gate buildings, not just their plans.
        buildings = players[seat - 1].state().get("buildings", [])
        expected = [("lookout_tower", xy) for xy in bot._plan["towers"]]
        expected.append(("gatehouse", bot._plan["gate"]))
        objects = {}
        for kind, xy in expected:
            types = ("gatehouse", "gatehouse_turned") if kind == "gatehouse" else (kind,)
            obj = next((b for b in buildings if b.get("type") in types and
                         (b.get("x"), b.get("y")) == xy), None)
            if obj:
                objects[obj["id"]] = kind
        edge = set(bot._line((left, top), (right, top)) +
                   bot._line((left, bottom), (right, bottom)) +
                   bot._line((left, top), (left, bottom)) +
                   bot._line((right, top), (right, bottom)))
        gaps = []
        fillers = {}
        for xy in sorted(edge):
            i = terrain.tile(*xy)
            if i is None:
                gaps.append((xy, "outside-map"))
            elif terrain.building[i] in objects:
                kind = objects[terrain.building[i]]
                fillers[kind] = fillers.get(kind, 0) + 1
            elif terrain.logic[i] & g.L_WALL and (owners[i] & 7) + 1 == seat:
                continue
            else:
                gaps.append((xy, f"wall={bool(terrain.logic[i] & g.L_WALL)} building={terrain.building[i]}"))
        test(f"p{seat}-ring-objects", len(objects) == len(expected) and not gaps and
             fillers.get("lookout_tower", 0) > 0 and fillers.get("gatehouse", 0) > 0,
             f"planned objects={objects}; perimeter fillers={fillers}; uncovered={gaps}")

        candidates = []
        sides = [
            ("top", range(left + 3, right - 2), range(top - 2, top + 3), True),
            ("bottom", range(left + 3, right - 2), range(bottom - 2, bottom + 3), True),
            ("left", range(top + 3, bottom - 2), range(left - 2, left + 3), False),
            ("right", range(top + 3, bottom - 2), range(right - 2, right + 3), False),
        ]
        for side, centers, normal, horizontal in sides:
            rejected = []
            for center in centers:
                lines = [[(along, n) if horizontal else (n, along) for n in normal]
                         for along in range(center - 1, center + 2)]
                cells = [xy for line in lines for xy in line]
                indices = [terrain.tile(*xy) for xy in cells]
                walls = [(xy, i) for xy, i in zip(cells, indices)
                         if i is not None and terrain.logic[i] & g.L_WALL]
                reasons = [reason for line in lines for reason in corridor_reasons(terrain, line, True)]
                if not walls:
                    reasons.append((None, "no-wall"))
                if any((owners[i] & 7) + 1 != seat for _, i in walls):
                    reasons.append((None, "foreign-wall"))
                clear_wall_line = any(corridor(terrain, line, True) and
                                      any((i := terrain.tile(*xy)) is not None and
                                          terrain.logic[i] & g.L_WALL for xy in line)
                                      for line in lines)
                if not clear_wall_line:
                    reasons.append((None, "no-clear-wall-line"))
                if not reasons:
                    candidates.append((side, cells, lines, [xy for xy, _ in walls]))
                else:
                    rejected.append((len(reasons), center, reasons))
            if rejected:
                _, center, reasons = min(rejected, key=lambda item: item[0])
                print(f"MVM-CASTLE2-RING p{seat}-candidate-rejection side={side} "
                      f"center={center} reasons={reasons}")
        test(f"p{seat}-wall-section", bool(candidates),
             f"verified three-wide strips across four sides: {len(candidates)}")
        if not candidates:
            print(f"MVM-CASTLE2-RING p{seat}-wall-owner-bbox bounds={(left, top, right, bottom)}")
            for y in range(top, bottom + 1):
                row = []
                for x in range(left, right + 1):
                    i = terrain.tile(x, y)
                    row.append("--" if i is None else
                               f"{int(bool(terrain.logic[i] & g.L_WALL))}{owners[i] & 7:x}")
                print(f"MVM-CASTLE2-RING p{seat}-wall-owner-row y={y} {' '.join(row)}")
            continue
        side, cells, lines, tiles = candidates[0]
        def snapshot():
            t = g.Terrain(g.game_pid())
            return [xy for xy in cells if t.logic[t.tile(*xy)] & g.L_WALL]
        print(f"MVM-CASTLE2-RING p{seat}-wall-layer-before side={side} {snapshot()}")
        other = 2 - seat
        other_before = _ring(players[other], bots[other])
        deleted = []
        # The referee accepts at most 12 orders per 200-tick turn.
        for start in range(0, len(tiles), 12):
            batch = tiles[start:start + 12]
            for tile in batch:
                players[seat - 1].delete_wall(*tile)
            results = _turn(players, 200)
            deleted.extend(results[seat - 1].get("results") or [])
        test(f"p{seat}-delete-wall", len(deleted) == len(tiles) and
             all(entry.get("ok") is True for entry in deleted),
             f"requested {tiles}; results: {deleted}")
        # Allow path-region rebuilding after the final deletion turn.
        _turn(players, 200)
        _turn(players, 200)
        remaining = snapshot()
        print(f"MVM-CASTLE2-RING p{seat}-wall-layer-after {remaining}")
        test(f"p{seat}-wall-cleared", not remaining, f"remaining wall tiles: {remaining}")
        cleared_terrain = g.Terrain(g.game_pid())
        clear_lines = [line for line in lines if corridor(cleared_terrain, line, False)]
        test(f"p{seat}-corridor-clear", bool(clear_lines),
             f"clear inside-to-outside paths: {len(clear_lines)} of {len(lines)}")
        after = _ring(players[seat - 1], bot)
        other_after = _ring(players[other], bots[other])
        test(f"p{seat}-ring-open", after.get("ring_closed") is False, f"deleted {tiles}: {after}")
        test(f"p{seat}-other-unchanged", isinstance(other_before.get("ring_closed"), bool) and
             other_after.get("ring_closed") is other_before.get("ring_closed"),
             f"seat {other + 1}: {other_before} -> {other_after}")


def cmd_mvm_castle2_ring(a):
    label = "MVM-CASTLE2-RING"
    names = [os.environ.get("BENCH_SIDE") or (os.environ.get("CRUSADER_CONTAINER", "") + "r"),
             os.environ.get("CRUSADER_CONTAINER")]
    if any(not n or n in {"sc", "rg", "peek8", "g5walls"} for n in names) or names[0] == names[1]:
        print(f"{label} FAIL set distinct isolated BENCH_SIDE and CRUSADER_CONTAINER")
        raise SystemExit(1)
    checks = []
    def test(name, condition, detail=""):
        checks.append(bool(condition))
        print(f"{label} {name} {'PASS' if condition else 'FAIL'} {detail}")
    cid = None
    try:
        cid = subprocess.run(["docker", "run", "-d", "--name", names[0], "-p", "127.0.0.1::8000",
                              "-e", "SCENARIO=mvm-ltn-v2", "-e", "SEED=1", "-e", "BENCH_LOG_KEY=smoke-key",
                              "-e", "BENCH_MVM_DIAGNOSTICS=1", "-e", "BENCH_P1_TOKEN=" + TOKENS[0],
                              "-e", "BENCH_P2_TOKEN=" + TOKENS[1],
                              os.environ.get("BENCH_IMAGE", "crusader-base:1.41")],
                             check=True, capture_output=True, text=True).stdout.strip()
        if not cid:
            raise RuntimeError("docker did not return a container ID")
        port = subprocess.run(["docker", "port", cid, "8000"], check=True,
                              capture_output=True, text=True).stdout.split()[0]
        url = "http://" + port
        deadline = time.monotonic() + 240
        while True:
            try:
                with urllib.request.urlopen(url + "/health", timeout=2):
                    break
            except (OSError, urllib.error.URLError):
                if time.monotonic() >= deadline:
                    raise RuntimeError("bridge health did not start within 240s")
                time.sleep(1)
        from crusader import Game
        import real_game as g
        previous_container = os.environ.get("BENCH_CONTAINER_ID")
        os.environ["BENCH_CONTAINER_ID"] = cid
        try:
            _check([Game.connect(url, token=token) for token in TOKENS], test, g)
        finally:
            if previous_container is None:
                os.environ.pop("BENCH_CONTAINER_ID", None)
            else:
                os.environ["BENCH_CONTAINER_ID"] = previous_container
    except Exception as exc:
        test("execution", False, repr(exc))
    finally:
        if cid:
            cleanup = subprocess.run(["docker", "rm", "-f", cid], capture_output=True, text=True)
            test("cleanup", cleanup.returncode == 0, f"exit={cleanup.returncode}")
    ok = bool(checks) and all(checks)
    print(f"{label} {'PASS' if ok else 'FAIL'} {sum(checks)}/{len(checks)} assertions")
    if not ok:
        raise SystemExit(1)


def _assert_poor_catapult_refusal(players, test, keeps):
    """Spend gold through the market, then check a valid tent is refused for each seat."""
    pid = g.game_pid()
    cost = g.i32(pid, g.COSTS + g.SIEGE_ENGINES["catapult"][1] * 20 + 16)
    for seat in (2, 1):
        me = players[seat - 1]
        # Buying and selling wood loses the market spread, without relying on
        # writable game memory or unlimited stockpile capacity.
        trades_ok = True
        goods = [name for name in ("wood", "stone", "iron", "pitch")
                 if g.i32(pid, g.TRADEABLE + 4 * g.GOODS[name])]
        good = max(goods, key=lambda name: g.i32(pid, g.PRICES + 8 * g.GOODS[name])) if goods else None
        for _ in range(12):
            stock = _stock(me)
            if stock["gold"] < cost:
                break
            buy_price = g.i32(pid, g.PRICES + 8 * g.GOODS[good]) if good else 0
            lots = min(10, stock["gold"] // buy_price) if buy_price > 0 else 0
            if not lots:
                trades_ok = False
                break
            me.trade(good, 5 * lots)
            result = _turn(players, 200)[seat - 1]
            if res(result).get("ok") is not True:
                trades_ok = False
                break
            if _stock(me)["gold"] < cost:
                break
            # Sell the game's next valid lot when possible to make room.
            amount = _stock(me)[good]
            lot = 50 if amount >= 200 else 20 if amount >= 100 else 10 if amount >= 50 else 5
            if amount >= lot:
                me.trade(good, -lot)
                result = _turn(players, 200)[seat - 1]
                if res(result).get("ok") is not True:
                    trades_ok = False
                    break
        gold = _stock(me)["gold"]
        test(f"p{seat}-poor-setup", trades_ok and 0 <= gold < cost,
             f"market trades left {gold} gold; catapult costs {cost}")
        engineers = _units(seat, g.UNIT_TYPE["engineer"])
        spot = site(me, "catapult", (keeps[seat - 1]["x"] - 12, keeps[seat - 1]["y"] + 8))
        test(f"p{seat}-poor-prerequisites", bool(engineers) and spot is not None,
             f"engineers={engineers}; site={spot}")
        if not engineers or spot is None:
            continue
        own0 = _stock(me)
        isolation = _isolation_snapshot(players, seat)
        terrain = g.Terrain(pid)
        tile = terrain.tile(*spot)
        before = terrain.building[tile]
        me.build_siege([engineers[0]["id"]], "catapult", *spot)
        result = _turn(players, 200)[seat - 1]
        response = res(result)
        test(f"p{seat}-poor-catapult-refused", gold < cost and response.get("ok") is False
             and "gold" in str(response).lower(), str(response))
        after = g.Terrain(pid).building[tile]
        test(f"p{seat}-poor-no-tent", before == after, f"building {before} -> {after}")
        test(f"p{seat}-poor-own-stock", own0 == _stock(me), f"{own0} -> {_stock(me)}")
        _assert_isolation(test, f"p{seat}-poor", isolation, _isolation_snapshot(players, seat))


def cmd_mvm_siege_slice(a):
    """Build and crew one catapult per seat, checking the actual game records."""
    import struct
    import real_game as g
    from mvm_more_smokes import _run, _turn
    from mvm_castle_smoke import keep, site, settle, supply, place_each, res, refused

    def check(players, test):
        settle(players)
        keeps = supply(players, ("engineers_guild",), test)
        place_each(players, ["engineers_guild"], keeps, test)
        for p in players:
            p.recruit("engineer", 3)
        outs = _turn(players, 200)
        for seat in (1, 2):
            test(f"p{seat}-recruit-ok", res(outs[seat - 1]).get("ok") is True, str(res(outs[seat - 1])))
        for _ in range(4):
            _turn(players, 200)
        pid = g.game_pid()
        eng = {s: [u["id"] for u in g.units(pid) if u["owner"] == s and u["type"] == g.UNIT_TYPE["engineer"]]
               for s in (1, 2)}
        test("engineers-recruited", all(len(eng[s]) >= 3 for s in (1, 2)), str(eng))
        if not all(len(eng[s]) >= 3 for s in (1, 2)):
            return
        price = g.i32(pid, g.COSTS + g.SIEGE_ENGINES["catapult"][1] * 20 + 16)
        drops, engines = {}, {}
        for seat in (2, 1):
            me, other = players[seat - 1], players[2 - seat]
            k = keeps[seat - 1]
            spot = site(me, "catapult", (k["x"] - 12, k["y"] + 8))
            test(f"p{seat}-tent-site", spot is not None, str(spot))
            if spot is None:
                continue
            before_units = {u["uid"] for u in g.units(pid)}
            other_units = {(u["id"], u["uid"], u["type"], u["owner"]) for u in g.units(pid) if u["owner"] == 3 - seat}
            before, other_before = me.state()["stock"].copy(), other.state()["stock"].copy()
            isolation = _isolation_snapshot(players, seat)
            me.build_siege(eng[seat][:2], "catapult", *spot)
            out = _turn(players, 200)[seat - 1]
            _assert_isolation(test, f"p{seat}-build", isolation, _isolation_snapshot(players, seat))
            test(f"p{seat}-build-ok", res(out).get("ok") is True, str(res(out)))
            after, other_after = me.state()["stock"], other.state()["stock"]
            drops[seat] = before["gold"] - after["gold"]
            test(f"p{seat}-gold-cost", price > 0 and drops[seat] == price,
                 f"gold {before['gold']} -> {after['gold']}, cost {price}")
            test(f"p{seat}-other-stock-unchanged", other_before == other_after, f"{other_before} -> {other_after}")
            t = g.Terrain(pid)
            bid = t.building[t.tile(*spot)]
            owner = None
            if bid > 0:
                with open(f"/proc/{pid}/mem", "rb") as mem:
                    mem.seek(g.BUILDINGS_BASE + bid * g.BUILDING_SIZE + g.B_TYPE)
                    _, _, owner, _ = struct.unpack("<hhhi", mem.read(10))
            test(f"p{seat}-tent-owner", bid > 0 and owner == seat, f"building {bid}, owner {owner}")
            engine = None
            for _ in range(13):
                engine = next((u for u in g.units(pid) if u["type"] == g.SIEGE_ENGINES["catapult"][2]
                               and u["owner"] == seat and u["uid"] not in before_units), None)
                if engine:
                    break
                _turn(players, 200)
            test(f"p{seat}-engine-owner", engine is not None, str(engine))
            other_now = {(u["id"], u["uid"], u["type"], u["owner"]) for u in g.units(pid) if u["owner"] == 3 - seat}
            test(f"p{seat}-other-units-unchanged", other_units == other_now, f"before {other_units}, after {other_now}")
            if not engine:
                continue
            eid = engine["id"]
            engines[seat] = eid
            def crew():
                with open(f"/proc/{pid}/mem", "rb") as mem:
                    mem.seek(g.UNITS + eid * g.UNIT_SIZE + g.U_CREW)
                    return struct.unpack("<h", mem.read(2))[0]
            for _ in range(5):
                if crew() == 2:
                    break
                _turn(players, 200)
            own_stock0, other_stock0 = me.state()["stock"].copy(), other.state()["stock"].copy()
            other_units0 = {(u["id"], u["uid"], u["type"], u["owner"]) for u in g.units(pid) if u["owner"] == 3 - seat}
            isolation = _isolation_snapshot(players, seat)
            me.unman(eid)
            out = _turn(players, 200)[seat - 1]
            _assert_isolation(test, f"p{seat}-unman", isolation, _isolation_snapshot(players, seat))
            test(f"p{seat}-unman-ok", res(out).get("ok") is True, str(res(out)))
            test(f"p{seat}-unmanned", crew() == 0, f"crew {crew()}")
            own_stock1, other_stock1 = me.state()["stock"], other.state()["stock"]
            other_units1 = {(u["id"], u["uid"], u["type"], u["owner"]) for u in g.units(pid) if u["owner"] == 3 - seat}
            test(f"p{seat}-unman-stock-unchanged", own_stock0 == own_stock1 and other_stock0 == other_stock1,
                 f"own {own_stock0} -> {own_stock1}; other {other_stock0} -> {other_stock1}")
            test(f"p{seat}-unman-other-units-unchanged", other_units0 == other_units1, f"{other_units0} -> {other_units1}")
            own_before, other_before = me.state()["stock"].copy(), other.state()["stock"].copy()
            other_units = {(u["id"], u["uid"], u["type"], u["owner"]) for u in g.units(pid) if u["owner"] == 3 - seat}
            isolation = _isolation_snapshot(players, seat)
            me.man(eng[seat][:2], eid)
            out = _turn(players, 200)[seat - 1]
            _assert_isolation(test, f"p{seat}-man", isolation, _isolation_snapshot(players, seat))
            test(f"p{seat}-man-ok", res(out).get("ok") is True, str(res(out)))
            for _ in range(5):
                if crew() == 2:
                    break
                _turn(players, 200)
            test(f"p{seat}-man-crew", crew() == 2, f"engine {eid}, crew {crew()}")
            test(f"p{seat}-man-stock-unchanged", me.state()["stock"] == own_before and other.state()["stock"] == other_before,
                 f"own {own_before} -> {me.state()['stock']}; other {other_before} -> {other.state()['stock']}")
            other_now = {(u["id"], u["uid"], u["type"], u["owner"]) for u in g.units(pid) if u["owner"] == 3 - seat}
            test(f"p{seat}-man-other-units-unchanged", other_now == other_units, f"{other_units} -> {other_now}")
            lord = next((u["id"] for u in g.units(pid) if u["owner"] == seat and u["type"] == 55), None)
            if lord is None:
                test(f"p{seat}-non-engineer-refused", False, "no lord")
            else:
                isolation = _isolation_snapshot(players, seat)
                me.man([lord], eid)
                out = _turn(players, 200)[seat - 1]
                _assert_isolation(test, f"p{seat}-non-engineer", isolation, _isolation_snapshot(players, seat))
                test(f"p{seat}-non-engineer-refused", refused(res(out)), str(res(out)))
        for seat in (2, 1):
            enemy_engine = engines.get(3 - seat)
            if enemy_engine is None:
                test(f"p{seat}-enemy-engine-refused", False, "enemy engine was not built")
                continue
            isolation = _isolation_snapshot(players, seat)
            players[seat - 1].unman(enemy_engine)
            out = _turn(players, 200)[seat - 1]
            _assert_isolation(test, f"p{seat}-enemy-engine", isolation, _isolation_snapshot(players, seat))
            test(f"p{seat}-enemy-engine-refused", refused(res(out)), str(res(out)))
        test("same-catapult-charge", drops.get(1) == drops.get(2) == price and price > 0, f"drops {drops}, cost {price}")
        _assert_poor_catapult_refusal(players, test, keeps)
    _run("MVM-SIEGE-SLICE", check, "mvm-ltn-v3")


def cmd_mvm_siege_assault(a):
    """Exercise both assault commands in each direction in a single referee match."""
    import struct
    import real_game as g
    from mvm_more_smokes import _run, _turn
    from mvm_castle_smoke import (settle, supply, place_each, free_line, keep,
                                  res, refused, wall_at, site, BT5)

    def check(players, test):
        settle(players)
        keeps = supply(players, ("engineers_guild", "tunnelers_guild"), test)
        place_each(players, ["engineers_guild", "tunnelers_guild"], keeps, test)
        walls = {}
        for seat in (1, 2):
            k = keeps[seat - 1]
            # Keep the path helper's ten-tile search free of other walls so
            # the clicked tile is the only possible wall target nearby.
            terrain = g.Terrain(g.game_pid())
            candidates = []
            for dy in range(12, 45):
                for dx in range(-30, 31):
                    x, y = k["x"] + dx, k["y"] + dy
                    i = terrain.tile(x, y)
                    rival = keeps[2 - seat]
                    if (i is None or not terrain.free(i) or
                            (x-k["x"])**2 + (y-k["y"])**2 >
                            (x-rival["x"])**2 + (y-rival["y"])**2):
                        continue
                    neighbours = [terrain.tile(x + ox, y + oy)
                                  for ox in range(-10, 11) for oy in range(-10, 11)]
                    if all(j is not None and not (terrain.logic[j] & g.L_WALL)
                           for j in neighbours):
                        candidates.append((x, y))
                if candidates:
                    break
            # Facing the middle: the game takes a tunnel entrance only within ~64 tiles of an enemy wall (assault-2.log
            # probe), so the other seat's own-half tunnel needs this wall on the middle side.
            candidates.sort(key=lambda c: (c[0]-rival["x"])**2 + (c[1]-rival["y"])**2)
            test(f"p{seat}-isolated-wall-site", bool(candidates), str(candidates[:1]))
            if not candidates:
                return
            walls[seat] = (candidates[0], candidates[0])
            players[seat - 1].build_wall(*walls[seat][0], *walls[seat][1], kind="wall")
            players[seat - 1].recruit("laddermen", 2)
            players[seat - 1].recruit("tunneler", 2)
        outs = _turn(players, 200)
        for seat in (1, 2):
            test(f"p{seat}-setup-orders", all(res(outs[seat - 1], i).get("ok") is True for i in range(3)), str(outs[seat - 1]))
            mid = walls[seat][0]
            test(f"p{seat}-wall-owner", wall_at(mid)[0] and wall_at(mid)[2] == seat, str(wall_at(mid)))
        for _ in range(4):
            _turn(players, 200)
        pid = g.game_pid()
        units = g.units(pid)
        ids = {seat: {kind: [u["id"] for u in units if u["owner"] == seat and u["type"] == g.UNIT_TYPE[kind]]
                      for kind in ("laddermen", "tunneler")} for seat in (1, 2)}
        for seat in (1, 2):
            test(f"p{seat}-assault-units", all(ids[seat][kind] for kind in ids[seat]), str(ids[seat]))
        if not all(ids[seat][kind] for seat in (1, 2) for kind in ids[seat]):
            return

        def task(uid):
            return struct.unpack("<h", g.read_bytes(pid, g.UNITS + uid * g.UNIT_SIZE + 0x2C0, 2))[0]

        def target_tile(unit):
            # Handler 0x5296bb stores the path helper's chosen tile here.
            if unit is None:
                return None
            return struct.unpack("<i", g.read_bytes(pid, g.UNITS + unit["id"] * g.UNIT_SIZE + 0x3A8, 4))[0]

        for seat in (2, 1):
            me, other = players[seat - 1], players[2 - seat]
            own = walls[seat][0]
            enemy = walls[3 - seat][0]
            before = _isolation_snapshot(players, seat)
            me.set_ladder(ids[seat]["laddermen"][:1], *enemy)
            out = _turn(players, 200)[seat - 1]
            after = _isolation_snapshot(players, seat)
            _assert_isolation(test, f"p{seat}-ladder", before, after)
            test(f"p{seat}-ladder-ok", res(out).get("ok") is True, str(res(out)))
            before = _isolation_snapshot(players, seat)
            me.set_ladder(ids[seat]["laddermen"][:1], *own)
            refusal = _turn(players, 200)[seat - 1]
            after = _isolation_snapshot(players, seat)
            _assert_isolation(test, f"p{seat}-ladder-refusal", before, after)
            test(f"p{seat}-ladder-own-wall-refused", refused(res(refusal)), str(res(refusal)))
            ladder = next((u for u in g.units(pid) if u["id"] == ids[seat]["laddermen"][0]), None)
            state = task(ladder["id"]) if ladder else None
            for _ in range(20):
                if state == 3:
                    break
                _turn(players, 200)
                ladder = next((u for u in g.units(pid) if u["id"] == ids[seat]["laddermen"][0]), None)
                state = task(ladder["id"]) if ladder else None
            target = target_tile(ladder)
            expected = g.Terrain(pid).tile(*enemy)
            wall = wall_at(enemy)
            test(f"p{seat}-ladder-order", ladder is not None and ladder["owner"] == seat and state == 3,
                 f"unit={ladder}, task={state}")
            test(f"p{seat}-ladder-target", target == expected and wall[0] and wall[2] == 3 - seat,
                 f"clicked={enemy}, expected tile={expected}, chosen tile={target}, wall={wall}")

            # The public find_sites API does not offer tunnels. Use the game's
            # placement diagnostic for free candidates, within the referee half.
            terrain = g.Terrain(pid)
            home, enemy_keep = keeps[seat - 1], keeps[2 - seat]
            def own_half(x, y):
                return ((x-home["x"])**2 + (y-home["y"])**2 <=
                        (x-enemy_keep["x"])**2 + (y-enemy_keep["y"])**2)
            # 40% of the way to the enemy keep: in the own half and within the game's tunnel reach of the enemy's wall.
            candidates = terrain.find_sites("tunnel", limit=50,
                                            near=(home["x"] + (enemy_keep["x"] - home["x"]) * 2 // 5,
                                                  home["y"] + (enemy_keep["y"] - home["y"]) * 2 // 5 + 6),
                                            probe_limit=None)
            spot = next(((c["x"], c["y"]) for c in candidates
                         if all(own_half(c["x"] + dx, c["y"] + dy)
                                for dx in (0, 2) for dy in (0, 2))
                         and g.game_refuses("tunnel", c["x"], c["y"], pid, player=seat) is None), None)
            test(f"p{seat}-tunnel-site", spot is not None, str(spot))
            if spot is None:
                # Why: the game's reason along the keep-to-keep line, both halves (G3b: some saves refuse every spot).
                line = []
                for k in range(0, 41):
                    x = home["x"] + (enemy_keep["x"] - home["x"]) * k // 40
                    y = home["y"] + (enemy_keep["y"] - home["y"]) * k // 40 + 6
                    if terrain.tile(x, y) is not None:
                        line.append((x, y, own_half(x, y), g.game_refuses("tunnel", x, y, pid, player=seat)))
                print(f"MVM-SIEGE-ASSAULT p{seat}-tunnel-probe candidates={len(candidates)} line={line}", flush=True)
                continue
            prior = g.Terrain(pid).building[g.Terrain(pid).tile(*spot)]
            before = _isolation_snapshot(players, seat)
            me.dig_tunnel(ids[seat]["tunneler"][:1], *spot)
            out = _turn(players, 200)[seat - 1]
            after = _isolation_snapshot(players, seat)
            _assert_isolation(test, f"p{seat}-tunnel", before, after)
            test(f"p{seat}-tunnel-ok", res(out).get("ok") is True, str(res(out)))
            before = _isolation_snapshot(players, seat)
            me.dig_tunnel(ids[seat]["laddermen"][:1], *spot)
            refusal = _turn(players, 200)[seat - 1]
            after = _isolation_snapshot(players, seat)
            _assert_isolation(test, f"p{seat}-tunnel-wrong-unit", before, after)
            test(f"p{seat}-tunnel-wrong-unit-refused", refused(res(refusal)), str(res(refusal)))
            before = _isolation_snapshot(players, seat)
            me.dig_tunnel(ids[seat]["tunneler"][:1], keeps[2 - seat]["x"], keeps[2 - seat]["y"])
            refusal = _turn(players, 200)[seat - 1]
            after = _isolation_snapshot(players, seat)
            _assert_isolation(test, f"p{seat}-tunnel-enemy-half", before, after)
            test(f"p{seat}-tunnel-enemy-half-refused", refused(res(refusal), "own half"), str(res(refusal)))
            terrain_after = g.Terrain(pid)
            bid = terrain_after.building[terrain_after.tile(*spot)]
            record = None
            if bid > 0:
                record = struct.unpack("<hhhi", g.read_bytes(pid, g.BUILDINGS_BASE + bid * g.BUILDING_SIZE + g.B_TYPE, 10))
            test(f"p{seat}-tunnel-owner", bid > 0 and bid != prior and record is not None and record[0] == 85 and record[2] == seat,
                 f"tile {spot}: previous={prior}, building={bid}, type/field/owner/uid={record}")
    _run("MVM-SIEGE-ASSAULT", check, "mvm-ltn-v3")


import struct
import real_game as g
from mvm_more_smokes import _run, _turn, _refused
from mvm_castle_smoke import keep, site, settle, res

def _u16(addr):
    return struct.unpack("<H", g.read_bytes(g.game_pid(), addr, 2))[0]


def _product(bid):
    """The workshop's next product, building +0x290 (GCT 33; econ_smoke WORKSHOP reads the same field)."""
    return _u16(g.BUILDINGS_BASE + bid * g.BUILDING_SIZE + 0x290)


def _sleep(seat):
    return g.read_bytes(g.game_pid(), g.ASLEEP + g.STRIDE * (seat - 1) + g.BT_OF["fletcher"], 1)[0]


def _ban(seat):
    return _u16(g.FOOD_BANNED + g.STRIDE * (seat - 1) + 2 * g.FOOD_SLOT["bread"])


ENGINE_TYPES = set(g.ENGINE_NAMES) | set(g.MOUNTED_ENGINES)


def _churn(kind):
    """Only soldiers, engineers, laddermen, tunnelers, the lord and siege engines are compared: peasants and workers take
    jobs, switch job type or leave, cows (51) are born, and other town units (57, 62) come and go on their own every turn
    (mvm-siege-crew.log, mvm-econ-controls-2.log, mvm-econ-reports-2.log)."""
    return kind not in g.UNIT_NAMES and kind not in ENGINE_TYPES


def _isolation_snapshot(players, seat, eaten=()):
    """Capture the opponent immediately at a single-actor turn boundary. `eaten`: goods the opponent uses up on its own
    (a working fletcher takes wood, the town eats bread), left out of the stock comparison."""
    pid = g.game_pid()
    opponent = 3 - seat
    offset = g.STRIDE * (opponent - 1)
    units = []
    for unit in g.units(pid):
        if unit["owner"] == opponent and not _churn(unit["type"]):
            # Identity and hp only: peasants and type-57 units walk and change task on their own every turn (slice1.log),
            # so x/y/task differ without any command. A command landing on the wrong seat shows in the owner/crew/stock asserts.
            units.append(tuple(unit[key] for key in ("id", "uid", "type", "owner", "hp")))
    return {
        "stock": {k: v for k, v in players[opponent - 1].state()["stock"].items() if k not in eaten},
        "units": sorted(units),
        "sleep-flags": g.read_bytes(pid, g.ASLEEP + offset, 91),
        "last-weapon": g.i32(pid, g.LAST_WEAPON + offset),
        "food-flags": g.read_bytes(pid, g.FOOD_BANNED + offset, 8),
        "cows": g.i32(pid, g.COWS + offset),
    }


def _assert_isolation(test, name, before, after):
    for field in before:
        if field == "cows":  # the opponent's dairy breeds; a wrongly routed throw would lower the count
            test(f"{name}-other-cows-not-taken", after[field] >= before[field], f"{before[field]} -> {after[field]}")
            continue
        test(f"{name}-other-{field}-unchanged", before[field] == after[field],
             f"{before[field]} -> {after[field]}")


# The other seat's own fletcher takes wood and its town eats a loaf from the granary each turn (econ-controls-3.log).
EATEN = ("wood", "bread")


def cmd_mvm_econ_controls(a):
    def check(players, test):
        settle(players)
        for name, dy in (("fletcher", 10), ("granary", -10)):  # the granary's panel has the food toggles
            for p in players:
                k = keep(p.state())
                xy = site(p, name, (k["x"], k["y"] + dy))
                if xy is None:
                    test(f"{name}-site", False, str(k)); return
                p.build(name, *xy)
            outs = _turn(players, 200)
            for seat in (1, 2):
                test(f"p{seat}-{name}-build", res(outs[seat-1]).get("ok") is True, str(outs[seat-1]))
        settle(players)  # the starting food moves into the new granary
        workshops = [next((b for b in p.state()["buildings"] if b["type"] == "fletcher"), None) for p in players]
        if not all(workshops):
            test("both-fletchers-exist", False, str(workshops)); return
        for seat in (2, 1):
            me, enemy = players[seat-1], 3-seat
            own, foreign = workshops[seat-1], workshops[enemy-1]
            test(f"p{seat}-workshop-owner", any(b["id"] == own["id"] and b["owner"] == seat for b in g.buildings(g.game_pid(), g.Terrain(g.game_pid()))), str(own))
            before = (_product(own["id"]), _product(foreign["id"]))
            # Choose the other product, regardless of the initial workshop default.
            weapon = "crossbows" if before[0] != g.GOODS["crossbows"] else "bows"
            isolation = _isolation_snapshot(players, seat, EATEN)
            me.set_workshop_product(own["id"], weapon)
            results = _turn(players, 200)[seat-1]
            isolation_after = _isolation_snapshot(players, seat, EATEN)
            after = (_product(own["id"]), _product(foreign["id"]))
            _assert_isolation(test, f"p{seat}-product", isolation, isolation_after)
            test(f"p{seat}-product-command", res(results, 0).get("ok") is True, str(results))
            test(f"p{seat}-product-changed", after[0] == g.GOODS[weapon] and after[0] != before[0], f"{before} -> {after}; {weapon}")
            test(f"p{seat}-product-other-unchanged", after[1] == before[1], f"{before} -> {after}")
            isolation = _isolation_snapshot(players, seat, EATEN)
            me.set_workshop_product(foreign["id"], weapon)
            refused = _turn(players, 200)[seat-1]
            isolation_after = _isolation_snapshot(players, seat, EATEN)
            _assert_isolation(test, f"p{seat}-product-refused", isolation, isolation_after)
            test(f"p{seat}-product-enemy-refused", res(refused).get("ok") is False, str(res(refused)))
            before = (_sleep(seat), _sleep(enemy))
            isolation = _isolation_snapshot(players, seat, EATEN)
            me.set_building_active(own["id"], bool(before[0]))
            results = _turn(players, 200)[seat-1]
            isolation_after = _isolation_snapshot(players, seat, EATEN)
            after = (_sleep(seat), _sleep(enemy))
            _assert_isolation(test, f"p{seat}-sleep", isolation, isolation_after)
            test(f"p{seat}-sleep-command", res(results, 0).get("ok") is True, str(results))
            test(f"p{seat}-sleep-changed", bool(after[0]) != bool(before[0]), f"{before} -> {after}")
            test(f"p{seat}-sleep-other-unchanged", after[1] == before[1], f"{before} -> {after}")
            isolation = _isolation_snapshot(players, seat, EATEN)
            me.set_building_active(foreign["id"], False)
            refused = _turn(players, 200)[seat-1]
            isolation_after = _isolation_snapshot(players, seat, EATEN)
            _assert_isolation(test, f"p{seat}-sleep-refused", isolation, isolation_after)
            test(f"p{seat}-sleep-enemy-refused", res(refused).get("ok") is False, str(res(refused)))
            before = (_ban(seat), _ban(enemy))
            isolation = _isolation_snapshot(players, seat, EATEN)
            me.set_food_allowed("bread", bool(before[0]))
            results = _turn(players, 200)[seat-1]
            isolation_after = _isolation_snapshot(players, seat, EATEN)
            after = (_ban(seat), _ban(enemy))
            _assert_isolation(test, f"p{seat}-food", isolation, isolation_after)
            test(f"p{seat}-food-command", res(results, 0).get("ok") is True, str(results))
            test(f"p{seat}-food-changed", bool(after[0]) != bool(before[0]), f"{before} -> {after}")
            test(f"p{seat}-food-other-unchanged", after[1] == before[1], f"{before} -> {after}")
    _run("MVM-ECON-CONTROLS", check, "mvm-ltn-v3")


def cmd_mvm_econ_reports(a):
    import collections
    def check(players, test):
        settle(players)
        # Equip both seats identically, then buy goods and recruit for seat 2 only.
        keeps = supply(players, ("fletcher", "engineers_guild", "granary"), test)
        place_each(players, ["fletcher", "engineers_guild", "granary"], keeps, test)
        settle(players)  # the starting food moves into the new granary (bread +9 for the other seat, reports-2.log)
        before = [dict(p.state()["stock"]) for p in players]
        isolated = _isolation_snapshot(players, 2, EATEN)
        players[1].trade("stone", 25)
        out = _turn(players, 200)[1]
        _assert_isolation(test, "p2-trade", isolated, _isolation_snapshot(players, 2, EATEN))
        after = [dict(p.state()["stock"]) for p in players]
        test("p2-goods-buy-accepted", res(out).get("ok") is True, str(out))
        test("p2-goods-diverged", after[1]["stone"] > before[1]["stone"] and after[1]["stone"] != after[0]["stone"], f"{before} -> {after}")
        test("p2-buy-other-stone-unchanged", before[0]["stone"] == after[0]["stone"], f"{before[0]} -> {after[0]}")
        troop_ids = lambda seat: {u["id"] for u in g.units(g.game_pid()) if u["owner"] == seat and u["type"] == g.UNIT_TYPE["engineer"]}
        before_ids = [troop_ids(n) for n in (1, 2)]
        isolated = _isolation_snapshot(players, 2, EATEN)
        players[1].recruit("engineer", 3)
        out = _turn(players, 200)[1]
        _assert_isolation(test, "p2-recruit", isolated, _isolation_snapshot(players, 2, EATEN))
        for _ in range(3):
            _turn(players, 200)
        after_ids = [troop_ids(n) for n in (1, 2)]
        test("p2-recruit-accepted", res(out).get("ok") is True, str(out))
        test("p2-engineers-diverged", len(after_ids[1] - before_ids[1]) == 3 and len(after_ids[1]) != len(after_ids[0]), f"{before_ids} -> {after_ids}")
        test("p2-recruit-other-unchanged", after_ids[0] == before_ids[0], f"{before_ids[0]} -> {after_ids[0]}")
        # Give the records different tax/ration settings before reading pages.
        isolated = _isolation_snapshot(players, 2, EATEN)
        players[1].set_tax(2)
        players[1].set_rations("half")
        result = _turn(players, 200)[1]
        _assert_isolation(test, "p2-tax-rations", isolated, _isolation_snapshot(players, 2, EATEN))
        test("p2-divergence-commands", all(res(result, i).get("ok") is True for i in (0, 1)), str(result))
        snapshots = {}
        records = {}
        for seat in (2, 1):
            me, enemy = players[seat-1], players[2-seat]
            buildings = me.state()["buildings"]
            pid = g.game_pid()
            rec = lambda off: g.i32(pid, g.PLAYER + g.STRIDE * (seat-1) + off)
            for kind in ("keep", "granary"):
                b = next((x for x in buildings if x["type"] == kind), None)
                if b is None:
                    test(f"p{seat}-{kind}-exists", False, str(buildings)); continue
                isolated = _isolation_snapshot(players, seat, EATEN)
                panel = me.building_info(b["id"])
                _assert_isolation(test, f"p{seat}-{kind}-panel", isolated, _isolation_snapshot(players, seat, EATEN))
                expected = {"peasants": rec(0x2180), "tax": rec(0x14)-3} if kind == "keep" else {"food_units": rec(0x209c), "food_types_eaten": rec(0x20a8)}
                test(f"p{seat}-{kind}-record", all(panel.get(k) == v for k,v in expected.items()), f"panel={panel}; record={expected}")
            workshop = next((b for b in buildings if b["type"] == "fletcher"), None)
            if workshop is None:
                test(f"p{seat}-workshop-exists", False, str(buildings))
            else:
                isolated = _isolation_snapshot(players, seat, EATEN)
                panel = me.building_info(workshop["id"])
                _assert_isolation(test, f"p{seat}-workshop-panel", isolated, _isolation_snapshot(players, seat, EATEN))
                base = g.BUILDINGS_BASE - 0x14 + workshop["id"] * g.BUILDING_SIZE
                states = [struct.unpack("<h", g.read_bytes(pid, base + off, 2))[0] for off in (0x2a2, 0x2a4)]
                # Independently check text IDs via the game's text table; no panel
                # status expected if neither record state has a mapped line.
                def game_text(group, index):
                    ptr = g.game_call(g.GAME_TEXT, g.GAME_TEXT_THIS, group, index, pid=pid) & 0xffffffff
                    return g.read_bytes(pid, ptr, 200).split(b"\0")[0].decode("latin-1") if ptr else None
                expected_status = [f"{game_text(0x21, label)} {game_text(0x21, table[state])}" for label, table, state in zip((3, 4), (g.WORKSHOP_LINE1, g.WORKSHOP_LINE2), states) if state in table]
                test(f"p{seat}-workshop-panel", panel.get("id") == workshop["id"] and panel.get("type") == "fletcher" and panel.get("status", []) == expected_status, f"panel={panel}; states={states}; expected={expected_status}")
            foreign = keep(enemy.state())
            isolated = _isolation_snapshot(players, seat, EATEN)
            error = _refused(lambda: me.building_info(foreign["id"]))
            _assert_isolation(test, f"p{seat}-enemy-panel-refusal", isolated, _isolation_snapshot(players, seat, EATEN))
            test(f"p{seat}-enemy-panel-refused", bool(error), error)
            # No simulation turn occurs between snapshots: reports must not alter
            # the other seat's stock, unit identities, or control flags.
            def other_snapshot():
                other = 3-seat
                return ({name: g.i32(pid, g.STOCK + g.STRIDE*(other-1) + 4*idx) for name, idx in g.GOODS.items()},
                        {(u["id"], u["type"], u["hp"]) for u in g.units(pid) if u["owner"] == other},
                        g.read_bytes(pid, g.ASLEEP + g.STRIDE*(other-1), 256),
                        g.read_bytes(pid, g.FOOD_BANNED + g.STRIDE*(other-1), 8))
            before_read = other_snapshot()
            pages = {}
            for name in g.REPORT_PAGES:
                isolated = _isolation_snapshot(players, seat, EATEN)
                pages[name] = me.report(name)
                _assert_isolation(test, f"p{seat}-{name}-report", isolated, _isolation_snapshot(players, seat, EATEN))
            after_read = other_snapshot()
            test(f"p{seat}-reports-other-unchanged", before_read == after_read, f"before={before_read}; after={after_read}")
            snapshots[seat] = pages
            records[seat] = {}
            direct_stock = lambda name: g.i32(pid, g.STOCK + g.STRIDE * (seat-1) + 4 * g.GOODS[name])
            for page, names in (("food", ("meat", "cheese", "bread", "apples")), ("stores", g.STORE_GOODS), ("weapons", g.WEAPON_GOODS)):
                expected = {name: direct_stock(name) for name in names}
                records[seat][page] = expected
                test(f"p{seat}-{page}-record", pages[page] == expected, f"page={pages[page]}; record={expected}")
            expected = {"good_things": rec(0x212c), "bad_things": rec(0x2130), "popularity_effect": rec(0x2134), "efficiency_pct": rec(0x211c)}
            if abs(rec(0x2134)) < 5:
                expected["next_level_in"] = rec(0x2138)
            records[seat]["fear"] = expected
            test(f"p{seat}-fear-record", pages["fear"] == expected, f"page={pages['fear']}; record={expected}")
            blessed = rec(0x240)
            expected = {"priests": rec(0x2298), "blessed_pct": blessed, "popularity_effect": g.RELIGION_POP(blessed) // 25}
            if blessed < 95:
                expected["next_level_at"] = next(n for n in (25, 50, 75, 100) if blessed < n)
            records[seat]["religion"] = expected
            test(f"p{seat}-religion-record", pages["religion"] == expected, f"page={pages['religion']}; record={expected}")
            # Reconstruct all popularity lines from record fields, not the report helper.
            gated = rec(0x2180) != 0
            food = (-200 if rec(0x20a0) == 0 else {0: -200, 1: -100, 2: 0, 3: 100, 4: 200}.get(rec(0x218c), 0)) + {2: 25, 3: 50, 4: 75}.get(rec(0x20a8), 0)
            tax = 25 if rec(0x14) < 3 and rec(0x50c) <= 0 else g.TAX_POP[min(max(rec(0x2188), 0), 11)]
            crowd = rec(0x80)
            crowding = 0 if crowd <= 100 else -50 * min((crowd - 81) // 20, 5)
            religion = g.RELIGION_POP(blessed) + 25 * bool(rec(0x28c)) + 50 * bool(rec(0x290))
            ale_pct = g.game_call(g.ALE_COVERAGE, g.GAME_CORE, seat, pid=pid)
            raw = {"food": food if gated else 0, "tax": tax if gated else 0, "crowding": crowding if gated else 0,
                   "fear_factor": 25 * rec(0x2134), "religion": religion,
                   "ale_coverage": 0 if ale_pct < 25 else 50 * min(ale_pct // 25, 4)}
            for index, off in enumerate((0x2318, 0x231a, 0x2310, 0x2312, 0x2314, 0x2316)):
                value = struct.unpack("<h", g.read_bytes(pid, g.PLAYER + g.STRIDE * (seat-1) + off, 2))[0]
                if value:
                    raw[f"event_{index}"] = value
            if rec(0x2228):
                raw["event_flag"] = 400
            expected = {key: g._pop_drawn(value) for key, value in raw.items()}
            expected["coming_month"] = g._pop_drawn(sum(raw.values()))
            records[seat]["popularity"] = expected
            test(f"p{seat}-popularity-record", pages["popularity"] == expected, f"page={pages['popularity']}; record={expected}")
            expected = 5 * rec(0x2134)
            names = {**g.UNIT_NAMES, **g.ENGINE_NAMES, **g.MOUNTED_ENGINES}
            troops = collections.Counter(names[u["type"]] for u in g.units(pid) if u["owner"] == seat and u["hp"] > 0 and u["type"] in g.ARMY_PAGE_TYPES and u["type"] in names and names[u["type"]] not in ("lord", "peasant"))
            records[seat]["army"] = {"fear_bonus": expected, "troops": dict(troops)}
            test(f"p{seat}-army-record", pages["army"] == records[seat]["army"], f"page={pages['army']}; fear bonus={expected}; troops={dict(troops)}")
            n = min(g.i32(pid, g.POP_MONTHS), 300)
            raw = g.read_bytes(pid, g.POP_HISTORY + seat * 0x258, 2*n) if n else b""
            expected = list(struct.unpack(f"<{n}h", raw))
            records[seat]["population"] = {"history": expected}
            test(f"p{seat}-population-record", pages["population"] == records[seat]["population"], f"page={pages['population']}; record={expected}")
            expected = [{"player": n, "gold": max(0, g.i32(pid, g.PLAYER + g.STRIDE * (n-1) + 0x50c)), "troops": g.i32(pid, g.PLAYER + g.STRIDE * (n-1) + 0x53c)} for n in range(1, 9) if g.read_bytes(pid, g.MERIT_ACTIVE + n, 1)[0]]
            records[seat]["merit"] = {"lords": expected}
            test(f"p{seat}-merit-record", pages["merit"] == records[seat]["merit"], f"page={pages['merit']}; record={expected}")
        for page in g.REPORT_PAGES:
            different = records[1][page] != records[2][page]
            test(f"{page}-record-difference-reflected", not different or snapshots[1][page] != snapshots[2][page],
                 f"record differs={different}; p1={snapshots[1][page]}; p2={snapshots[2][page]}")
        test("tax-record-diverged", g.i32(g.game_pid(), g.PLAYER + 0x14) != g.i32(g.game_pid(), g.PLAYER + g.STRIDE + 0x14), "seat 2 tax changed")
        test("popularity-page-diverged", snapshots[1]["popularity"] != snapshots[2]["popularity"], str(snapshots))
        test("stores-page-diverged", snapshots[1]["stores"] != snapshots[2]["stores"], f"{snapshots[1]['stores']} vs {snapshots[2]['stores']}")
        test("army-page-diverged", snapshots[1]["army"]["troops"] != snapshots[2]["army"]["troops"], f"{snapshots[1]['army']} vs {snapshots[2]['army']}")
    _run("MVM-ECON-REPORTS", check, "mvm-ltn-v3")

from mvm_castle_smoke import run_both, supply, place_each

def _short(uid, offset):
    return struct.unpack("<H", g.read_bytes(g.game_pid(), g.UNITS + uid * g.UNIT_SIZE + offset, 2))[0]


def _units(seat, kind):
    return [u for u in g.units(g.game_pid()) if u["owner"] == seat and u["type"] == kind]


def _stock(p):
    return dict(p.state()["stock"])


def _snapshot_other(players, seat):
    return _stock(players[2 - seat]), {u["id"] for u in g.units(g.game_pid()) if u["owner"] == 3 - seat}


def _compare_other(test, name, before, after):
    test(name + "-other-stock", before[0] == after[0], f"{before[0]} -> {after[0]}")
    test(name + "-other-units", before[1] == after[1], f"{before[1]} -> {after[1]}")


def _prepare(players, test, buildings):
    settle(players)
    keeps = supply(players, tuple(buildings), test)
    place_each(players, list(buildings), keeps, test)
    for seat in (1, 2):
        players[seat - 1].recruit("engineer", 4)
        out = _turn(players, 200)[seat - 1]
        test(f"p{seat}-engineers-recruit", res(out).get("ok") is True, str(res(out)))
    for _ in range(4):
        _turn(players, 200)
    return keeps


def _place_engine(players, test, seat, name, keep_):
    me = players[seat - 1]
    engineers = _units(seat, g.UNIT_TYPE["engineer"])
    if not engineers:
        test(f"p{seat}-{name}-engineers", False, str(engineers))
        return None
    spots = me.find_sites(name, limit=1, near=[keep_["x"] - 12, keep_["y"] + 8])
    if not spots:
        test(f"p{seat}-{name}-site", False, str(spots))
        return None
    xy = (spots[0]["x"], spots[0]["y"])
    kind = g.SIEGE_ENGINES[name][2]
    before = {u["id"] for u in _units(seat, kind)}
    own0, other0 = _stock(me), _snapshot_other(players, seat)
    isolation = _isolation_snapshot(players, seat)
    me.build_siege([u["id"] for u in engineers], name, *xy)
    out = _turn(players, 200)[seat - 1]
    _assert_isolation(test, f"p{seat}-{name}-build", isolation, _isolation_snapshot(players, seat))
    test(f"p{seat}-{name}-accepted", res(out).get("ok") is True, str(res(out)))
    own1, other1 = _stock(me), _snapshot_other(players, seat)
    terrain = g.Terrain(g.game_pid())
    tile = terrain.tile(*xy)
    bid = terrain.building[tile]
    # A tent's BuildingType is the engine's own (SIEGE_ENGINES[name][1]: catapult 80, live engines log). Read the record.
    if bid > 0:
        address = g.BUILDINGS_BASE + bid * g.BUILDING_SIZE
        tent_type = struct.unpack("<h", g.read_bytes(g.game_pid(), address + g.B_TYPE, 2))[0]
        tent_owner = struct.unpack("<h", g.read_bytes(g.game_pid(), address + g.B_TYPE + 4, 2))[0]
    else:
        tent_type, tent_owner = None, None
    bt = g.SIEGE_ENGINES[name][1]
    test(f"p{seat}-{name}-tent-owner", (tent_type, tent_owner) == (bt, seat),
         f"building {bid}: type={tent_type} (want {bt}), owner={tent_owner}")
    cost = g.i32(g.game_pid(), g.COSTS + bt * 20 + 16)
    test(f"p{seat}-{name}-gold", own0["gold"] - own1["gold"] == cost, f"{own0['gold']} -> {own1['gold']}, cost {cost}")
    _compare_other(test, f"p{seat}-{name}", other0, other1)
    spawned = [u for u in _units(seat, kind) if u["id"] not in before]
    for _ in range(5):
        if spawned:
            break
        _turn(players, 200)
        spawned = [u for u in _units(seat, kind) if u["id"] not in before]
    test(f"p{seat}-{name}-owner", len(spawned) == 1, str(spawned))
    return spawned[0]["id"] if len(spawned) == 1 else None


def cmd_mvm_siege_engines(a):
    def mobile(name):
        def check(players, test):
            keeps = _prepare(players, test, ("engineers_guild",))
            for seat in (2, 1):
                uid = _place_engine(players, test, seat, name, keeps[seat - 1])
                # Builders become crew; release them before the next build.
                if uid is not None and _short(uid, g.U_CREW) > 0:
                    isolation = _isolation_snapshot(players, seat)
                    players[seat - 1].unman(uid)
                    out = _turn(players, 200)[seat - 1]
                    _assert_isolation(test, f"p{seat}-{name}-release", isolation, _isolation_snapshot(players, seat))
                    test(f"p{seat}-{name}-release-accepted", res(out).get("ok") is True, str(res(out)))
                    for _ in range(3):
                        if _short(uid, g.U_CREW) == 0:
                            break
                        _turn(players, 200)
                    test(f"p{seat}-{name}-release-crew", _short(uid, g.U_CREW) == 0, str(_short(uid, g.U_CREW)))
        return check

    def mounted(name, tower_kind):
        def check(players, test):
            _prepare(players, test, ("engineers_guild", tower_kind))
            for seat in (2, 1):
                me, other = players[seat - 1], players[2 - seat]
                tower = next(b for b in me.state()["buildings"] if b["type"] == tower_kind)
                enemy = next(b for b in other.state()["buildings"] if b["type"] == tower_kind)
                exy = (enemy["x"] + 2, enemy["y"] + 2)
                isolation = _isolation_snapshot(players, seat)
                me.build(name, *exy)
                out = _turn(players, 200)[seat - 1]
                _assert_isolation(test, f"p{seat}-{name}-enemy", isolation, _isolation_snapshot(players, seat))
                test(f"p{seat}-{name}-enemy-refused", res(out).get("ok") is False, str(res(out)))
                xy = (tower["x"] + 2, tower["y"] + 2)
                kind = g.MOUNTS[name][1]
                ids0 = {u["id"] for u in _units(seat, kind)}
                before, other0 = _stock(me), _snapshot_other(players, seat)
                isolation = _isolation_snapshot(players, seat)
                me.build(name, *xy)
                out = _turn(players, 200)[seat - 1]
                _assert_isolation(test, f"p{seat}-{name}-mount", isolation, _isolation_snapshot(players, seat))
                test(f"p{seat}-{name}-accepted", res(out).get("ok") is True, str(res(out)))
                created = [u for u in _units(seat, kind) if u["id"] not in ids0]
                test(f"p{seat}-{name}-owner", len(created) == 1, str(created))
                # re-findings-defences: mapper 210/211 -> cost row 86/87.
                bt = {"mangonel": 86, "ballista": 87}[name]
                cost = struct.unpack("<5i", g.read_bytes(g.game_pid(), g.COSTS + bt * 20, 20))
                after = _stock(me)
                expected = dict(zip(("wood", "stone", "iron", "pitch", "gold"), cost))
                actual = {key: before[key] - after[key] for key in expected}
                test(f"p{seat}-{name}-cost", actual == expected, f"paid {actual}; table {expected}")
                _compare_other(test, f"p{seat}-{name}", other0, _snapshot_other(players, seat))
        return check

    def poor(players, test):
        keeps = _prepare(players, test, ("engineers_guild",))
        _assert_poor_catapult_refusal(players, test, keeps)

    from mvm_more_smokes import _run_matches
    matches = [(name, mobile(name)) for name in g.SIEGE_ENGINES]
    matches += [(name, mounted(name, tower)) for name, tower in
                (("mangonel", "square_tower"), ("ballista", "round_tower"))]
    matches.append(("poor-catapult", poor))
    _run_matches("MVM-SIEGE-ENGINES", matches, "mvm-ltn-v3")


def cmd_mvm_siege_crew(a):
    def check(players, test):
        keeps = _prepare(players, test, ("engineers_guild", "dairy_farm"))
        ids = {seat: _place_engine(players, test, seat, "catapult", keeps[seat - 1]) for seat in (2, 1)}
        if not all(ids.values()):
            return
        for seat in (2, 1):
            me = players[seat - 1]
            uid = ids[seat]
            for command, args, field, predicate in (
                ("unman", (uid,), g.U_CREW, lambda x, y: x > 0 and y == 0),
                ("man", ([u["id"] for u in _units(seat, g.UNIT_TYPE["engineer"])], uid), g.U_CREW, lambda x, y: y > x),
                ("buy_ammo", (uid,), g.U_AMMO, lambda x, y: y - x == g.AMMO_SHOTS),
            ):
                before = _short(uid, field)
                stock0, other0 = _stock(me), _isolation_snapshot(players, seat)
                getattr(me, command)(*args)
                out = _turn(players, 200)[seat - 1]
                other1 = _isolation_snapshot(players, seat)
                stock1 = _stock(me)
                for _ in range(3 if command == "man" else 0):
                    _turn(players, 200)
                after = _short(uid, field)
                test(f"p{seat}-{command}-accepted", res(out).get("ok") is True, str(res(out)))
                test(f"p{seat}-{command}-effect", predicate(before, after), f"{before} -> {after}")
                costs = {key: stock0[key] - stock1[key] for key in ("wood", "stone", "iron", "pitch", "gold")}
                expected = {key: (g.AMMO_STONE if command == "buy_ammo" and key == "stone" else 0) for key in costs}
                test(f"p{seat}-{command}-stock-cost", costs == expected, f"paid {costs}; expected {expected}")
                _assert_isolation(test, f"p{seat}-{command}", other0, other1)
            engineers = _units(seat, g.UNIT_TYPE["engineer"])
            for command, args in (("man", ([u["id"] for u in engineers], ids[3-seat])),
                                  ("unman", (ids[3-seat],)), ("buy_ammo", (ids[3-seat],)),
                                  ("throw_cow", (ids[3-seat], keeps[2-seat]["x"], keeps[2-seat]["y"]))):
                other0 = _isolation_snapshot(players, seat)
                getattr(me, command)(*args)
                out = _turn(players, 200)[seat - 1]
                other1 = _isolation_snapshot(players, seat)
                _assert_isolation(test, f"p{seat}-{command}-refused", other0, other1)
                test(f"p{seat}-{command}-enemy-refused", res(out).get("ok") is False, str(res(out)))
            # COW smoke (real_smoke._cow_run): a spot 18 tiles from the engine, watched 400 ticks. South, clear of both
            # bases: a carcass near the seat's own stockpiles sickened its spearmen (crew2.log). The dairy breeds
            # meanwhile, so the throw is one of this seat's cow units gone and the count = before - 1 + newborns. Ammo is
            # logged: the game turns instruction 22 into a stone shot when it finds no cows (0x52887A).
            eng = next(u for u in g.units(g.game_pid()) if u["id"] == uid)
            tx, ty = eng["x"], eng["y"] + 18
            ammo0 = _short(uid, g.U_AMMO)
            stock0 = _stock(me)
            cows0 = g.i32(g.game_pid(), g.COWS + g.STRIDE * (seat - 1))
            herd0 = {u["uid"] for u in _units(seat, 51)}
            other0 = _isolation_snapshot(players, seat)
            me.throw_cow(uid, tx, ty)
            out = _turn(players, 200)[seat - 1]
            _turn(players, 200)
            other1 = _isolation_snapshot(players, seat)
            stock1 = _stock(me)
            cows1 = g.i32(g.game_pid(), g.COWS + g.STRIDE * (seat - 1))
            herd1 = {u["uid"] for u in _units(seat, 51)}
            test(f"p{seat}-cow-accepted", res(out).get("ok") is True, str(res(out)))
            costs = {key: stock0[key] - stock1[key] for key in ("wood", "stone", "iron", "pitch", "gold")}
            test(f"p{seat}-cow-stock-cost", all(v == 0 for v in costs.values()), str(costs))
            gone, born = herd0 - herd1, herd1 - herd0
            test(f"p{seat}-cow-consumed", len(gone) == 1 and cows1 == cows0 - 1 + len(born),
                 f"count {cows0} -> {cows1}; cow units gone {sorted(gone)}, born {sorted(born)}; "
                 f"engine {eng} ammo {ammo0} -> {_short(uid, g.U_AMMO)}, target ({tx},{ty})")
            _assert_isolation(test, f"p{seat}-cow", other0, other1)
    run_both("MVM-SIEGE-CREW", check, "mvm-ltn-v3")
