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
        left, top, right, _ = bot._plan["bounds"]
        terrain = g.Terrain(g.game_pid())
        owners = g.read_bytes(g.game_pid(), g.TMS + g.WALL_OWNER, g.N_TILES)
        candidates = []
        # Cut a seven-tile opening across a straight section, away from corners.
        for center in range(left + 5, right - 4):
            cells = [(x, y) for y in range(top - 3, top + 4)
                     for x in range(center - 3, center + 4)]
            indices = [terrain.tile(x, y) for x, y in cells]
            if any(i is None for i in indices):
                continue
            walls = [(xy, i) for xy, i in zip(cells, indices) if terrain.logic[i] & g.L_WALL]
            if (all(terrain.logic[terrain.tile(x, top)] & g.L_WALL
                    for x in range(center - 3, center + 4)) and
                    all((owners[i] & 7) + 1 == seat for _, i in walls) and
                    all(not terrain.building[i] and terrain.logic[i] & g.L_LAND and
                        not terrain.logic[i] & g.L_BLOCKED for i in indices)):
                candidates.append((cells, [xy for xy, _ in walls]))
        test(f"p{seat}-wall-section", bool(candidates),
             f"verified clear seven-wide top cross-sections: {len(candidates)}")
        if not candidates:
            continue
        cells, tiles = candidates[0]
        def snapshot():
            t = g.Terrain(g.game_pid())
            return [xy for xy in cells if t.logic[t.tile(*xy)] & g.L_WALL]
        print(f"MVM-CASTLE2-RING p{seat}-wall-layer-before {snapshot()}")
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
