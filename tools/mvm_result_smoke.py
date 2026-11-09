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
    from mvm_bots import RushBot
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
        players, pid = start("mvm-short-cap")
        uids = {p: rs.g.i32(pid, rs.g.LORD_UID + rs.g.STRIDE * (p-1)) for p in (1, 2)}
        result = None
        for _ in range(20):
            outcomes = turn(players)
            result = outcomes[0].get("match_over")
            if result:
                break
        scores = {p: rs.g.skirmish_score(pid, player=p) for p in (1, 2)}
        alive = {p: rs.g.lord_alive(pid, uids[p], player=p) for p in (1, 2)}
        expected = decide(alive, 200, 200, {p: scores[p]["score"] for p in (1, 2)})
        check("short-cap", result == outcomes[1].get("match_over") == expected and
              result is not None and result.get("reason") == "tick cap",
              f"result={result}, expected={expected}, scores={scores}; counterfactual missing/wrong cap")
        game_score_result = decide(alive, 200, 200, {p: scores[p]["game_score"] for p in (1, 2)})
        check("market-counterfactual", game_score_result != expected and result == expected,
              f"market-excluded={expected} game-score={game_score_result} raw={scores}; counterfactual requires different decisions")
        cleanup()
        for attacker in (1, 2):
            players, pid = start("mvm-rush-v1")
            original = {p: rs.g.i32(pid, rs.g.LORD_UID + rs.g.STRIDE * (p-1)) for p in (1, 2)}
            bot = RushBot(attacker)
            result = None
            for _ in range(600):
                try:
                    bot.step(players[attacker-1])
                except CrusaderError as exc:
                    print(f"MVM-RESULT bot refusal player={attacker}: {exc}", flush=True)
                outcomes = turn(players)
                result = outcomes[0].get("match_over")
                if result:
                    break
            alive = {p: rs.g.lord_alive(pid, original[p], player=p) for p in (1, 2)}
            check(f"lord-death-p{3-attacker}", not alive[3-attacker] and alive[attacker] and
                  result == {"reason": "lord dead", "winner": attacker} and
                  result == outcomes[1].get("match_over"),
                  f"alive={alive} result={result}; counterfactual cap or other lord survived")
            cleanup()
    except Exception as exc:
        check("execution", False, repr(exc))
    finally:
        cleanup()
    print(f"MVM-RESULT {'PASS' if checks and all(checks) else 'FAIL'} {sum(checks)}/{len(checks)} assertions")
    if not checks or not all(checks):
        raise SystemExit(1)
