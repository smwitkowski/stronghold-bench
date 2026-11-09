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
            for _ in range(14401):
                for p in (1, 2):
                    try:
                        bots[p].step(players[p])
                    except CrusaderError as exc:
                        print(f"bot player {p} submission refused: {exc}")
                result = end(players)
                if result[1].get("match_over"):
                    break
            else:
                raise RuntimeError("match exceeded 14401 slices")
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
