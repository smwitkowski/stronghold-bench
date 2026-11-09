"""Side-swapped SDK bot match and signed replay smoke (real game required)."""
import hashlib
import hmac
import os
import subprocess
from concurrent.futures import ThreadPoolExecutor

import mvm_bots
import mvm_replay


def _tokens(key):
    return {p: os.environ.get(f"BENCH_P{p}_TOKEN") or hmac.new(
        key.encode(), f"mvm-player-{p}".encode(), hashlib.sha256).hexdigest() for p in (1, 2)}


def cmd_mvm_pair(args):
    import real_smoke as rs
    from crusader import Game, CrusaderError

    side = os.environ.get("BENCH_SIDE")
    container = os.environ.get("CRUSADER_CONTAINER")
    if not side or not container or side == container or side in {"sc", "rg", "peek8", "g5walls"} or container in {"sc", "rg", "peek8", "g5walls"}:
        raise RuntimeError("set BENCH_SIDE and CRUSADER_CONTAINER to dedicated, non-default names")
    key = "mvm-pair-smoke-key"
    seed = getattr(args, "seed", None) or 1
    scenario = "mvm-rush-v1"

    owned = []

    def fresh():
        # Docker's name reservation is atomic: never remove an existing container.
        started = subprocess.run(
            ["docker", "run", "-d", "--name", side, "-p", "127.0.0.1::8000",
             "-e", f"SCENARIO={scenario}", "-e", f"BENCH_LOG_KEY={key}",
             "-e", f"SEED={seed}", "-e", "BENCH_DRAW_EVERY", "-e", "BENCH_NO_CHARGE",
             *sum((["-e", f"BENCH_P{p}_TOKEN={os.environ[f'BENCH_P{p}_TOKEN']}"]
                    if os.environ.get(f"BENCH_P{p}_TOKEN") else [] for p in (1, 2)), []),
             os.environ.get("BENCH_IMAGE", "crusader-base:1.41")],
            check=True, capture_output=True, text=True)
        cid = started.stdout.strip()
        if not cid:
            raise RuntimeError("docker run returned no container ID")
        owned.append(cid)
        os.environ["BENCH_CONTAINER_ID"] = cid
        port = subprocess.run(["docker", "port", cid, "8000"], check=True,
                              capture_output=True, text=True).stdout.split()[0]
        rs.URL = "http://" + port
        import urllib.request
        rs.g.wait_for(lambda: urllib.request.urlopen(rs.URL + "/health", timeout=2).status == 200,
                      240, "bridge health")
        return {p: Game.connect(rs.URL, token=t) for p, t in _tokens(key).items()}

    def cleanup():
        while owned:
            subprocess.run(["docker", "rm", "-f", owned.pop()], capture_output=True)

    def end(players):
        with ThreadPoolExecutor(max_workers=2) as pool:
            pending = {p: pool.submit(players[p].end_turn) for p in (1, 2)}
            return {p: pending[p].result() for p in (1, 2)}

    try:
        for swapped in (False, True):
            players = fresh()
            bots = ({1: mvm_bots.EconomyBot(1), 2: mvm_bots.RushBot(2)} if swapped else
                    {1: mvm_bots.RushBot(1), 2: mvm_bots.EconomyBot(2)})
            pid = rs.g.game_pid()
            uids = {p: rs.g.i32(pid, rs.g.LORD_UID + rs.g.STRIDE * (p - 1)) for p in (1, 2)}
            for _ in range(14401):
                for p in (1, 2):
                    try:
                        bots[p].step(players[p])
                    except CrusaderError as exc:
                        raise RuntimeError(f"player {p} bot read failed: {exc}") from exc
                result = end(players)
                for p in (1, 2):
                    bots[p].resolved(result[p])
                if result[1].get("match_over"):
                    break
            else:
                raise RuntimeError("match exceeded 14401 slices")
            if result[1].get("match_over") != result[2].get("match_over") or result[1]["match_over"].get("error"):
                raise RuntimeError(f"invalid or inconsistent match result: {result}")
            lords = {p: rs.g.lord(pid, player=p) for p in (1, 2)}
            alive = {p: rs.g.lord_alive(pid, uids[p], player=p) for p in (1, 2)}
            scores = {p: rs.g.skirmish_score(pid, player=p) for p in (1, 2)}
            print(f"PAIR terminal alive={alive} lords(hp)={lords} scores={scores}")
            from mvm_result_engine import decide
            outcome = result[1]["match_over"]
            if outcome.get("reason") == "tick cap":
                score_values = {p: scores[p]["score"] for p in (1, 2)}
                expected = decide(alive, 1, 1, score_values)
                gap = abs(score_values[1] - score_values[2])
                threshold = max(abs(score_values[1]), abs(score_values[2]))
                print(f"PAIR cap score difference={gap}; 20*difference={20*gap}; draw threshold={threshold}; expected={expected}")
                if expected != outcome:
                    raise RuntimeError("cap outcome differs from market-excluded score adjudication")
            issues = []
            for p, bot in bots.items():
                total = bot.accepted + bot.refused
                rate = bot.accepted / total if total else 0
                print(f"PAIR player={p} bot={type(bot).__name__} accepted={bot.accepted} refused={bot.refused} acceptance={rate:.1%} effective={bot.effective} execution_refused={bot.execution_refused}")
                if rate < 0.90:
                    issues.append(f"player {p} submission acceptance below 90%")
                if not bot.effective.get("recruit") or not bot.effective.get("attack"):
                    issues.append(f"player {p} did not execute both recruit and attack")
            if issues:
                raise RuntimeError("; ".join(issues))
            original = rs.side_log()
            print(f"PAIR {'B' if swapped else 'A'}-P1 match result={result[1].get('match_over')}")
            mvm_replay.verify(original, key.encode())
            print(f"PAIR {'B' if swapped else 'A'}-P1 SIGNATURE PASS")
            cleanup()
            replay_players = fresh()
            mvm_replay.replay(original, replay_players, key.encode())
            replay_log = rs.side_log()
            mvm_replay.compare(original, replay_log, key.encode())
            print(f"PAIR {'B' if swapped else 'A'}-P1 REPLAY-SAME")
            cleanup()
        print("MVM-PAIR PASS")
    except Exception as exc:
        print(f"MVM-PAIR FAIL {exc}")
        raise
    finally:
        cleanup()
