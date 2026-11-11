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
