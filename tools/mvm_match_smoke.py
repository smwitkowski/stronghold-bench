"""Stage-a live referee checks, run only by the supervisor against a built game image."""
import concurrent.futures
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request

TOKENS = ("smoke-player-one", "smoke-player-two")


def call(url, command, token=None, **args):
    headers = {"Content-Type": "application/json"}
    if token is not None:
        headers["Authorization"] = "Bearer " + token
    request = urllib.request.Request(url + "/api/" + command, data=json.dumps(args).encode(),
                                     headers=headers, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=240) as response:
            return response.status, json.load(response)
    except urllib.error.HTTPError as error:
        return error.code, json.load(error)


def run(name):
    side, container = os.environ.get("BENCH_SIDE"), os.environ.get("CRUSADER_CONTAINER")
    if not side or not container or side == container or {side, container} & {"sc", "rg", "peek8", "g5walls"}:
        print(f"{name.upper()} FAIL explicitly set distinct BENCH_SIDE and CRUSADER_CONTAINER, not reserved names")
        raise SystemExit(1)
    checks = []
    def check(label, ok, detail):
        checks.append(bool(ok))
        print(f"{label} {'PASS' if ok else 'FAIL'} {detail}", flush=True)
    try:
        subprocess.run(["docker", "rm", "-f", side], capture_output=True)
        subprocess.run(["docker", "run", "-d", "--name", side, "-p", "127.0.0.1::8000",
                        "-e", "SCENARIO=mvm-rush-v1", "-e", "SEED=1", "-e", "BENCH_LOG_KEY=smoke-key",
                        "-e", "BENCH_P1_TOKEN=" + TOKENS[0], "-e", "BENCH_P2_TOKEN=" + TOKENS[1],
                        os.environ.get("BENCH_IMAGE", "crusader-base:1.41")], check=True, capture_output=True)
        port = subprocess.run(["docker", "port", side, "8000"], capture_output=True, text=True, check=True).stdout.split()[0]
        url = "http://" + port
        deadline = time.monotonic() + 240
        while True:
            try:
                with urllib.request.urlopen(url + "/health", timeout=2):
                    break
            except (OSError, urllib.error.URLError):
                if time.monotonic() >= deadline:
                    raise RuntimeError("bridge health did not start")
                time.sleep(1)
        unauth = call(url, "state")
        bad = call(url, "state", "incorrect-token")
        one = call(url, "state", TOKENS[0])
        two = call(url, "state", TOKENS[1])
        check("AUTH", unauth[0] in (401, 403) and bad[0] in (401, 403) and one[0] == two[0] == 200,
              f"missing={unauth[0]} invalid={bad[0]} player1={one[0]} player2={two[0]} (counterfactual invalid denied)")
        if one[0] != 200 or two[0] != 200:
            raise RuntimeError("cannot read both players")
        t0, t2 = one[1]["result"]["tick"], two[1]["result"]["tick"]
        check("INITIAL-TICK", t0 == t2, f"player ticks {t0}/{t2}")
        if name == "mvm-turns":
            rejected = call(url, "advance", TOKENS[0], ticks=1)
            check("NO-ADVANCE", rejected[0] >= 400, f"advance response {rejected} (counterfactual direct advance)")
            q1 = call(url, "set_tax", TOKENS[0], level=1)
            q2 = call(url, "set_tax", TOKENS[1], level=2)
            check("BUFFER", q1[0] == q2[0] == 200, f"player commands {q1}/{q2}")
            with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
                first = pool.submit(call, url, "end_turn", TOKENS[0])
                time.sleep(0.5)
                waiting = not first.done()
                paused = call(url, "state", TOKENS[1])
                second = pool.submit(call, url, "end_turn", TOKENS[1])
                r1, r2 = first.result(), second.result()
            check("LOCKSTEP", waiting and paused[0] == 200 and paused[1]["result"]["tick"] == t0,
                  f"first waits={waiting}, other reads paused={paused[0] == 200 and paused[1]['result']['tick'] == t0}")
            after = call(url, "state", TOKENS[0])
            after2 = call(url, "state", TOKENS[1])
            tax1 = after[1].get("result", {}).get("tax")
            tax2 = after2[1].get("result", {}).get("tax")
            check("PLAYER-COMMANDS", tax1 == 1 and tax2 == 2,
                  f"tax player1={tax1} player2={tax2}; counterfactual both commands assigned to one player")
            moved = after[0] == 200 and after[1]["result"]["tick"] > t0
            check("TURN-ADVANCE", r1[0] == r2[0] == 200 and moved,
                  f"returns={r1}/{r2}; counterfactual stopped clock tick={t0}; moved={moved}")
        print(f"{name.upper()} {'PASS' if all(checks) else 'FAIL'} {sum(checks)}/{len(checks)} checks")
        if not all(checks):
            raise SystemExit(1)
    except Exception as exc:
        print(f"{name.upper()} FAIL {type(exc).__name__}: {exc}")
        raise SystemExit(1)
    finally:
        subprocess.run(["docker", "rm", "-f", side], capture_output=True)
