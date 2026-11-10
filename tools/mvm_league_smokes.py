"""Live M2 referee smokes; run only with dedicated supervisor-owned names."""
import concurrent.futures
import os
import subprocess
import time
import urllib.error
import urllib.request

from mvm_match_smoke import TOKENS


def _run(label, body):
    import real_smoke as rs
    from crusader import Game
    names = [os.environ.get("BENCH_SIDE"), os.environ.get("CRUSADER_CONTAINER")]
    checks, owned = [], []

    def test(name, ok, detail):
        checks.append(bool(ok))
        print(f"{label} {name} {'PASS' if ok else 'FAIL'} {detail}", flush=True)

    def cleanup():
        while owned:
            cid = owned.pop()
            result = subprocess.run(["docker", "rm", "-f", cid], capture_output=True, text=True)
            test("cleanup", result.returncode == 0, f"exit={result.returncode}")

    def start(scenario):
        proc = subprocess.run(["docker", "run", "-d", "--name", names[0], "-p", "127.0.0.1::8000",
            "-e", f"SCENARIO={scenario}", "-e", "SEED=1", "-e", "BENCH_LOG_KEY=smoke-key",
            "-e", f"BENCH_P1_TOKEN={TOKENS[0]}", "-e", f"BENCH_P2_TOKEN={TOKENS[1]}",
            os.environ.get("BENCH_IMAGE", "crusader-base:1.41")], check=True, capture_output=True, text=True)
        cid = proc.stdout.strip()
        if not cid:
            raise RuntimeError("docker returned no container ID")
        owned.append(cid)
        os.environ["BENCH_CONTAINER_ID"] = cid
        port = subprocess.run(["docker", "port", cid, "8000"], check=True, capture_output=True, text=True).stdout.split()[0]
        url = "http://" + port
        deadline = time.monotonic() + 240
        while True:
            try:
                with urllib.request.urlopen(url + "/health", timeout=2):
                    break
            except (OSError, urllib.error.URLError):
                if time.monotonic() >= deadline:
                    raise RuntimeError("bridge health timed out")
                time.sleep(1)
        return [Game.connect(url, token=t) for t in TOKENS], rs.g.game_pid()

    try:
        if any(not n or n in {"sc", "rg", "peek8", "g5walls"} for n in names) or names[0] == names[1]:
            raise RuntimeError("set distinct dedicated BENCH_SIDE and CRUSADER_CONTAINER names")
        body(start, cleanup, test, rs)
    except Exception as exc:
        test("execution", False, repr(exc))
    finally:
        cleanup()
    ok = bool(checks) and all(checks)
    print(f"{label} {'PASS' if ok else 'FAIL'} {sum(checks)}/{len(checks)} assertions", flush=True)
    if not ok:
        raise SystemExit(1)


def _turn(players):
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(p.end_turn) for p in players]
        return [f.result() for f in futures]


def cmd_mvm_ai_seat(args):
    def body(start, cleanup, test, rs):
        from crusader import CrusaderError
        counts = {}
        for scenario in ("mvm-rush-v1-rat", "mvm-rush-v1"):
            players, pid = start(scenario)
            count = lambda: sum(b["owner"] == 2 for b in rs.g.buildings(pid, rs.g.Terrain(pid)))
            before, tick = count(), rs.g.i32(pid, rs.g.TICK)
            if scenario.endswith("-rat"):
                try:
                    players[1].set_tax(0)
                except CrusaderError as exc:
                    test("p2-refused", bool(str(exc)), str(exc))
                else:
                    test("p2-refused", False, "seat 2 command accepted")
            for _ in range(10):
                results = [players[0].end_turn()] if scenario.endswith("-rat") else _turn(players)
                if results[0].get("match_over"):
                    raise RuntimeError(f"match ended early: {results[0]}")
            after, end_tick = count(), rs.g.i32(pid, rs.g.TICK)
            test(scenario + "-ticks", end_tick > tick, f"ticks {tick} -> {end_tick}")
            counts[scenario] = (before, after)
            cleanup()
        a, b = counts["mvm-rush-v1-rat"], counts["mvm-rush-v1"]
        test("rat-builds", a[1] > a[0], f"building count {a}")
        test("ai-off-counterfactual", b[1] == b[0], f"building count {b}")
    _run("MVM-AI-SEAT", body)


def cmd_mvm_events(args):
    def body(start, cleanup, test, rs):
        import mvm_bots
        players, _ = start("mvm-rush-v1")
        bots = [mvm_bots.RushBot(1), mvm_bots.RushBot(2)]
        for _ in range(30):
            for bot, player in zip(bots, players):
                bot.step(player)
            results = _turn(players)
            for bot, result in zip(bots, results):
                bot.resolved(result)
            raw = rs.side_log()
            event_players = {e.get("player") for e in raw if e.get("kind") == "event"}
            if {1, 2} <= event_players or results[0].get("match_over"):
                break
        for i, player in enumerate(players, 1):
            events = player.events()
            test(f"p{i}-private", all(e.get("player") != 3-i for e in events), f"events={events}")
        test("raw-both-players", {1, 2} <= event_players, f"raw event players={event_players}")
    _run("MVM-EVENTS", body)


def cmd_mvm_draw(args):
    def body(start, cleanup, test, rs):
        from mvm_result_engine import decide
        players, pid = start("mvm-league-cap")
        uids = {p: rs.g.i32(pid, rs.g.LORD_UID + rs.g.STRIDE * (p-1)) for p in (1, 2)}
        for _ in range(4001):
            results = _turn(players)
            if results[0].get("match_over"):
                break
        outcome = results[0].get("match_over")
        scores = {p: rs.g.skirmish_score(pid, player=p)["score"] for p in (1, 2)}
        alive = {p: rs.g.lord_alive(pid, uids[p], player=p) for p in (1, 2)}
        gap = abs(scores[1] - scores[2])
        larger = max(abs(scores[1]), abs(scores[2]))
        expected = decide(alive, 4000, 4000, scores)
        test("cap-result", outcome == results[1].get("match_over") == expected and outcome.get("reason") == "tick cap",
             f"market-excluded scores={scores} gap={gap} 20*gap={20*gap} larger={larger} referee={outcome} expected={expected}")
    _run("MVM-DRAW", body)
