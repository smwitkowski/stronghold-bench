"""Live result smoke. Run only on the supervisor's host with isolated names."""
import concurrent.futures
import os
import subprocess
import time
import urllib.error
import urllib.request

from mvm_match_smoke import TOKENS


def cmd_mvm_result(args):
    import real_smoke as rs
    from crusader import Game, CrusaderError
    from mvm_result_engine import decide

    side, other = os.environ.get("BENCH_SIDE"), os.environ.get("CRUSADER_CONTAINER")
    if not side or not other or side == other or {side, other} & {"sc", "rg", "peek8", "g5walls"}:
        raise RuntimeError("set distinct isolated BENCH_SIDE and CRUSADER_CONTAINER")
    checks, owned = [], []
    def check(label, ok, detail):
        checks.append(bool(ok))
        print(f"MVM-RESULT {label} {'PASS' if ok else 'FAIL'} {detail}", flush=True)
    def start(scenario):
        proc = subprocess.run(["docker", "run", "-d", "--name", side, "-p", "127.0.0.1::8000",
            "-e", f"SCENARIO={scenario}", "-e", "SEED=1", "-e", "BENCH_LOG_KEY=smoke-key",
            "-e", "BENCH_TURN_TIMEOUT=180", "-e", f"BENCH_P1_TOKEN={TOKENS[0]}",
            "-e", f"BENCH_P2_TOKEN={TOKENS[1]}", os.environ.get("BENCH_IMAGE", "crusader-base:1.41")],
            check=True, capture_output=True, text=True)
        cid = proc.stdout.strip()
        if not cid:
            raise RuntimeError("docker run returned no container ID")
        owned.append(cid)
        os.environ["BENCH_CONTAINER_ID"] = cid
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
                    raise RuntimeError("bridge health timed out")
                time.sleep(1)
        return [Game.connect(url, token=token) for token in TOKENS], rs.g.game_pid()
    def cleanup():
        while owned:
            subprocess.run(["docker", "rm", "-f", owned.pop()], capture_output=True)
    def turn(players):
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            return list(pool.map(lambda p: p.end_turn(), players))
    try:
        # A market must actually be built and goods sold before comparing scores.
        players, pid = start("mvm-result-trade")
        uids = {p: rs.g.i32(pid, rs.g.LORD_UID + rs.g.STRIDE * (p-1)) for p in (1, 2)}
        initial = {p: rs.g.skirmish_score(pid, player=p) for p in (1, 2)}
        site = players[0].find_sites("market", limit=1)
        if not site:
            raise RuntimeError("no market site available")
        pos = site[0]
        players[0].build("market", pos["x"], pos["y"]) if isinstance(pos, dict) else players[0].build("market", *pos[:2])
        peer_site = players[1].find_sites("market", limit=1)
        if not peer_site:
            raise RuntimeError("no opponent market site available")
        peer_pos = peer_site[0]
        players[1].build("market", peer_pos["x"], peer_pos["y"]) if isinstance(peer_pos, dict) else players[1].build("market", *peer_pos[:2])
        first = turn(players)
        print(f"MVM-RESULT market-build outcomes={first}", flush=True)
        if not all(outcome.get("results") and outcome["results"][0].get("ok") is True for outcome in first):
            raise RuntimeError("both matching markets must be built")
        sold_attempts = 0
        result = first[0].get("match_over")
        outcomes = first
        # Cycle purchases and sales, allowing each to execute in a separate slice.
        for i in range(200):
            if result:
                break
            try:
                players[0].trade("wood", 100 if i % 2 == 0 else -100)
                submitted_trade = True
            except CrusaderError as exc:
                submitted_trade = False
                print(f"MVM-RESULT trade refusal slice={i}: {exc}", flush=True)
            outcomes = turn(players)
            if submitted_trade and i % 2 and outcomes[0].get("results", [{}])[0].get("ok") is True:
                sold_attempts += 1
            print(f"MVM-RESULT trade slice={i} outcomes={outcomes}", flush=True)
            result = outcomes[0].get("match_over")
        scores = {p: rs.g.skirmish_score(pid, player=p) for p in (1, 2)}
        alive = {p: rs.g.lord_alive(pid, uids[p], player=p) for p in (1, 2)}
        expected = decide(alive, 4000, 4000, {p: scores[p]["score"] for p in (1, 2)})
        game_score_result = decide(alive, 4000, 4000, {p: scores[p]["game_score"] for p in (1, 2)})
        game_over = rs.g.i32(pid, rs.g.GAME_OVER)
        check("real-market-sales", sold_attempts > 0 and scores[1]["market_sales"] > initial[1]["market_sales"],
              f"attempts={sold_attempts} before={initial} after={scores} gameOver={game_over}")
        check("market-counterfactual", result == outcomes[1].get("match_over") == expected and
              expected is not None and expected.get("reason") == "tick cap" and game_score_result != expected,
              f"market-excluded={expected} game-score={game_score_result} actual={result} raw={scores} gameOver={game_over}; counterfactual requires different decisions")
        cleanup()
        for attacker in (1, 2):
            players, pid = start("mvm-rush-v1")
            original = {p: rs.g.i32(pid, rs.g.LORD_UID + rs.g.STRIDE * (p-1)) for p in (1, 2)}
            target_pos = rs.g.lord(pid, player=3-attacker)
            if not target_pos:
                raise RuntimeError("enemy lord missing at start")
            result = None
            commands = {"build": 0, "recruit": 0, "move": 0, "attack": 0}
            effective = dict.fromkeys(commands, 0)
            for _ in range(600):
                player = players[attacker-1]
                state = player.state()
                submitted = []
                try:
                    if not any(b.get("type") == "mercenary_post" for b in state.get("buildings", [])):
                        own_lord = next(u for u in state["units"] if u.get("owner") == attacker and u.get("type") == "lord")
                        away = 1 if own_lord["x"] >= target_pos["x"] else -1
                        near = (max(0, min(399, own_lord["x"] + 17 * away)), own_lord["y"])
                        sites = player.find_sites("mercenary_post", limit=1, near=near)
                        if sites:
                            site = sites[0]
                            player.build("mercenary_post", site["x"], site["y"]) if isinstance(site, dict) else player.build("mercenary_post", *site[:2])
                            commands["build"] += 1
                            submitted.append("build")
                    else:
                        idle = state.get("idle_peasants", 0)
                        if idle and state.get("gold", 0) >= 80:
                            player.recruit("arabian_swordsman", count=min(idle, state["gold"] // 80, 5))
                            commands["recruit"] += 1
                            submitted.append("recruit")
                    army = [u["id"] for u in state.get("units", []) if u.get("owner") == attacker and u.get("type") == "arabian_swordsman"]
                    if army:
                        player.look(target_pos["x"], target_pos["y"])
                        visible = player.state().get("units", [])
                        lord = next((u for u in visible if u.get("owner") == 3-attacker and u.get("type") == "lord"), None)
                        if lord:
                            player.attack(army, lord["id"])
                            commands["attack"] += 1
                            submitted.append("attack")
                        else:
                            player.move(army, target_pos["x"], target_pos["y"])
                            commands["move"] += 1
                            submitted.append("move")
                except CrusaderError as exc:
                    print(f"MVM-RESULT bot refusal player={attacker}: {exc}", flush=True)
                outcomes = turn(players)
                resolved = outcomes[attacker-1].get("results", [])
                if len(resolved) != len(submitted):
                    raise RuntimeError(f"submitted/result mismatch: {submitted} / {resolved}")
                for name, entry in zip(submitted, resolved):
                    if entry.get("ok") is True:
                        effective[name] += 1
                    else:
                        print(f"MVM-RESULT execution refusal {name}: {entry}", flush=True)
                result = outcomes[0].get("match_over")
                if result:
                    break
            alive = {p: rs.g.lord_alive(pid, original[p], player=p) for p in (1, 2)}
            lords = {p: rs.g.lord(pid, player=p) for p in (1, 2)}
            scores = {p: rs.g.skirmish_score(pid, player=p) for p in (1, 2)}
            game_over = rs.g.i32(pid, rs.g.GAME_OVER)
            check(f"lord-death-p{3-attacker}", not alive[3-attacker] and alive[attacker] and
                  effective["recruit"] > 0 and effective["attack"] > 0 and
                  result == {"reason": "lord dead", "winner": attacker} and
                  result == outcomes[1].get("match_over"),
                  f"alive={alive} lords(hp)={lords} score={scores} gameOver={game_over} submitted={commands} effective={effective} result={result}; counterfactual cap or other lord survived")
            cleanup()
    except Exception as exc:
        check("execution", False, repr(exc))
    finally:
        cleanup()
    print(f"MVM-RESULT {'PASS' if checks and all(checks) else 'FAIL'} {sum(checks)}/{len(checks)} assertions")
    if not checks or not all(checks):
        raise SystemExit(1)
