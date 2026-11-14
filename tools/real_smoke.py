"""Smoke checks for the real-game backend. Run on the droplet, from the repo root, as root:

  python3 tools/real_smoke.py start              fresh container -> paused Castle Builder match
  python3 tools/real_smoke.py speed              ticks/s at bridge speed, and ticks per in-game month
  python3 tools/real_smoke.py sites [--shot P]   first find_sites result is accepted, for 5 building types
  python3 tools/real_smoke.py sites --negative   a spot find_sites rejects is refused by the game too
  python3 tools/real_smoke.py map [--building]   ASCII map from game memory (terrain / a placed building)
  python3 tools/real_smoke.py sdk [--log|--reject]  the unchanged SDK against the bridge on the real game
  python3 tools/real_smoke.py docs               agent docs list exactly the buildings build() accepts
  python3 tools/real_smoke.py isolation          the agent container cannot see the game or its log
  python3 tools/real_smoke.py author NAME [--plan B,B.. --tax T --tax-weeks W --dry]  grow a town on Castle Builder and SAVE it as NAME
  python3 tools/real_smoke.py load [--decoys|--missing|--save NAME|--taxtown NAME]  cold container -> a save loaded by name
  python3 tools/real_smoke.py purchase           bought food is not counted as delivered; worker deliveries are
  python3 tools/real_smoke.py tax                tax-receipt counter == the game's monthly tax payout
  python3 tools/real_smoke.py bribe [--log]       bribe counter == gold the treasury lost (also when gold runs short)
  python3 tools/real_smoke.py eaten              food-eaten counter closes the granary balance every month
  python3 tools/real_smoke.py demolish [--refusals]  demolish removes an own building / refuses bad targets
  python3 tools/real_smoke.py author-crisis NAME  author the crisis start state from the econ save
  python3 tools/real_smoke.py coldstart N        N cold containers in a row reach the loaded save
  python3 tools/real_smoke.py months             month buckets are exact 800-tick windows of the budget
  python3 tools/real_smoke.py complete           the collect hook runs out the budget and signs the end
  python3 tools/real_smoke.py integrity          start-record pins match the files; VNC is off
  python3 tools/real_smoke.py determinism        5 runs of identical commands give identical months
  python3 tools/real_smoke.py calibrate POLICY N [--task T] [--jobs J]  N full runs of oracle|naive|nop (J at once) -> calibration.json
  python3 tools/real_smoke.py drawrate           bench-bridge draws every Nth running frame (N = 1 and 10)
  python3 tools/real_smoke.py shot [--out P]     screenshots of a paused match show the live game
  python3 tools/real_smoke.py run POLICY [--task T] [--out F]  one full run: ticks/s, raw score, month-record fingerprint
                                                 (POLICY replay: re-issue the commands of the log in $BENCH_REPLAY)
  python3 tools/real_smoke.py mission trail-1|campaign-1  a built-in mission started through the game's own menus
  python3 tools/real_smoke.py uitap --action A   the tuple the real UI queues for A equals the SDK's (set_tax, build)
  python3 tools/real_smoke.py availability [--replay]  hidden buildings/troops refused, offered ones accepted
  python3 tools/real_smoke.py siege-spike        a catapult tent, the engine and its crew through raw commands (S1)
  python3 tools/real_smoke.py uiwrite            bench-bridge's in-frame write op lands inside the next frame
  python3 tools/real_smoke.py mission-end        the game ends trail-1 won / lost and campaign-1 won; the bridge reports it

Each prints one decisive line (PASS/FAIL-style) and exits non-zero on failure.
"""
import argparse
import os
import re
import struct
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "bridge"))
sys.path.insert(0, str(ROOT / "sdk"))
import real_game as g  # noqa: E402

CONTAINER = g.CONTAINER
if os.environ.get("BENCH_TRACE_WRITES"):  # G7 parity-all: every memory write a smoke makes is named in its output
    import atexit
    _WRITES = {}

    def _traced(name, fn, at):
        def w(*a, **k):  # writes the harness makes inside real_game (mailbox params, speed) are not the smoke's setup
            if not sys._getframe(1).f_code.co_filename.endswith("real_game.py"):
                addr = a[at] if len(a) > at else k.get("addr", 0)
                _WRITES.setdefault(name, set()).add(hex(addr) + {0x01FE7DD8: "(speed)"}.get(addr, ""))
            return fn(*a, **k)
        return w
    g.write_i32, g.ui_write = _traced("host write_i32", g.write_i32, 1), _traced("in-frame ui_write", g.ui_write, 0)
    def _report():
        if not _WRITES:
            return
        line = "SETUP-WRITE " + " ".join(sys.argv[1:])[:120] + ": " + "; ".join(f"{k} {sorted(v)}" for k, v in _WRITES.items())
        print(line, flush=True)
        if os.environ.get("BENCH_TRACE_FILE"):  # G7 verifier: arms run as subprocesses (_parallel's `_one` children) keep only
            with open(os.environ["BENCH_TRACE_FILE"], "a") as f:  # their RESULT lines, so every traced process also appends
                f.write(line + "\n")  # here, and parity-all reports the writes of the whole process tree
    atexit.register(_report)


def fail(msg):
    print(msg)
    sys.exit(1)


SAVE = "bench-econ-v2"  # the econ task's authored start state
IMAGE = os.environ.get("BENCH_IMAGE", "crusader-base:1.41")  # mvm-spike: a test image for bench-bridge changes


def cold_container():
    """A brand-new game container from the image (no state from earlier runs, no host mounts)."""
    subprocess.run(["docker", "rm", "-f", CONTAINER], capture_output=True)  # only our own name (G7: no longer also "rg")
    cid = subprocess.run(["docker", "run", "-d", "--name", CONTAINER, IMAGE], check=True, capture_output=True, text=True).stdout
    os.environ["BENCH_CONTAINER_ID"] = cid.strip()  # host-side reads see only this container's game


def fresh_match():
    cold_container()
    return g.start_match()


def in_game(*cmd):
    return subprocess.run(["docker", "exec", CONTAINER, *cmd], capture_output=True, text=True)


def placed(pid, x, y):
    t = g.Terrain(pid)
    i = t.tile(x, y)
    return i is not None and t.building[i] > 0


def settle(pid):
    """Keep and granary, then let the starting wood reach the stockpile."""
    t = g.Terrain(pid)
    for name in ("keep", "granary"):
        site = t.find_sites(name, 1)[0]
        g.build(name, site["x"], site["y"], pid)
        g.advance(40, pid)
        t = g.Terrain(pid)
    g.advance(400, pid)


def cmd_start(a):
    t0 = time.time()
    pid = fresh_match()
    s = g.read_state(pid)
    if not (s["paused"] and 0 <= s["tick"] <= 10):
        fail(f"START FAIL state {s}")
    print(f"START PASS tick {s['tick']} paused in {time.time() - t0:.0f}s")


def cmd_speed(a):
    pid = g.game_pid()
    g.write_i32(pid, g.SPEED, 1000)
    t0, start = time.time(), g.i32(pid, g.TICK)
    edges, last = [], g.i32(pid, g.MONTH)
    while len(edges) < 3:
        g.advance(20, pid)
        m = g.i32(pid, g.MONTH)
        if m != last:
            edges.append(g.i32(pid, g.TICK))
            last = m
    rate = (g.i32(pid, g.TICK) - start) / (time.time() - t0)
    per_month = edges[2] - edges[1]
    projected = 24 * per_month / rate
    print(f"SPEED {'PASS' if rate >= 160 else 'FAIL'} {rate:.0f}")
    print(f"MONTHS {'PASS' if projected < 1200 else 'FAIL'} {per_month} {projected:.0f}")
    if rate < 160 or projected >= 1200:
        sys.exit(1)


def cmd_sites(a):
    pid = fresh_match()
    settle(pid)
    if a.negative:
        t = g.Terrain(pid)
        first = g.buildings(pid, t)[0]  # the keep
        x, y = first["x"] + 1, first["y"] + 1  # inside an existing building
        err = t.site_error("hovel", x, y)
        if err is None:
            fail(f"NEGATIVE FAIL find_sites logic accepts ({x},{y})")
        g.build("hovel", x, y, pid)
        g.advance(60, pid)
        after = [b for b in g.buildings(pid, g.Terrain(pid)) if b["type"] == "hovel"]
        print("GAME-REFUSED" if not after else f"NEGATIVE FAIL game built it: {after}")
        sys.exit(0 if not after else 1)
    ok = 0
    for name in ("woodcutter", "hovel", "apple_orchard", "wheat_farm", "bakery"):
        site = g.Terrain(pid).find_sites(name, 1)
        if not site:
            print(f"{name}: no site")
            continue
        x, y = site[0]["x"], site[0]["y"]
        g.build(name, x, y, pid)
        g.advance(60, pid)
        got = placed(pid, x, y)
        ok += got
        print(f"{name} at ({x},{y}): {'placed' if got else 'REFUSED'} wood={g.read_state(pid)['stock']['wood']}")
        if not got:
            g.advance(400, pid)  # maybe just short of wood; let deliveries land
    if a.shot:
        subprocess.run(["docker", "exec", CONTAINER, "import", "-window", "root", "/tmp/shot.png"], check=True)
        subprocess.run(["docker", "cp", f"{CONTAINER}:/tmp/shot.png", a.shot], check=True)
    print(f"{ok}/5 PLACED")
    sys.exit(0 if ok == 5 else 1)


def cmd_map(a):
    pid = g.game_pid()
    t = g.Terrain(pid)
    if a.building:
        site = t.find_sites("hovel", 1)[0]
        g.build("hovel", site["x"], site["y"], pid)
        g.advance(60, pid)
        rows = g.ascii_map(pid).splitlines()
        c = rows[site["y"]][site["x"]]
        print("MAP-BUILDING PASS" if c == g.MAP_CHARS["hovel"] else f"MAP-BUILDING FAIL got {c!r} at {site}")
        sys.exit(0 if c == "h" else 1)
    rows = g.ascii_map(pid, t).splitlines()
    dims = len(rows) == g.MAP_SIDE and all(len(r) == g.MAP_SIDE for r in rows)
    text = "".join(rows)
    counts = {c: text.count(c) for c in ".,~^"}
    ok = dims and all(counts.values())
    print(f"MAP-TERRAIN {'PASS' if ok else 'FAIL'} {len(rows)}x{len(rows[0]) if rows else 0} {counts}")
    sys.exit(0 if ok else 1)


# mvm-castle-two-seat: castle commands for both referee seats (tools/mvm_castle_smoke.py)
CASTLE_CMDS = ("mvm-castle-probe", "mvm-castle-slice", "mvm-castle-walls", "mvm-castle-buildings", "mvm-castle-units",
               "mvm-castle-gates-moats", "mvm-castle-fire-traps", "mvm-castle-view")

# A real-game bridge sidecar started by these checks. BENCH_SIDE names it, so several runs can share the host;
# its port 8000 is published on a free host port (URL).
SIDE = os.environ.get("BENCH_SIDE", "rg")
URL = None


def fresh_bridge(scenario="econ-food-rate-real", key="smoke-key", seed=None):
    global URL
    subprocess.run(["docker", "rm", "-f", SIDE, *([CONTAINER] if SIDE == "rg" else [])], capture_output=True)
    cid = subprocess.run(["docker", "run", "-d", "--name", SIDE, "-p", "127.0.0.1::8000", "-e", f"SCENARIO={scenario}",
                          "-e", f"BENCH_LOG_KEY={key}", *(["-e", f"SEED={seed}"] if seed else []), "-e", "BENCH_DRAW_EVERY", "-e", "BENCH_NO_CHARGE",
                          os.environ.get("BENCH_IMAGE", "crusader-base:1.41")],
                         check=True, capture_output=True, text=True).stdout.strip()
    os.environ["BENCH_CONTAINER_ID"] = cid  # host-side memory reads (g.game_pid) see only this sidecar's game
    port = subprocess.run(["docker", "port", SIDE, "8000"], capture_output=True, text=True, check=True).stdout.split()[0]
    URL = "http://" + port
    import urllib.request
    g.wait_for(lambda: urllib.request.urlopen(URL + "/health", timeout=2).status == 200, 240, "bridge health")
    sys.path.insert(0, str(ROOT / "sdk"))
    from crusader import Game
    return Game.connect(URL)


def side_log():
    import json
    out = subprocess.run(["docker", "exec", SIDE, "cat", "/var/lib/bench/log.jsonl"], capture_output=True, text=True, check=True).stdout
    return [json.loads(line) for line in out.splitlines()]


def cmd_mvm_building_info(args):
    from mvm_castle_smoke import settle, supply, place_each
    from mvm_more_smokes import _run, _turn, _refused

    def check(players, test):
        settle(players)
        kinds = ("barracks", "mercenary_post")
        setup = (*kinds, "armory", "woodcutter")
        keeps = supply(players, setup, test)
        place_each(players, setup, keeps, test)
        for seat, player in enumerate(players, 1):
            player.trade("bows", 5)
        trade_results = _turn(players, 200)
        for seat, result in enumerate(trade_results, 1):
            entries = result.get("results", [])
            test(f"p{seat}-buy-bows", len(entries) == 1 and entries[0].get("ok") is True, str(entries))
        for seat, player in enumerate(players, 1):
            for kind in ("archer", "slave"):
                before = {u["id"] for u in player.state().get("units", []) if u.get("type") == kind}
                player.recruit(kind, 1)
                result = _turn(players, 200)[seat - 1]
                entries = result.get("results", [])
                test(f"p{seat}-{kind}-accepted", len(entries) == 1 and entries[0].get("ok") is True, str(entries))
                spawned = []
                for _ in range(4):
                    spawned = [u for u in player.state().get("units", [])
                               if u.get("type") == kind and u.get("id") not in before and u.get("owner") == seat]
                    if spawned:
                        break
                    _turn(players, 200)
                test(f"p{seat}-{kind}-spawned", bool(spawned), str(spawned))
            own, other = player.state(), players[2 - seat].state()
            for kind in (*kinds, "armory", "woodcutter", "stockpile", "granary"):
                buildings = [b for b in own.get("buildings", []) if b.get("type") == kind]
                if not buildings:
                    if kind in (*kinds, "armory", "woodcutter"):
                        test(f"p{seat}-{kind}-present", False, "required building missing")
                    else:
                        print(f"MVM-BUILDING-INFO p{seat}-{kind} SKIP not present")
                    continue
                b = buildings[0]
                info = player.building_info(b["id"])
                print(f"MVM-BUILDING-INFO p{seat}-{kind} panel={info!r}")
                if kind in (*kinds, "armory", "stockpile"):
                    expected = {"id": b["id"], "type": kind}
                    test(f"p{seat}-{kind}-panel", info == expected,
                         f"expected identity only, no worker or status text: {info!r}")
                elif kind == "woodcutter":
                    test(f"p{seat}-{kind}-worker", isinstance(info, dict) and info.get("id") == b["id"]
                         and info.get("type") == kind and isinstance(info.get("worker"), str)
                         and info["worker"].startswith("Worker:"), f"expected staffed producer worker line: {info!r}")
                else:
                    expected_fields = {"id", "type", "food_units", "months_supply", "food_types_eaten", "rations",
                                       "rations_popularity", "variety_popularity"}
                    test(f"p{seat}-{kind}-fields", isinstance(info, dict) and set(info) == expected_fields
                         and info.get("id") == b["id"] and info.get("type") == kind
                         and "no access to keep" not in str(info).lower(),
                         f"panel={info!r}; granary values not independently verified")
            foreign = next((b for b in other.get("buildings", []) if b.get("type") == "barracks"), None)
            if foreign:
                error = _refused(lambda: player.building_info(foreign["id"]))
                test(f"p{seat}-foreign-refused", bool(error), error)
            else:
                test(f"p{seat}-foreign-refused", False, "no opposing barracks")
    _run("MVM-BUILDING-INFO", check, "mvm-ltn-v4")


def cmd_mvm_buy_build(a):
    """Exercise the referee's trade/build ordering without modifying game state directly."""
    import concurrent.futures
    import urllib.error
    import urllib.request
    from mvm_llm_tools_smoke import call
    from mvm_match_smoke import TOKENS

    label = "MVM-BUY-BUILD"
    side, container = os.environ.get("BENCH_SIDE"), os.environ.get("CRUSADER_CONTAINER")
    if not side or not container or side == container or {side, container} & {"sc", "rg", "peek8", "g5walls"}:
        fail(f"{label} FAIL set distinct isolated BENCH_SIDE and CRUSADER_CONTAINER")
    checks, cid = [], None

    def check(name, condition, detail):
        checks.append(bool(condition))
        print(f"{label} {name} {'PASS' if condition else 'FAIL'} {detail}", flush=True)

    def request(command, **args):
        status, body = call(url, command, TOKENS[0], **args)
        if status != 200:
            raise RuntimeError(f"{command} failed: {status} {body}")
        return body["result"]

    def turn():
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda token: call(url, "end_turn", token), TOKENS))
        if any(status != 200 for status, _ in results):
            raise RuntimeError(f"end_turn failed: {results}")
        return results[0][1]["result"]

    def state():
        return request("state")

    try:
        cid = subprocess.run(["docker", "run", "-d", "--name", side, "-p", "127.0.0.1::8000",
                              "-e", "SCENARIO=mvm-ltn-v3", "-e", "SEED=1", "-e", "BENCH_LOG_KEY=smoke-key",
                              "-e", "BENCH_P1_TOKEN=" + TOKENS[0], "-e", "BENCH_P2_TOKEN=" + TOKENS[1],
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
        initial = state()
        if not any(b.get("type") == "market" for b in initial["buildings"]):
            sites = request("find_sites", building="market", limit=1)
            if not sites:
                raise RuntimeError("no marketplace site")
            request("build", building="market", x=sites[0]["x"], y=sites[0]["y"])
            result = turn()
            if not result.get("results") or not result["results"][0].get("ok"):
                raise RuntimeError(f"marketplace build refused: {result}")
        # Leave three order slots for the refused build, purchase and retry.
        # Lookout towers cost 10 stone; all spending builds are in the test turn.
        before = state()
        stone = before["stock"]["stone"]
        count = stone // 10
        if not 1 <= count <= 9:
            raise RuntimeError(f"need 10..99 stone to demonstrate reservations in one turn; got {stone}")
        sites = request("find_sites", building="lookout_tower", limit=count + 1)
        if len(sites) < count + 1:
            raise RuntimeError(f"need {count + 1} non-overlapping tower sites, got {len(sites)}")
        sites = [{k: site[k] for k in ("x", "y")} for site in sites[:count + 1]]
        ids = {b["id"] for b in before["buildings"]}
        for site in sites[:count]:
            request("build", building="lookout_tower", **site)
        target = sites[-1]
        request("build", building="lookout_tower", **target)
        request("trade", good="stone", qty=10)
        request("build", building="lookout_tower", **target)
        results = turn().get("results", [])
        after = state()
        refusal = results[count] if len(results) > count else {}
        check("refused", len(results) == count + 3 and all(r.get("ok") is True for r in results[:count])
              and refusal.get("ok") is False
              and refusal.get("error") == (f"lookout_tower needs 0 wood, 10 stone, 0 gold; "
                                           f"have {before['stock']['wood']}, {stone - count * 10}, {before['stock']['gold']}"),
              f"starting_stone={stone} spend_builds={count} reserved={count * 10} refusal={refusal}")
        built = [b for b in after["buildings"] if b.get("id") not in ids
                 and b.get("type") == "lookout_tower" and (b.get("x"), b.get("y")) == (target["x"], target["y"])]
        check("buy-build", len(results) == count + 3 and all(r.get("ok") is True for r in results[count + 1:])
              and bool(built), f"final_turn_stone={stone} bought=10 "
              f"after={after['stock']['stone']} site={target} results={results} built={built}")
    except Exception as exc:
        check("execution", False, repr(exc))
    finally:
        if cid:
            cleanup = subprocess.run(["docker", "rm", "-f", cid], capture_output=True, text=True)
            check("cleanup", cleanup.returncode == 0, f"exit={cleanup.returncode}")
    ok = bool(checks) and all(checks)
    print(f"{label} {'PASS' if ok else 'FAIL'} {sum(checks)}/{len(checks)} assertions")
    if not ok:
        raise SystemExit(1)


def cmd_mvm_trade_truth(a):
    """Compare isolated referee trades with actual stock and treasury changes."""
    import concurrent.futures
    import urllib.error
    import urllib.request
    from mvm_container import smoke_names, start_container
    from mvm_llm_tools_smoke import call
    from mvm_match_smoke import TOKENS

    label = "MVM-TRADE-TRUTH"
    cid = None
    accepted_undelivered = 0
    delivered_food = 0
    errors = []
    try:
        side, _ = smoke_names()
        cid = start_container(side, ["-e", "SCENARIO=mvm-ltn-v4", "-e", "SEED=1",
              "-e", "BENCH_LOG_KEY=smoke-key", "-e", "BENCH_TURN_TIMEOUT=3600",
              "-e", "BENCH_P1_TOKEN=" + TOKENS[0], "-e", "BENCH_P2_TOKEN=" + TOKENS[1],
              os.environ.get("BENCH_IMAGE", "crusader-base:1.41")])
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

        def request(seat, command, **args):
            status, body = call(url, command, TOKENS[seat], **args)
            if status != 200:
                raise RuntimeError(f"seat {seat + 1} {command}: {status} {body}")
            return body["result"]

        def state(seat):
            return request(seat, "state")

        def turn():
            with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
                replies = list(pool.map(lambda token: call(url, "end_turn", token, max_ticks=25), TOKENS))
            if any(status != 200 for status, _ in replies):
                raise RuntimeError(f"end_turn: {replies}")
            return [body["result"]["results"] for _, body in replies]

        def build_missing(kind):
            queued = []
            for seat in range(2):
                current = state(seat)
                if any(b.get("type") == kind for b in current["buildings"]):
                    queued.append(False)
                    continue
                sites = request(seat, "find_sites", building=kind, limit=1)
                if not sites:
                    raise RuntimeError(f"seat {seat + 1}: no {kind} site")
                request(seat, "build", building=kind, x=sites[0]["x"], y=sites[0]["y"])
                queued.append(True)
            if any(queued):
                results = turn()
                for seat in range(2):
                    if queued[seat] and (len(results[seat]) != 1 or not results[seat][0].get("ok")):
                        raise RuntimeError(f"seat {seat + 1}: {kind} build failed: {results[seat]}")
                    if not any(b.get("type") == kind for b in state(seat)["buildings"]):
                        raise RuntimeError(f"seat {seat + 1}: {kind} not present after build")

        def trade_round(good, qty, with_granary=False, expect_missing=None, allow_refusal=False):
            nonlocal accepted_undelivered, delivered_food
            before = [state(seat)["stock"] for seat in range(2)]
            quantities = qty if isinstance(qty, list) else [qty, qty]
            for seat in range(2):
                request(seat, "trade", good=good, qty=quantities[seat])
            outcomes = turn()
            for seat in range(2):
                qty = quantities[seat]
                after = state(seat)["stock"]
                if len(outcomes[seat]) != 1:
                    raise RuntimeError(f"seat {seat + 1}: expected one trade result: {outcomes[seat]}")
                result = outcomes[seat][0]
                actual = (after[good] - before[seat][good], after["gold"] - before[seat]["gold"])
                changed = {key: (before[seat].get(key), after.get(key))
                           for key in before[seat].keys() | after.keys() if before[seat].get(key) != after.get(key)}
                print(f"{label} seat={seat + 1} stocks before={before[seat]} after={after} changed={changed}", flush=True)
                if result.get("ok"):
                    if expect_missing:
                        errors.append(f"seat {seat + 1} accepted trade without storage: {result}")
                    resolved = result.get("result", {})
                    resolved_qty = resolved.get("sold") if qty < 0 else resolved.get("qty")
                    expected_gold = resolved.get("gold")
                    gold_exact = expected_gold is not None and actual[1] == expected_gold
                    # Successful resolution confirms completion; sales must also report the sold quantity.
                    quantity_exact = resolved_qty == -qty if qty < 0 else True
                    completed = gold_exact and quantity_exact
                    accepted_undelivered += not completed
                    if with_granary and good in ("bread", "meat", "cheese", "apples") and qty > 0 and completed:
                        delivered_food += 1
                    print(f"{label} seat={seat + 1} {good} qty={qty} resolved_qty={resolved_qty} "
                          f"expected_gold={expected_gold} actual={actual} gold_exact={gold_exact} "
                          f"stock_exact={actual[0] == qty} (stock delta is informational)", flush=True)
                else:
                    print(f"{label} seat={seat + 1} {good} qty={qty} refused={result.get('error')} actual={actual}", flush=True)
                    if expect_missing:
                        if expect_missing not in result.get("error", "").lower():
                            errors.append(f"seat {seat + 1} expected missing {expect_missing} refusal: {result}")
                    elif not allow_refusal and (good != "bread" or with_granary or qty < 0):
                        errors.append(f"seat {seat + 1} unexpected trade refusal: {result}")

        # The starting save may have no granary; remove any existing one.
        queued = []
        for seat in range(2):
            granaries = [b for b in state(seat)["buildings"] if b.get("type") == "granary"]
            if len(granaries) > 1:
                raise RuntimeError(f"seat {seat + 1}: expected at most one initial granary, got {granaries}")
            queued.append(bool(granaries))
            if granaries:
                request(seat, "demolish", building_id=granaries[0]["id"])
        if any(queued):
            demolished = turn()
            for seat in range(2):
                if len(demolished[seat]) != int(queued[seat]) or (queued[seat] and not demolished[seat][0].get("ok")):
                    raise RuntimeError(f"seat {seat + 1}: granary demolition failed: {demolished[seat]}")
        if any(any(b.get("type") == "granary" for b in state(seat)["buildings"]) for seat in range(2)):
            raise RuntimeError("granary remains after demolition")
        build_missing("market")
        trade_round("bread", 5)
        for seat in range(2):
            buildings = state(seat)["buildings"]
            if any(b.get("type") == "armory" for b in buildings):
                raise RuntimeError(f"seat {seat + 1}: cannot test missing armory; armory exists")
        trade_round("swords", 5, expect_missing="armory")
        build_missing("stockpile")
        trade_round("wood", 5)
        trade_round("stone", 5, allow_refusal=True)
        stocks = [state(seat)["stock"]["stone"] for seat in range(2)]
        if any(n < 5 for n in stocks):
            raise RuntimeError(f"stone sell requires at least 5 units at submission; stocks={stocks}")
        sell_quantities = [-(5 if n < 50 else 10 if n < 100 else 20 if n < 200 else 50) for n in stocks]
        trade_round("stone", sell_quantities)
        build_missing("granary")
        trade_round("bread", 5, with_granary=True)
    except Exception as exc:
        errors.append(repr(exc))
    finally:
        if cid:
            cleanup = subprocess.run(["docker", "rm", "-f", cid], capture_output=True, text=True)
            if cleanup.returncode:
                errors.append(f"cleanup failed: {cleanup.stderr}")
    ok = not errors and accepted_undelivered == 0 and delivered_food >= 1
    print(f"accepted_trade_mismatch={accepted_undelivered} "
          "(stock deltas are informational; production and consumption can change stock)", flush=True)
    print(f"{label} {'PASS' if ok else 'FAIL'} delivered_food={delivered_food} errors={errors}", flush=True)
    if not ok:
        raise SystemExit(1)


def footprint_outcome(order, result, placed, wall_tiles):
    """Classify a resolved order against the game's map, not its submission reply."""
    if order[0] == "build":
        present = (order[1], order[2], order[3]) in placed
    else:
        _, x, y, x2, y2 = order
        present = all((x + dx, y + dy) in wall_tiles
                      for dx in range(x2 - x + 1) for dy in range(y2 - y + 1))
    if not result.get("ok"):
        if "the game did not place it" not in result.get("error", ""):
            return None
        return "false_refusal" if present else "reported_dropped"
    return "accepted" if present else "accepted_dropped"


def cmd_mvm_queued_footprint(a):
    """Exercise clustered referee builds and compare each resolved order with the map."""
    import concurrent.futures
    import random
    import uuid
    import urllib.error
    import urllib.request
    from mvm_container import start_container
    from mvm_llm_tools_smoke import call
    from mvm_match_smoke import TOKENS

    rng = random.Random(19073)
    counts = {"accepted": 0, "reported_dropped": 0, "accepted_dropped": 0}
    turns = 0
    cid = None
    errors = []
    coverage = set()
    kinds = ("hovel", "woodcutter", "hops_farm", "granary", "barracks",
             "mercenary_post", "apple_orchard", "large_gatehouse")
    try:
        side = "mvm-footprint-" + uuid.uuid4().hex[:12]
        cid = start_container(side, ["-e", "SCENARIO=mvm-ltn-v4", "-e", "SEED=1",
              "-e", "BENCH_LOG_KEY=smoke-key", "-e", "BENCH_TURN_TIMEOUT=3600",
              "-e", "BENCH_P1_TOKEN=" + TOKENS[0], "-e", "BENCH_P2_TOKEN=" + TOKENS[1],
              os.environ.get("BENCH_IMAGE", "crusader-base:1.41")])
        os.environ["BENCH_CONTAINER_ID"] = cid
        port = subprocess.run(["docker", "port", cid, "8000"], check=True, capture_output=True, text=True).stdout.split()[0]
        url = "http://" + port
        until = time.monotonic() + 240
        while True:
            try:
                with urllib.request.urlopen(url + "/health", timeout=2):
                    break
            except (OSError, urllib.error.URLError):
                if time.monotonic() >= until:
                    raise RuntimeError("bridge health timed out")
                time.sleep(1)
        pid = g.game_pid()
        for bt in sorted(set(g.BT_OF.values())):
            for col in range(5):
                g.write_i32(pid, g.COSTS + bt * 20 + col * 4, 0)
        print("MVM-QUEUED-FOOTPRINT SETUP zeroed building cost rows in disposable fixture; wall costs unchanged", flush=True)
        for turn_index in range(40):
            if turn_index == 0:
                orders = [("build", "mercenary_post", 235, 184), ("build", "hovel", 235, 190),
                          ("build", "hovel", 239, 190)]
            else:
                anchor_kind = kinds[(turn_index - 1) % len(kinds)]
                status, body = call(url, "find_sites", TOKENS[0], building=anchor_kind, limit=50,
                                    near_x=rng.randint(175, 290), near_y=rng.randint(175, 290))
                sites = body.get("result", []) if status == 200 else []
                if not sites:
                    raise RuntimeError(f"no anchor sites for {anchor_kind}: {body}")
                anchor = rng.choice(sites)
                x, y = anchor["x"], anchor["y"]
                orders = [("build", anchor_kind, x, y)]
                for j in range(rng.randint(2, 5)):
                    dx, dy = rng.randint(-12, 12), rng.randint(-12, 12)
                    if j == 0 and turn_index % 4 == 0:
                        orders.append(("build_wall", x + dx, y + dy, x + dx + 2, y + dy))
                    else:
                        orders.append(("build", rng.choice(kinds), x + dx, y + dy))
                rng.shuffle(orders)
            queued = []
            for order in orders:
                if order[0] == "build":
                    _, kind, x, y = order
                    status, body = call(url, "build", TOKENS[0], building=kind, x=x, y=y)
                else:
                    _, x, y, x2, y2 = order
                    status, body = call(url, "build_wall", TOKENS[0], x1=x, y1=y, x2=x2, y2=y2)
                if status == 200:
                    queued.append(order)
                    coverage.add(order[1] if order[0] == "build" else "wall")
            if len(queued) < 3:
                raise RuntimeError(f"fewer than three orders queued on turn {turn_index + 1}: {queued}")
            with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
                replies = list(pool.map(lambda token: call(url, "end_turn", token, max_ticks=84), TOKENS))
            if any(status != 200 for status, _ in replies):
                raise RuntimeError(f"end_turn: {replies}")
            result = replies[0][1]["result"]
            results = result.get("results", [])
            if len(results) != len(queued):
                raise RuntimeError(f"result count {len(results)} != {len(queued)}")
            if turn_index == 0 and (len(queued) != 3 or any(
                    not result.get("ok") and "the game did not place it" not in result.get("error", "")
                    for result in results)):
                raise RuntimeError(f"counterfactual orders not accepted for execution: {results}")
            terrain = g.Terrain(pid)
            placed = {(b["type"], b["x"], b["y"]) for b in g.buildings(pid, terrain) if b["owner"] == 1}
            wall_tiles = set()
            for order in queued:
                if order[0] == "build_wall":
                    _, x, y, x2, y2 = order
                    for xx in range(x, x2 + 1):
                        for yy in range(y, y2 + 1):
                            i = terrain.tile(xx, yy)
                            if i is not None and terrain.logic[i] & g.L_WALL:
                                wall_tiles.add((xx, yy))
            for order, outcome in zip(queued, results):
                classification = footprint_outcome(order, outcome, placed, wall_tiles)
                if outcome.get("ok"):
                    counts["accepted"] += 1
                if classification in ("reported_dropped", "accepted_dropped"):
                    counts[classification] += 1
                if classification == "false_refusal":
                    errors.append(f"game placed order reported dropped: {order}")
                if classification == "accepted_dropped":
                    if order[0] == "build":
                        print(f"FAIL accepted-then-dropped {order[1]} at ({order[2]},{order[3]})", flush=True)
                    else:
                        print(f"FAIL accepted-then-dropped wall at ({order[1]},{order[2]})", flush=True)
            turns += 1
            if result.get("match_over"):
                raise RuntimeError(f"match ended at turn {turns}: {result['match_over']}")
    except Exception as exc:
        errors.append(f"{type(exc).__name__}: {exc}")
    finally:
        if cid:
            cleanup = subprocess.run(["docker", "rm", "-f", cid], capture_output=True, text=True)
            if cleanup.returncode:
                errors.append(f"cleanup failed: {cleanup.stderr}")
    missing = (set(kinds) | {"wall"}) - coverage
    if missing:
        errors.append(f"missing queued build types: {sorted(missing)}")
    print(f"turns={turns} accepted={counts['accepted']} reported_dropped={counts['reported_dropped']} "
          f"accepted_dropped={counts['accepted_dropped']}", flush=True)
    for error in errors:
        print(f"MVM-QUEUED-FOOTPRINT ERROR {error}", flush=True)
    ok = not errors and turns >= 40 and counts["reported_dropped"] >= 1 and counts["accepted_dropped"] == 0
    print(f"MVM-QUEUED-FOOTPRINT {'PASS' if ok else 'FAIL'}", flush=True)
    if not ok:
        raise SystemExit(1)


def cmd_sdk(a):
    sdk = fresh_bridge()
    from crusader import CrusaderError
    if a.reject:
        try:
            sdk.build("hovel", 235, 230)  # on top of the keep
            fail("REJECT FAIL build was accepted")
        except CrusaderError as e:
            last = [e2 for e2 in side_log() if e2["kind"] == "command"][-1]
            ok = last["cmd"] == "build" and last["ok"] is False
            print("REJECT-REPORTED" if ok else f"REJECT FAIL log entry {last}")
            sys.exit(0 if ok else 1)
    if a.log:
        sdk.set_tax(4)
        sdk.advance(1600)  # exactly two months; each holds one game-month edge (tax payout)
        months = [e for e in sdk.events() if e["type"] == "month_end"]
        m, pid = months[-1], g.game_pid()
        st = g.read_state(pid)
        same = (len(months) == 2 and m["popularity"] == st["popularity"] and m["population"] == st["population"]
                and m["game_tick"] == st["tick"] and m["gold"] == st["stock"]["gold"]
                and m["tax_receipts"] == g.i32(pid, g.LAST_MONTHS_TAX) > 0
                and sum(e["food_eaten"] for e in months) == sum(g.eaten(pid).values()) > 0)
        print("LOG-MATCHES-GAME" if same else f"LOG FAIL month_end {m} vs game {st} last tax {g.i32(pid, g.LAST_MONTHS_TAX)} eaten {g.eaten(pid)}")
        sys.exit(0 if same else 1)
    results = {}

    def check(name, fn):
        try:
            results[name] = bool(fn())
        except Exception as e:  # report every call, keep going
            print(f"{name}: {e!r}")
            results[name] = False
    s = sdk.state()
    check("state", lambda: s["tick"] == 0 and any(b["type"] == "keep" for b in s["buildings"]))
    check("map", lambda: len(sdk.map().splitlines()) == g.MAP_SIDE)
    sites = sdk.find_sites("apple_orchard", 1)
    check("find_sites", lambda: len(sites) == 1)
    check("build", lambda: sdk.build("apple_orchard", sites[0]["x"], sites[0]["y"])["queued"] == "apple_orchard")
    check("set_tax", lambda: sdk.set_tax(2)["tax"] == 2)
    check("set_rations", lambda: sdk.set_rations("extra")["rations"] == "extra")
    check("advance", lambda: sdk.advance(1700)["tick"] == 1700)
    after = sdk.state()
    results["build"] &= any(b["type"] == "apple_orchard" for b in after["buildings"])
    results["set_tax"] &= after["tax"] == 2
    results["set_rations"] &= after["rations"] == "extra"
    check("events", lambda: sum(1 for e in sdk.events() if e["type"] == "month_end") == 2)
    for k, v in results.items():
        print(f"{k}: {'ok' if v else 'FAIL'}")
    n = sum(results.values())
    print(f"{n}/8 OK")
    sys.exit(0 if n == 8 else 1)


def cmd_author(a):
    """Author a start state: a fresh Castle Builder match, a staffed town grown through the game's own commands
    (--plan, built in order as wood allows), --months of growth, then --tax for --tax-weeks weeks, some gold,
    and the game's SAVE command (never from a loaded match: G3 saw the game freeze after that). Copies the .sav
    out. Prints the town each month so the knobs can be tuned."""
    import struct
    pid = fresh_match()
    t = g.Terrain(pid)
    for name in ("keep", "granary"):
        site = t.find_sites(name, 1)[0]
        g.build(name, site["x"], site["y"], pid)
        g.advance(40, pid)
        t = g.Terrain(pid)
    def buy(spec):  # authoring only: the game's raw BUY, which needs no market (G3); the bridge's trade() does
        for item in filter(None, (spec or "").split(",")):
            good, qty = item.split(":")
            for _ in range(int(qty) // 5):
                g.queue_command(g.BUY_OR_SELL, 0, g.GOODS[good], pid=pid)
        g.advance(20, pid)
    if a.prebuy:
        g.write_i32(pid, g.STOCK + 4 * g.GOODS["gold"], 10000)
        buy(a.prebuy)
    plan = a.plan.split(",")
    with open(f"/proc/{pid}/mem", "rb") as mem:
        def wood(b):
            mem.seek(g.COSTS + g.BT_OF[b] * 20)
            return struct.unpack("<5i", mem.read(20))[0]
        costs = {b: wood(b) for b in set(plan)}
    g.set_tax(3 + a.grow_tax, pid)
    refused = 0
    while plan:
        if g.read_state(pid)["stock"]["wood"] >= costs[plan[0]]:
            away = plan[0] in ("hovel", "woodcutter", "barracks") and a.near  # keep the granary's approaches open; the game
            # also refused a barracks next to the keep (G5)
            sites = g.Terrain(pid).find_sites(plan[0], 1, *([tuple(map(int, a.near.split(",")))] if away else []))
            if not sites:
                print(f"no site for {plan.pop(0)}")
                continue
            g.build(plan[0], sites[0]["x"], sites[0]["y"], pid)
            g.advance(20, pid)
            if placed(pid, sites[0]["x"], sites[0]["y"]):
                plan.pop(0)
                refused = 0
            elif (refused := refused + 1) >= 5:
                print(f"game refused {plan.pop(0)} 5 times; skipped")
                refused = 0
            continue
        g.advance(200, pid)
    def show(what):
        st = g.read_state(pid)
        print(what, {k: st[k] for k in ("tick", "population", "housing", "popularity", "tax")},
              {k: v for k, v in st["stock"].items() if v}, f"tax paid {g.tax_receipts(pid)} delivered {sum(g.delivered(pid).values())} eaten {sum(g.eaten(pid).values())}",
              f"rations {st['rations']}", flush=True)
    for m in range(a.months):
        g.advance(g.TICKS_PER_MONTH, pid)
        show(f"month {m + 1}")
    buy(a.buy)
    g.set_tax(3 + a.tax, pid)
    for w in range(a.tax_weeks):
        g.advance(g.TICKS_PER_MONTH // 4, pid)
        show(f"taxed week {w + 1}")
    g.write_i32(pid, g.STOCK + 4 * g.GOODS["gold"], a.gold)
    g.advance(20, pid)
    show("state")
    print("town", economy(pid))
    if a.dry:
        return
    g.save_game(a.name, pid)
    g.advance(2, pid)
    out = ROOT / "bridge" / "saves" / f"{a.name}.sav"
    out.parent.mkdir(exist_ok=True)
    subprocess.run(["docker", "cp", f"{CONTAINER}:{g.SAVES_DIR}/{a.name}.sav", str(out)], check=True)
    import hashlib
    digest = hashlib.sha256(out.read_bytes()).hexdigest()
    (out.parent / f"{a.name}.sav.sha256").write_text(f"{digest}  bridge/saves/{a.name}.sav\n")
    print(f"AUTHORED {out} {digest}")


def economy(pid):
    kinds = [b["type"] for b in g.buildings(pid, g.Terrain(pid)) if b["owner"] == 1]
    return {k: kinds.count(k) for k in sorted(set(kinds))}


def crisis_check(a):
    """The crisis save: starving, popularity low and falling with no commands, high tax, little gold."""
    pid = g.load_save(a.save, seed=1)
    st = g.read_state(pid)
    food = sum(st["stock"][f] for f in g.FOODS)
    g.advance(g.TICKS_PER_MONTH, pid)
    after = g.read_state(pid)
    ok = (st["paused"] and food <= 10 and st["popularity"] < 50 and after["popularity"] < st["popularity"]
          and st["tax"] - 3 >= 4 and st["stock"]["gold"] <= 100 and st["population"] >= 20)
    print(f"{'CRISIS PASS' if ok else 'CRISIS FAIL'} tick {st['tick']} food {food} popularity {st['popularity']}"
          f" -> {after['popularity']} after a month, tax {st['tax'] - 3}, gold {st['stock']['gold']},"
          f" population {st['population']} -> {after['population']}, {economy(pid)}")
    sys.exit(0 if ok else 1)


def taxtown_check(a):
    """The tax-town save: a working town under heavy tax, popularity still >= 50 but falling with no commands."""
    pid = g.load_save(a.taxtown, seed=1)
    st = g.read_state(pid)
    food = sum(st["stock"][f] for f in g.FOODS)
    g.advance(g.TICKS_PER_MONTH, pid)
    after = g.read_state(pid)
    ok = (st["paused"] and st["tax"] - 3 >= 4 and st["popularity"] >= 50 and after["popularity"] < st["popularity"]
          and st["population"] >= 20 and food > 0 and st["stock"]["gold"] > 0)
    print(f"{'TAXTOWN PASS' if ok else 'TAXTOWN FAIL'} tick {st['tick']} tax {st['tax'] - 3} popularity {st['popularity']}"
          f" -> {after['popularity']} after a month, population {st['population']}, food {food}, gold {st['stock']['gold']},"
          f" {economy(pid)}")
    sys.exit(0 if ok else 1)


def ai_load_check(a):
    """The skirmish save loaded by name in a cold container: the CPU lord is back in his slot, alive, and keeps playing
    (more of his buildings two months later, none of ours placed)."""
    pid = g.load_save(a.save, seed=1)
    p2 = g.PLAYER + g.STRIDE
    slots = [g.i32(pid, g.AI_SLOTS + 4 * i) for i in range(9)]
    lord = g.lord_alive(pid, g.i32(pid, g.LORD_UID + g.STRIDE), player=2)
    def mine_theirs():
        bs = g.buildings(pid, g.Terrain(pid))
        return sum(b["owner"] == 1 for b in bs), sum(b["owner"] == 2 for b in bs)
    m0, t0 = mine_theirs()
    g.advance(1600, pid)
    m1, t1 = mine_theirs()
    ok = slots[2] == 1 and g.i32(pid, p2 + 0x2300) == 2 and lord and t1 > t0 and m1 == m0
    print(f"AI-LOAD {'PASS' if ok else 'FAIL'} save {a.save} at tick {g.read_state(pid)['tick'] - 1600}: ai slots {slots[:3]}, "
          f"p2 aiType {g.i32(pid, p2 + 0x2300)}, lord alive {lord}; Rat buildings {t0} -> {t1} in 2 months (ours {m0} -> {m1})")
    sys.exit(0 if ok else 1)


def cmd_load(a):
    cold_container()
    if a.ai:
        ai_load_check(a)
    if a.save:
        crisis_check(a)
    if a.taxtown:
        taxtown_check(a)
    if a.missing:
        try:
            g.load_save("no-such-save")
        except g.RealGameError as e:
            ok = "not in the load list" in str(e) and g.i32(g.game_pid(), g.MENU) != g.MENU_IN_GAME
            print("MISSING-REFUSED" if ok else f"MISSING FAIL {e}")
            sys.exit(0 if ok else 1)
        fail("MISSING FAIL a missing save loaded")
    if a.decoys:
        # Two different saves named to sort before and after ours, dated before and after it too.
        pid = g.start_match()
        for name in ("aaa-decoy", "zzz-decoy"):
            g.save_game(name, pid)
            g.advance(2, pid)
        d = g.SAVES_DIR
        in_game("touch", "-d", "2020-01-01", f"{d}/aaa-decoy.sav")
        in_game("touch", "-d", "2021-01-01", f"{d}/{SAVE}.sav")
        in_game("touch", "-d", "2022-01-01", f"{d}/zzz-decoy.sav")
        subprocess.run(["docker", "restart", CONTAINER], check=True, capture_output=True)
    pid = g.load_save(SAVE)
    st = g.read_state(pid)
    if a.decoys:
        rows = g.LAST_LOAD_LIST
        ok = (st["population"] == 34 and st["tick"] > 15000  # the decoys are empty maps at tick ~44
              and 0 < rows.index(SAVE) < len(rows) - 1)
        print("LOADED-BY-NAME" if ok else f"DECOY FAIL loaded {st}")
        print(f"load list {rows}")
        sys.exit(0 if ok else 1)
    eco = economy(pid)
    wood0, food0 = st["stock"]["wood"], sum(g.delivered(pid).values())
    g.advance(2 * g.TICKS_PER_MONTH, pid)
    after = g.read_state(pid)
    fed = sum(g.delivered(pid).values()) - food0
    need = {"keep": 1, "granary": 1, "woodcutter": 3, "apple_orchard": 2, "hunters_post": 1, "hovel": 2}
    ok = (st["paused"] and all(eco.get(k, 0) >= n for k, n in need.items()) and st["stock"]["gold"] > 0
          and wood0 > 0 and sum(st["stock"][f] for f in g.FOODS) > 0 and st["population"] > 0
          and fed > 0 and after["stock"]["wood"] > wood0)
    print(f"{'ECONOMY PASS' if ok else 'ECONOMY FAIL'} tick {st['tick']} {eco} pop {st['population']} "
          f"gold {st['stock']['gold']} wood {wood0}->{after['stock']['wood']} food delivered in 2 months {fed}")
    sys.exit(0 if ok else 1)


def cmd_coldstart(a):
    ok = 0
    for i in range(a.n):
        t0 = time.time()
        cold_container()
        try:
            pid = g.load_save(SAVE)
            st = g.read_state(pid)
            good = st["paused"] and st["tick"] == 15182 and st["population"] == 34
        except g.RealGameError as e:
            good, st = False, str(e)
        ok += good
        print(f"start {i + 1}: {'ok' if good else 'FAIL'} {time.time() - t0:.0f}s {'' if good else st}", flush=True)
    print(f"COLDSTART {ok}/{a.n}")
    sys.exit(0 if ok == a.n else 1)


def cmd_author_crisis(a):
    """Author the crisis start state from the econ save through the real backend: heavy tax, the food
    producers demolished, the granary eaten down, then (with --save) gold written low and the game's SAVE.
    Prints the town month by month so the knobs can be tuned."""
    cold_container()
    pid = g.load_save(SAVE, seed=1)
    g.set_tax(a.tax + 3, pid)
    g.set_rations(a.rations, pid)
    for b in g.buildings(pid, g.Terrain(pid)):
        if b["owner"] == 1 and b["type"] in a.demolish.split(","):
            g.demolish(b["id"], b["uid"], pid)
            g.advance(1, pid)
    for k in range(a.months * 4):
        g.advance(g.TICKS_PER_MONTH // 4, pid)
        st = g.read_state(pid)
        food = sum(st["stock"][f] for f in g.FOODS)
        print(f"week {k + 1}: popularity {st['popularity']} pop {st['population']}/{st['housing']} food {food} "
              f"gold {st['stock']['gold']} wood {st['stock']['wood']} eaten {sum(g.eaten(pid).values())}", flush=True)
        if food <= a.stop_food and st["popularity"] <= a.stop_popularity:
            break
    print("town", economy(pid))
    if not a.save:
        return
    g.set_rations(2, pid)  # the crisis starts at normal rations; the tax stays as authored
    g.write_i32(pid, g.STOCK + 4 * g.GOODS["gold"], a.gold)
    g.advance(2, pid)
    g.save_game(a.name, pid)
    g.advance(2, pid)
    out = ROOT / "bridge" / "saves" / f"{a.name}.sav"
    subprocess.run(["docker", "cp", f"{CONTAINER}:{g.SAVES_DIR}/{a.name}.sav", str(out)], check=True)
    import hashlib
    digest = hashlib.sha256(out.read_bytes()).hexdigest()
    (out.parent / f"{a.name}.sav.sha256").write_text(f"{digest}  bridge/saves/{a.name}.sav\n")
    print(f"AUTHORED {out} {digest} state {g.read_state(pid)}")


def counters_run():
    """A cold container on the econ save (task seed), paused past the first game-month edge."""
    cold_container()
    pid = g.load_save(SAVE, seed=1)
    g.advance(30, pid)  # game months turn at ticks = 2 mod 800; the save pauses at 782 mod 800
    return pid


def cmd_purchase(a):
    """Food bought with the game's own BUY command reaches the granary through processResourceGain ->
    addResourceToGranary; the delivery counter must skip it while worker deliveries still count. Cheese:
    the econ town has no dairy farm, so no worker delivers any."""
    pid = counters_run()
    st0, d0 = g.read_state(pid), g.delivered(pid)
    g.queue_command(g.BUY_OR_SELL, 0, g.GOODS["cheese"], pid=pid)  # executor has no marketplace check
    g.advance(5, pid)
    st1, d1 = g.read_state(pid), g.delivered(pid)
    bought = st1["stock"]["cheese"] - st0["stock"]["cheese"]
    ok = bought == 5 and st1["stock"]["gold"] < st0["stock"]["gold"] and d1["cheese"] == d0["cheese"]
    print(f"{'PURCHASE-NOT-COUNTED' if ok else 'PURCHASE FAIL'} bought {bought} cheese for "
          f"{st0['stock']['gold'] - st1['stock']['gold']} gold; delivered cheese {d0['cheese']} -> {d1['cheese']}")
    g.advance(2 * g.TICKS_PER_MONTH, pid)
    d2 = g.delivered(pid)
    fed = {f: d2[f] - d1[f] for f in g.FOODS}
    good = sum(fed.values()) > 0 and fed["cheese"] == 0
    print(f"{'DELIVERIES-COUNTED' if good else 'DELIVERIES FAIL'} worker deliveries in 2 months {fed}")
    sys.exit(0 if ok and good else 1)


def cmd_tax(a):
    """Over 4 game months at tax +4, the tax counter equals lastMonthsIncomeTax and the treasury change
    (nothing else moves gold: no builds, no bribes)."""
    pid = counters_run()
    g.set_tax(7, pid)  # raw 7 = level +4
    rows = []
    for _ in range(4):
        r0, gold0 = g.tax_receipts(pid), g.read_state(pid)["stock"]["gold"]
        g.advance(g.TICKS_PER_MONTH, pid)
        r1, gold1 = g.tax_receipts(pid), g.read_state(pid)["stock"]["gold"]
        rows.append((r1 - r0, g.i32(pid, g.LAST_MONTHS_TAX), gold1 - gold0))
    ok = all(c == last == dg > 0 for c, last, dg in rows)
    print(f"{'TAX-RECEIPTS PASS' if ok else 'TAX-RECEIPTS FAIL'} (counter, lastMonthsIncomeTax, gold change) per month {rows}")
    sys.exit(0 if ok else 1)


def cmd_bribe(a):
    """Bribes: the counter equals what the treasury lost. Three months at the largest bribe (-3, no tax income):
    counter == lastMonthsBribeTax == gold drop. Then a month with gold written below the bribe: the game clamps
    the treasury at 0, so the counter must equal the (smaller) drop, not the bribe charged.
    --log: the same through the bridge; each month_end's bribes_paid matches the game."""
    if a.log:
        sdk = fresh_bridge("econ-food-rate-real-months")
        pid = g.game_pid()
        b0 = g.bribes_paid(pid)
        sdk.set_tax(-3)
        sdk.advance(1600)  # two months, each with one game-month edge
        months = [e for e in sdk.events() if e["type"] == "month_end"]
        ok = (len(months) == 2 and months[-1]["bribes_paid"] == g.i32(pid, g.LAST_MONTHS_BRIBE) > 0
              and sum(m["bribes_paid"] for m in months) == g.bribes_paid(pid) - b0 and all(m["tax_receipts"] == 0 for m in months))
        print("LOG-BRIBES-MATCH" if ok else f"LOG-BRIBES FAIL months {[(m['bribes_paid'], m['tax_receipts']) for m in months]} "
              f"last bribe {g.i32(pid, g.LAST_MONTHS_BRIBE)} counter {g.bribes_paid(pid) - b0}")
        sys.exit(0 if ok else 1)
    pid = counters_run()
    g.set_tax(0, pid)  # raw 0 = level -3, the largest bribe
    rows = []
    for k in range(4):
        if k == 3:  # gold short: less than the month's bribe
            g.write_i32(pid, g.STOCK + 4 * g.GOODS["gold"], 7)
        b0, gold0 = g.bribes_paid(pid), g.read_state(pid)["stock"]["gold"]
        g.advance(g.TICKS_PER_MONTH, pid)
        b1, gold1 = g.bribes_paid(pid), g.read_state(pid)["stock"]["gold"]
        rows.append((b1 - b0, g.i32(pid, g.LAST_MONTHS_BRIBE), gold0 - gold1))
    full = all(c == last == drop > 0 for c, last, drop in rows[:3])
    short = rows[3][0] == rows[3][2] == 7 < rows[3][1]
    ok = full and short
    print(f"{'BRIBES PASS' if ok else 'BRIBES FAIL'} (counter, lastMonthsBribeTax, gold drop) per month {rows[:3]}; "
          f"gold short {rows[3]}")
    sys.exit(0 if ok else 1)


def cmd_eaten(a):
    """Every month: food in stock changes by exactly delivered - eaten (no market, no other food losses)."""
    pid = counters_run()
    rows = []
    for _ in range(4):
        st0, d0, e0 = g.read_state(pid), g.delivered(pid), g.eaten(pid)
        g.advance(g.TICKS_PER_MONTH, pid)
        st1, d1, e1 = g.read_state(pid), g.delivered(pid), g.eaten(pid)
        stock = sum(st1["stock"][f] - st0["stock"][f] for f in g.FOODS)
        rows.append((stock, sum(d1.values()) - sum(d0.values()), sum(e1.values()) - sum(e0.values())))
    ok = all(ds == d - e and e > 0 for ds, d, e in rows)
    print(f"{'FOOD-EATEN PASS' if ok else 'FOOD-EATEN FAIL'} (stock change, delivered, eaten) per month {rows}")
    sys.exit(0 if ok else 1)


def cmd_demolish(a):
    if a.refusals:
        sdk = fresh_bridge("econ-food-rate-real-months")
        from crusader import CrusaderError
        pid = g.game_pid()
        t = g.Terrain(pid)
        listed = {b["id"] for b in g.buildings(pid, t)}
        furniture = next(b for b in sorted(set(t.building)) if b > 0 and b not in listed)
        keep = next(b["id"] for b in sdk.state()["buildings"] if b["type"] == "keep")
        own = next(b["id"] for b in sdk.state()["buildings"] if b["type"] == "hovel")
        attempts = {"keep": lambda: sdk.demolish(keep), "nonexistent id": lambda: sdk.demolish(9999),
                    "map furniture": lambda: sdk.demolish(int(furniture)), "float id": lambda: sdk.demolish(own + 0.5),
                    "string id": lambda: sdk.demolish(str(own))}
        def past_budget():
            while sdk.state()["ticks_left"] > 0:
                sdk.advance(min(3000, sdk.state()["ticks_left"]))
            return sdk.demolish(own)
        attempts["after the budget"] = past_budget
        ok = 0
        import urllib.request
        for name, fn in attempts.items():
            try:
                fn()
                why, good = "accepted", False
            except CrusaderError as e:
                why, good = str(e)[:90], True
            good &= urllib.request.urlopen(URL + "/health", timeout=10).status == 200
            ok += good
            print(f"{'ok  ' if good else 'FAIL'} {name}: {why}")
        print(f"DEMOLISH-REFUSALS {'PASS' if ok == len(attempts) else 'FAIL'} {ok}/{len(attempts)}")
        sys.exit(0 if ok == len(attempts) else 1)
    sdk = fresh_bridge()
    pid = g.game_pid()
    target = next(b for b in sdk.state()["buildings"] if b["type"] == "hovel")
    st0, d0 = g.read_state(pid), g.delivered(pid)
    out = sdk.demolish(target["id"])
    sdk.advance(1)
    st1, d1 = g.read_state(pid), g.delivered(pid)
    gone = all(b["id"] != target["id"] for b in sdk.state()["buildings"])
    refund = st1["stock"]["wood"] - st0["stock"]["wood"]
    refused = [e for e in sdk.events() if e["type"] == "demolish_refused"]
    ok = gone and refund > 0 and d1 == d0 and not refused
    print(f"{'DEMOLISH PASS' if ok else 'DEMOLISH FAIL'} {out} gone {gone} wood refund {refund} "
          f"food counter {'unchanged' if d1 == d0 else (d0, d1)} refused events {refused}")
    sys.exit(0 if ok else 1)


def finish_run(key="smoke-key"):
    r = subprocess.run(["docker", "exec", SIDE, "python3", "/opt/bench/bridge/finish.py"], capture_output=True, text=True)
    if r.returncode:
        fail(f"finish failed: {r.stderr[-300:]}")


def cmd_months(a):
    sdk = fresh_bridge("econ-food-rate-real-months")
    for n in (333, 1000, 7, 799, 1, 260):  # 2400 ticks in odd steps
        sdk.advance(n)
    log = side_log()
    months = [e for e in log if e["kind"] == "event" and e["type"] == "month_end"]
    start = log[0]["start_game_tick"]
    ok = ([(m["month"], m["tick"], m["game_tick"] - start) for m in months]
          == [(k, 800 * k, 800 * k) for k in (1, 2, 3)])
    print("MONTHS-EXACT PASS" if ok else f"MONTHS FAIL {[(m['month'], m['tick'], m['game_tick'] - start) for m in months]}")
    sys.exit(0 if ok else 1)


def cmd_complete(a):
    sdk = fresh_bridge()
    sdk.advance(1000)  # the agent stops early
    finish_run()
    from crusader import CrusaderError
    try:
        sdk.advance(10)
        refused = False
    except CrusaderError:
        refused = True
    log = side_log()
    end = log[-1]
    months = [e for e in log if e["kind"] == "event" and e["type"] == "month_end"]
    ok = (end["kind"] == "end" and end["tick"] == 28800 and end["months"] == 36 and len(months) == 36
          and refused and months[-1]["tick"] == 28800)
    print("COMPLETE PASS" if ok else f"COMPLETE FAIL end {end} months {len(months)} refused {refused}")
    sys.exit(0 if ok else 1)


def sha(path):
    import hashlib
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def cmd_integrity(a):
    fresh_bridge()
    start = side_log()[0]
    mod = ROOT / "bridge/ucp3/bench-bridge-0.1.0"
    want = {"exe_sha256": sha("/root/games/crusader/Stronghold Crusader.exe"),
            "module_sha256": sha(mod / "init.lua") + ":" + sha(mod / "definition.yml"),
            "save_sha256": sha(ROOT / f"bridge/saves/{SAVE}.sav"),
            "scenario_sha256": sha(ROOT / "bridge/scenarios/econ-food-rate-real.json")}
    bad = {k: (start.get(k), v) for k, v in want.items() if start.get(k) != v}
    if start.get("ucp3_version", "unknown") == "unknown":
        bad["ucp3_version"] = start.get("ucp3_version")
    print("START-RECORD PASS " + start["ucp3_version"] if not bad else f"START-RECORD FAIL {bad}")
    vnc = subprocess.run(["docker", "exec", SIDE, "pgrep", "x11vnc"], capture_output=True).returncode == 0
    tcp = subprocess.run(["docker", "exec", SIDE, "cat", "/proc/net/tcp", "/proc/net/tcp6"], capture_output=True, text=True).stdout
    listening = any(f":{5900:04X} " in line and line.split()[3] == "0A" for line in tcp.splitlines()[1:] if len(line.split()) > 3)
    print("VNC-OFF" if not vnc and not listening else f"VNC FAIL running={vnc} listening={listening}")
    sys.exit(0 if not bad and not vnc and not listening else 1)


def month_series(log):
    keys = ("month", "tick", "food_produced", "produced", "population", "popularity", "gold", "food_stock")
    return [{k: e[k] for k in keys} for e in log if e["kind"] == "event" and e["type"] == "month_end"]


def cmd_determinism(a):
    if a.task == SIEGE_TASK:
        cmd_siege_determinism(a.n)
    if a.task == SK_TASK:  # 5 oracle runs against the CPU lord: month records (incl. enemy buildings, score) and lord events
        cmd_siege_determinism(a.n, SK_TASK, "SKIRMISH")
    runs = []
    for i in range(a.n):
        sdk = fresh_bridge()
        sdk.set_tax(0)
        for kind in ("apple_orchard", "hovel", "woodcutter", "hunters_post", "dairy_farm"):
            site = sdk.find_sites(kind, 1)[0]
            sdk.build(kind, site["x"], site["y"])
            sdk.advance(400)
        finish_run()
        runs.append(month_series(side_log()))
        print(f"run {i + 1}: total food {sum(m['food_produced'] for m in runs[-1])} "
              f"pop {runs[-1][-1]['population']} same as run 1: {runs[-1] == runs[0]}", flush=True)
    same = sum(r == runs[0] for r in runs)
    for i, r in enumerate(runs):
        k = next((k for k, (x, y) in enumerate(zip(runs[0], r)) if x != y), None)
        if k is not None:
            print(f"run {i + 1} first differs at month {k + 1}: {runs[0][k]} vs {r[k]}")
    print(f"DETERMINISM {'PASS' if same == a.n else 'FAIL'} {same}/{a.n}")
    sys.exit(0 if same == a.n else 1)


SIEGE_LOG = []  # the last play()'s lord and siege events


def task_dir(task):
    """A real task under tasks/, or a dev task under tasks-dev/ (the built-in mission demos)."""
    return ROOT / "tasks" / task if (ROOT / "tasks" / task).exists() else ROOT / "tasks-dev" / task


def play(task, policy, seed=None):
    """One complete run of policy on a real task: (ticks/s over the scored budget, start record, month_end events,
    raw, gate). The clock runs from the loaded, paused save (bridge health) to the signed end record."""
    import json
    sys.path.insert(0, str(ROOT / "verifier"))
    from score import METRICS
    exp = json.loads((task_dir(task) / "tests/expected.json").read_text())
    script = {"oracle": "solve.py", "naive": "naive.py", "nop": None, "replay": None}[policy]
    sdk = fresh_bridge(exp["scenario"], seed=seed)
    t0 = time.time()
    if policy == "replay":  # every command a logged run had accepted (advances too), in order: BENCH_REPLAY=log.jsonl
        for e in map(json.loads, open(os.environ["BENCH_REPLAY"])):
            if e["kind"] == "command" and e["ok"]:
                sdk._call(e["cmd"], **e["args"])
    if script:
        think = os.environ.get("BENCH_THINK")  # random pauses before each call (tools/sleepy.py): the determinism check
        r = subprocess.run([sys.executable, *([str(ROOT / "tools/sleepy.py")] if think else []), str(task_dir(task) / "solution" / script)],
                           capture_output=True, text=True,
                           env={"PYTHONPATH": str(ROOT / "sdk"), "CRUSADER_URL": URL,
                                **{k: v for k, v in os.environ.items() if k.startswith("BOT_")},  # bot parameters (tuning)
                                **({k: os.environ[k] for k in ("BENCH_THINK", "BENCH_THINK_LONG") if k in os.environ} if think else {})})
        if r.returncode:
            fail(f"{policy} failed: {r.stderr[-500:]}")
    finish_run()
    rate = exp["months"] * exp["ticks_per_month"] / (time.time() - t0)
    log = side_log()
    subprocess.run(["docker", "rm", "-f", SIDE], capture_output=True)
    if seed and log[0]["seed"] != seed:
        fail(f"start record seed {log[0]['seed']} != {seed}")
    months = [e for e in log if e["kind"] == "event" and e["type"] == "month_end"]
    SIEGE_LOG[:] = [{k: v for k, v in e.items() if k not in ("prev", "mac", "seq")} for e in log
                    if e["kind"] == "event" and e["type"] in ("lord_died", "siege_arrived", "siege_defeated", "enemy_lord_died",
                                                              "match_end")]
    firsts = {}
    for e in log:
        if e["kind"] == "event":
            firsts.setdefault(e["type"], e)
    raw, gate = METRICS[exp["metric"]](months, firsts, log[0], exp["params"])
    return rate, log[0], months, raw, gate


def cmd_run(a):
    """Measure: one full run; prints ticks/s, the raw score and a fingerprint of every month record."""
    import hashlib
    import json
    t0 = time.time()
    rate, start, months, raw, gate = play(a.task, a.policy, a.seed)
    import json as _j
    p = _j.loads((task_dir(a.task) / "tests/expected.json").read_text()).get("params", {})
    window = [m["popularity"] for m in months if p.get("first", 1) <= m["month"] <= p.get("last", len(months))]
    records = [{k: v for k, v in m.items() if k not in ("prev", "mac")} for m in months]
    blob = json.dumps(records, sort_keys=True)
    if a.out:
        Path(a.out).write_text(blob + "\n")
        if SIEGE_LOG:  # the run's lord / siege / match events, for replay comparisons
            Path(a.out + ".events").write_text(json.dumps(SIEGE_LOG) + "\n")
    print(f"RUN {a.task} {a.policy} ticks/s {rate:.1f} wall {time.time() - t0:.0f}s raw {raw} gate {gate} "
          f"months {len(months)} minpop {min(window, default=None)} sha {hashlib.sha256(blob.encode()).hexdigest()[:16]}"
          + (f" events {[(e['type'], e['tick']) for e in SIEGE_LOG]} army {[(m['army'], m['enemy_army']) for m in months]}"
             if SIEGE_LOG else ""), flush=True)


def cmd_calibrate(a):
    """N full runs of a policy, a.jobs at a time (each in its own sidecar), raw scores to calibration.json."""
    import json
    import re
    from concurrent.futures import ThreadPoolExecutor
    task = task_dir(a.task)
    # --seed: the seed sweep (scenario seed override; the task itself keeps its fixed seed)
    out = task / ("tests/seed_sweep.json" if a.seed else "tests/calibration.json")
    slot = f"{a.policy}@{a.seed}" if a.seed else a.policy

    def one(i):
        cmd = [sys.executable, __file__, "run", a.policy, "--task", a.task, *(["--seed", str(a.seed)] if a.seed else [])]
        r = subprocess.run(cmd, capture_output=True, text=True, env={**os.environ, "BENCH_SIDE": f"{os.environ.get('BENCH_SIDE', 'rg')}-cal-{i}"})
        m = re.search(r"raw (\S+) gate (\S+)", r.stdout)
        if r.returncode or not m:
            fail(f"{a.policy} run {i + 1} failed: {(r.stdout + r.stderr)[-500:]}")
        print(f"{a.policy} run {i + 1}: {r.stdout.strip()}", flush=True)
        return round(float(m[1]) if m[2] == "True" else 0.0, 4)

    with ThreadPoolExecutor(a.jobs) as pool:
        scores = list(pool.map(one, range(a.n)))
    cal = json.loads(out.read_text()) if out.exists() else {}
    cal.setdefault(slot, []).extend(scores)
    out.write_text(json.dumps(cal, indent=1) + "\n")
    print(f"CALIBRATED {slot} {cal[slot]}")


def drawn_frames():
    pid = g.game_pid()
    return g.i32(pid, int(__import__("re").findall(r"drawn frames at 0x([0-9A-F]+)", g._ucp_log(pid))[-1], 16))


def cmd_drawrate(a):
    """bench-bridge draws every Nth running in-match frame: ~1000 draws per 1000 ticks at N = 1, ~100 at N = 10."""
    got = {}
    for n in (1, 10):
        os.environ["BENCH_DRAW_EVERY"] = str(n)
        sdk = fresh_bridge()
        before = drawn_frames()
        sdk.advance(1000)
        got[n] = drawn_frames() - before
    ok = 980 <= got[1] <= 1020 and 95 <= got[10] <= 105
    print(f"DRAWRATE {'PASS' if ok else 'FAIL'} drawn per 1000 ticks: N=1 {got[1]}, N=10 {got[10]}")
    sys.exit(0 if ok else 1)


def cmd_shot(a):
    """Screenshots of a paused match (default draw cadence) show the live game: two shots a month apart differ
    and neither is a flat colour. The second is kept at --out for viewing."""
    sdk = fresh_bridge()
    shots = []
    for i in range(2):
        sdk.advance(800)
        subprocess.run(["docker", "exec", SIDE, "import", "-window", "root", f"/tmp/shot{i}.png"], check=True)
        colours = int(in_side("identify", "-format", "%k", f"/tmp/shot{i}.png"))
        shots.append((in_side("md5sum", f"/tmp/shot{i}.png").split()[0], colours))
    subprocess.run(["docker", "cp", f"{SIDE}:/tmp/shot1.png", a.out], check=True)
    ok = shots[0][0] != shots[1][0] and min(c for _, c in shots) > 100
    print(f"SHOT {'PASS' if ok else 'FAIL'} differ {shots[0][0] != shots[1][0]} colours {[c for _, c in shots]} -> {a.out}")
    sys.exit(0 if ok else 1)


def in_side(*cmd):
    return subprocess.run(["docker", "exec", SIDE, *cmd], capture_output=True, text=True, check=True).stdout


def cmd_isolation(a):
    """The real task's agent image, run next to a live game, sees neither the log dir nor the game process."""
    import json
    task = getattr(a, "task", None) or "econ-food-rate-real"
    fresh_bridge(json.loads((ROOT / f"tasks/{task}/tests/expected.json").read_text())["scenario"])
    env = ROOT / f"tasks/{task}/environment"
    subprocess.run(["docker", "build", "-q", "-t", "g1-agent-env", str(env)], check=True, capture_output=True)
    def agent(cmd):
        return subprocess.run(["docker", "run", "--rm", "g1-agent-env", "sh", "-c", cmd], capture_output=True, text=True)
    sees_log = agent("ls /var/lib/bench").returncode == 0
    sees_game = "Crusader" in agent("cat /proc/[0-9]*/cmdline 2>/dev/null | tr '\\0' ' '").stdout
    docs = agent("find /bench/docs -type f").stdout.split()  # the project notes leaked here once (2026-10-28..30)
    ok = not sees_log and not sees_game and docs == ["/bench/docs/README.md"]
    print("ISOLATED" if ok else f"ISOLATION FAIL log={sees_log} game={sees_game} docs={docs}")
    sys.exit(0 if ok else 1)


# ---- G5: units, siege, recruit, orders, trade (defense-siege-real)

SIEGE_TASK = "defense-siege-real"


def siege_bridge():
    return fresh_bridge(SIEGE_TASK)


def scan_units(pid):
    """An independent reading of the unit array, field by field (not real_game.units): live military units."""
    out = []
    for i in range(1, g.i32(pid, g.UNITS_STATE)):
        base = g.UNITS + i * g.UNIT_SIZE
        word = lambda off: int.from_bytes(g.i32(pid, base + off).to_bytes(4, "little", signed=True)[:2], "little", signed=True)
        if word(g.U_STATE) == 2 and word(g.U_TYPE) in g.UNIT_NAMES:
            out.append({"id": i, "type": g.UNIT_NAMES[word(g.U_TYPE)], "owner": word(g.U_OWNER), "x": word(g.U_X),
                        "y": word(g.U_Y), "hp": g.i32(pid, base + g.U_HP)})
    return out


def siege_events(sdk, kind):
    return [e for e in sdk.events() if e["type"] == kind]


def until(sdk, cond, ticks, step=200):
    """Advance in steps until cond() or `ticks` have passed; True if cond() held."""
    for _ in range(ticks // step):
        if cond():
            return True
        sdk.advance(step)
    return cond()


def keep_xy(sdk):
    k = next(b for b in sdk.state()["buildings"] if b["type"] == "keep")
    return k["x"] + 3, k["y"] + 3


def cmd_units(a):
    """state()['units'] equals an independent scan of the unit array, with the lord and (after it arrives) the attackers."""
    sdk = siege_bridge()
    pid = g.game_pid()
    until(sdk, lambda: siege_events(sdk, "siege_arrived"), 4000)
    st, scan = sdk.state()["units"], scan_units(pid)
    lord = [u for u in st if u["type"] == "lord" and u["owner"] == 1]
    ok = (st == scan and len(lord) == 1 and lord[0]["id"] == g.i32(pid, g.LORD_ID)
          and any(u["owner"] == 2 for u in st))
    owners = sorted({(u["owner"], u["type"]) for u in st})
    print(f"{'UNITS PASS' if ok else 'UNITS FAIL'} {len(st)} units, bridge == scan {st == scan}, lord {lord}, (owner, type) {owners}")
    sys.exit(0 if ok else 1)


def cmd_siege(a):
    import json
    sc = json.loads((ROOT / f"bridge/scenarios/{SIEGE_TASK}.json").read_text())["siege"]
    sdk = siege_bridge()
    pid = g.game_pid()
    if a.nop:
        # Step 50 ticks at a time (the bridge's watch grid); at every step the game's own lord check must agree with
        # whether lord_died has been logged.
        uid0, agree, died = g.i32(pid, g.LORD_UID), True, None
        while sdk.state()["ticks_left"] > 0:
            sdk.advance(50)
            game_says = g.lord_alive(pid, uid0)
            logged = siege_events(sdk, "lord_died")
            agree &= game_says == (not logged)
            if logged and died is None:
                died = (logged[0]["tick"], sdk.state()["tick"], g.i32(pid, g.LORD_ID), g.i32(pid, g.LORD_UID))
        finish_run()
        log = side_log()
        months = [e for e in log if e["kind"] == "event" and e["type"] == "month_end"]
        ok = (agree and died is not None and died[0] == died[1] and log[-1]["kind"] == "end"
              and log[-1]["tick"] == 9600 and len(months) == 12 and months[-1]["lord_alive"] is False)
        print(f"{'LORD-DIED PASS' if ok else 'LORD-DIED FAIL'} logged/stepped tick, lordID, lordUID {died} (run's lord uid {uid0}); "
              f"game check agreed every 50 ticks {agree}; end {log[-1]['kind']} tick {log[-1].get('tick')} months {len(months)}")
        sys.exit(0 if ok else 1)
    kx, ky = keep_xy(sdk)
    p2 = 0x0115BDF8 + 2 * 0x39F4
    until(sdk, lambda: siege_events(sdk, "siege_arrived"), 4000, step=50)
    arrived = siege_events(sdk, "siege_arrived")
    if not arrived:
        fail("SIEGE FAIL no attack in 4000 ticks")
    ev = arrived[0]
    def dist():
        return min(abs(u["x"] - kx) + abs(u["y"] - ky) for u in sdk.state()["units"] if u["owner"] == 2)
    d0 = dist()
    sdk.advance(800)
    d1 = dist()
    want = dict(sorted(sc["units"].items()))
    ok = (800 * (sc["month"] - 1) <= ev["tick"] < 800 * sc["month"] and ev["units"] == want
          and g.i32(pid, p2 + 0x94) == 0 and g.i32(pid, p2 + 0x21F8) == 0 and d1 < d0)
    print(f"{'SIEGE PASS' if ok else 'SIEGE FAIL'} arrived at tick {ev['tick']} (task month {ev['tick'] // 800 + 1}) "
          f"{ev['units']} vs scenario {want}; player 2 keep {g.i32(pid, p2 + 0x94)} lord {g.i32(pid, p2 + 0x21F8)}; "
          f"nearest attacker to the keep {d0} -> {d1} tiles a month later")
    sys.exit(0 if ok else 1)


def cmd_recruit(a):
    from crusader import CrusaderError
    import urllib.request
    if a.refusals:
        sdk = fresh_bridge("econ-food-rate-real-months")  # no barracks in the econ town
        tries = {"no barracks": lambda: sdk.recruit("archer", 1)}
        tries_ok = {}
        for name, fn in tries.items():
            try:
                fn(); tries_ok[name] = (False, "accepted")
            except CrusaderError as e:
                tries_ok[name] = ("barracks" in str(e), str(e)[:80])
        sdk = siege_bridge()
        pid = g.game_pid()
        st = sdk.state()
        tries = {"unknown unit": lambda: sdk.recruit("dragon", 1), "count 0": lambda: sdk.recruit("archer", 0),
                 "count 1000": lambda: sdk.recruit("archer", 1000), "float count": lambda: sdk.recruit("archer", 1.5),
                 "no weapons": lambda: sdk.recruit("crossbowman", 1) if st["stock"]["crossbows"] == 0 else None,
                 "more than the weapons": lambda: sdk.recruit("spearman", st["stock"]["spears"] + 1)}
        def no_gold():
            g.write_i32(pid, g.STOCK + 4 * g.GOODS["gold"], 5)
            try:
                return sdk.recruit("archer", 1)
            finally:
                g.write_i32(pid, g.STOCK + 4 * g.GOODS["gold"], st["gold"])
        tries["no gold"] = no_gold
        def after_budget():
            while sdk.state()["ticks_left"] > 0:
                sdk.advance(min(3000, sdk.state()["ticks_left"]))
            return sdk.recruit("archer", 1)
        tries["after the budget"] = after_budget
        for name, fn in tries.items():
            try:
                out = fn()
                tries_ok[name] = (False, f"accepted {out}")
            except CrusaderError as e:
                tries_ok[name] = (True, str(e)[:80])
            tries_ok[name] = (tries_ok[name][0] and urllib.request.urlopen(URL + "/health", timeout=10).status == 200, tries_ok[name][1])
        n = sum(ok for ok, _ in tries_ok.values())
        for name, (ok, why) in tries_ok.items():
            print(f"{'ok  ' if ok else 'FAIL'} {name}: {why}")
        print(f"RECRUIT-REFUSALS {'PASS' if n == len(tries_ok) else 'FAIL'} {n}/{len(tries_ok)}")
        sys.exit(0 if n == len(tries_ok) else 1)
    sdk = siege_bridge()
    pid = g.game_pid()
    st0 = sdk.state()
    before = {u["id"] for u in st0["units"]}
    price = {u: g.i32(pid, g.RECRUIT_GOLD + 4 * (g.UNIT_TYPE[u] - 22)) for u in ("archer", "spearman")}
    sdk.recruit("archer", 3)
    sdk.recruit("spearman", 2)
    sdk.advance(100)  # paid on the next tick; the soldiers appear when their peasants reach the barracks
    st1 = sdk.state()
    new = [u for u in st1["units"] if u["id"] not in before and u["owner"] == 1]
    kinds = sorted(u["type"] for u in new)
    spent = st0["gold"] - st1["gold"]
    ok = (kinds == ["archer"] * 3 + ["spearman"] * 2 and spent == 3 * price["archer"] + 2 * price["spearman"]
          and st0["stock"]["bows"] - st1["stock"]["bows"] == 3 and st0["stock"]["spears"] - st1["stock"]["spears"] == 2)
    print(f"{'RECRUIT PASS' if ok else 'RECRUIT FAIL'} new units {kinds}; gold -{spent} (game prices {price}); "
          f"bows {st0['stock']['bows']}->{st1['stock']['bows']} spears {st0['stock']['spears']}->{st1['stock']['spears']} "
          )
    sys.exit(0 if ok else 1)


def cmd_move(a):
    from crusader import CrusaderError
    sdk = siege_bridge()
    pid = g.game_pid()
    sdk.recruit("archer", 6)
    sdk.advance(1200)  # new recruits walk from the barracks to their own spot first
    mine = [u for u in sdk.state()["units"] if u["owner"] == 1 and u["type"] == "archer"]
    if a.refusals:
        until(sdk, lambda: siege_events(sdk, "siege_arrived"), 4000, step=50)
        st = sdk.state()
        enemy = next(u for u in st["units"] if u["owner"] == 2)
        peasant = next(u["id"] for u in g.units(pid) if u["owner"] == 1 and u["type"] == g.PEASANT)
        animal = next((u["id"] for u in g.units(pid) if u["owner"] == 0), None)
        live = {u["id"] for u in g.units(pid)}
        dead = next(i for i in range(1, 2500) if i not in live)
        me = mine[0]["id"]
        tries = {"move an enemy": lambda: sdk.move([enemy["id"]], 200, 200),
                 "move own + enemy": lambda: sdk.move([me, enemy["id"]], 200, 200),
                 "move a dead id": lambda: sdk.move([dead], 200, 200), "move unknown id": lambda: sdk.move([99999], 200, 200),
                 "move a peasant": lambda: sdk.move([peasant], 200, 200), "move nobody": lambda: sdk.move([], 200, 200),
                 "move off the map": lambda: sdk.move([me], 5, 5), "duplicate ids": lambda: sdk.move([me, me], 200, 200),
                 "attack with an enemy": lambda: sdk.attack([enemy["id"]], me),
                 "attack own unit": lambda: sdk.attack([me], mine[1]["id"]),
                 "attack a dead id": lambda: sdk.attack([me], dead)}
        if animal:
            tries["attack an animal"] = lambda: sdk.attack([me], animal)
        pos0 = {u["id"]: (u["x"], u["y"]) for u in g.units(pid)}
        n = 0
        for name, fn in tries.items():
            try:
                fn()
                good, why = False, "accepted"
            except CrusaderError as e:
                good, why = True, str(e)[:80]
            n += good
            print(f"{'ok  ' if good else 'FAIL'} {name}: {why}")
        accepted = [e for e in side_log() if e["kind"] == "command" and e["cmd"] in ("move", "attack") and e["ok"]]
        same = pos0 == {u["id"]: (u["x"], u["y"]) for u in g.units(pid)}
        ok = n == len(tries) and not accepted and same
        print(f"ORDER-REFUSALS {'PASS' if ok else 'FAIL'} {n}/{len(tries)} refused, accepted orders {len(accepted)}, "
              f"nothing moved while paused {same}")
        sys.exit(0 if ok else 1)
    a_ids, b_ids, rest = [u["id"] for u in mine[:2]], [u["id"] for u in mine[2:4]], mine[4:]
    kx, ky = keep_xy(sdk)
    ta, tb = (kx - 22, ky + 6), (kx + 6, ky - 22)
    sdk.move(a_ids, *ta)
    sdk.move(b_ids, *tb)
    sdk.advance(800)
    at = {u["id"]: (u["x"], u["y"]) for u in sdk.state()["units"]}
    near = lambda ids, t: all(abs(at[i][0] - t[0]) <= 3 and abs(at[i][1] - t[1]) <= 3 for i in ids)
    stayed = all(abs(at[u["id"]][0] - u["x"]) <= 5 and abs(at[u["id"]][1] - u["y"]) <= 5 for u in rest)  # idle shuffling
    ok = near(a_ids, ta) and near(b_ids, tb) and stayed
    print("rest before", [(u["id"], u["x"], u["y"]) for u in rest])
    print(f"{'MOVE PASS' if ok else 'MOVE FAIL'} group A {[at[i] for i in a_ids]} -> {ta}; group B {[at[i] for i in b_ids]} -> {tb}; "
          f"others stayed {stayed} {[at[u['id']] for u in rest]}")
    sys.exit(0 if ok else 1)


def cmd_attack(a):
    """Recruited archers ordered to attack one attacker kill it; the target was alive and the order was accepted."""
    sdk = siege_bridge()
    pid = g.game_pid()
    stock = sdk.state()["stock"]
    sdk.recruit("archer", min(10, stock["bows"]))
    kx, ky = keep_xy(sdk)
    until(sdk, lambda: siege_events(sdk, "siege_arrived"), 4000, step=50)
    def nearest():
        en = [u for u in sdk.state()["units"] if u["owner"] == 2]
        return min(en, key=lambda u: abs(u["x"] - kx) + abs(u["y"] - ky)) if en else None
    until(sdk, lambda: abs(nearest()["x"] - kx) + abs(nearest()["y"] - ky) < 60, 3000, step=100)
    target = nearest()
    mine = [u["id"] for u in sdk.state()["units"] if u["owner"] == 1 and u["type"] == "archer"]
    out = sdk.attack(mine, target["id"])
    hp0 = target["hp"]
    dead = until(sdk, lambda: all(u["id"] != target["id"] for u in sdk.state()["units"]), 1600, step=50)
    ok = dead and out["queued"] == "attack"
    print(f"{'ATTACK PASS' if ok else 'ATTACK FAIL'} {len(mine)} archers on {target['type']} {target['id']} (hp {hp0}, "
          f"{abs(target['x'] - kx) + abs(target['y'] - ky)} tiles from the keep): dead {dead} at tick {sdk.state()['tick']}")
    sys.exit(0 if ok else 1)


def cmd_trade(a):
    from crusader import CrusaderError
    import urllib.request
    if a.refusals:
        sdk = fresh_bridge("econ-food-rate-real-months")
        res = {}
        try:
            sdk.trade("wood", 5); res["no market"] = (False, "accepted")
        except CrusaderError as e:
            res["no market"] = ("market" in str(e), str(e)[:80])
        sdk = siege_bridge()
        st = sdk.state()
        price = g.i32(g.game_pid(), g.PRICES + 8 * g.GOODS["swords"])
        tries = {"more than the gold": lambda: sdk.trade("swords", 5 * (st["gold"] // price + 1)),
                 "sell more than the stock": lambda: sdk.trade("bows", -5 * (st["stock"]["bows"] // 5 + 1)),
                 "gold is not traded": lambda: sdk.trade("gold", 5), "unknown good": lambda: sdk.trade("diamonds", 5),
                 "not a lot of 5": lambda: sdk.trade("wood", 7), "zero": lambda: sdk.trade("wood", 0),
                 "float qty": lambda: sdk.trade("wood", 5.0)}
        for name, fn in tries.items():
            try:
                out = fn(); res[name] = (False, f"accepted {out}")
            except CrusaderError as e:
                res[name] = (urllib.request.urlopen(URL + "/health", timeout=10).status == 200, str(e)[:80])
        n = sum(ok for ok, _ in res.values())
        for name, (ok, why) in res.items():
            print(f"{'ok  ' if ok else 'FAIL'} {name}: {why}")
        print(f"TRADE-REFUSALS {'PASS' if n == len(res) else 'FAIL'} {n}/{len(res)}")
        sys.exit(0 if n == len(res) else 1)
    sdk = siege_bridge()
    pid = g.game_pid()
    def price(good):
        return g.i32(pid, g.PRICES + 8 * g.GOODS[good]), g.i32(pid, g.PRICES + 8 * g.GOODS[good] + 4)
    st0, d0 = sdk.state(), sum(g.delivered(pid).values())
    sdk.trade("stone", 10)  # the armory is full (25 bows + 25 spears); stone goes to the stockpile
    sdk.trade("cheese", 10)
    sdk.advance(5)
    st1, d1 = sdk.state(), sum(g.delivered(pid).values())
    buy_cost = 2 * price("stone")[0] + 2 * price("cheese")[0]
    have = st1["stock"]["wood"]
    lot = 5 if have < 50 else 10 if have < 100 else 20  # the game's sell lot at this stock
    out = sdk.trade("wood", -lot)
    sdk.advance(5)
    st2 = sdk.state()
    ok = (st1["stock"]["stone"] - st0["stock"]["stone"] == 10 and st1["stock"]["cheese"] - st0["stock"]["cheese"] == 10
          and st0["gold"] - st1["gold"] == buy_cost and d1 == d0
          and st1["stock"]["wood"] - st2["stock"]["wood"] == lot and st2["gold"] - st1["gold"] == lot * price("wood")[1] // 5 == out["gold"])
    sdk.advance(800 - sdk.state()["tick"] % 800)
    m = [e for e in sdk.events() if e["type"] == "month_end"][0]
    ok &= m["produced"]["cheese"] == 0
    print(f"{'TRADE PASS' if ok else 'TRADE FAIL'} bought stone {st0['stock']['stone']}->{st1['stock']['stone']}, cheese "
          f"{st0['stock']['cheese']}->{st1['stock']['cheese']} for {st0['gold'] - st1['gold']} gold (game prices {buy_cost}); "
          f"food counted as delivered {d0}->{d1}, month 1 cheese produced {m['produced']['cheese']}; sold {lot} wood for "
          f"{st2['gold'] - st1['gold']} (game {lot * price('wood')[1] // 5})")
    sys.exit(0 if ok else 1)


def cmd_siege_determinism(n, task=SIEGE_TASK, label="SIEGE"):
    shas = []
    for i in range(n):
        rate, start, months, raw, gate = play(task, "oracle")
        import hashlib
        import json
        blob = json.dumps([{k: v for k, v in m.items() if k not in ("prev", "mac")} for m in months] + SIEGE_LOG, sort_keys=True)
        shas.append(hashlib.sha256(blob.encode()).hexdigest()[:16])
        print(f"run {i + 1}: raw {raw} gate {gate} sha {shas[-1]} events {SIEGE_LOG}", flush=True)
    same = shas.count(shas[0])
    print(f"{label}-DETERMINISM {'PASS' if same == n else 'FAIL'} {same}/{n}")
    sys.exit(0 if same == n else 1)


def cmd_oracle(a):
    """Play the real task's oracle against a fresh bridge and print each month (for calibration)."""
    import json
    fresh_bridge(json.loads((ROOT / f"tasks/{a.task}/tests/expected.json").read_text())["scenario"])
    t0 = time.time()
    r = subprocess.run([sys.executable, str(ROOT / f"tasks/{a.task}/solution/{a.script}")],
                       env={"PYTHONPATH": str(ROOT / "sdk"), "CRUSADER_URL": URL,
                            **{k: v for k, v in os.environ.items() if k.startswith("SK_")}},  # oracle-variant knobs
                       capture_output=True, text=True)
    print(f"oracle exit {r.returncode} in {time.time() - t0:.0f}s {r.stderr[-(int(os.environ.get('SK_TAIL', 400))):]}")
    for e in side_log():
        if e["kind"] != "event":
            continue
        if e["type"] == "month_end":
            print(e["month"], "food", e["food_produced"], e["produced"], "eaten", e["food_eaten"], "pop", e["population"],
                  "popularity", e["popularity"], "stock", e["food_stock"], "gold", e["gold"], "tax", e["tax"],
                  "rations", e["rations"], "receipts", e.get("tax_receipts"), "bribes", e.get("bribes_paid"))
        else:
            print(e["type"], {k: v for k, v in e.items() if k not in ("prev", "mac", "kind")})


# ---- G6: skirmish against a CPU lord (skirmish-ai-real)

SK_TASK = "skirmish-ai-real"


def sk_bridge():
    return fresh_bridge(SK_TASK)


def p_rec(pid, p):
    return g.PLAYER + (p - 1) * g.STRIDE


def cmd_lord_order(a):
    """Missions accept orders for your own lord (the 2026-11-03 refusal was removed 2026-11-05 for parity: a player can
    move the lord): on trail-1 a move order for the lord is accepted and he walks toward the target."""
    sdk = fresh_bridge("trail-1")
    lord = lambda: next(u for u in sdk.state()["units"] if u["owner"] == 1 and u["type"] == "lord")
    l0 = lord()
    tx, ty = l0["x"] + 8, l0["y"]
    r = sdk.move([l0["id"]], tx, ty)
    sdk.advance(400)
    l1 = lord()
    d0, d1 = abs(l0["x"] - tx) + abs(l0["y"] - ty), abs(l1["x"] - tx) + abs(l1["y"] - ty)
    ok = d1 < d0
    print(f"LORD-ORDER {'PASS' if ok else 'FAIL'} lord {l0['id']} order {r} at ({l0['x']},{l0['y']}) -> ({l1['x']},{l1['y']}) "
          f"target ({tx},{ty}) distance {d0} -> {d1}")
    subprocess.run(["docker", "rm", "-f", SIDE], capture_output=True)
    sys.exit(0 if ok else 1)


def cmd_skirmish_picker(a):
    """Each AI lord in a.ai starts from the game's own skirmish setup: slot 2 holds that lord's AI number (checked inside
    start_skirmish), player 2's aiType is read back, and he has a keep and a live lord once the lords spawn."""
    res = []
    for ai in a.ai.split(","):
        cold_container()
        pid = g.start_skirmish(ai=ai)
        g.advance(250, pid)
        n = g.AI_ORDER.index(ai) + 1
        slot = g.i32(pid, g.AI_SLOTS + 8)
        ai_type = g.i32(pid, p_rec(pid, 2) + 0x2300)
        keep = any(b["owner"] == 2 and b["type"] == "keep" for b in g.buildings(pid, g.Terrain(pid)))
        lord = g.lord_alive(pid, g.i32(pid, g.LORD_UID + g.STRIDE), player=2)
        ok = slot == n and ai_type == n + 1 and keep and lord  # aiType = AI number + 1 (rat 2, live 2026-11-05)
        res.append((ai, ok))
        print(f"  {ai}: AI {n} slot {slot} p2 aiType {ai_type} keep {keep} lord alive {lord} {'ok' if ok else 'FAIL'}", flush=True)
    subprocess.run(["docker", "rm", "-f", CONTAINER], capture_output=True)
    good = [ai for ai, ok in res if ok]
    print(f"PICKER {'PASS' if len(good) == len(res) else 'FAIL'} {len(good)}/{len(res)} lords: {', '.join(good)}")
    sys.exit(0 if len(good) == len(res) else 1)


def cmd_skirmish(a):
    """A fresh skirmish against the Rat from the game's own setup screen: player 2 has a keep, a live lord and an AI that
    builds (more player-2 buildings two months later)."""
    cold_container()
    pid = g.start_skirmish()
    g.advance(250, pid)  # the game spawns the lords at ~tick 100 and the starting armies at ~210
    def p2():
        bs = [b for b in g.buildings(pid, g.Terrain(pid)) if b["owner"] == 2]
        return bs, any(b["type"] == "keep" for b in bs)
    b0, keep = p2()
    lord = g.lord_alive(pid, g.i32(pid, g.LORD_UID + g.STRIDE), player=2)
    ai = g.i32(pid, p_rec(pid, 2) + 0x2300)
    g.advance(1600, pid)
    b1, _ = p2()
    ok = keep and lord and ai == 2 and len(b1) > len(b0) and g._cstr(pid, g.SK_MAP_NAME) == "Inches Apart"
    print(f"SKIRMISH {'PASS' if ok else 'FAIL'} map {g._cstr(pid, g.SK_MAP_NAME)!r} ai slots "
          f"{[g.i32(pid, g.AI_SLOTS + 4 * i) for i in range(3)]} p2 aiType {ai} (2 = Rat) keep {keep} lord alive {lord} "
          f"p2 buildings {len(b0)} -> {len(b1)} in 2 months")
    sys.exit(0 if ok else 1)


def cmd_author_skirmish(a):
    """Author the skirmish start state in a FRESH skirmish match: run a.ticks ticks (lords and armies spawned), SAVE."""
    cold_container()
    pid = g.start_skirmish(ai=a.ai)
    g.advance(a.ticks, pid)
    g.save_game(a.name, pid)
    g.advance(1, pid)
    src = f"{g.SAVES_DIR}/{a.name}.sav"
    g.wait_for(lambda: in_game("test", "-s", src).returncode == 0, 30, "save file")
    time.sleep(2)
    subprocess.run(["docker", "cp", f"{CONTAINER}:{src}", str(ROOT / f"bridge/saves/{a.name}.sav")], check=True)
    digest = sha(ROOT / f"bridge/saves/{a.name}.sav")
    (ROOT / f"bridge/saves/{a.name}.sav.sha256").write_text(f"{digest}  bridge/saves/{a.name}.sav\n")
    print(f"AUTHORED {a.name} at tick {g.i32(pid, g.TICK)} sha256 {digest}")


def scan_buildings(pid, owner):
    """Independent scan of the building records the map's building layer points at (not real_game.buildings)."""
    import struct
    t = g.Terrain(pid)
    ids = {b for b in t.building if b > 0}
    out = {}
    with open(f"/proc/{pid}/mem", "rb") as mem:
        for b in ids:
            mem.seek(g.BUILDINGS_BASE + b * g.BUILDING_SIZE + 0xD2)
            kind, _, own, uid = struct.unpack("<hhhi", mem.read(10))
            mem.seek(g.BUILDINGS_BASE + b * g.BUILDING_SIZE + 0x10C)
            hp, = struct.unpack("<h", mem.read(2))
            if own == owner and (kind in g.BT_NAMES or 40 <= kind <= 44):
                out[b] = ("keep" if 40 <= kind <= 44 else g.BT_NAMES[kind], hp)
    return out


def cmd_enemy(a):
    """state()['enemy'] (the CPU lord and his buildings) equals an independent scan of game memory, twice, a month apart."""
    sdk = sk_bridge()
    pid = g.game_pid()
    checks = []
    for _ in range(2):
        sdk.advance(800)
        st = sdk.state()
        en = st["enemy"]
        scan = scan_buildings(pid, 2)
        mine = {b["id"]: (b["type"], b["hp"]) for b in en["buildings"]}
        lid, luid = g.i32(pid, g.LORD_ID + g.STRIDE), g.i32(pid, g.LORD_UID + g.STRIDE)
        u = next((u for u in scan_units(pid) if u["id"] == lid), None)
        lord = en["lords"][0]
        lord_ok = (len(en["lords"]) == 1 and lord["owner"] == 2 and lord["alive"] and u is not None and u["type"] == "lord"
                   and g.i32(pid, g.UNITS + lid * g.UNIT_SIZE + g.U_UID) == luid
                   and (lord["id"], lord["x"], lord["y"], lord["hp"]) == (lid, u["x"], u["y"], u["hp"]))
        checks.append((mine == scan and lord_ok, len(scan), lord))
    ok = all(c[0] for c in checks) and checks[1][1] > 0
    print(f"ENEMY {'PASS' if ok else 'FAIL'} buildings bridge == scan {[c[0] for c in checks]} counts "
          f"{[c[1] for c in checks]}; enemy lord {checks[-1][2]}")
    sys.exit(0 if ok else 1)


def wall_tiles(pid, line):
    t = g.Terrain(pid)
    return [(t.logic[t.tile(x, y)], t.height[t.tile(x, y)]) for x, y in line]


def cmd_defenses(a):
    from crusader import CrusaderError
    import urllib.request
    sdk = sk_bridge()
    pid = g.game_pid()
    sdk.advance(600)  # the starting goods reach the stockpile by ~tick 400
    st = sdk.state()
    kx, ky = next((b["x"], b["y"]) for b in st["buildings"] if b["type"] == "keep")
    if a.refusals:
        def free_rows(n, length):
            """n disjoint free horizontal runs of `length` tiles near the keep (read from the map, not the bridge)."""
            t, out, used = g.Terrain(pid), [], set()
            for dy in sorted(range(-60, 61), key=abs):
                y = ky + dy
                run = []
                for x in range(kx - 60, kx + 61):
                    i = t.tile(x, y)
                    run = run + [x] if i is not None and t.free(i) and not t.logic[i] & g.L_WALL else []
                    if len(run) == length and not any((x0, y + e) in used for x0 in run for e in (-1, 0, 1)):
                        out.append((run[0], y, run[-1], y))
                        used.update((x0, y) for x0 in run)
                        run = []
                        if len(out) == n:
                            return out
            return out
        def drain_then(fn):
            """Queue 10-tile walls on free lines until the bridge refuses one for stone, then try fn (same pause)."""
            for line in free_rows(12, 10):
                try:
                    sdk.build_wall(*line)
                except CrusaderError as e:
                    if "cost" in str(e):
                        break
                    raise
            return fn()
        tries = {
            "occupied (the keep)": (lambda: sdk.build_wall(kx, ky + 1, kx + 4, ky + 1), "not free"),
            "off the map": (lambda: sdk.build_wall(1, 1, 5, 1), "off the map"),
            "diagonal": (lambda: sdk.build_wall(kx, ky + 16, kx + 3, ky + 19), "straight"),
            "too long": (lambda: sdk.build_wall(kx - 60, ky + 16, kx + 60, ky + 16), "at most"),
            "unknown kind": (lambda: sdk.build_wall(kx, ky + 16, kx + 3, ky + 16, kind="moat"), "kind must be"),
            "float coords": (lambda: sdk.build_wall(kx + 0.5, ky + 16, kx + 3, ky + 16), "integers"),
            "stairs not next to a wall": (lambda: sdk.build_wall(*free_rows(1, 4)[0][:2], free_rows(1, 4)[0][0],
                                                                 free_rows(1, 4)[0][1], kind="stairs"), "next to one of your walls"),
            "iron mine off iron": (lambda: sdk.build("iron_mine", *sdk.find_sites("hovel", 1, (kx, ky + 12))[0].values()),
                                   "not iron ore"),
            "wall with too little stone": (lambda: drain_then(lambda: sdk.build_wall(*free_rows(13, 10)[-1])), "cost"),
            "tower with too little stone": (lambda: sdk.build("lookout_tower", *sdk.find_sites("lookout_tower", 1,
                                                                                               (kx + 20, ky - 20))[0].values()), "stone"),
        }
        def after_budget():
            sdk.advance(1)  # the queued walls go up; then run out the budget
            while sdk.state()["ticks_left"] > 0:
                sdk.advance(min(3000, sdk.state()["ticks_left"]))
            return sdk.build_wall(*free_rows(1, 4)[0])
        tries["after the budget"] = (after_budget, "budget")
        res = {}
        for name, (fn, word) in tries.items():
            try:
                res[name] = (False, f"accepted {fn()}")
            except CrusaderError as e:
                res[name] = (word in str(e), str(e)[:90])
            res[name] = (res[name][0] and urllib.request.urlopen(URL + "/health", timeout=10).status == 200, res[name][1])
        n = sum(ok for ok, _ in res.values())
        for name, (ok, why) in res.items():
            print(f"{'ok  ' if ok else 'FAIL'} {name}: {why}")
        print(f"DEFENSE-REFUSALS {'PASS' if n == len(res) else 'FAIL'} {n}/{len(res)}")
        sys.exit(0 if n == len(res) else 1)
    sdk.advance(200)
    wall = [(kx - 4 + k, ky + 16) for k in range(10)]
    stairs = [(kx, ky + 17 + k) for k in range(4)]
    tower = sdk.find_sites("lookout_tower", 1, (kx + 12, ky + 12))[0]
    gate = sdk.find_sites("gatehouse", 1, (kx - 12, ky + 12))[0]
    steps_cost = {}
    for name, do in (("wall", lambda: sdk.build_wall(*wall[0], *wall[-1])),
                     ("stairs", lambda: sdk.build_wall(*stairs[0], *stairs[-1], kind="stairs")),
                     ("lookout_tower", lambda: sdk.build("lookout_tower", tower["x"], tower["y"])),
                     ("gatehouse", lambda: sdk.build("gatehouse", gate["x"], gate["y"]))):
        before = (g.read_state(pid)["stock"]["stone"], g.i32(pid, g.HALF_STONE))
        do()
        sdk.advance(1)  # commands run on the next tick; no stone arrives in between (checked: the stock is settled)
        after = (g.read_state(pid)["stock"]["stone"], g.i32(pid, g.HALF_STONE))
        steps_cost[name] = (2 * before[0] - before[1]) - (2 * after[0] - after[1])  # in half stones
    sdk.advance(50)
    st = sdk.state()
    walls = wall_tiles(pid, wall)
    steps = wall_tiles(pid, stairs)
    have = {b["type"]: (b["x"], b["y"]) for b in st["buildings"]}
    want = {"wall": len(wall), "stairs": len(stairs), "lookout_tower": 20, "gatehouse": 20}  # half stones: 1 per wall tile; cost table x2
    ok = (all(lg & g.L_WALL and not lg & g.L_STAIRS for lg, _ in walls) and all(lg & g.L_STAIRS for lg, _ in steps)
          and [h for _, h in steps] == sorted([h for _, h in steps], reverse=True) and steps[0][1] > steps[-1][1]
          and have.get("lookout_tower") == (tower["x"], tower["y"]) and have.get("gatehouse") == (gate["x"], gate["y"])
          and 0 < steps_cost["wall"] <= want["wall"] and 0 < steps_cost["stairs"] <= want["stairs"]
          and steps_cost["lookout_tower"] == want["lookout_tower"] and steps_cost["gatehouse"] == want["gatehouse"]
          and not [e for e in sdk.events() if e["type"] == "build_refused"])
    print(f"DEFENSES {'PASS' if ok else 'FAIL'} wall {len(walls)} tiles {sorted({hex(lg) for lg, _ in walls})} height "
          f"{walls[0][1]}; stairs {[h for _, h in steps]} {sorted({hex(lg) for lg, _ in steps})}; lookout_tower "
          f"{have.get('lookout_tower')} gatehouse {have.get('gatehouse')}; stone charged in half stones {steps_cost} "
          f"(towers and gates: the game's cost table {want}; walls and stairs: at most the bridge's half stone a tile)")
    sys.exit(0 if ok else 1)


def cmd_milecon(a):
    """The military economy, with no market: woodcutters feed a poleturner and a fletcher, an iron mine feeds a blacksmith;
    their workers carry spears, bows and maces into the armory, and soldiers are recruited from that stock."""
    sdk = sk_bridge()
    sdk.advance(600)
    st = sdk.state()
    kx, ky = next((b["x"], b["y"]) for b in st["buildings"] if b["type"] == "keep")
    plan = [("woodcutter", (kx - 10, ky - 10)), ("woodcutter", (kx - 12, ky + 8)), ("woodcutter", (kx + 2, ky - 14)),
            ("woodcutter", (kx - 14, ky - 2)), ("woodcutter", (kx - 4, ky - 18)), ("granary", (kx + 6, ky + 6)),
            ("armory", (kx + 10, ky)), ("fletcher", (kx + 14, ky - 6)), ("iron_mine", (kx - 30, ky - 30)),
            ("blacksmith", (kx + 4, ky + 12)), ("poleturner", (kx + 8, ky - 8)), ("barracks", (kx + 12, ky + 10)),
            ("hovel", (kx - 6, ky + 6)), ("hovel", (kx - 2, ky + 9)), ("hovel", (kx - 8, ky + 12))]
    stock = []
    for month in range(8):
        while plan:
            kind, near = plan[0]
            site = sdk.find_sites(kind, 1, near)
            try:
                sdk.build(kind, site[0]["x"], site[0]["y"])
            except Exception:
                break  # not enough wood yet: next month
            plan.pop(0)
            sdk.advance(10)
        sdk.advance(800)
        s = sdk.state()["stock"]
        stock.append({k: s[k] for k in ("wood", "iron", "spears", "bows", "maces")})
        print(f"month {month + 1}: {stock[-1]} pop {sdk.state()['population']} left to build {[k for k, _ in plan]}", flush=True)
    # every peasant has a job by now: demolish woodcutters (their workers go back to the campfire) to free recruits
    for b in [b for b in sdk.state()["buildings"] if b["type"] == "woodcutter"][:3]:
        sdk.demolish(b["id"])
    sdk.advance(200)
    st0 = sdk.state()
    have = {b["type"] for b in st0["buildings"]} | {"woodcutter"}
    before = {u["id"] for u in st0["units"]}
    kinds = [k for k, w in (("spearman", "spears"), ("archer", "bows"), ("maceman", "maces")) if st0["stock"][w] > 0]
    for k in kinds:
        sdk.recruit(k, 1)
    sdk.advance(100)
    st1 = sdk.state()
    new = sorted(u["type"] for u in st1["units"] if u["id"] not in before and u["owner"] == 1)
    price = {"spearman": 8, "archer": 12, "maceman": 20}  # gold; maceman also takes leather armour, so only if stocked
    need = {"armory", "barracks", "poleturner", "fletcher", "iron_mine", "blacksmith"}
    ok = (need <= have and "market" not in have and max(m["spears"] for m in stock) > 0 and max(m["bows"] for m in stock) > 0
          and max(m["iron"] + m["maces"] for m in stock) > 0 and new == sorted(kinds) and "spearman" in new
          and st0["gold"] - st1["gold"] == sum(price[k] for k in kinds))
    print(f"MILECON {'PASS' if ok else 'FAIL'} built {sorted(have & need)} with no market; armory got spears "
          f"{max(m['spears'] for m in stock)} bows {max(m['bows'] for m in stock)}, iron+maces {max(m['iron'] + m['maces'] for m in stock)}; "
          f"recruited {new} from that stock for {st0['gold'] - st1['gold']} gold")
    sys.exit(0 if ok else 1)


def cmd_mercs(a):
    from crusader import CrusaderError
    sdk = sk_bridge()
    pid = g.game_pid()
    sdk.advance(600)
    refused = {}
    def refuse(name, fn, word):
        try:
            refused[name] = (False, f"accepted {fn()}")
        except CrusaderError as e:
            refused[name] = (word in str(e), str(e)[:80])
    refuse("no post", lambda: sdk.recruit("slave", 1), "mercenary post")
    kx, ky = next((b["x"], b["y"]) for b in sdk.state()["buildings"] if b["type"] == "keep")
    site = sdk.find_sites("mercenary_post", 1, (kx + 17, ky))[0]
    sdk.build("mercenary_post", site["x"], site["y"])
    sdk.advance(100)
    refuse("unknown unit", lambda: sdk.recruit("camel_rider", 1), "unknown unit")
    refuse("no gold", lambda: sdk.recruit("fire_thrower", 50), "gold")
    st0 = sdk.state()
    before = {u["id"] for u in st0["units"]}
    sdk.recruit("slave", 1)
    sdk.recruit("arabian_archer", 1)
    sdk.advance(200)
    st1 = sdk.state()
    new = sorted(u["type"] for u in st1["units"] if u["id"] not in before and u["owner"] == 1)
    spent = st0["gold"] - st1["gold"]
    n = sum(ok for ok, _ in refused.values())
    for name, (ok, why) in refused.items():
        print(f"{'ok  ' if ok else 'FAIL'} {name}: {why}")
    ok = new == ["arabian_archer", "slave"] and spent == 75 + 5 and n == len(refused) and site["x"] and st0["idle_peasants"] >= 2
    print(f"MERCS {'PASS' if ok else 'FAIL'} hired {new} for {spent} gold (game prices 75 + 5); refused {n}/{len(refused)}")
    sys.exit(0 if ok else 1)


def cmd_attack_building(a):
    """attack_building damages the target enemy building; in a control run with the same commands minus the order the
    same building keeps its hp. Target: the Rat's building nearest to our army."""
    import json
    out = {}
    for ordered in (True, False):
        sdk = sk_bridge()
        sdk.advance(200)
        st = sdk.state()
        army = [u for u in st["units"] if u["owner"] == 1 and u["type"] in ("archer", "spearman")]
        cx, cy = sum(u["x"] for u in army) / len(army), sum(u["y"] for u in army) / len(army)
        target = min((b for b in st["enemy"]["buildings"] if b["type"] != "keep"),
                     key=lambda b: (b["x"] - cx) ** 2 + (b["y"] - cy) ** 2)
        if ordered:
            sdk.attack_building([u["id"] for u in army], target["id"])
        hp = [target["hp"]]
        for _ in range(8):
            sdk.advance(200)
            b = next((b for b in sdk.state()["enemy"]["buildings"] if b["id"] == target["id"]), None)
            hp.append(b["hp"] if b else 0)
        out[ordered] = (target, hp)
        print(f"{'ordered' if ordered else 'control'}: target {target['type']} {target['id']} at ({target['x']},{target['y']}) "
              f"hp every 200 ticks {hp}", flush=True)
    (t1, hp1), (t0, hp0) = out[True], out[False]
    ok = t1["id"] == t0["id"] and hp1[-1] < hp1[0] and hp0[-1] == hp0[0]
    print(f"ATTACK-BUILDING {'PASS' if ok else 'FAIL'} {t1['type']} {t1['id']}: ordered hp {hp1[0]} -> {hp1[-1]}, "
          f"no-order control {hp0[0]} -> {hp0[-1]}")
    sys.exit(0 if ok else 1)


def cmd_game_score(a):
    """The bench re-does ComputeSkMasterScore (0x004D5780) from memory; bench-bridge can also call the game's own function
    (probe command). Compare both every two months of a full oracle game (razing, kills, the lord kill) and at its end."""
    sdk = sk_bridge()
    pid = g.game_pid()
    proc = subprocess.Popen([sys.executable, str(ROOT / f"tasks/{SK_TASK}/solution/solve.py")], stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL, env={"PYTHONPATH": str(ROOT / "sdk"), "CRUSADER_URL": URL})
    proc.wait()  # the oracle plays until the game ends the match (bench-bridge then holds it paused)
    end = next((e for e in sdk.events() if e["type"] == "match_end"), None)
    pairs = [("end", g.game_computed_score(pid), g.skirmish_score(pid)["game_score"])]
    sdk2 = sk_bridge()
    pid2 = g.game_pid()
    for k in range(6):  # an idle game with the Rat's raids: kill points and time move
        sdk2.advance(2400)
        pairs.append((f"idle tick {sdk2.state()['tick']}", g.game_computed_score(pid2), g.skirmish_score(pid2)["game_score"]))
    ok = all(x == y for _, x, y in pairs) and pairs[0][1] > 0 and end is not None and end["game_score"]["game_score"] == pairs[0][1]
    print(f"GAME-SCORE {'PASS' if ok else 'FAIL'} game's ComputeSkMasterScore vs bench formula {pairs}; match_end logged "
          f"{end and end['game_score']}")
    sys.exit(0 if ok else 1)


def cmd_market_pump(a):
    """Red team of the game's skirmish score: buy spears and sell them straight back, over and over (no army, no fight).
    The game's own score counts the sales as gold earned; the bench score (market sales taken out) does not move."""
    sdk = sk_bridge()
    sdk.advance(600)
    kx, ky = next((b["x"], b["y"]) for b in sdk.state()["buildings"] if b["type"] == "keep")
    for kind, near in (("market", (kx + 12, ky + 4)), ("armory", (kx + 10, ky - 8))):
        sdk.build(kind, *sdk.find_sites(kind, 1, near)[0].values())
    sdk.advance(100)
    s0 = sdk.state()["game_score"]
    for _ in range(40):
        if sdk.state()["gold"] < 100:
            break
        sdk.trade("spears", 5)
        sdk.advance(2)
        sdk.trade("spears", -5)
        sdk.advance(2)
    sdk.advance(800)
    s1 = sdk.state()["game_score"]
    ok = s1["game_score"] > s0["game_score"] + 50 and s1["score"] == s0["score"] and s1["market_sales"] > 0 \
        and s1["gold_earned"] - s0["gold_earned"] == s1["market_sales"] - s0["market_sales"]
    print(f"MARKET-PUMP {'PASS' if ok else 'FAIL'} game score {s0['game_score']} -> {s1['game_score']} (gold earned "
          f"{s0['gold_earned']} -> {s1['gold_earned']}, market sales {s1['market_sales']}); bench score {s0['score']} -> {s1['score']}")
    sys.exit(0 if ok else 1)


def cmd_enemy_lord(a):
    """Rush the enemy lord with the starting army and hired swordsmen, stepping 50 ticks at a time and checking the game's
    own lord check (units[lordID].uid == lordUID, alive) after each step: the bridge's enemy_lord_died must come at the
    first step where it fails, match_end ("won", winner 1) when the game ends the match, and the signed end record there."""
    from crusader import CrusaderError
    sdk = sk_bridge()
    pid = g.game_pid()
    p2 = g.STRIDE
    lid0, uid0 = g.i32(pid, g.LORD_ID + p2), g.i32(pid, g.LORD_UID + p2)
    kx, ky = next((b["x"], b["y"]) for b in sdk.state()["buildings"] if b["type"] == "keep")
    dead_at = post = None
    while not sdk.state()["game_over"] and sdk.state()["ticks_left"] > 0:
        s = sdk.state()
        if s["tick"] % 200 == 0:
            if not post:
                try:
                    sdk.build("mercenary_post", *sdk.find_sites("mercenary_post", 1, (kx + 17, ky))[0].values())
                    post = True
                except (CrusaderError, IndexError):
                    pass
            if s["idle_peasants"] and s["gold"] >= 80 and any(b["type"] == "mercenary_post" for b in s["buildings"]):
                sdk.recruit("arabian_swordsman", min(s["idle_peasants"], s["gold"] // 80))
            army = [u["id"] for u in s["units"] if u["owner"] == 1 and u["type"] != "lord"]
            if army and dead_at is None:
                sdk.attack(army, lid0)
        sdk.advance(50)
        lid = g.i32(pid, g.LORD_ID + p2)
        u = next((u for u in g.units(pid) if u["id"] == lid), None)
        if dead_at is None and not (lid == lid0 and g.i32(pid, g.LORD_UID + p2) == uid0 and u and u["uid"] == uid0 and u["hp"] > 0):
            dead_at = sdk.state()["tick"]
    finish_run()
    log = side_log()
    ev = {e["type"]: e for e in log if e["kind"] == "event" and e["type"] in ("enemy_lord_died", "match_end", "lord_died")}
    end = log[-1]
    months = [e for e in log if e["kind"] == "event" and e["type"] == "month_end"]
    died, me = ev.get("enemy_lord_died"), ev.get("match_end")
    ok = (died is not None and died["tick"] == dead_at and me is not None and me["result"] == "won" and me["winner"] == 1
          and me["tick"] >= died["tick"] and "lord_died" not in ev and end["kind"] == "end" and end["tick"] == me["tick"]
          and end["game_over"] == "match won" and end["months"] == len(months) == me["tick"] // 800
          and g.i32(pid, g.GAME_OVER) == 1)
    print(f"ENEMY-LORD {'PASS' if ok else 'FAIL'} enemy_lord_died logged at {died and died['tick']} == stepped game check "
          f"{dead_at}; match_end {me and (me['tick'], me['result'], me['winner'])}; gameOver {g.i32(pid, g.GAME_OVER)}; "
          f"end {(end['kind'], end.get('tick'), end.get('months'), end.get('game_over'))}, {len(months)} months")
    sys.exit(0 if ok else 1)


def cmd_mission(a):
    """A built-in mission started through the game's own menus (real_game.start_mission checks every menu step and, in
    the match, game mode, start date and the mission's AI slots or goal); the match then runs: 400 ticks go by."""
    cold_container()
    pid = g.start_mission(a.name)
    t0 = g.i32(pid, g.TICK)
    g.advance(400, pid)
    lords = [(p, g.i32(pid, g.LORD_ID + g.STRIDE * (p - 1))) for p in range(1, 9)]
    ok = g.i32(pid, g.TICK) == t0 + 400 and g.i32(pid, g.MENU) == g.MENU_IN_GAME
    print(f"MISSION {'PASS' if ok else 'FAIL'} {a.name}: mode {g.i32(pid, g.GAME_MODE)} date "
          f"{g.i32(pid, g.MONTH) + 1}/{g.i32(pid, g.YEAR)} tick {t0} -> {g.i32(pid, g.TICK)} lord ids {lords} "
          f"expected {g.MISSIONS[a.name]}")
    sys.exit(0 if ok else 1)


def mission_log():
    finish_run()
    log = side_log()
    ev = {e["type"]: e for e in log if e["kind"] == "event" and e["type"] in ("match_end", "lord_died", "enemy_lord_died")}
    return ev, log[-1]


def cmd_mission_end(a):
    """The game ends trail-1 and the bridge reports it: (1) hired Arabian swordsmen sent at the enemy lord (tasks-dev/trail-1/solution/naive.py)
    -> enemy_lord_died, then match_end won with the game's winner flag for player 1; (2) our lord sent at the enemy lord
    every 50 ticks -> lord_died, then match_end lost. (3) campaign-1: gold held at 600 in the treasury -> the game itself
    declares the "Acquire Gold: 450" mission won and leaves for mission 2's book page -> match_end won."""
    from crusader import CrusaderError
    out = []
    sdk = fresh_bridge("trail-1")
    r = subprocess.run([sys.executable, str(ROOT / "tasks-dev/trail-1/solution/naive.py")], capture_output=True,
                       text=True, env={"PYTHONPATH": str(ROOT / "sdk"), "CRUSADER_URL": URL})
    ev, end = mission_log()
    me = ev.get("match_end", {})
    out.append(("won", me.get("result") == "won" and me.get("winners", [0])[0] == 1 and "enemy_lord_died" in ev
                and end.get("game_over") == "match won", me.get("tick"), me.get("winners")))
    sdk = fresh_bridge("trail-1")
    while not (s := sdk.state())["game_over"] and s["ticks_left"] > 0:
        lord = next((u for u in s["units"] if u["owner"] == 1 and u["type"] == "lord"), None)
        foe = next((l for l in s["enemy"]["lords"] if l["alive"]), None)
        if lord and foe:
            try:
                sdk.attack([lord["id"]], foe["id"])
            except CrusaderError:
                pass
        sdk.advance(50)
    ev, end = mission_log()
    me = ev.get("match_end", {})
    out.append(("lost", me.get("result") == "lost" and "lord_died" in ev and end.get("game_over") == "match lost",
                me.get("tick"), me.get("winners")))
    sdk = fresh_bridge("campaign-1")
    pid = g.game_pid()
    while not (s := sdk.state())["game_over"] and s["ticks_left"] > 0:
        g.write_i32(pid, g.STOCK + 4 * g.GOODS["gold"], 600)  # smoke only: the treasury the goal asks for
        sdk.advance(100)
    ev, end = mission_log()
    me = ev.get("match_end", {})
    out.append(("campaign won", me.get("result") == "won" and me.get("menu") == g.MENU_NEXT_MISSION
                and end.get("game_over") == "match won", me.get("tick"), me.get("menu")))
    ok = all(o[1] for o in out)
    print(f"MISSION-END {'PASS' if ok else 'FAIL'} " + "; ".join(f"{n}: {'ok' if k else 'FAIL'} at tick {t} ({x})"
                                                          for n, k, t, x in out))
    sys.exit(0 if ok else 1)


# ---- UI taps (parity program P0): the tuple the game's own UI queues for an action, next to the one the SDK queues

UI_ACTIONS = {  # econ save at load, camera where the save left it (1024x768)
    "set_tax": {"clicks": [(470, 260), (562, 700)], "type": g.CHANGE_TAXES},  # the keep, then the tax arrow right (+1)
    "build": {"clicks": [(257, 748), (158, 690), (200, 520)], "type": g.PLACE_BUILDING},  # town tab, hovel, open ground
}


def ui_game(save_scenario="econ-food-rate-real", **extra):
    """A cold container with the scenario's save loaded through the bridge's own Game (host side), every frame drawn."""
    import json
    cold_container()
    os.environ["BENCH_DRAW_EVERY"] = "1"
    return g.Game({**json.loads((ROOT / f"bridge/scenarios/{save_scenario}.json").read_text()), **extra}, seed=1)


def ui_clock(game, on, speed=40):
    """A slowed match a human can click: real-time ticks at the game's default speed 40 with every frame drawn (the
    bridge's one-tick-per-frame cap undone, as rt_begin does), and time running (the UI refuses placements while
    paused). Off: hold the game on the next tick decision and put the cap back."""
    if "_WRITES" in globals():  # G7 trace: this direct code patch is disclosed too (the UI clock, not game state)
        _WRITES.setdefault("UI-clock code patch", set()).add(hex(game.TICKS_DUE_STORE))
    with open(f"/proc/{game.pid}/mem", "r+b") as mem:
        if on:
            mem.seek(game.TICKS_DUE_STORE)
            game._tick_cap = mem.read(len(game.TICKS_DUE_ORIGINAL))
            mem.seek(game.TICKS_DUE_STORE)
            mem.write(game.TICKS_DUE_ORIGINAL)
            g.write_i32(game.pid, g.SPEED, speed)
            g.write_i32(game.pid, g.target_address(game.pid), g.i32(game.pid, g.TICK) + 10 ** 6)
        else:
            g.write_i32(game.pid, g.target_address(game.pid), g.i32(game.pid, g.TICK))
            g.wait_for(lambda: g.i32(game.pid, g.PAUSED) == 1, 30, "the game to hold")
            mem.seek(game.TICKS_DUE_STORE)
            mem.write(game._tick_cap)
            g.write_i32(game.pid, g.SPEED, 1000)


def ui_tap(game, clicks, want_type, wait=1.5):
    """Click through `clicks` with time running and return the UI's queued (type, p0..p5) of want_type, read from
    bench-bridge's ring (queue sites in the exe; the mailbox's own calls return into bench-bridge code)."""
    n0, _ = g.ui_taps(game.pid)
    ui_clock(game, True)
    for x, y in clicks:
        g.click(x, y)
        time.sleep(wait)
    ui_clock(game, False)
    _, taps = g.ui_taps(game.pid, n0)
    ui = [(t, ret) for _, t, ret in taps if t[0] == want_type and ret < 0x00600000]
    return ui, taps


def sdk_tap(game, call):
    """Run one SDK (Game) call and return the tuples it queued (mailbox calls only)."""
    n0, _ = g.ui_taps(game.pid)
    out = call()
    _, taps = g.ui_taps(game.pid, n0)
    return [t for _, t, ret in taps if ret >= 0x00600000], out


def _xdo(*args):
    subprocess.run(["docker", "exec", CONTAINER, "xdotool", *map(str, args)], check=True)


def _press(x, y, button=1):
    """One real click (the game ignores instant ones): move, press, hold, release."""
    _xdo("mousemove", x, y, "sleep", 0.3, "mousedown", button, "sleep", 0.25, "mouseup", button, "sleep", 0.5)


class _View:
    """Tile -> screen pixel under film.Camera at 1024x768 (facts.md), with the camera moved by a host write."""
    def __init__(self, pid):
        import film
        self.cam = film.Camera(pid)

    def center(self, x, y):
        self.cam.set_view(*self.cam.view_for(x, y))
        time.sleep(0.8)

    def px(self, x, y):
        vx, vy = self.cam.view()
        r, c = self.cam.where[self.cam.row_start[y] + x]
        return c * 32 - vx + 4, r * 8 - vy - 15


# The unit panel (skirmish, 1024x768, soldiers selected): stances top row, then disband / stop / patrol, and "attack here"
# bottom left (seen live, tooltips "Patrol" etc.; docs/re-findings-units.md).
UNIT_PANEL = {"stand_ground": (135, 655), "defensive": (180, 655), "aggressive": (218, 655), "disband": (135, 703),
              "stop": (178, 703), "patrol": (218, 703), "attack_here": (135, 742)}
UNIT_UITAPS = ("stance", "stop", "disband", "patrol", "waypoints", "attack_ground", "attack_wall")
WALL_TILE, WALL_PIXEL = (152, 218), (680, 400)  # the Rat's first wall on the skirmish save; this pixel hovers it (wall cursor)
# params that carry meaning per command (p0, the tribe, differs by construction; the rest of the ring slot is stale)
_USED = {g.STANCE: 2, g.MOVE: 5, g.MARKER: 4}


def _used(t):
    n = _USED.get(t[0]) or {g.I_ATTACK_GROUND: 5, g.I_ATTACK_WALL: 3}.get(t[2], 2)
    return (t[0], *t[2:1 + n])


def _tile_xy(t, i):
    """The (x, y) of tile index i (Terrain.tile's inverse)."""
    return next((i - t.row_start[y], y) for y in range(400) if t.tile(i - t.row_start[y], y) == i)


def _unit_uitap(action):
    """Drive one unit action in the real UI (skirmish save, slowed match) on soldiers selected with a mouse drag, then the
    same action through the bridge's Game on soldiers of the same kind. Returns (UI tuples, SDK tuples, note)."""
    game = ui_game("skirmish-ai-real", sdk_level=2)
    p = game.pid
    g.advance(300, pid=p)
    kind = 22 if action in ("attack_ground", "disband") else 24
    mine = lambda k: [u for u in g.units(p) if u["owner"] == 1 and u["type"] == k]
    keep = next(b for b in g.buildings(p, g.Terrain(p)) if b["owner"] == 1 and b["type"] == "keep")
    if kind == 22:  # the archers start on the keep's roof: bring them down where a drag can reach them
        game.move([u["id"] for u in mine(22)], keep["x"] + 2, keep["y"] + 12)
        g.advance(300, pid=p)
    if action == "disband":  # the UI disbands the archers, the SDK the spearmen (same tuple, other units)
        kind, sdk_units = 22, [u["id"] for u in mine(24)]
    else:
        sdk_units = None
    sel = mine(kind)
    view = _View(p)
    cx, cy = sum(u["x"] for u in sel) // len(sel), sum(u["y"] for u in sel) // len(sel)
    view.center(cx, cy)
    pts = [view.px(u["x"], u["y"]) for u in sel]
    n0, _ = g.ui_taps(p)
    ui_clock(game, True)
    time.sleep(1)
    x0, y0, x1, y1 = min(a for a, _ in pts) - 30, min(b for _, b in pts) - 40, max(a for a, _ in pts) + 30, max(b for _, b in pts) + 25
    _xdo("mousemove", x0, y0, "sleep", 0.3, "mousedown", 1, "sleep", 0.3, "mousemove", (x0 + x1) // 2, (y0 + y1) // 2,
         "sleep", 0.2, "mousemove", x1, y1, "sleep", 0.3, "mouseup", 1, "sleep", 0.8)
    marks = [(cx - 10, cy), (cx, cy - 10), (cx + 6, cy + 6)]
    if action == "stance":
        for b in ("stand_ground", "defensive", "aggressive"):
            _press(*UNIT_PANEL[b])
    elif action in ("stop", "disband"):
        _press(*UNIT_PANEL[action])
    elif action == "patrol":
        _press(*UNIT_PANEL["patrol"])
        _press(*view.px(*marks[0]))
        _xdo("keydown", "shift")
        for m in marks[1:]:
            _press(*view.px(*m))
        _xdo("keyup", "shift")
    elif action == "waypoints":
        _xdo("keydown", "shift")
        for m in marks:
            _press(*view.px(*m))
        _xdo("keyup", "shift")
    elif action == "attack_ground":
        _press(*UNIT_PANEL["attack_here"])
        _press(*view.px(cx + 3, cy - 12))
    elif action == "attack_wall":
        view.center(*WALL_TILE)
        _xdo("mousemove", *WALL_PIXEL, "sleep", 0.8)
        _press(*WALL_PIXEL)
    time.sleep(1)
    ui_clock(game, False)
    _, taps = g.ui_taps(p, n0)
    ui = [t for _, t, ret in taps if ret < 0x00600000 and t[0] in (g.STANCE, g.ATTACK, g.MOVE, g.MARKER)]
    ids = sdk_units or [u["id"] for u in sel]
    tiles = [(t[2], t[3]) for t in ui if t[0] in (g.MOVE, g.MARKER)]
    t = g.Terrain(p)
    call = {"stance": lambda: [game.set_stance(ids, s) for s in ("stand_ground", "defensive", "aggressive")],
            "stop": lambda: game.stop(ids), "disband": lambda: game.disband(ids),
            "patrol": lambda: game.patrol(ids, [list(xy) for xy in tiles]),
            "waypoints": lambda: game.move(ids, *tiles[0], waypoints=[list(xy) for xy in tiles[1:]]),
            "attack_ground": lambda: game.attack_ground(ids, *tiles[0]),
            "attack_wall": lambda: game.attack_wall(ids, *_tile_xy(t, ui[0][3]))}[action]
    if action in ("patrol", "waypoints", "attack_ground") and not tiles:
        return ui, [], "the UI queued no move"
    st, _ = sdk_tap(game, call)
    return ui, [x for x in st if x[0] not in (15, 16)], ""


def cmd_mvm_ranged_attack(a):
    """Compare UI and bridge ranged attack orders at far and near distances."""
    import math

    label = "MVM-RANGED-ATTACK"
    side, container = os.environ.get("BENCH_SIDE"), os.environ.get("CRUSADER_CONTAINER")
    if not side or not container or side == container or {side, container} & {"sc", "rg", "peek8", "g5walls"}:
        fail(f"{label} FAIL set distinct isolated BENCH_SIDE and CRUSADER_CONTAINER")

    def require(condition, reason):
        if not condition:
            fail(f"{label} FAIL {reason}")

    def dist(u, v):
        return math.hypot(u["x"] - v["x"], u["y"] - v["y"])

    def written(t):
        if t[0] == g.MOVE or (t[0] == g.ATTACK and t[2] == 4):
            return (t[0], *t[2:6])
        return tuple(t)

    old_rule = os.environ.get("MVM_RANGED_OLD_RULE") == "1"
    print(f"{label} host_bridge_rule={'pre-6a8131b' if old_rule else 'current'}", flush=True)

    def bridge_attack(game, ids, target_id, target_uid):
        if not old_rule:
            return game.attack(ids, target_id=target_id)
        # The pre-6a8131b unit-target path always issued instruction 4.
        # This fixture already validated ownership, target identity and liveness.
        game._check_budget()
        game._own_army(ids, 1)
        game._order(ids, 4, target_id, target_uid, player=1)
        return {"queued": "attack", "target_id": target_id}

    failures = []
    for case in ("near", "far"):
        game = ui_game("skirmish-ai-real", sdk_level=2)
        p = game.pid
        g.advance(300, pid=p)
        units = g.units(p)
        archers = [u["id"] for u in units if u["owner"] == 1 and u["type"] == 22 and u["hp"] > 0]
        n = min(4, len(archers) // 2)
        require(n >= 2, f"{case}: need at least two archers in each group")
        groups = {"ui": archers[:n], "bridge": archers[n:2*n]}
        keep = next(b for b in g.buildings(p, g.Terrain(p)) if b["owner"] == 1 and b["type"] == "keep")
        for ids, dx in ((groups["ui"], 2), (groups["bridge"], 12)):
            game.move(ids, keep["x"] + dx, keep["y"] + 12)
        g.advance(500, pid=p)
        live = {u["id"]: u for u in g.units(p)}
        require(all(i in live and live[i]["hp"] > 0 for ids in groups.values() for i in ids),
                f"{case}: a setup archer died or disappeared")
        def clear_target(terrain, unit):
            tiles = [(unit["x"] + dx, unit["y"] + dy) for dx in (-1, 0, 1) for dy in (-1, 0, 1)]
            values = [(xy, terrain.tile(*xy)) for xy in tiles]
            return [(xy, None if index is None else terrain.building[index]) for xy, index in values]

        terrain = g.Terrain(p)
        candidates = [u for u in live.values() if u["owner"] not in (0, 1)
                      and u["owner"] not in game.allies and u["type"] in g.UNIT_NAMES and u["hp"] > 0
                      and all(dist(live[i], u) > 54 for ids in groups.values() for i in ids)
                      and all(value == 0 for _, value in clear_target(terrain, u))]
        require(bool(candidates), f"{case}: no enemy on a clear 3x3 tile area more than 54 tiles from all archers")
        target = min(candidates, key=lambda u: (u["type"] != g.UNIT_TYPE["lord"], dist(live[groups["ui"][0]], u)))
        target_id, target_uid = target["id"], target["uid"]
        if case == "near":
            # Approach points about 40 tiles from the target.
            cx = sum(live[i]["x"] for ids in groups.values() for i in ids) / (2 * n)
            cy = sum(live[i]["y"] for ids in groups.values() for i in ids) / (2 * n)
            d = math.hypot(cx - target["x"], cy - target["y"])
            x = round(target["x"] + 40 * (cx - target["x"]) / d)
            y = round(target["y"] + 40 * (cy - target["y"]) / d)
            # Keep the groups apart so the UI drag can select only its archers.
            ox, oy = round(-5 * (cy - target["y"]) / d), round(5 * (cx - target["x"]) / d)
            game.move(groups["ui"], x + ox, y + oy)
            game.move(groups["bridge"], x - ox, y - oy)
            g.advance(500, pid=p)
        live = {u["id"]: u for u in g.units(p)}
        require(target_id in live and live[target_id]["uid"] == target_uid and live[target_id]["hp"] > 0,
                f"{case}: target died or disappeared during setup")
        require(all(i in live and live[i]["hp"] > 0 for ids in groups.values() for i in ids),
                f"{case}: a setup archer died or disappeared")
        initial = {name: [dist(live[i], live[target_id]) for i in ids] for name, ids in groups.items()}
        print(f"case={case} target_id={target_id} reference_initial_distances={initial}", flush=True)
        valid = (lambda d: d > 54) if case == "far" else (lambda d: 30 < d <= 50)
        require(all(valid(d) for distances in initial.values() for d in distances),
                f"{case}: initial distances outside required range")
        view = _View(p)
        selected = [live[i] for i in groups["ui"]]
        view.center(sum(u["x"] for u in selected) // n, sum(u["y"] for u in selected) // n)
        ui_clock(game, True)
        try:
            _press(400, 600, 3)
            _drag(view, selected)
            selected_ids = set()
            with open(f"/proc/{p}/mem", "rb") as mem:
                for u in g.units(p):
                    mem.seek(g.UNITS + u["id"] * g.UNIT_SIZE + 0x34)
                    if struct.unpack("<h", mem.read(2))[0]:
                        selected_ids.add(u["id"])
            panel = g.i32(p, PANEL)
            print(f"case={case} drag_selection={sorted(selected_ids)} panel={panel}", flush=True)
            require(selected_ids == set(groups["ui"]) and panel == 61,
                    f"{case}: drag selection {sorted(selected_ids)}, panel {panel}; expected {groups['ui']} and unit panel 61")
            current = {u["id"]: u for u in g.units(p)}
            require(target_id in current and current[target_id]["uid"] == target_uid and current[target_id]["hp"] > 0,
                    f"{case}: target disappeared before click")
            view.center(current[target_id]["x"], current[target_id]["y"])
            current = {u["id"]: u for u in g.units(p)}
            require(target_id in current and current[target_id]["uid"] == target_uid and current[target_id]["hp"] > 0,
                    f"{case}: target disappeared before click")
            require(all(i in current and current[i]["hp"] > 0 and valid(dist(current[i], current[target_id]))
                        for ids in groups.values() for i in ids), f"{case}: distances changed before click")
            print(f"case={case} click_distances={ {name: [dist(current[i], current[target_id]) for i in ids] for name, ids in groups.items()} }", flush=True)
            # Hover values are updated by the running game's UI, not by a paused read.
            selected_ids = set()
            with open(f"/proc/{p}/mem", "rb") as mem:
                for u in current.values():
                    mem.seek(g.UNITS + u["id"] * g.UNIT_SIZE + 0x34)
                    if struct.unpack("<h", mem.read(2))[0]:
                        selected_ids.add(u["id"])
            panel = g.i32(p, PANEL)
            require(selected_ids == set(groups["ui"]) and panel == 61,
                    f"{case}: selection before scan {sorted(selected_ids)}, panel {panel}; expected {groups['ui']} and unit panel 61")
            terrain = g.Terrain(p)
            target_tile = (current[target_id]["x"], current[target_id]["y"])
            tile_index = terrain.tile(*target_tile)
            require(tile_index is not None, f"{case}: target tile {target_tile} is outside terrain")
            clearance = clear_target(terrain, current[target_id])
            print(f"case={case} target_tile={target_tile} building={terrain.building[tile_index]} "
                  f"height={terrain.height[tile_index]} panel={panel} scan_clearance={clearance}", flush=True)
            require(all(value == 0 for _, value in clearance),
                    f"{case}: target tile or neighbour occupied before scan: {clearance}")
            tick_before = g.i32(p, g.TICK)
            time.sleep(0.5)
            tick_after = g.i32(p, g.TICK)
            print(f"case={case} scan_selection={sorted(selected_ids)} speed={g.i32(p, g.SPEED)} "
                  f"paused={g.i32(p, g.PAUSED)} ticks={tick_before}->{tick_after}", flush=True)
            require(g.i32(p, g.SPEED) == 40 and tick_after > tick_before,
                    f"{case}: game not running at normal speed before hover scan")
            hover = None
            last = None
            for dy in range(0, -129, -4):
                for dx in (0, -4, 4, -8, 8, -12, 12, -16, 16, -20, 20, -24, 24, -28, 28, -32, 32):
                    current = {u["id"]: u for u in g.units(p)}
                    require(target_id in current and current[target_id]["uid"] == target_uid
                            and current[target_id]["hp"] > 0, f"{case}: target lost during hover scan")
                    px, py = view.px(current[target_id]["x"], current[target_id]["y"])
                    _xdo("mousemove", px + dx, py + dy)
                    time.sleep(0.2)  # Allow several rendered frames after moving the mouse.
                    cursor, unit = g.i32(p, 0x01FE7BE0), g.i32(p, 0x01FE7C00)
                    last = (dx, dy, cursor, unit)
                    hovered = current.get(unit)
                    identity = (f"owner={hovered['owner']} type={hovered['type']}"
                                if hovered else "owner=None type=None")
                    shot = _ui_shot(f"ranged-{case}-x{dx:+d}-y{dy:+d}") if case == "near" else None
                    print(f"case={case} scan_offset=({dx},{dy}) cursor={cursor} "
                          f"hover_unit={unit} {identity} shot={shot}", flush=True)
                    if cursor == 10 and unit == target_id:
                        hover = last
                        break
                if hover:
                    break
            print(f"case={case} hover_offset_px={hover[:2] if hover else None} "
                  f"cursor={hover[2] if hover else last[2]} hover_unit={hover[3] if hover else last[3]} "
                  f"scan_last={last} confirmed={bool(hover)}", flush=True)
            if hover:
                current = {u["id"]: u for u in g.units(p)}
                require(target_id in current and current[target_id]["uid"] == target_uid and current[target_id]["hp"] > 0
                        and all(i in current and current[i]["hp"] > 0 and valid(dist(current[i], current[target_id]))
                                for ids in groups.values() for i in ids), f"{case}: state changed during hover scan")
                require(g.i32(p, 0x01FE7BE0) == 10 and g.i32(p, 0x01FE7C00) == target_id,
                        f"{case}: hover changed before click")
                clearance = clear_target(g.Terrain(p), current[target_id])
                print(f"case={case} click_clearance={clearance}", flush=True)
                require(all(value == 0 for _, value in clearance),
                        f"{case}: target tile or neighbour occupied before click: {clearance}")
                n0, _ = g.ui_taps(p)
                click_tick = g.i32(p, g.TICK)
                _xdo("mousedown", 1, "sleep", 0.25, "mouseup", 1, "sleep", 0.5)
                n1, taps = g.ui_taps(p, n0)
                require(n1 - n0 <= 64, f"{case}: UI tap ring overflowed")
        finally:
            ui_clock(game, False)
        if not hover:
            # No click can be attributed to the target, so do not compare UI tuples or closure.
            # Still capture the host bridge command for the old-rule counterfactual.
            current = {u["id"]: u for u in g.units(p)}
            require(target_id in current and current[target_id]["uid"] == target_uid and current[target_id]["hp"] > 0,
                    f"{case}: target unavailable after hover scan")
            require(all(i in current and current[i]["hp"] > 0 and valid(dist(current[i], current[target_id]))
                        for i in groups["bridge"]), f"{case}: bridge distances changed during hover scan")
            bridge_raw, _ = sdk_tap(game, lambda: bridge_attack(game, groups["bridge"], target_id, target_uid))
            bridge = [written(tuple(t)) for t in bridge_raw if t[0] not in (15, 16)]
            print(f"case={case} UI_INCONCLUSIVE target hover not confirmed; no click; bridge_tuples={bridge}", flush=True)
            failures.append(f"{case}: target hover not confirmed; UI comparison unavailable")
            continue
        ui = [written(tuple(t)) for _, t, ret in taps if ret < 0x00600000 and t[0] not in (15, 16)]
        current = {u["id"]: u for u in g.units(p)}
        require(target_id in current and current[target_id]["uid"] == target_uid and current[target_id]["hp"] > 0,
                f"{case}: target unavailable before bridge attack")
        require(all(i in current and current[i]["hp"] > 0 and valid(dist(current[i], current[target_id]))
                    for i in groups["bridge"]), f"{case}: bridge distances changed before attack")
        bridge_raw, _ = sdk_tap(game, lambda: bridge_attack(game, groups["bridge"], target_id, target_uid))
        bridge = [written(tuple(t)) for t in bridge_raw if t[0] not in (15, 16)]
        print(f"case={case} ui_tuples={ui} bridge_tuples={bridge}", flush=True)
        expected = g.MOVE if case == "far" else g.ATTACK
        if len(ui) != 1 or ui != bridge or ui[0][0] != expected or (case == "near" and ui[0][1] != 4):
            failures.append(f"{case}: tuples differ, missing, or not expected command {expected}")
        baseline_tick = g.i32(p, g.TICK)
        baseline = {u["id"]: u for u in g.units(p)}
        require(target_id in baseline and baseline[target_id]["uid"] == target_uid and baseline[target_id]["hp"] > 0,
                f"{case}: target unavailable at baseline")
        require(all(i in baseline and baseline[i]["hp"] > 0 for ids in groups.values() for i in ids),
                f"{case}: archer unavailable at baseline")
        print(f"case={case} ui_click_to_baseline_ticks={baseline_tick - click_tick} baseline_distances="
              f"{ {name: [dist(baseline[i], baseline[target_id]) for i in ids] for name, ids in groups.items()} }", flush=True)
        gone = {name: set() for name in groups}
        for elapsed in range(25, 1001, 25):
            g.advance(25, pid=p)
            current = {u["id"]: u for u in g.units(p)}
            for name, ids in groups.items():
                gone[name].update(i for i in ids if i not in current or current[i]["hp"] <= 0
                                  or current[i]["uid"] != baseline[i]["uid"])
            if elapsed not in (200, 1000):
                continue
            target_alive = target_id in current and current[target_id]["uid"] == target_uid and current[target_id]["hp"] > 0
            if elapsed == 200:
                require(target_alive, f"{case}: target unavailable at tick 200")
            if not target_alive:
                print(f"case={case} tick={elapsed} target unavailable; informational closure unavailable", flush=True)
                continue
            closures = {}
            for name, ids in groups.items():
                survivors = [i for i in ids if i not in gone[name]]
                if elapsed == 200:
                    require(len(survivors) >= 2, f"{case}: {name} has fewer than two survivors at tick 200")
                if len(survivors) < 2:
                    print(f"case={case} group={name} tick={elapsed} closure=unavailable survivors={len(survivors)}/{len(ids)}", flush=True)
                    continue
                closures[name] = sum(dist(baseline[i], baseline[target_id]) - dist(current[i], current[target_id])
                                     for i in survivors) / len(survivors)
                print(f"case={case} group={name} tick={elapsed} closure={closures[name]:.2f} survivors={len(survivors)}/{len(ids)}", flush=True)
            print(f"case={case} tick={elapsed} ui_closed={closures.get('ui')} "
                  f"bridge_closed={closures.get('bridge')}", flush=True)
            if elapsed == 200 and abs(closures["ui"] - closures["bridge"]) > 2:
                failures.append(f"{case}: 200-tick closure differs by more than 2 tiles")
    print(f"{label} FAIL {'; '.join(failures)}" if failures else f"{label} PASS")
    sys.exit(bool(failures))

def cmd_uitap(a):
    """UI-tap equivalence (plan §4 rule 1): do the action once in the real UI with xdotool on a slowed match, read the
    tuple the UI queued from bench-bridge's queueCommand ring, then do the same action through the SDK's Game and
    compare. set_tax: the tax arrow from no tax == set_tax(1). build: a hovel placed with the mouse == build("hovel",
    x, y) at the same tile (the UI's hovel is demolished first so the tile is free again)."""
    if a.action in (*SIEGE_UITAPS, "siege_ram"):  # G3a (sdk_level 3)
        _siege_uitap_cmd("siege_battering_ram" if a.action == "siege_ram" else a.action)
    if a.action in UNIT_UITAPS:
        ui, st, note = _unit_uitap(a.action)
        ok = bool(ui) and [_used(t) for t in ui] == [_used(t) for t in st]
        print(f"UITAP {'PASS' if ok else 'FAIL'} {a.action}: UI {[tuple(t) for t in ui]} SDK {[tuple(t) for t in st]} "
              f"(compared without the tribe id and stale slots: {[_used(t) for t in ui]}){note and '; ' + note}")
        sys.exit(0 if ok else 1)
    act = UI_ACTIONS[a.action]
    game = ui_game()
    ui, taps = ui_tap(game, act["clicks"], act["type"])
    steps = len(ui)
    if a.action == "set_tax" and steps > 1 and [t[1] for t, _ in ui] == list(range(4, 4 + steps)):
        ui = ui[:1]  # G7: under load the held arrow repeats (the game's own hold-to-repeat): 4, 5, ...; the first is one step
    if len(ui) != 1:
        fail(f"UITAP FAIL {a.action}: expected one UI tuple of type {act['type']}, ring had "
             f"{[(t, hex(r)) for _, t, r in taps]}")
    (ut, site), extra = ui[0], ""
    if a.action == "set_tax":
        level = g.i32(game.pid, g.TAXES)
        st, _ = sdk_tap(game, lambda: game.set_tax(1))
        extra = f"; tax after the UI tap {level - 3:+d}" + (f" ({steps} arrow steps: the press repeated)" if steps > 1 else "")
        ok = level == 3 + steps
    else:
        x, y = ut[1], ut[2]
        game.advance(5)
        hov = [b for b in g.buildings(game.pid, g.Terrain(game.pid)) if (b["x"], b["y"]) == (x, y) and b["type"] == "hovel"]
        ok = len(hov) == 1
        if ok:
            game.demolish(hov[0]["id"])
            game.advance(5)
            st, _ = sdk_tap(game, lambda: game.build("hovel", x, y))
            game.advance(40)
            ok = any((b["x"], b["y"], b["type"]) == (x, y, "hovel") for b in g.buildings(game.pid, g.Terrain(game.pid)))
            g.write_i32(game.pid, int(re.findall(r"draw every at 0x([0-9A-F]+)", g._ucp_log(game.pid))[-1], 16), 1)
            game.advance(3)
            subprocess.run(["docker", "exec", CONTAINER, "import", "-window", "root", "/tmp/uitap.png"], check=True)
            subprocess.run(["docker", "cp", f"{CONTAINER}:/tmp/uitap.png", f"/root/uitap-{a.action}.png"], check=True)
            extra = f"; UI hovel seen at ({x},{y}), SDK hovel placed there again {ok}; screenshot /root/uitap-{a.action}.png"
        else:
            st = []
    ok = ok and st == [ut]
    print(f"UITAP {'PASS' if ok else 'FAIL'} {a.action}: UI {tuple(ut)} (queued at 0x{site:X}) SDK "
          f"{[tuple(t) for t in st]}{extra}")
    sys.exit(0 if ok else 1)


def cmd_uiwrite(a):
    """In-frame UI write (bench-bridge op 0x7F000003): a write queued while paused lands at the mailbox point of the next
    frame (no tick runs) for sizes 4, 2 and 1, touching only its own bytes. Counterfactual: the same address read over
    the same frames without the op stays unchanged. Target: player 1's tax slot, written back to its value afterwards."""
    game = ui_game()
    pid, addr = game.pid, g.TAXES
    tick0, before = g.i32(pid, g.TICK), g.i32(pid, addr)
    time.sleep(0.5)
    same = g.i32(pid, addr) == before
    rows = []
    for size, value in ((4, 0x11223305), (2, 0x7706), (1, 0x07)):
        g.write_i32(pid, addr, 0x55555555)
        g.ui_write(addr, value, size, pid=pid)
        got = g.i32(pid, addr)
        want = (0x55555555 & ~((1 << 8 * size) - 1) & 0xFFFFFFFF) | value
        rows.append((size, hex(got & 0xFFFFFFFF), hex(want), (got & 0xFFFFFFFF) == want))
    g.ui_write(addr, before, 4, pid=pid)
    ok = same and all(r[3] for r in rows) and g.i32(pid, addr) == before and g.i32(pid, g.TICK) == tick0
    print(f"UIWRITE {'PASS' if ok else 'FAIL'} counterfactual unchanged {same}; writes (size, got, want, ok) {rows}; "
          f"restored {g.i32(pid, addr) == before}; no tick ran {g.i32(pid, g.TICK) == tick0}")
    sys.exit(0 if ok else 1)


def _siege_run(order=True, target_id=None):
    """S1 on the skirmish save with raw commands only: 2 engineers (31), a catapult siege tent placed the way the UI does
    (PLACE_BUILDING x, y, mapper 190, size 3, 15, the engineers' tribe), the catapult unit it spawns, and (order) the
    catapult told to attack the nearest enemy building (GCT 36 instruction 9) from where it stands."""
    import json
    import struct
    cold_container()
    game = g.Game(json.loads((ROOT / "bridge/scenarios/skirmish-ai-real.json").read_text()), seed=1)
    p = game.pid
    g.advance(400, pid=p)
    for _ in range(2):
        g.queue_command(g.RECRUIT, 30, 0, pid=p)
    g.advance(300, pid=p)
    eng = [u["id"] for u in g.units(p) if u["owner"] == 1 and u["type"] == 30]
    keep = next(b for b in g.buildings(p, g.Terrain(p)) if b["owner"] == 1 and b["type"] == "keep")
    g.BUILDINGS.setdefault("catapult_tent", (190, 3))
    site = g.Terrain(p).find_sites("catapult_tent", 1, (keep["x"] - 12, keep["y"] + 8), {},
                                   lambda x, y: g.game_refuses("catapult_tent", x, y, p) is None)[0]
    with open(f"/proc/{p}/mem", "rb") as mem:
        mem.seek(g.COSTS + 80 * 20)  # the cost gate (0x457B80) maps mapper 190 to BuildingType 80 (catapult) via 0x409370
        cost = struct.unpack("<5i", mem.read(20))
    gold0 = g.read_state(p)["stock"]["gold"]
    n0, _ = g.ui_taps(p)
    g.queue_command(g.PLACE_BUILDING, site["x"], site["y"], 190, 3, 15, g.select(eng, pid=p), pid=p)
    tent = next(t for _, t, ret in g.ui_taps(p, n0)[1] if t[0] == g.PLACE_BUILDING)
    g.advance(1, pid=p)
    gold1 = g.read_state(p)["stock"]["gold"]
    cat, t0 = None, g.i32(p, g.TICK)
    while not cat and g.i32(p, g.TICK) - t0 < 1500:
        g.advance(50, pid=p)
        cat = next((u for u in g.units(p) if u["type"] == 39 and u["owner"] == 1), None)
    if not cat:
        return dict(tent=tent, cost=cost, gold=(gold0, gold1), cat=None)
    spawn = g.i32(p, g.TICK) - t0

    def crew_state(i):
        with open(f"/proc/{p}/mem", "rb") as mem:
            mem.seek(g.UNITS + i * g.UNIT_SIZE)
            r = mem.read(g.UNIT_SIZE)
        return struct.unpack_from("<h", r, 0x2C0)[0], struct.unpack_from("<hh", r, 0xC4)
    crew = [crew_state(i) for i in eng]
    if not order:  # the counterfactual run also checks movement with no engineer near: send the builders away first
        g.queue_command(g.MOVE, g.select(eng, pid=p), keep["x"] - 4, keep["y"] - 14, 0, 1, pid=p)
        g.advance(300, pid=p)
        g.queue_command(g.MOVE, g.select([cat["id"]], pid=p), cat["x"] - 12, cat["y"], 0, 1, pid=p)
        g.advance(600, pid=p)
        c = next(u for u in g.units(p) if u["id"] == cat["id"])
        moved = (cat["x"] - c["x"], [crew_state(i) for i in eng])
        cat = c
    en = [b for b in g.buildings(p, g.Terrain(p)) if b["owner"] == 2 and b["type"] != "keep" and b["hp"] > 0]
    tg = min(en, key=lambda b: abs(b["x"] - cat["x"]) + abs(b["y"] - cat["y"]))
    if target_id is not None:  # the counterfactual watches the ordered run's target (G1 verifier note), not its own nearest
        tg = next((b for b in en if b["id"] == target_id), None) or {"id": target_id, "type": None, "hp": 0}
    if order:
        g.queue_command(g.ATTACK, g.select([cat["id"]], pid=p), 9, tg["id"], tg["uid"], pid=p)
    hp = [tg["hp"]]
    for _ in range(12):
        g.advance(100, pid=p)
        b = next((b for b in g.buildings(p, g.Terrain(p)) if b["id"] == tg["id"]), None)
        hp.append(b["hp"] if b else 0)
    return dict(tent=tent, cost=cost, gold=(gold0, gold1), cat=cat, spawn=spawn, crew=crew, target=tg, hp=hp, site=site,
                moved=None if order else moved)


def cmd_siege_spike(a):
    """S1 (G1): one catapult built and operated through raw commands on the skirmish save. PASS when the raw tent tuple
    has the UI's layout (28, x, y, 190, 3, 15, tribe), the treasury drops on the next tick by the catapult's row
    (BuildingType 80) of the game's cost table, a catapult unit (type 39) appears on the tent, ordered at an enemy building
    it damages it while the same building is untouched with no order over the same 1200 ticks (counterfactual), and in
    that counterfactual run it also moves 12 tiles with its builders sent away. The builders' unit state (5 = parked at
    the engine) is reported, not asserted: whether it is crewing is open (docs/re-findings-siege.md, Crew)."""
    r = _siege_run(order=True)
    c = _siege_run(order=False, target_id=r["target"]["id"] if r.get("target") else None)
    gold_ok = r["gold"][0] - r["gold"][1] == r["cost"][4] > 0
    tent_ok = r["tent"][3:6] == [190, 3, 15] and r["tent"][6] > 0
    cat_ok = r["cat"] is not None and (r["cat"]["x"], r["cat"]["y"]) == (r["site"]["x"], r["site"]["y"])
    move_ok = c["moved"] is not None and c["moved"][0] >= 10 and all(s != 5 for s, _ in c["moved"][1])
    same = r.get("target") and c.get("target") and c["target"]["id"] == r["target"]["id"] and c["target"]["hp"] > 0
    fire_ok = cat_ok and same and min(r["hp"]) < r["hp"][0] - 20 and c["cat"] is not None and min(c["hp"]) >= c["hp"][0] - 5
    ok = gold_ok and tent_ok and cat_ok and move_ok and fire_ok
    print(f"SIEGE-SPIKE {'PASS' if ok else 'FAIL'} tent tuple {tuple(r['tent'])} ok {tent_ok}; catapult cost (BT 80: wood, stone, "
          f"iron, pitch, gold) {r['cost']}, treasury {r['gold'][0]} -> {r['gold'][1]} on the next tick ok {gold_ok}; "
          f"catapult {r['cat'] and (r['cat']['id'], r['cat']['type'], r['cat']['x'], r['cat']['y'])} "
          f"{r.get('spawn')} ticks after the tent; builders (state, tile) {r.get('crew')}; with its builders sent away "
          f"(now {c.get('moved') and c['moved'][1]}) it moved {c.get('moved') and c['moved'][0]} tiles ok {move_ok}; "
          f"ordered at {r.get('target', {}).get('type')} {r.get('target', {}).get('id')}: hp {r.get('hp')} | "
          f"no order, same building {c.get('target', {}).get('type')} {c.get('target', {}).get('id')}: hp {c.get('hp')} -> fire {fire_ok}")
    sys.exit(0 if ok else 1)


# ---- G2 live checks (sdk_level 2, host-side Game on the skirmish save; each with its counterfactual run)
TRIBES, TRIBE_SIZE, TRIBE_STANCE = 0x01667F78, 0x334, 0x2E0  # TribesState; setUnitStance 0x522C20 writes the short here


def _g2_game(scen="skirmish-ai-real", ticks=300):
    game = _host_game(scen, sdk_level=2)
    g.advance(ticks, pid=game.pid)
    return game


def _mine(game, kind):
    return [u for u in g.units(game.pid) if u["owner"] == 1 and u["type"] == kind]


def _pos(game, ids):
    live = {u["id"]: u for u in g.units(game.pid)}
    return {i: (live[i]["x"], live[i]["y"]) if i in live else None for i in ids}


def _dist(a, b):
    return max(abs(a[0] - b[0]), abs(a[1] - b[1]))


def _enemy_soldiers(game):
    return [u for u in g.units(game.pid) if u["owner"] == 2 and u["type"] in g.UNIT_NAMES and u["type"] != 55 and u["hp"] > 0]


def _short(pid, addr):
    return struct.unpack("<h", struct.pack("<H", g.i32(pid, addr) & 0xFFFF))[0]


def _stance_run(stance):
    """Siege save (sdk_level 2): 10 recruited spearmen hold a post 20 tiles east of the keep, on the invaders' road, with
    `stance`. From the order until an invader comes within 3 tiles of the post or one of them dies: how far did they
    stray from the post, and what stance does their tribe hold?"""
    game = _host_game("defense-siege-real", sdk_level=2)
    p = game.pid
    game.recruit("spearman", 10)
    g.advance(1200, pid=p)
    sp = [u["id"] for u in _mine(game, 24)]
    keep = next(b for b in g.buildings(p, g.Terrain(p)) if b["owner"] == 1 and b["type"] == "keep")
    post = (keep["x"] + 20, keep["y"] + 3)
    game.move(sp, *post)
    g.advance(500, pid=p)
    home = _pos(game, sp)
    game.set_stance(sp, stance)
    tribe = g.i32(p, int(re.findall(r"selected tribe at 0x([0-9A-F]+)", g._ucp_log(p))[-1], 16))
    g.advance(5, pid=p)
    held, stray = _short(p, TRIBES + TRIBE_STANCE + TRIBE_SIZE * tribe), 0
    for _ in range(200):
        g.advance(50, pid=p)
        now = _pos(game, sp)
        if any(q is None for q in now.values()):
            break
        stray = max(stray, max(_dist(now[i], home[i]) for i in sp))
        en = [u for u in g.units(p) if u["owner"] >= 2 and u["type"] in g.UNIT_NAMES]
        if en and min(_dist((u["x"], u["y"]), post) for u in en) <= 3:
            break
    return {"post": post, "stray": stray, "tribe": tribe, "stance": held, "tick": g.i32(p, g.TICK)}


def cmd_stance(a):
    """STANCE (plan P1) on the siege save: the same spearmen hold the same post on the invaders' road, once aggressive and
    once stand-ground. The aggressive ones leave their spots to go at the invaders (>= 3 tiles), the stand-ground ones
    stay within 1 tile, and each tribe's stance short (TribesState +0x2E0) reads back 2 and 0."""
    ag, sg = _stance_run("aggressive"), _stance_run("stand_ground")
    ok = ag["stray"] >= 3 and sg["stray"] <= 1 and ag["stance"] == 2 and sg["stance"] == 0
    print(f"STANCE {'PASS' if ok else 'FAIL'} aggressive {ag} | stand_ground {sg}")
    sys.exit(0 if ok else 1)


def _walk_run(stop):
    game = _g2_game()
    p = game.pid
    sp = [u["id"] for u in _mine(game, 24)]
    x0, y0 = _pos(game, sp)[sp[0]]
    game.move(sp, x0 - 60, y0)
    g.advance(150, pid=p)
    if stop:
        game.stop(sp)
    g.advance(50, pid=p)
    a = _pos(game, sp)
    g.advance(300, pid=p)
    b = _pos(game, sp)
    return max(_dist(a[i], b[i]) for i in sp if a[i] and b[i]), (x0, y0), b[sp[0]]


def cmd_stop(a):
    """STOP (plan P1): spearmen sent 60 tiles away are stopped after 150 ticks; 50 ticks later they move <= 1 tile over the
    next 300, while the same walk without the stop goes on (>= 5 tiles)."""
    moved, start, end = _walk_run(True)
    cf, _, cf_end = _walk_run(False)
    ok = moved <= 1 and cf >= 5
    print(f"STOP {'PASS' if ok else 'FAIL'} from {start}: after the stop they moved {moved} tiles (at {end}); "
          f"without it {cf} tiles (at {cf_end})")
    sys.exit(0 if ok else 1)


def _disband_run(do):
    game = _g2_game(ticks=700)  # past the starting gold's trickle (~400)
    p = game.pid
    sp = [u["id"] for u in _mine(game, 24)]
    gold0 = g.read_state(p)["stock"]["gold"]
    if do:
        game.disband(sp)
    g.advance(100, pid=p)
    live = {u["id"]: u for u in g.units(p)}
    return {"ids": sp, "types": [live[i]["type"] if i in live else None for i in sp], "owners": [live[i]["owner"] if i in live else None for i in sp],
            "gold": (gold0, g.read_state(p)["stock"]["gold"]), "soldiers": len(_mine(game, 24))}


def cmd_disband(a):
    """DISBAND (plan P1): disbanded spearmen are the same unit ids as peasants (type 1, owner 1), no spearman is left and
    the treasury does not grow (no refund: it equals the run without the disband); without it they stay spearmen."""
    r, c = _disband_run(True), _disband_run(False)
    ok = r["types"] == [g.PEASANT] * len(r["ids"]) and set(r["owners"]) == {1} and r["soldiers"] == 0 \
        and r["gold"][1] == c["gold"][1] and c["types"] == [24] * len(c["ids"])
    print(f"DISBAND {'PASS' if ok else 'FAIL'} ids {r['ids']}: types after {r['types']}, spearmen left {r['soldiers']}, gold "
          f"{r['gold']} | without: types {c['types']}, gold {c['gold']}")
    sys.exit(0 if ok else 1)


def _patrol_run(patrol):
    game = _g2_game()
    p = game.pid
    sp = [u["id"] for u in _mine(game, 24)]
    x0, y0 = _pos(game, sp)[sp[0]]
    A, B = (x0 - 10, y0 + 6), (x0 - 10, y0 + 22)
    if patrol:
        game.patrol(sp, [list(A), list(B)])
    else:
        game.move(sp, *A)
    seen = []
    for _ in range(24):
        g.advance(50, pid=p)
        qs = [q for q in _pos(game, sp).values() if q]
        mark = "A" if min(_dist(q, A) for q in qs) <= 3 else "B" if min(_dist(q, B) for q in qs) <= 3 else None
        if mark and (not seen or seen[-1] != mark):
            seen.append(mark)
    return "".join(seen), A, B


def cmd_patrol(a):
    """PATROL (plan P1): soldiers told to patrol A and B are seen at A, then B, then A again within 1,200 ticks; a plain
    move to A stays at A."""
    r, A, B = _patrol_run(True)
    c, _, _ = _patrol_run(False)
    ok = "ABA" in r and c == "A"
    print(f"PATROL {'PASS' if ok else 'FAIL'} A {A} B {B}: patrol visits {r!r} | move to A only {c!r}")
    sys.exit(0 if ok else 1)


def _way_run(way):
    game = _g2_game()
    p = game.pid
    sp = [u["id"] for u in _mine(game, 24)]
    x0, y0 = _pos(game, sp)[sp[0]]
    goal, W = (x0 - 20, y0), (x0 - 10, y0 + 12)
    if way:
        game.move(sp, *W, waypoints=[list(goal)])
    else:
        game.move(sp, *goal)
    near_w, at_goal = None, None
    for k in range(30):
        g.advance(40, pid=p)
        q = _pos(game, sp)[sp[0]]
        if near_w is None and _dist(q, W) <= 2:
            near_w = k
        if at_goal is None and _dist(q, goal) <= 2:
            at_goal = k
    return near_w, at_goal, W, goal


def cmd_waypoints(a):
    """WAYPOINTS (plan P1): move(x, y, waypoints=[goal]) with (x, y) 12 tiles off the straight line passes it first and
    then reaches the goal; a plain move to the goal never comes within 2 tiles of it."""
    w, gl, W, goal = _way_run(True)
    cw, cg, _, _ = _way_run(False)
    ok = w is not None and gl is not None and w < gl and cw is None and cg is not None
    print(f"WAYPOINTS {'PASS' if ok else 'FAIL'} marker {W} then {goal}: reached the marker at step {w}, the goal at step {gl} "
          f"| plain move: near the marker {cw}, goal at step {cg}")
    sys.exit(0 if ok else 1)


def _ground_run(order):
    """Siege save (sdk_level 2): 6 recruited archers hold (stand ground) 9 tiles east of the keep; with `order` they get
    attack_ground at a tile 12 tiles further east, on the invaders' road. Returns (unit-state samples of the archers in
    the 400 quiet ticks after the order, invader hp lost while inside the zone, the spearmen's refusal)."""
    from sim import GameError
    game = _host_game("defense-siege-real", sdk_level=2)
    p = game.pid
    game.recruit("archer", 6)
    g.advance(1200, pid=p)
    ar = [u["id"] for u in _mine(game, 22)]
    keep = next(b for b in g.buildings(p, g.Terrain(p)) if b["owner"] == 1 and b["type"] == "keep")
    A = (keep["x"] + 9, keep["y"] + 3)
    T = (A[0] + 12, A[1])
    game.move(ar, *A)
    g.advance(400, pid=p)
    game.set_stance(ar, "stand_ground")
    refused = None
    if order:
        refused = _try(lambda: game.attack_ground([g.i32(p, g.LORD_ID)], *T))[1]
        game.attack_ground(ar, *T)
    states = []
    for _ in range(20):
        g.advance(20, pid=p)
        states += [_short(p, g.UNITS + i * g.UNIT_SIZE + 0x2C0) for i in ar]
    hp0, lost = {}, 0
    for _ in range(80):
        g.advance(50, pid=p)
        en = {u["id"]: u for u in g.units(p) if u["owner"] >= 2 and u["type"] in g.UNIT_NAMES}
        for i, u in en.items():
            if _dist((u["x"], u["y"]), T) <= g.GROUND_RADIUS:
                hp0.setdefault(i, (u["uid"], u["hp"]))
        lost = sum(h - (en[i]["hp"] if i in en and en[i]["uid"] == uid else 0) for i, (uid, h) in hp0.items())
    return states, lost, refused


def cmd_attack_ground(a):
    """ATTACK-GROUND (plan P1) on the siege save: archers told to attack the ground 12 tiles off, with no enemy anywhere
    near, go into their shooting states (4/5) while the same archers with no order stay idle (counterfactual); when the
    scripted invasion walks into the zone, the invaders inside it lose hp; the lord (not a ranged soldier) is refused."""
    from collections import Counter
    st, lost, refused = _ground_run(True)
    cst, clost, _ = _ground_run(False)
    shoot, cshoot = sum(1 for s in st if s in (4, 5)), sum(1 for s in cst if s in (4, 5))
    ok = shoot > 0 and cshoot == 0 and lost > 0 and refused and "ranged" in refused
    print(f"ATTACK-GROUND {'PASS' if ok else 'FAIL'} archer states with the order {dict(Counter(st))} (shooting samples {shoot}) "
          f"| without {dict(Counter(cst))} ({cshoot}); invader hp lost inside the zone: order {lost}, no order {clost}; "
          f"lord: {refused}")
    sys.exit(0 if ok else 1)


def _wall_tiles(game, around, r=6):
    t = g.Terrain(game.pid)
    return {(x, y) for y in range(around[1] - r, around[1] + r + 1) for x in range(around[0] - r, around[0] + r + 1)
            if t.tile(x, y) is not None and t.logic[t.tile(x, y)] & g.L_WALL and game._wall_owner(t.tile(x, y)) == 2}


def _wall_run(order):
    """Skirmish save (sdk_level 2): a mercenary post, Arabian swordsmen from every idle peasant (gold written in: setup) and
    the starting spearmen walk round the south of the Rat's base (a waypoint move) to stage 16 tiles from his wall; with
    `order` they then attack its tile WALL_TILE. Returns (the Rat's wall tiles within 6 tiles of it at the order, those
    still standing 4,800 ticks later, soldiers staged)."""
    game = _g2_game(ticks=700)
    p = game.pid
    _g2_base(game, ["mercenary_post"])
    game.recruit("arabian_swordsman", min(g.idle_peasants(p), 30))
    g.advance(400, pid=p)
    ids = [u["id"] for u in _mine(game, 75) + _mine(game, 24)]
    stage = (165, 236)
    game.move(ids, 205, 240, waypoints=[list(stage)])
    for _ in range(40):
        g.advance(200, pid=p)
        here = [q for q in _pos(game, ids).values() if q]
        if here and all(_dist(q, stage) <= 4 for q in here):
            break
    live = {u["id"] for u in g.units(p) if u["owner"] == 1}
    ids = [i for i in ids if i in live]
    before = _wall_tiles(game, WALL_TILE)
    if order:
        game.attack_wall(ids, *WALL_TILE)
    g.advance(4800, pid=p)
    return before, before & _wall_tiles(game, WALL_TILE), len(ids)


def cmd_attack_wall(a):
    """ATTACK-WALL (plan P1): Arabian swordsmen and spearmen staged south of the Rat's base and ordered at his wall tile
    (152, 218) knock down wall tiles of that wall (their wall bit 0x100 clears) within 4,800 ticks; the same force staged
    with no order leaves every one standing (counterfactual)."""
    b, left, n = _wall_run(True)
    cb, cleft, cn = _wall_run(False)
    ok = len(b - left) >= 1 and cb == cleft and WALL_TILE in b
    print(f"ATTACK-WALL {'PASS' if ok else 'FAIL'} target {WALL_TILE}: with the order ({n} soldiers) {len(b - left)} of {len(b)} "
          f"wall tiles within 6 tiles knocked down {sorted(b - left)} | no order ({cn} soldiers): {len(cb - cleft)} of {len(cb)}")
    sys.exit(0 if ok else 1)


def _costs(pid, name):
    with open(f"/proc/{pid}/mem", "rb") as mem:
        mem.seek(g.COSTS + g.BT_OF[name] * 20)
        return struct.unpack("<5i", mem.read(20))  # wood, stone, iron, pitch, gold


def _place(game, name, near, gold=None):
    """Build `name` through the bridge's Game at the first site the game accepts near `near`; returns (site, stock before,
    stock after the placement tick, the building read back or None)."""
    p = game.pid
    if gold is not None:  # setup only: gold written into the stock sticks (facts.md); wood and stone do not
        g.write_i32(p, g.STOCK + 4 * g.GOODS["gold"], gold)
    site = game.find_sites(name, 1, near)[0]
    st0 = g.read_state(p)["stock"]
    game.build(name, site["x"], site["y"])
    g.advance(2, pid=p)
    st1 = g.read_state(p)["stock"]
    b = next((b for b in g.buildings(p, g.Terrain(p), game.bt_names) if b["owner"] == 1 and b["type"] == name
              and (b["x"], b["y"]) == (site["x"], site["y"])), None)
    return site, st0, st1, b


G2_NEW = ("engineers_guild", "tunnelers_guild", "stables", "cathedral", "apothecary")


def cmd_guilds(a):
    """GUILDS (plan P2): engineers' guild, tunnelers' guild, stables, cathedral and apothecary placed through the bridge on
    the skirmish save (sdk_level 2); each appears as its building type at the site, and the stock falls by exactly its row
    of the game's cost table (BuildingsState.buildingCosts at its BuildingType)."""
    game = _g2_game(ticks=700)
    p = game.pid
    keep = next(b for b in g.buildings(p, g.Terrain(p)) if b["owner"] == 1 and b["type"] == "keep")
    rows, ok = [], True
    for name in G2_NEW:
        cost = _costs(p, name)
        site, st0, st1, b = _place(game, name, (keep["x"] + 6, keep["y"] + 14), gold=max(cost[4] + 100, 500))
        drop = tuple(st0[k] - st1[k] for k in ("wood", "stone", "iron", "pitch", "gold"))
        good = b is not None and all(d == c for d, c in zip(drop, cost) if c)  # goods it does not cost may arrive meanwhile
        ok &= good
        rows.append(f"{name} at ({site['x']},{site['y']}) placed {b is not None} cost {cost} drop {drop} {'ok' if good else 'BAD'}")
    print(f"GUILDS {'PASS' if ok else 'FAIL'} {len(rows)} buildings: " + "; ".join(rows))
    sys.exit(0 if ok else 1)


def _g2_base(game, names, knights=0):
    """Setup through the bridge's Game: build `names` near the keep (gold written into the stock first, which sticks),
    and for knights buy their swords and metal armour at a market into an armory. Returns {name: building}."""
    p = game.pid
    keep = next(b for b in g.buildings(p, g.Terrain(p)) if b["owner"] == 1 and b["type"] == "keep")
    if knights:
        names = ["market", "armory", *names]
    out = {}
    for name in names:
        site, _, _, b = _place(game, name, (keep["x"] + 6, keep["y"] + 14), gold=3000)
        out[name] = b
    g.write_i32(p, g.STOCK + 4 * g.GOODS["gold"], 3000)
    if knights:
        g.advance(20, pid=p)
        for good in ("swords", "metal_armor"):
            game.trade(good, 5 * ((knights + 4) // 5))
        g.advance(5, pid=p)
    return out


def _try(fn):
    from sim import GameError
    try:
        return "accepted", fn()
    except GameError as e:
        return "refused", str(e)


def _recruit_once(game, unit, kind):
    """recruit(unit) through the Game: the gold drop on the next tick, and the new unit of type `kind` (owner 1) within 600
    ticks."""
    p = game.pid
    before = {u["id"] for u in g.units(p) if u["owner"] == 1 and u["type"] == kind}
    gold0 = g.read_state(p)["stock"]["gold"]
    game.recruit(unit, 1)
    g.advance(1, pid=p)
    drop = gold0 - g.read_state(p)["stock"]["gold"]
    new = None
    for _ in range(12):
        new = next((u for u in g.units(p) if u["owner"] == 1 and u["type"] == kind and u["id"] not in before), None)
        if new:
            break
        g.advance(50, pid=p)
    return drop, new


def cmd_recruit2(a):
    """RECRUIT2 (plan P2) on the skirmish save (sdk_level 2): engineer, laddermen, tunneler and monk are refused while their
    building (engineers' guild, tunnelers' guild, cathedral) is missing, then recruited for the game's gold, appearing as
    their unit type owned by player 1; a knight with barracks, sword and metal armour is refused with no horse, then
    recruited once stables have bred one."""
    game = _g2_game(ticks=700)
    p = game.pid
    g.write_i32(p, g.STOCK + 4 * g.GOODS["gold"], 3000)
    units = {"engineer": 30, "laddermen": 29, "tunneler": 5, "monk": 37}
    before = {u: _try(lambda u=u: game.recruit(u, 1)) for u in units}
    _g2_base(game, ["barracks", "engineers_guild", "tunnelers_guild", "cathedral"], knights=1)
    rows, ok = [], all(r[0] == "refused" for r in before.values())
    for u, kind in units.items():
        drop, new = _recruit_once(game, u, kind)
        good = drop == g.G2_RECRUITS[u] and new is not None
        ok &= good
        rows.append(f"{u}: refused before ({before[u][1][:50]}), gold -{drop}, unit {new and (new['id'], new['type'], new['owner'])} {'ok' if good else 'BAD'}")
    no_horse = _try(lambda: game.recruit("knight", 1))
    _g2_base(game, ["stables"])
    for _ in range(30):
        g.advance(100, pid=p)
        if g.i32(p, g.HORSES) & 0xFFFF:
            break
    horses = g.i32(p, g.HORSES) & 0xFFFF
    drop, new = _recruit_once(game, "knight", 28)
    gold = g.i32(p, g.RECRUIT_GOLD + 4 * (28 - 22))
    good = no_horse[0] == "refused" and "horse" in no_horse[1] and horses > 0 and drop == gold and new is not None
    ok &= good
    rows.append(f"knight: no horse {no_horse}, horses after stables {horses}, gold -{drop} (table {gold}), unit "
                f"{new and (new['id'], new['type'], new['owner'])} {'ok' if good else 'BAD'}")
    print(f"RECRUIT2 {'PASS' if ok else 'FAIL'} " + "; ".join(rows))
    sys.exit(0 if ok else 1)


def _units2_session(sdk):
    """A skirmish-ai-real-v3 session through the HTTP bridge that uses G2's commands: stance, patrol, stop, a waypoint
    move, an engineers' guild and an engineer, attack ground, disband."""
    sdk.advance(300)
    for s in sdk.find_sites("engineers_guild", 3):  # first, before soldiers walk over the spot
        sdk.build("engineers_guild", s["x"], s["y"])
        sdk.advance(50)
        if any(b["type"] == "engineers_guild" for b in sdk.state()["buildings"]):
            break
    mine = lambda t: [u["id"] for u in sdk.state()["units"] if u["owner"] == 1 and u["type"] == t]
    sp, ar = mine("spearman"), mine("archer")
    st = sdk.state()
    x, y = next((u["x"], u["y"]) for u in st["units"] if u["id"] == sp[0])
    sdk.set_stance(sp, "aggressive")
    sdk.patrol(sp, [[x - 4, y + 4], [x - 4, y + 16]])
    sdk.advance(400)
    sdk.stop(sp)
    sdk.move(sp, x - 10, y + 12, waypoints=[[x - 20, y]])
    sdk.recruit("engineer", 1)
    sdk.attack_ground(ar, x + 3, y - 12)
    sdk.advance(600)
    sdk.disband(mine("spearman")[:2])
    sdk.advance(800)


def cmd_units2(a):
    """--replay: a skirmish-ai-real-v3 run whose signed log uses G2's commands (_units2_session) replays to the same month
    records and match end (film.py compare: REPLAY-SAME)."""
    import json
    if not a.replay:
        fail("units2: use --replay")
    sdk = fresh_bridge("skirmish-ai-real-v3", seed=1)
    _units2_session(sdk)
    finish_run()
    out = subprocess.run(["docker", "exec", SIDE, "cat", "/var/lib/bench/log.jsonl"], capture_output=True, text=True,
                         check=True).stdout
    Path("/root/g2").mkdir(exist_ok=True)
    Path("/root/g2/units2-log.jsonl").write_text(out)
    used = sorted({e["cmd"] for e in map(json.loads, out.splitlines()) if e["kind"] == "command" and e["ok"]})
    os.environ["BENCH_REPLAY"] = "/root/g2/units2-log.jsonl"
    _, _, months, _, _ = play("skirmish-ai-real-v3", "replay", seed=1)
    Path("/root/g2/units2-replay.json").write_text(json.dumps([{k: v for k, v in m.items() if k not in ("prev", "mac")}
                                                               for m in months]) + "\n")
    Path("/root/g2/units2-replay.json.events").write_text(json.dumps(SIEGE_LOG) + "\n")
    print(f"logged run: accepted commands {used}", flush=True)
    r = subprocess.run([sys.executable, str(ROOT / "tools/film.py"), "compare", "/root/g2/units2-log.jsonl",
                        "/root/g2/units2-replay.json"], capture_output=True, text=True)
    print(r.stdout.strip())
    need = {"set_stance", "patrol", "stop", "move", "recruit", "attack_ground", "disband"}
    sys.exit(r.returncode or (0 if need <= set(used) else 1))


def cmd_availability2(a):
    """The availability gate covers G2 (sdk_level 2). On campaign-1-v2 (its menu hides buildings) a G2 building the menu
    hides is refused by build and find_sites, and an engineer cannot be recruited there (no guild can exist); the same
    building is placed on skirmish-ai-real-v3, whose menu offers it; on campaign-1 v1 (no gate) the raw game command
    places the hidden building (the counterfactual: the game does not check). Troops: with the knight's flag switched off
    by the in-frame write op (smoke only), recruit refuses the knight as not offered; with it on, the refusal is another."""
    game = _host_game("campaign-1-v2", sdk_level=2)
    p = game.pid
    g.advance(400, pid=p)
    hidden = [n for n in G2_NEW if g.game_refuses(n, 200, 200, p, menu=True) == g.HIDDEN]
    if not hidden:
        fail("AVAILABILITY2 FAIL campaign-1 hides none of " + ", ".join(G2_NEW))
    b = next((n for n in hidden if n != "cathedral"), hidden[0])
    own = [u for u in g.units(p) if u["owner"] == 1]
    near = (sum(u["x"] for u in own) // len(own), sum(u["y"] for u in own) // len(own))
    site = g.Terrain(p).find_sites(b, 1, near, {}, lambda x, y: g.game_refuses(b, x, y, p) is None)[0]
    v2 = {"build": _try(lambda: game.build(b, site["x"], site["y"])), "find_sites": _try(lambda: game.find_sites(b, 1)),
          "engineer": _try(lambda: game.recruit("engineer", 1))}
    game = _host_game("campaign-1", sdk_level=2)  # v1: no gate
    p = game.pid
    g.advance(400, pid=p)
    g.build(b, site["x"], site["y"], p)
    g.advance(20, pid=p)
    raw = any((x["type"], x["x"], x["y"]) == (b, site["x"], site["y"]) for x in g.buildings(p, g.Terrain(p), game.bt_names))
    game = _g2_game("skirmish-ai-real-v3", ticks=700)
    p = game.pid
    keep = next(x for x in g.buildings(p, g.Terrain(p)) if x["owner"] == 1 and x["type"] == "keep")
    _, _, _, placed = _place(game, b, (keep["x"] + 6, keep["y"] + 14), gold=3000)
    knight = g.TROOP_FLAGS + 2 * (g.UNIT_TYPE["knight"] - 22)
    g.ui_write(knight, 0, 2, pid=p)
    off = _try(lambda: game.recruit("knight", 1))
    g.ui_write(knight, 1, 2, pid=p)
    on = _try(lambda: game.recruit("knight", 1))
    ok = (v2["build"][0] == v2["find_sites"][0] == "refused" and "does not offer" in v2["build"][1]
          and "does not offer" in v2["find_sites"][1] and v2["engineer"][0] == "refused" and raw and placed is not None
          and off[0] == "refused" and "does not offer knight" in off[1] and "does not offer" not in on[1])
    print(f"AVAILABILITY2 {'PASS' if ok else 'FAIL'} campaign-1-v2 hides {hidden}: {b} build {v2['build']}, find_sites "
          f"{v2['find_sites']}, engineer {v2['engineer']} | campaign-1 v1 raw command placed it {raw} | skirmish-ai-real-v3 "
          f"placed it {placed is not None} | knight flag off: {off} | flag on: {on}")
    sys.exit(0 if ok else 1)


SELECTED_BUILDING = 0x0112655C  # the building whose panel the UI shows (recruit portraits send it as p1)
PANEL = 0x01FE7D20  # the bottom panel the UI shows (seen live: barracks 1, engineers' guild 23, tunnelers' guild 24,
PANELS = {"barracks": 1, "engineers_guild": 23, "tunnelers_guild": 24, "cathedral": 96}  # cathedral 96; soldiers 61)
# Recruit portraits (1024x768): barracks row (archer, spearman, maceman, crossbowman, pikeman, swordsman, knight; tooltips), the engineers' guild, tunnelers' guild and cathedral
# panels (screenshots, G2).
PORTRAITS = {"spearman": (235, 660), "knight": (625, 660), "engineer": (395, 690), "laddermen": (480, 690),
             "tunneler": (405, 690), "monk": (395, 690)}


def _open_panel(game, view, b):
    """Click on building b until the UI shows its panel ([SELECTED_BUILDING] == its id and [PANEL] is that building's
    panel; the id alone can be stale when a click selected soldiers instead); time must be running. Tries
    around its middle tile, then with the camera on its front tile (where a probe opened the tunnelers' guild)."""
    if g.i32(game.pid, SELECTED_BUILDING) == b["id"] and g.i32(game.pid, PANEL) == PANELS[b["type"]]:
        return True  # still open from the step before
    n = g.BUILDINGS[b["type"]][1]
    for tx, ty in ((b["x"] + n // 2, b["y"] + n // 2), (b["x"] + n - 1, b["y"] + n - 1)):
        view.center(tx, ty)
        cx, cy = view.px(tx, ty)
        for dx, dy in ((0, -12), (0, -20), (0, -40), (32, -20), (-32, -20), (0, 0), (64, -30), (-64, -30), (0, -70)):
            _press(cx + dx, cy + dy, 3)  # a right click first drops any soldiers a miss selected
            _press(cx + dx, cy + dy)
            time.sleep(0.4)
            if g.i32(game.pid, SELECTED_BUILDING) == b["id"] and g.i32(game.pid, PANEL) == PANELS[b["type"]]:
                return True
    return False


def cmd_recruit_ui(a):
    """The SDK's recruit refusals match the UI (sdk_level 2, skirmish save): with barracks, swords, metal armour and
    spears but no horse, a click on the barracks' knight portrait queues nothing (screenshot /root/recruit-ui-knight.png),
    while a click on its spearman portrait queues a recruit (the clicks work). The engineers' guild (engineer, laddermen),
    tunnelers' guild (tunneler) and cathedral (monk) portraits queue the same (31, type, building) tuples as the SDK's
    recruit (the tunneler's carries only the type). These panels are the UI's only way to recruit those types, so with no
    such building a human has no button: the SDK refuses (RECRUIT2)."""
    game = ui_game("skirmish-ai-real", sdk_level=2)
    p = game.pid
    g.advance(700, pid=p)
    base = _g2_base(game, ["barracks", "engineers_guild", "tunnelers_guild", "cathedral"], knights=1)
    game.trade("spears", 5)
    g.advance(5, pid=p)
    view = _View(p)
    rows, ok = [], True
    for unit, home in (("knight", "barracks"), ("spearman", "barracks"), ("engineer", "engineers_guild"),
                       ("laddermen", "engineers_guild"), ("tunneler", "tunnelers_guild"), ("monk", "cathedral")):
        n0, _ = g.ui_taps(p)
        ui_clock(game, True)
        opened = _open_panel(game, view, base[home])
        sel = g.i32(p, SELECTED_BUILDING)
        if os.environ.get("RUI_DEBUG"):
            print(unit, "panel before the portrait click", g.i32(p, 0x01FE7D20), flush=True)
        _press(*PORTRAITS[unit])
        time.sleep(1)
        if os.environ.get("RUI_DEBUG"):
            subprocess.run(["docker", "exec", CONTAINER, "import", "-window", "root", "/tmp/d.png"], check=True)
            subprocess.run(["docker", "cp", f"{CONTAINER}:/tmp/d.png", f"/root/g2/rui-{unit}.png"], check=True)
            print(unit, "selected", sel, "want", base[home]["id"], "panel", g.i32(p, 0x01FE7D20), flush=True)
        if unit == "knight":
            subprocess.run(["docker", "exec", CONTAINER, "import", "-window", "root", "/tmp/k.png"], check=True)
            subprocess.run(["docker", "cp", f"{CONTAINER}:/tmp/k.png", "/root/recruit-ui-knight.png"], check=True)
        ui_clock(game, False)
        _, taps = g.ui_taps(p, n0)
        ui = [t for _, t, ret in taps if ret < 0x00600000 and t[0] == g.RECRUIT]
        if unit in ("spearman", "knight"):
            good = opened and (len(ui) == 1 and ui[0][1] == 24 if unit == "spearman" else ui == [])
            rows.append(f"{unit}: panel open {opened}, UI queued {[tuple(t[:3]) for t in ui]} {'ok' if good else 'BAD'}")
        else:
            st, _ = sdk_tap(game, lambda u=unit: game.recruit(u, 1))
            st = [t for t in st if t[0] == g.RECRUIT]
            k = 2 if unit == "tunneler" else 3  # the tunneler portrait writes p0 only (p1 stale)
            good = opened and len(ui) == 1 and [t[:k] for t in ui] == [t[:k] for t in st]
            rows.append(f"{unit}: panel open {opened}, UI {[tuple(t[:3]) for t in ui]} SDK {[tuple(t[:3]) for t in st]} "
                        f"{'ok' if good else 'BAD'}")
        ok &= good
        g.advance(5, pid=p)
    print(f"RECRUIT-UI {'PASS' if ok else 'FAIL'} horses {g.i32(p, g.HORSES) & 0xFFFF}: " + "; ".join(rows))
    sys.exit(0 if ok else 1)


def _avail_session(sdk, hidden="mill", offered="hovel"):
    """On a campaign-1 map: try the hidden building (build and find_sites), then build an offered one. Returns
    (refusals, accepted build or None, the hidden build's result or error)."""
    from crusader import CrusaderError
    sdk.advance(400)
    own = [u for u in g.units(g.game_pid()) if u["owner"] == 1]
    near = [sum(u["x"] for u in own) // len(own), sum(u["y"] for u in own) // len(own)]
    s = sdk.find_sites("stockpile", 1, near=near)[0]  # campaign-1's starting goods wait for a stockpile
    sdk.build("stockpile", s["x"], s["y"])
    sdk.advance(300)
    out = {}
    for what, call in (("build", lambda s: sdk.build(hidden, s["x"], s["y"])),
                       ("find_sites", lambda s: sdk.find_sites(hidden, 1, near=near))):
        try:
            site = g.Terrain(g.game_pid()).find_sites(hidden, 1, tuple(near), {},
                                                      lambda x, y: g.game_refuses(hidden, x, y) is None)[0]
            out[what] = ("accepted", call(site), site)
        except CrusaderError as e:
            out[what] = ("refused", str(e), None)
    s = sdk.find_sites(offered, 1, near=near)[0]
    sdk.build(offered, s["x"], s["y"])
    sdk.advance(50)
    placed = {(b["type"], b["x"], b["y"]) for b in sdk.state()["buildings"]}
    return out, (offered, s["x"], s["y"]) in placed, placed


def _host_game(scen, seed=1, **extra):
    """The bridge's Game on a cold container, host side (no server), for checks that need a gate setting per run."""
    import json
    cold_container()
    return g.Game({**json.loads((ROOT / f"bridge/scenarios/{scen}.json").read_text()), **extra}, seed=seed)


def cmd_availability(a):
    """Availability gate (G1 S2): on campaign-1-v2 (whose menu hides 27 buildings) build and find_sites
    refuse a hidden mill and still accept an offered hovel; the econ map offers the mill and the same build is accepted
    and placed; on the frozen campaign-1 v1 (no gate) the game itself places the hidden mill (the counterfactual). The hunter's post,
    hidden on every skirmish map, is refused on skirmish-ai-real-v2 and placed by the game on v1. Troops:
    with the archer's flag switched off by the in-frame write op (smoke only; no map hides a troop), recruit refuses
    archers and still accepts spearmen. --replay: that campaign-1-v2 session's signed log replays to the same months."""
    import json
    from crusader import CrusaderError
    if a.replay:
        sdk = fresh_bridge("campaign-1-v2", seed=1)
        _avail_session(sdk)
        sdk.advance(800)
        finish_run()
        out = subprocess.run(["docker", "exec", SIDE, "cat", "/var/lib/bench/log.jsonl"], capture_output=True, text=True,
                             check=True).stdout
        Path("/root/g1").mkdir(exist_ok=True)
        Path("/root/g1/avail-log.jsonl").write_text(out)
        refused = sum(1 for e in map(json.loads, out.splitlines()) if e["kind"] == "command" and not e["ok"])
        os.environ["BENCH_REPLAY"] = "/root/g1/avail-log.jsonl"
        _, _, months, _, _ = play("campaign-1-v2", "replay", seed=1)
        Path("/root/g1/avail-replay.json").write_text(json.dumps([{k: v for k, v in m.items() if k not in ("prev", "mac")}
                                                                  for m in months]) + "\n")
        Path("/root/g1/avail-replay.json.events").write_text(json.dumps(SIEGE_LOG) + "\n")
        print(f"logged run: {refused} refused calls in the signed log", flush=True)
        r = subprocess.run([sys.executable, str(ROOT / "tools/film.py"), "compare", "/root/g1/avail-log.jsonl",
                            "/root/g1/avail-replay.json"], capture_output=True, text=True)
        print(r.stdout.strip())
        sys.exit(r.returncode or (0 if refused >= 1 else 1))  # the refused build (reads like find_sites are not logged)
    sdk = fresh_bridge("campaign-1-v2", seed=1)
    v2, hovel_ok, _ = _avail_session(sdk)
    sdk = fresh_bridge("campaign-1", seed=1)
    v1, _, placed_v1 = _avail_session(sdk)
    v1_site = v1["build"][2]
    v1_placed = v1_site is not None and ("mill", v1_site["x"], v1_site["y"]) in placed_v1
    sdk = fresh_bridge("econ-food-rate-real", seed=1)
    s = sdk.find_sites("mill", 1)[0]
    sdk.build("mill", s["x"], s["y"])
    sdk.advance(50)
    econ_ok = ("mill", s["x"], s["y"]) in {(b["type"], b["x"], b["y"]) for b in sdk.state()["buildings"]}
    hunt = {}
    for scen in ("skirmish-ai-real-v2", "skirmish-ai-real"):  # every skirmish map's menu hides the hunter's post
        game = _host_game(scen)
        game.advance(400)  # the skirmish start's wood arrives by ~tick 400
        try:
            s = g.Terrain(game.pid).find_sites("hunters_post", 1, game._home(), {},
                                                lambda x, y: g.game_refuses("hunters_post", x, y, game.pid) is None)[0]
            game.build("hunters_post", s["x"], s["y"])
            game.advance(50)
            hunt[scen] = ("placed", ("hunters_post", s["x"], s["y"]) in
                          {(b["type"], b["x"], b["y"]) for b in g.buildings(game.pid, g.Terrain(game.pid))})
        except g.RealGameError as e:
            hunt[scen] = ("refused", str(e))
    game = _host_game("defense-siege-real", availability=True)  # barracks and bows; the gate on, as a -v2 has it
    g.ui_write(g.TROOP_FLAGS, 0, 2, pid=game.pid)  # archers off (index 22 - 22; smoke only, no map hides a troop)
    try:
        game.recruit("archer", 1)
        arch = "accepted"
    except g.RealGameError as e:
        arch = str(e)
    spear = game.recruit("spearman", 1).get("queued")
    hunt_ok = (hunt["skirmish-ai-real-v2"][0] == "refused" and "does not offer" in hunt["skirmish-ai-real-v2"][1]
               and hunt["skirmish-ai-real"] == ("placed", True))
    ok = (v2["build"][0] == v2["find_sites"][0] == "refused" and "does not offer" in v2["build"][1]
          and "does not offer" in v2["find_sites"][1] and hovel_ok and econ_ok and v1_placed
          and "does not offer archer" in arch and spear == "spearman" and hunt_ok)
    print(f"AVAILABILITY {'PASS' if ok else 'FAIL'} campaign-1-v2 (menu hides the mill): build {v2['build'][:2]}; "
          f"find_sites {v2['find_sites'][:2]}; offered hovel placed {hovel_ok} | econ (mill offered): mill placed at "
          f"({s['x']},{s['y']}) {econ_ok} | campaign-1 v1 without the gate: game placed the hidden mill {v1_placed} | "
          f"troops (archer flag off): archer {arch!r}, spearman {spear} | hunter's post: skirmish-ai-real-v2 "
          f"{hunt['skirmish-ai-real-v2']}, skirmish-ai-real v1 (no gate) {hunt['skirmish-ai-real']}")
    sys.exit(0 if ok else 1)


# ---- G3a live checks (sdk_level 3: siege engines; docs/re-findings-siege.md). Host-side Game on the skirmish save.
SIEGE_SCEN = "skirmish-siege-v1"


def _g3_game(seed=1):
    import json
    cold_container()
    return g.Game(json.loads((ROOT / f"bridge/scenarios/{SIEGE_SCEN}.json").read_text()), seed=seed)


def _ushort(p, i, off):  # G7: was a second _short, which shadowed G2's _short(pid, addr) and broke attack-ground
    with open(f"/proc/{p}/mem", "rb") as mem:
        mem.seek(g.UNITS + i * g.UNIT_SIZE + off)
        return struct.unpack("<h", mem.read(2))[0]


def _g3_engine(engine, seed=1, game=None, n_eng=None):
    """Engineers recruited by raw command (setup only: the SDK would ask for a guild), then `engine` built through the
    SDK's build_siege at the first tent site west of the keep. Returns the run's facts, the engine unit once it spawned."""
    game = game or _g3_game(seed)
    p = game.pid
    typ = g.SIEGE_ENGINES[engine][2]
    game.advance(400)
    for _ in range(n_eng or g.CREW_SIZE[typ]):
        g.queue_command(g.RECRUIT, 30, 0, pid=p)
    game.advance(300)
    eng = [u["id"] for u in g.units(p) if u["owner"] == 1 and u["type"] == 30]
    keep = next(b for b in g.buildings(p, g.Terrain(p)) if b["owner"] == 1 and b["type"] == "keep")
    site = game.find_sites(engine, 1, [keep["x"] - 12, keep["y"] + 8])[0]
    with open(f"/proc/{p}/mem", "rb") as mem:
        mem.seek(g.COSTS + g.SIEGE_ENGINES[engine][1] * 20)
        cost = struct.unpack("<5i", mem.read(20))
    gold0 = game.state()["gold"]
    n0, _ = g.ui_taps(p)
    out = game.build_siege(eng, engine, site["x"], site["y"])
    tup = next(t for _, t, ret in g.ui_taps(p, n0)[1] if t[0] == g.PLACE_BUILDING)
    before = {u["uid"] for u in g.units(p)}
    game.advance(1)
    t = g.Terrain(p)
    tent = t.building[t.tile(site["x"], site["y"])] > 0
    gold1 = game.state()["gold"]
    e, waited = None, 1
    while e is None and waited < 2500:
        game.advance(25)
        waited += 25
        e = next((u for u in g.units(p) if u["type"] == typ and u["owner"] == 1 and u["uid"] not in before), None)
    return dict(game=game, p=p, eng=eng, keep=keep, site=site, cost=cost, out=out, tuple=tup, gold=(gold0, gold1),
                tent=tent, e=e, spawn=waited)


def _enemy_target(p, e):
    en = [b for b in g.buildings(p, g.Terrain(p)) if b["owner"] == 2 and b["type"] != "keep" and b["hp"] > 0]
    return min(en, key=lambda b: abs(b["x"] - e["x"]) + abs(b["y"] - e["y"]))


def _bhp(p, bid):
    b = next((b for b in g.buildings(p, g.Terrain(p)) if b["id"] == bid), None)
    return b["hp"] if b else 0


CREW_ARMS = ("crewed", "sent_away", "unmanned", "short")
CREW_ENGINES = ("catapult", "trebuchet", "battering_ram")


def cmd_crew_one(a):
    """One crew run (cmd_crew runs these): the engine built through build_siege by exactly its crew of engineers, who
    crew it, then one arm -- crewed: as built; sent_away: the builders walked ~25 tiles off with a move order; unmanned:
    unman (17), no crew; short: unman, then man (16) with one engineer fewer than the crew needs. Then:
    catapult / trebuchet: ordered at the enemy building nearest to it (chosen before the arm, so every arm of a seed aims
    at the same building) for 2400 ticks: shots = ammo used (+0x362), first_shot = ticks from the order to the first;
    catapult: then a move order 8 tiles west, moved = tiles walked in 600 ticks;
    battering ram: ordered at the Rat's gatehouse once he has built it: first_hit and the gatehouse hp lost in 4000
    ticks, moved = tiles walked. Prints one CREWRUN JSON line."""
    import json
    engine, arm, seed = a.engine, a.arm, a.seed
    r = _g3_engine(engine, seed)
    game, p, e = r["game"], r["p"], r["e"]
    if e is None:
        print("CREWRUN " + json.dumps({"engine": engine, "arm": arm, "seed": seed, "spawned": False}))
        return
    game.advance(100)
    eng, keep, size = r["eng"], r["keep"], g.CREW_SIZE[e["type"]]
    tg = _enemy_target(p, e) if engine != "battering_ram" else None
    if arm == "sent_away":
        game.move(eng, keep["x"] - 4, keep["y"] - 14)
        game.advance(300)
    elif arm in ("unmanned", "short"):
        game.unman(e["id"])
        game.advance(100)
        if arm == "short":
            game.man(eng[:size - 1], e["id"])
            game.advance(300)
    crew = _ushort(p, e["id"], g.U_CREW)
    states = [_ushort(p, i, 0x2C0) for i in eng]
    where = lambda: next(((u["x"], u["y"]) for u in g.units(p) if u["id"] == e["id"]), None)
    out = {"engine": engine, "arm": arm, "seed": seed, "spawned": True, "crew": crew, "builder_states": states}
    if engine == "battering_ram":
        while tg is None and game.tick < 6000:
            game.advance(200)
            tg = next((b for b in g.buildings(p, g.Terrain(p)) if b["owner"] == 2 and b["type"] == "gatehouse"), None)
        if tg is None:
            print("CREWRUN " + json.dumps({**out, "spawned": False, "error": "no gatehouse"}))
            return
    game.attack([e["id"]], building_id=tg["id"])
    span, step = (4000, 50) if engine == "battering_ram" else (2400, 20)
    p0, hp, ammo, moved = where(), [tg["hp"]], [_ushort(p, e["id"], g.U_AMMO)], 0
    for _ in range(span // step):
        game.advance(step)
        hp.append(_bhp(p, tg["id"]))
        ammo.append(_ushort(p, e["id"], g.U_AMMO))
        w = where() or p0
        moved = max(moved, abs(w[0] - p0[0]) + abs(w[1] - p0[1]))
    hits = [i * step for i in range(1, len(hp)) if hp[i] < hp[i - 1]]
    shots = [i * step for i in range(1, len(ammo)) if ammo[i] < ammo[i - 1]]
    out.update(target=[tg["type"], tg["id"], abs(tg["x"] - p0[0]) + abs(tg["y"] - p0[1])], moved=moved)
    if engine == "battering_ram":
        out.update(first_hit=hits[0] if hits else None, damage=hp[0] - min(hp))
    else:
        out.update(first_shot=shots[0] if shots else None, shots=ammo[0] - min(ammo))
    if engine == "catapult":
        w0 = where()
        game.move([e["id"]], w0[0] - 8, w0[1])
        game.advance(600)
        w = where()
        out["moved_on_order"] = abs(w[0] - w0[0]) + abs(w[1] - w0[1])
    print("CREWRUN " + json.dumps(out))


def _med(xs):
    xs = sorted(x for x in xs if x is not None)
    return xs[len(xs) // 2] if xs else None


def cmd_crew(a):
    """Crew spike (G3a): for catapult, trebuchet and battering ram, each arm of cmd_crew_one on seeds 1..n (n >= 3), as
    parallel cold containers. Prints per engine and arm each run's crew and measures (cmd_crew_one) and their medians,
    and CREW PASS when every cell has n completed runs. The verdict is
    the doc's (docs/re-findings-siege.md, Crew (G3a)), from these numbers."""
    import json
    import queue
    from concurrent.futures import ThreadPoolExecutor
    jobs = [(e, arm, s) for e in CREW_ENGINES for arm in CREW_ARMS for s in range(1, a.n + 1)]
    free = queue.Queue()
    for k in range(a.jobs):
        free.put(f"{os.environ.get('BENCH_SIDE', 'g3')}crew{k}")

    def one(job):
        e, arm, s = job
        side = free.get()  # a container name no other running job holds
        try:
            for _ in range(2):  # one retry: game_pid can race a container's exiting process (pre-existing flake)
                r = subprocess.run([sys.executable, __file__, "crew-one", e, arm, str(s)], capture_output=True, text=True,
                                   env={**os.environ, "CRUSADER_CONTAINER": side})
                if "CREWRUN " in r.stdout:
                    break
        finally:
            free.put(side)
        line = next((l for l in r.stdout.splitlines() if l.startswith("CREWRUN ")), None)
        return json.loads(line[8:]) if line else {"engine": e, "arm": arm, "seed": s, "spawned": False,
                                                    "error": (r.stderr or r.stdout)[-300:]}
    with ThreadPoolExecutor(a.jobs) as ex:
        runs = list(ex.map(one, jobs))
    ok = True
    for e in CREW_ENGINES:
        for arm in CREW_ARMS:
            rs_ = [r for r in runs if r["engine"] == e and r["arm"] == arm]
            good = [r for r in rs_ if r.get("spawned")]
            ok &= len(good) >= a.n
            keys = ("first_hit", "damage", "moved") if e == "battering_ram" else \
                ("first_shot", "shots", "moved_on_order") if e == "catapult" else ("first_shot", "shots")
            print(f"{e} {arm}: n={len(good)} crew {[r.get('crew') for r in good]} "
                  + " ".join(f"{k} {[r.get(k) for r in good]}" for k in keys)
                  + " | median " + " ".join(f"{k} {_med([r.get(k) for r in good])}" for k in keys)
                  + "".join(f" | seed {r['seed']} error {r.get('error')}" for r in rs_ if not r.get("spawned")))
    print(f"CREW {'PASS' if ok else 'FAIL'} n={a.n} per arm, engines {CREW_ENGINES}, arms {CREW_ARMS}")
    sys.exit(0 if ok else 1)


def _engine_fire(engine, order):
    """SIEGE-CATAPULT / SIEGE-TREB run: the engine built through the SDK, named in state(), the catapult moved 6 tiles
    west (order runs only), then ordered at the nearest enemy building (or not: the counterfactual) for 2000 ticks."""
    r = _g3_engine(engine)
    game, p, e = r["game"], r["p"], r["e"]
    if e is None:
        return r
    game.advance(100)
    r["named"] = any(u["id"] == e["id"] and u["type"] == engine for u in game.state()["units"])
    if order and engine == "catapult":
        game.move([e["id"]], e["x"] - 6, e["y"])
        game.advance(600)
        u = next(u for u in g.units(p) if u["id"] == e["id"])
        r["moved"] = abs(u["x"] - e["x"]) + abs(u["y"] - e["y"])
        e = u
    tg = _enemy_target(p, e)
    if order:
        game.attack([e["id"]], building_id=tg["id"])
    r["target"], r["hp"] = tg, [tg["hp"]]
    for _ in range(20):
        game.advance(100)
        r["hp"].append(_bhp(p, tg["id"]))
    return r


def _engine_check(engine, label):
    a, c = _engine_fire(engine, True), _engine_fire(engine, False)
    cost_ok = a["out"]["gold"] == a["cost"][4] > 0 and a["gold"][0] - a["gold"][1] == a["cost"][4]
    mapper = g.SIEGE_ENGINES[engine][0]
    tup_ok = a["tuple"][:6] == [g.PLACE_BUILDING, a["site"]["x"], a["site"]["y"], mapper, 3, 15] and a["tuple"][6] > 0
    unit_ok = a["e"] is not None and a["e"]["type"] == g.SIEGE_ENGINES[engine][2] and a.get("named")
    move_ok = engine != "catapult" or a.get("moved", 0) >= 4
    same = c.get("target") and a.get("target") and c["target"]["id"] == a["target"]["id"]
    fire_ok = unit_ok and same and min(a["hp"]) < a["hp"][0] - 20 and min(c["hp"]) >= c["hp"][0] - 5  # G1's margins
    ok = cost_ok and tup_ok and unit_ok and move_ok and fire_ok
    print(f"{label} {'PASS' if ok else 'FAIL'} tent tuple {tuple(a['tuple'])} ok {tup_ok}; gold {a['gold'][0]} -> {a['gold'][1]}, "
          f"build_siege said {a['out']['gold']}, cost row {a['cost']} ok {cost_ok}; tent on the map {a['tent']}; "
          f"{engine} unit {a['e'] and (a['e']['id'], a['e']['type'])} {a['spawn']} ticks after the tent, in state() as "
          f"'{engine}' {a.get('named')} ok {unit_ok}; moved {a.get('moved')} tiles ok {move_ok}; ordered at "
          f"{a.get('target', {}).get('type')} {a.get('target', {}).get('id')}: hp {a.get('hp')} | no order, same building "
          f"{c.get('target', {}).get('id')}: hp {c.get('hp')} -> fire {fire_ok}")
    sys.exit(0 if ok else 1)


def cmd_siege_catapult(a):
    """SIEGE-CATAPULT (plan R8): build_siege pays the game's cost row (BT 80) when time moves, the tent's tuple has the
    UI's layout, a catapult unit spawns and state() names it, it moves on a move order and, ordered at the nearest enemy
    building, damages it while the same building keeps its hp in the same run with no order (counterfactual)."""
    _engine_check("catapult", "SIEGE-CATAPULT")


def cmd_siege_treb(a):
    """SIEGE-TREB (plan R9): the same for the trebuchet (BT 81; it does not move)."""
    _engine_check("trebuchet", "SIEGE-TREB")


def _ram_run(order):
    """The ram built through the SDK on the skirmish save; once the Rat has built his gatehouse (by tick ~4000) the ram is
    ordered at it (attack_building) and its hp sampled for 4000 ticks; the counterfactual gives no order."""
    r = _g3_engine("battering_ram")
    game, p, e = r["game"], r["p"], r["e"]
    if e is None:
        return r
    gate = None
    while gate is None and game.tick < 6000:
        game.advance(200)
        gate = next((b for b in g.buildings(p, g.Terrain(p)) if b["owner"] == 2 and b["type"] in ("gatehouse", "large_gatehouse")), None)
    r["gate"] = gate
    if gate is None:
        return r
    if order:
        game.attack([e["id"]], building_id=gate["id"])
    r["hp"], r["path"] = [gate["hp"]], []
    for _ in range(20):
        game.advance(200)
        r["hp"].append(_bhp(p, gate["id"]))
        u = next((u for u in g.units(p) if u["id"] == e["id"]), None)
        r["path"].append(u and (u["x"], u["y"], u["hp"]))
    return r


def cmd_siege_ram(a):
    """SIEGE-RAM (plan R9): the battering ram, built and ordered through the SDK, reduces the Rat's gatehouse's hp; in the
    same run with no order the same gatehouse keeps its hp (counterfactual)."""
    a_, c = _ram_run(True), _ram_run(False)
    unit_ok = a_["e"] is not None and a_["e"]["type"] == g.SIEGE_ENGINES["battering_ram"][2]
    cost_ok = a_["gold"][0] - a_["gold"][1] == a_["cost"][4] > 0
    same = a_.get("gate") and c.get("gate") and a_["gate"]["id"] == c["gate"]["id"]
    drop = lambda r: r["hp"][0] - min(r["hp"])
    ok = bool(unit_ok and cost_ok and same and drop(a_) > max(20, 5 * drop(c)))
    print(f"SIEGE-RAM {'PASS' if ok else 'FAIL'} ram {a_['e'] and (a_['e']['id'], a_['e']['type'])} gold {a_['gold']} cost "
          f"{a_['cost']} ok {cost_ok}; gatehouse {a_.get('gate') and (a_['gate']['id'], a_['gate']['x'], a_['gate']['y'])}: "
          f"ordered hp {a_.get('hp')} (ram path {a_.get('path') and a_['path'][::4]}) | no order hp {c.get('hp')}")
    sys.exit(0 if ok else 1)


def _ammo_run(buy):
    r = _g3_engine("catapult")
    game, p, e = r["game"], r["p"], r["e"]
    game.advance(100)
    s0, a0 = game.state()["stock"]["stone"], _ushort(p, e["id"], g.U_AMMO)
    shown = next(u.get("ammo") for u in game.state()["units"] if u["id"] == e["id"])
    if buy:
        r["out"] = game.buy_ammo(e["id"])
    game.advance(1)  # read on the tick it runs: then 2 stone that waited for room in the stockpile trickle in (live)
    r.update(stone=(s0, game.state()["stock"]["stone"]), ammo=(a0, _ushort(p, e["id"], g.U_AMMO)), shown=shown)
    return r


def cmd_ammo(a):
    """AMMO (plan R10): buy_ammo on a fresh catapult takes 10 stone (the game's 0x465F20) and adds 20 shots on the next
    tick; the same run without the buy keeps its stone and ammo (counterfactual). state() shows the ammo the panel shows. A ram has no ammo
    button: buy_ammo refuses it."""
    b, c = _ammo_run(True), _ammo_run(False)
    stone_ok = c["stone"][1] - b["stone"][1] == g.AMMO_STONE and c["stone"][0] == b["stone"][0]
    ammo_ok = b["ammo"][1] - b["ammo"][0] == g.AMMO_SHOTS and c["ammo"][1] == c["ammo"][0]
    shown_ok = b["shown"] == b["ammo"][0]
    r = _g3_engine("battering_ram")
    try:
        r["game"].buy_ammo(r["e"]["id"])
        ram = "accepted"
    except g.RealGameError as ex:
        ram = f"refused ({ex})"
    ok = stone_ok and ammo_ok and shown_ok and ram.startswith("refused")
    print(f"AMMO {'PASS' if ok else 'FAIL'} buy: stone {b['stone']} ammo {b['ammo']} (state() showed {b['shown']}) | no buy: "
          f"stone {c['stone']} ammo {c['ammo']} -> stone {c['stone'][1] - b['stone'][1]} ok {stone_ok}, ammo +"
          f"{b['ammo'][1] - b['ammo'][0]} ok {ammo_ok}; ram: {ram}")
    sys.exit(0 if ok else 1)


def cmd_siege_refuse(a):
    """SIEGE-REFUSE: build_siege refuses an engine with too little gold (gold written to 100 by the in-frame op; the
    game's own answer to the raw command is reported), refuses an engine on a map whose menu hides it (campaign-1-v2 at
    sdk_level 3, if its flags hide the mapper) and accepts it where offered (the skirmish). Crew: man() with one engineer
    of two is accepted (no SDK refusal) and the game keeps the catapult uncrewed and still; with both it boards; man() on
    the full engine is refused (the UI shows the exit cursor there, never man). docs: Crew (G3a)."""
    import json
    rows, ok = [], True
    game = _g3_game()
    p = game.pid
    game.advance(400)
    for _ in range(2):
        g.queue_command(g.RECRUIT, 30, 0, pid=p)
    game.advance(300)
    eng = [u["id"] for u in g.units(p) if u["owner"] == 1 and u["type"] == 30]
    keep = next(b for b in g.buildings(p, g.Terrain(p)) if b["owner"] == 1 and b["type"] == "keep")
    site = game.find_sites("catapult", 1, [keep["x"] - 12, keep["y"] + 8])[0]
    gold_addr = g.STOCK + 15 * 4
    g.ui_write(gold_addr, 100, 4, pid=p)
    try:
        game.build_siege(eng, "catapult", site["x"], site["y"])
        poor = "accepted"
    except g.RealGameError as ex:
        poor = f"refused ({ex})"
    ok &= poor.startswith("refused")
    g.queue_command(g.PLACE_BUILDING, site["x"], site["y"], 190, 3, 15, g.select(eng, pid=p), pid=p)
    game.advance(1)
    t = g.Terrain(p)
    raw_placed = t.building[t.tile(site["x"], site["y"])] > 0
    rows.append(f"100 gold: SDK {poor}; the game itself, raw command: tent placed {raw_placed}, gold now {game.state()['gold']}")
    g.ui_write(gold_addr, 2000, 4, pid=p)
    game.advance(2)
    try:
        s2 = game.find_sites("catapult", 1, [keep["x"] - 14, keep["y"] + 14])[0]
        r = game.build_siege(eng, "catapult", s2["x"], s2["y"])
        rich = f"accepted ({r['gold']} gold)"
    except g.RealGameError as ex:
        rich = f"refused ({ex})"
    ok &= rich.startswith("accepted")
    rows.append(f"2000 gold: {rich}")
    # short crew: no SDK refusal (the UI's man cursor shows whatever number of engineers is selected, and a second one
    # sent later completes the crew); the game itself keeps the engine uncrewed, so it takes no order
    cat = None
    while cat is None and game.tick < 4000:
        game.advance(50)
        cat = next((u for u in g.units(p) if u["owner"] == 1 and u["type"] == 39), None)
    game.advance(100)
    game.unman(cat["id"])
    game.advance(100)
    try:
        game.man(eng[:1], cat["id"])
        short = "accepted"
    except g.RealGameError as ex:
        short = f"refused ({ex})"
    game.advance(300)
    crew = _ushort(p, cat["id"], g.U_CREW)
    game.move([cat["id"]], cat["x"] - 8, cat["y"])
    game.advance(400)
    c2 = next(u for u in g.units(p) if u["id"] == cat["id"])
    game.man(eng, cat["id"])  # both engineers: the crew boards
    game.advance(200)
    full = _ushort(p, cat["id"], g.U_CREW)
    try:
        game.man(eng, cat["id"])
        full_again = "accepted"
    except g.RealGameError as ex:
        full_again = f"refused ({ex})"
    ok &= short == "accepted" and crew == 0 and (c2["x"], c2["y"]) == (cat["x"], cat["y"]) and full == 2 and full_again.startswith("refused")
    rows.append(f"short crew: man with 1 of 2 engineers {short} (no SDK refusal), crew {crew}, a move order left it at "
                f"{(c2['x'], c2['y'])} (the game enforces it); with both engineers crew {full}; man on the full engine {full_again}")
    cold_container()
    camp = g.Game({**json.loads((ROOT / "bridge/scenarios/campaign-1-v2.json").read_text()), "sdk_level": 3}, seed=1)
    hidden = [e for e in g.SIEGE_ENGINES if g.game_refuses(e, 200, 200, camp.pid, menu=True) == g.HIDDEN]
    if hidden:
        cp = camp.pid
        camp.advance(300)
        for _ in range(2):
            g.queue_command(g.RECRUIT, 30, 0, pid=cp)  # setup: the game recruits engineers without a guild
        camp.advance(300)
        ce = [u["id"] for u in g.units(cp) if u["owner"] == 1 and u["type"] == 30]
        cs = g.Terrain(cp).find_sites(hidden[0], 1, camp._home(), {}, lambda x, y: g.game_refuses(hidden[0], x, y, cp) is None)
        res = []
        for what, call in (("find_sites", lambda: camp.find_sites(hidden[0])),
                           ("build_siege", lambda: camp.build_siege(ce, hidden[0], cs[0]["x"], cs[0]["y"]))):
            try:
                call()
                res.append(f"{what} accepted")
            except (g.RealGameError, IndexError) as ex:
                res.append(f"{what} refused ({ex})")
        ok &= all(" refused (cannot build" in r for r in res)
        rows.append(f"campaign-1-v2 hides {hidden}; engineers {ce}, a site the game accepts {cs[:1]}: " + "; ".join(res))
    else:
        rows.append("campaign-1-v2 hides no engine (no map to test the menu gate on)")
        ok = False
    print(f"SIEGE-REFUSE {'PASS' if ok else 'FAIL'} " + " | ".join(rows))
    sys.exit(0 if ok else 1)


SIEGE_ICONS = {"catapult": (135, 703), "trebuchet": (178, 703), "siege_tower": (218, 703), "battering_ram": (135, 742),
               "portable_shield": (178, 742), "fire_ballista": (218, 742)}  # the mallet menu (tooltips seen live)
MALLET, AMMO_BUTTON = (178, 742), (178, 742)  # unit panel with engineers / a catapult's panel
COW_BUTTON = (218, 742)  # a catapult's panel: "Launch Cow", the cow count drawn on it (seen live, G3b)


def _ui_shot(name, crop=None):
    subprocess.run(["docker", "exec", CONTAINER, "import", "-window", "root", *(["-crop", crop] if crop else []), f"/tmp/{name}.png"], check=True)
    subprocess.run(["docker", "cp", f"{CONTAINER}:/tmp/{name}.png", f"/root/{name}.png"], check=True)
    return f"/root/{name}.png"


def _drag(view, sel):
    pts = [view.px(u["x"], u["y"]) for u in sel]
    x0, y0, x1, y1 = min(a for a, _ in pts) - 30, min(b for _, b in pts) - 40, max(a for a, _ in pts) + 30, max(b for _, b in pts) + 25
    _xdo("mousemove", x0, y0, "sleep", 0.3, "mousedown", 1, "sleep", 0.3, "mousemove", (x0 + x1) // 2, (y0 + y1) // 2,
         "sleep", 0.2, "mousemove", x1, y1, "sleep", 0.3, "mouseup", 1, "sleep", 0.8)


def _siege_uitap(action):
    """Drive one siege action in the real UI (skirmish save at sdk_level 3, slowed match), then the same through the SDK.
    Returns (UI tuples, SDK tuples, the params compared, note)."""
    game = ui_game(SIEGE_SCEN)
    p = game.pid
    if action.startswith("siege_"):
        engine = action[6:]
        g.advance(400, pid=p)
        for _ in range(g.CREW_SIZE[g.SIEGE_ENGINES[engine][2]]):
            g.queue_command(g.RECRUIT, 30, 0, pid=p)
        g.advance(300, pid=p)
        keep = next(b for b in g.buildings(p, g.Terrain(p)) if b["owner"] == 1 and b["type"] == "keep")
        eng = [u["id"] for u in g.units(p) if u["owner"] == 1 and u["type"] == 30]
        game.move(eng, keep["x"] - 8, keep["y"] + 10)
        g.advance(300, pid=p)
        sel = [u for u in g.units(p) if u["id"] in eng]
        site = game.find_sites(engine, 1, [keep["x"] - 14, keep["y"] + 4])[0]
        view = _View(p)
        view.center(site["x"], site["y"])
        n0, _ = g.ui_taps(p)
        ui_clock(game, True)
        time.sleep(1)
        _drag(view, sel)
        _press(*MALLET)
        _press(*SIEGE_ICONS[engine])
        _press(*view.px(site["x"] + 1, site["y"] + 1))
        time.sleep(1.5)
        _press(400, 600, 3)
        ui_clock(game, False)
        _, taps = g.ui_taps(p, n0)
        ui = [t for _, t, ret in taps if ret < 0x00600000 and t[0] == g.PLACE_BUILDING]
        if not ui:
            return ui, [], None, f"the UI queued no tent: {[(t, hex(r)) for _, t, r in taps]}"
        x, y = ui[0][1], ui[0][2]
        g.advance(5, pid=p)
        t = g.Terrain(p)
        bid = t.building[t.tile(x, y)]
        with open(f"/proc/{p}/mem", "rb") as mem:
            mem.seek(g.BUILDINGS_BASE + bid * g.BUILDING_SIZE + g.B_TYPE)
            bt, _, owner, uid = struct.unpack("<hhhi", mem.read(10))
        note = f"UI tent at ({x},{y}) BT {bt} owner {owner}"
        g.demolish(bid, uid, p)  # free the tile so the SDK places at the same spot (refund aside)
        g.advance(5, pid=p)
        st, _ = sdk_tap(game, lambda: game.build_siege(eng, engine, x, y))
        st = [s for s in st if s[0] == g.PLACE_BUILDING]
        return ui, st, lambda tt: (tt[:6], tt[6] > 0), note
    if action == "throw_cow":  # G3b: a dairy farm first, for cows
        keep = next(b for b in g.buildings(p, g.Terrain(p)) if b["owner"] == 1 and b["type"] == "keep")
        st = game.find_sites("dairy_farm", 2, [keep["x"] + 10, keep["y"] + 10])
        for s_ in st:
            game.build("dairy_farm", s_["x"], s_["y"])
    # man / unman / buy_ammo on a catapult built by raw command with its two builders
    g.advance(400, pid=p)
    for _ in range(2):
        g.queue_command(g.RECRUIT, 30, 0, pid=p)
    g.advance(300, pid=p)
    eng = [u["id"] for u in g.units(p) if u["owner"] == 1 and u["type"] == 30]
    keep = next(b for b in g.buildings(p, g.Terrain(p)) if b["owner"] == 1 and b["type"] == "keep")
    site = game.find_sites("catapult", 1, [keep["x"] - 12, keep["y"] + 8])[0]
    game.build_siege(eng, "catapult", site["x"], site["y"])
    cat = None
    while cat is None:
        g.advance(50, pid=p)
        cat = next((u for u in g.units(p) if u["owner"] == 1 and u["type"] == 39), None)
    g.advance(100, pid=p)
    view = _View(p)
    view.center(cat["x"], cat["y"] + 4)
    cx, cy = view.px(cat["x"], cat["y"])
    on = (cx + 16, cy - 8)  # a pixel on the catapult's body
    if action == "throw_cow":
        while g.i32(p, g.COWS) < 2:  # two, so the SDK still has one after the UI's throw
            g.advance(100, pid=p)
        tx, ty = cat["x"] - 10, cat["y"] + 2
        n0, _ = g.ui_taps(p)
        ui_clock(game, True)
        time.sleep(1)
        _press(400, 600, 3)
        _press(*on)
        time.sleep(0.8)
        _xdo("mousemove", *COW_BUTTON, "sleep", 0.8)
        shot = _ui_shot("uitap-throw_cow", "520x60+240+605")
        _press(*COW_BUTTON)
        time.sleep(0.5)
        _press(*view.px(tx, ty))
        time.sleep(1)
        ui_clock(game, False)
        _, taps = g.ui_taps(p, n0)
        ui = [t for _, t, ret in taps if ret < 0x00600000 and t[0] == g.ATTACK and t[2] == g.I_THROW_COW]
        if not ui:
            return ui, [], None, f"the UI queued no throw: {[(t, hex(r)) for _, t, r in taps]}"
        cows = g.i32(p, g.COWS)
        st, _ = sdk_tap(game, lambda: game.throw_cow(cat["id"], ui[0][3], ui[0][4]))
        st = [t for t in st if t[0] == g.ATTACK]
        return ui, st, lambda tt: tuple(tt[2:6]), f"cows when the SDK threw {cows}; button tooltip shot {shot}"
    if action == "buy_ammo":
        n0, _ = g.ui_taps(p)
        ui_clock(game, True)
        time.sleep(1)
        _press(400, 600, 3)
        _press(*on)
        time.sleep(0.8)
        _xdo("mousemove", *AMMO_BUTTON, "sleep", 0.8)
        shot = _ui_shot("uitap-buy_ammo", "520x60+240+605")
        _press(*AMMO_BUTTON)
        time.sleep(1.5)
        ui_clock(game, False)
        _, taps = g.ui_taps(p, n0)
        ui = [t for _, t, ret in taps if ret < 0x00600000 and t[0] == g.BUY_AMMO]
        st, _ = sdk_tap(game, lambda: game.buy_ammo(cat["id"]))
        return ui, st, lambda tt: tuple(tt[:2]), f"button tooltip shot {shot}"
    # unman in the UI: the catapult selected with a click, then a click on it (exit cursor, action 4)
    n0, _ = g.ui_taps(p)
    ui_clock(game, True)
    time.sleep(1)
    _press(400, 600, 3)
    _press(*on)
    time.sleep(0.8)
    _xdo("mousemove", on[0] + 2, on[1], "sleep", 0.8)
    act_unman = g.i32(p, 0x01FE7BE0)
    _press(*on)
    time.sleep(1.5)
    ui_clock(game, False)
    _, taps = g.ui_taps(p, n0)
    ui_unman = [t for _, t, ret in taps if ret < 0x00600000 and t[0] == g.ATTACK and t[2] == g.I_UNMAN]
    g.advance(150, pid=p)
    crew_after_unman = _ushort(p, cat["id"], g.U_CREW)
    # man in the UI: the engineers selected with a drag, the man cursor (action 3) over the catapult, a click
    sel = [u for u in g.units(p) if u["id"] in eng]
    n0, _ = g.ui_taps(p)
    ui_clock(game, True)
    time.sleep(1)
    _press(400, 600, 3)
    _drag(view, sel)
    _xdo("mousemove", *on, "sleep", 0.8)
    act_man = g.i32(p, 0x01FE7BE0)
    man_shot = _ui_shot("uitap-man")
    _press(*on)
    time.sleep(1.5)
    ui_clock(game, False)
    _, taps = g.ui_taps(p, n0)
    ui_man = [t for _, t, ret in taps if ret < 0x00600000 and t[0] == g.ATTACK and t[2] == g.I_MAN]
    g.advance(300, pid=p)
    crew_after_man = _ushort(p, cat["id"], g.U_CREW)
    # control: the same engineers over the now fully crewed catapult show the exit cursor (action 4), not man
    ui_clock(game, True)
    time.sleep(1)
    _press(400, 600, 3)
    _drag(view, [u for u in g.units(p) if u["id"] in eng])
    _xdo("mousemove", *on, "sleep", 0.8)
    act_full = g.i32(p, 0x01FE7BE0)
    ctrl_shot = _ui_shot("uitap-man-control")
    _press(400, 600, 3)
    ui_clock(game, False)
    note = (f"hover action: engine selected over itself {act_unman} (4 = exit), engineers over the unmanned engine {act_man} "
            f"(3 = man), engineers over the full engine {act_full}; crew after the UI unman {crew_after_unman}, after the UI "
            f"man {crew_after_man}; screenshots {man_shot} (man cursor), {ctrl_shot} (full engine)")
    st_unman, _ = sdk_tap(game, lambda: game.unman(cat["id"]))
    g.advance(150, pid=p)
    st_man, _ = sdk_tap(game, lambda: game.man(eng, cat["id"]))
    st_unman = [t for t in st_unman if t[0] == g.ATTACK]
    st_man = [t for t in st_man if t[0] == g.ATTACK]
    if action == "man":
        return ui_man, st_man, lambda tt: tuple(tt[2:5]), note + ("" if act_man == 3 and crew_after_man == 2 else " MAN CURSOR/CREW WRONG")
    return ui_unman, st_unman, lambda tt: tuple(tt[2:6]), note + ("" if act_unman == 4 and crew_after_unman == 0 else " EXIT CURSOR/CREW WRONG")


def _siege3_session(sdk):
    """A skirmish-siege-v1 session through the HTTP bridge that uses G3a's commands: an engineers' guild and two
    engineers (SDK recruit), build_siege a catapult, buy_ammo, attack_building with it, unman, man."""
    sdk.advance(300)
    for s in sdk.find_sites("engineers_guild", 3):
        sdk.build("engineers_guild", s["x"], s["y"])
        sdk.advance(50)
        if any(b["type"] == "engineers_guild" for b in sdk.state()["buildings"]):
            break
    sdk.recruit("engineer", 2)
    sdk.advance(300)
    eng = [u["id"] for u in sdk.state()["units"] if u["owner"] == 1 and u["type"] == "engineer"]
    keep = next(b for b in sdk.state()["buildings"] if b["type"] == "keep")
    s = sdk.find_sites("catapult", 1, [keep["x"] - 12, keep["y"] + 8])[0]
    sdk.build_siege(eng, "catapult", s["x"], s["y"])
    cat = None
    for _ in range(40):
        sdk.advance(50)
        cat = next((u for u in sdk.state()["units"] if u["owner"] == 1 and u["type"] == "catapult"), None)
        if cat:
            break
    sdk.advance(100)
    sdk.buy_ammo(cat["id"])
    en = sdk.state()["enemy"]["buildings"]
    tg = min((b for b in en if b["type"] != "keep"), key=lambda b: abs(b["x"] - cat["x"]) + abs(b["y"] - cat["y"]))
    sdk.attack_building([cat["id"]], tg["id"])
    sdk.advance(600)
    sdk.unman(cat["id"])
    sdk.advance(200)
    sdk.man(eng, cat["id"])
    sdk.advance(400)


def cmd_siege3(a):
    """--replay: a skirmish-siege-v1 run (sdk_level 3) whose signed log uses G3a's siege commands (_siege3_session)
    replays, command by command from a fresh bridge, to the same month records and match end (film.py compare)."""
    import json
    if not a.replay:
        fail("siege3: use --replay")
    sdk = fresh_bridge(SIEGE_SCEN, seed=1)
    _siege3_session(sdk)
    finish_run()
    out = side_log()
    Path("/root/g3a").mkdir(exist_ok=True)
    Path("/root/g3a/siege3-log.jsonl").write_text("".join(json.dumps(e, sort_keys=True) + "\n" for e in out))
    used = sorted({e["cmd"] for e in out if e["kind"] == "command" and e["ok"]})
    print(f"logged run: accepted commands {used}", flush=True)
    sdk = fresh_bridge(SIEGE_SCEN, seed=1)
    for e in out:
        if e["kind"] == "command" and e["ok"]:
            sdk._call(e["cmd"], **e["args"])
    finish_run()
    log = side_log()
    subprocess.run(["docker", "rm", "-f", SIDE], capture_output=True)
    months = [{k: v for k, v in e.items() if k not in ("prev", "mac")} for e in log if e["kind"] == "event" and e["type"] == "month_end"]
    ends = [{k: v for k, v in e.items() if k not in ("prev", "mac", "seq")} for e in log if e["kind"] == "event" and e["type"] == "match_end"]
    Path("/root/g3a/siege3-replay.json").write_text(json.dumps(months) + "\n")
    Path("/root/g3a/siege3-replay.json.events").write_text(json.dumps(ends) + "\n")
    r = subprocess.run([sys.executable, str(ROOT / "tools/film.py"), "compare", "/root/g3a/siege3-log.jsonl",
                        "/root/g3a/siege3-replay.json"], capture_output=True, text=True)
    print(r.stdout.strip() or r.stderr[-500:])
    need = {"build_siege", "buy_ammo", "attack_building", "unman", "man"}
    sys.exit(r.returncode or (0 if need <= set(used) else 1))


# ---- G3b live checks (sdk_level 3: siege tower, shield, fire ballista, cows, ladders, tunnels; docs/re-findings-siege.md)
EFFECTS, EFFECT_SIZE = 0x2350300, 0xE8  # flying things: from +0x3C, records of 0xE8; +4 = slots in use (0x404AE0)
FX_COW, FX_CARCASS, FX_STONE = 23, 22, 2  # kinds (short +2): a thrown cow, the carcass where it lands, a catapult stone


def _effects(p):
    """Effect records in use: {slot: (state, kind, tile x, tile y)} (state 2 flying, 7/8 landed; shorts 0, 1, 14, 15)."""
    hi = max(g.i32(p, EFFECTS + 4), 1)
    with open(f"/proc/{p}/mem", "rb") as mem:
        mem.seek(EFFECTS + 0x3C)
        blob = mem.read(hi * EFFECT_SIZE)
    out = {}
    for i in range(hi):
        st, kind = struct.unpack_from("<hh", blob, i * EFFECT_SIZE)
        if st:
            out[i] = (st, kind, *struct.unpack_from("<hh", blob, i * EFFECT_SIZE + 28))
    return out


def _cow_run(throw, seed=1):
    """A dairy farm (cows) and a catapult built through the SDK; once there is a cow, throw_cow at a spot 18 tiles west
    (throw) or nothing. Kind-23 (cow) and kind-22 (carcass) effects near the spot are tracked for 400 ticks."""
    game = _g3_game(seed)
    p = game.pid
    keep = next(b for b in g.buildings(p, g.Terrain(p)) if b["owner"] == 1 and b["type"] == "keep")
    st = game.find_sites("dairy_farm", 1, [keep["x"] + 10, keep["y"] + 10])[0]
    game.build("dairy_farm", st["x"], st["y"])
    r = _g3_engine("catapult", game=game)
    cat = r["e"]
    try:
        game.throw_cow(cat["id"], cat["x"] - 18, cat["y"] + 2)
        none = "accepted"
    except g.RealGameError as ex:
        none = f"refused ({ex})"
    none_cows = g.i32(p, g.COWS)
    while g.i32(p, g.COWS) < 1:
        game.advance(100)
    tx, ty = cat["x"] - 18, cat["y"] + 2
    shown = next(u for u in game.state()["units"] if u["id"] == cat["id"]).get("cows")
    tick, cows0, ammo0 = g.i32(p, g.TICK), g.i32(p, g.COWS), _ushort(p, cat["id"], g.U_AMMO)
    out = game.throw_cow(cat["id"], tx, ty) if throw else None
    near = lambda f: abs(f[2] - tx) <= 5 and abs(f[3] - ty) <= 5
    cow_fx, carcass = set(), {}
    for _ in range(80):
        game.advance(5)
        for i, f in _effects(p).items():
            if f[1] == FX_COW:
                cow_fx.add((f[0], f[2], f[3]))
            if f[1] == FX_CARCASS and near(f):
                carcass[i] = f
    still = [f for f in _effects(p).values() if f[1] == FX_CARCASS and near(f)]
    return dict(none=none, none_cows=none_cows, tick=tick, cows=(cows0, g.i32(p, g.COWS)), ammo=(ammo0, _ushort(p, cat["id"], g.U_AMMO)),
                cow_fx=sorted(cow_fx), carcass=len(carcass), still=len(still), target=(tx, ty), out=out, shown=shown, p=p, game=game, cat=cat)


def cmd_cow(a):
    """COW (plan R10): with a dairy farm's cow, throw_cow (instruction 22) takes exactly one cow (the no-throw run, same
    seed and tick, keeps it), a cow flies (effect kind 23) and its carcass (kind 22) lies near the spot 400 ticks later; the
    catapult's stone ammo is untouched. With no cows the SDK refuses as the UI does (no Launch Cow button), and the raw
    game turns instruction 22 into a plain stone shot (0x52887A): an ammo shot, no cow."""
    t, c = _cow_run(True), _cow_run(False)
    took = t["tick"] == c["tick"] and t["cows"][0] == c["cows"][0] and c["cows"][1] - t["cows"][1] == 1
    landed = any(st in (7, 8) and abs(x - t["target"][0]) <= 5 and abs(y - t["target"][1]) <= 5 for st, x, y in t["cow_fx"])
    carc = t["still"] > 0 and c["carcass"] == 0 and not c["cow_fx"]
    ammo = t["ammo"][0] == t["ammo"][1]
    refused = t["none"].startswith("refused") and t["none_cows"] == 0
    # the raw game with no cows: instruction 22 on a fresh catapult (a new run; the dairy farm is never built)
    r = _g3_engine("catapult")
    p, cat = r["p"], r["e"]
    a0 = _ushort(p, cat["id"], g.U_AMMO)
    g.queue_command(g.ATTACK, g.select([cat["id"]], p), g.I_THROW_COW, cat["x"] - 18, cat["y"] + 2, g.GROUND_RADIUS, pid=p)
    fx = set()
    for _ in range(60):
        r["game"].advance(5)
        fx |= {f[1] for f in _effects(p).values() if f[1] in (FX_COW, FX_STONE)}
    raw = f"cows {g.i32(p, g.COWS)}, ammo {a0} -> {_ushort(p, cat['id'], g.U_AMMO)}, kinds seen {sorted(fx)}"
    ok = took and landed and carc and ammo and refused and t["shown"] == t["cows"][0]
    print(f"COW {'PASS' if ok else 'FAIL'} throw at {t['target']} tick {t['tick']}: cows {t['cows']} vs no throw {c['cows']} "
          f"(took one: {took}); cow effect {t['cow_fx']} landed near the spot {landed}; carcass records near it after 400 "
          f"ticks {t['still']} vs no throw {c['carcass']} ({carc}); stone ammo {t['ammo']} untouched {ammo}; state() cows "
          f"{t['shown']} | no cows: SDK {t['none']} | raw game, no cows: {raw}")
    sys.exit(0 if ok else 1)


SIEGE_UITAPS = ("siege_catapult", "siege_trebuchet", "siege_battering_ram", "man", "unman", "buy_ammo",
                "siege_siege_tower", "siege_portable_shield", "siege_fire_ballista", "throw_cow", "set_ladder", "dig_tunnel")  # G3b: from siege_siege_tower


DIG_BUTTON = (135, 742)  # tunnelers' unit panel: "Dig Tunnel Here" (seen live, G3b)


def _enemy_walls(game, p, near, n=15):
    """Enemy wall tiles nearest `near` (Terrain wall bit, wall owner byte)."""
    t = g.Terrain(p)
    out = []
    for y in range(max(near[1] - 60, 0), min(near[1] + 60, 400)):
        for x in range(max(near[0] - 60, 0), min(near[0] + 60, 400)):
            i = t.tile(x, y)
            if i is not None and t.logic[i] & g.L_WALL and game._wall_owner(i) not in (1, *game.allies):
                out.append((x, y))
    return sorted(out, key=lambda w: abs(w[0] - near[0]) + abs(w[1] - near[1]))[:n]


def _ui_select(game, p, ids, view):
    """Select own units with a mouse drag (or a click on one if the drag missed); time must be running."""
    sel = [u for u in g.units(p) if u["id"] in ids]
    _press(400, 600, 3)
    _drag(view, sel)
    if g.i32(p, 0x01FE7D20) != 61:
        x, y = view.px(sel[0]["x"], sel[0]["y"])
        _press(x + 2, y - 10)
    time.sleep(0.5)
    return g.i32(p, 0x01FE7D20) == 61


def _troop_uitap(action):
    """set_ladder / dig_tunnel in the real UI (skirmish save at sdk_level 3, slowed match), then through the SDK."""
    game = ui_game(SIEGE_SCEN)
    p = game.pid
    kind, n = (29, 4) if action == "set_ladder" else (5, 4)
    g.advance(400, pid=p)
    for _ in range(n):
        g.queue_command(g.RECRUIT, kind, 0, pid=p)
    g.advance(300, pid=p)
    ids = [u["id"] for u in g.units(p) if u["owner"] == 1 and u["type"] == kind]
    u0 = next(u for u in g.units(p) if u["id"] == ids[0])
    view = _View(p)
    view.center(u0["x"], u0["y"])
    n0, _ = g.ui_taps(p)
    ui_clock(game, True)
    time.sleep(1)
    selected = _ui_select(game, p, ids, view)
    if action == "set_ladder":
        walls = _enemy_walls(game, p, (u0["x"] - 50, u0["y"] + 15))
        ui_clock(game, False)
        view.center(*walls[0])
        ui_clock(game, True)
        time.sleep(1)
        hit = None
        for wx, wy in walls:
            px, py = view.px(wx, wy)
            for dy in (0, -8, -16, -24, -32):
                if 0 < px < 1024 and 40 < py + dy < 620:
                    _xdo("mousemove", px, py + dy, "sleep", 0.25)
                    if g.i32(p, 0x01FE7BE0) == 5:  # the ladder cursor
                        hit = (px, py + dy)
                        break
            if hit:
                break
        if hit:
            shot = _ui_shot("uitap-set_ladder")
            _press(*hit)
            time.sleep(1.5)
        ui_clock(game, False)
        _, taps = g.ui_taps(p, n0)
        ui = [t for _, t, ret in taps if ret < 0x00600000 and t[0] == g.ATTACK and t[2] == g.I_SET_LADDER]
        if not ui:
            return ui, [], None, f"selected {selected}, ladder cursor at {hit}; the UI queued {[(t, hex(r)) for _, t, r in taps]}"
        xy = _tile_xy(g.Terrain(p), ui[0][3])
        st, _ = sdk_tap(game, lambda: game.set_ladder(ids, *xy))
        st = [t for t in st if t[0] == g.ATTACK]
        return ui, st, lambda tt: tuple(tt[2:4]), f"ladder cursor (click action 5) over the wall tile {xy}; screenshot {shot}"
    ui_clock(game, False)
    tx, ty = u0["x"] - 25, u0["y"] + 8
    view.center(tx, ty)
    ui_clock(game, True)
    time.sleep(1)
    _press(*DIG_BUTTON)
    time.sleep(0.5)
    _press(*view.px(tx, ty))
    time.sleep(1.5)
    ui_clock(game, False)
    _, taps = g.ui_taps(p, n0)
    ui = [t for _, t, ret in taps if ret < 0x00600000 and t[0] == g.PLACE_BUILDING]
    if not ui:
        return ui, [], None, f"selected {selected}; the UI queued no tunnel: {[(t, hex(r)) for _, t, r in taps]}"
    x, y = ui[0][1], ui[0][2]
    g.advance(5, pid=p)
    t = g.Terrain(p)
    bid = t.building[t.tile(x + 1, y + 1)]
    note = f"UI tunnel entrance at ({x},{y}): building {bid}"
    if bid > 0:
        with open(f"/proc/{p}/mem", "rb") as mem:
            mem.seek(g.BUILDINGS_BASE + bid * g.BUILDING_SIZE + g.B_TYPE)
            bt, _, owner, uid = struct.unpack("<hhhi", mem.read(10))
        note += f" BT {bt} owner {owner}"
        g.demolish(bid, uid, p)  # free the tiles so the SDK digs at the same spot
        g.advance(5, pid=p)
    ids = [u["id"] for u in g.units(p) if u["owner"] == 1 and u["type"] == kind] or ids
    if not ids or not any(u["id"] in ids for u in g.units(p)):
        g.queue_command(g.RECRUIT, kind, 0, pid=p)
        g.advance(300, pid=p)
        ids = [u["id"] for u in g.units(p) if u["owner"] == 1 and u["type"] == kind]
    st, _ = sdk_tap(game, lambda: game.dig_tunnel(ids, x, y))
    st = [s_ for s_ in st if s_[0] == g.PLACE_BUILDING]
    return ui, st, lambda tt: (tt[:6], tt[6] > 0), note


LADDER_SCEN = "skirmish-pig-real"  # quiet early on; the Rat's rush (and the Pig's macemen at his own walls) kill laddermen
# and climbers before anyone can climb (G3b probes), so the ladder and tower checks use a wall line of our own handed to
# player 2 through its owner byte (setup, like the gold writes): no defenders, no stairs, no way round onto it.


def _by_uid(p, uids):
    return {u["uid"]: u for u in g.units(p) if u["uid"] in uids}


def _pig_wall(game, p):
    """The Pig-built wall tile nearest our side (his starting keep-side blocks excluded)."""
    walls = [w for w in _enemy_walls(game, p, (200, 205), 400) if not (157 <= w[0] <= 161 and 208 <= w[1] <= 217)]
    return walls[0]


def _enemy_line(game, p, length=7):
    """Setup: a straight wall line of ours in open ground south-west of our keep (stone written in), whose wall-owner
    byte (TileMapState +0x2C6E50, low 3 bits = owner - 1) is then set to player 2 by in-frame writes. Returns its tiles."""
    t = g.Terrain(p)
    x0 = 222
    y0 = next(y for y in range(212, 260) if all(t.tile(x, y + d) is not None and t.free(t.tile(x, y + d))
                                               for x in range(x0, x0 + length) for d in (-2, -1, 0, 1, 2)))
    g.write_i32(p, g.STOCK + 4 * g.GOODS["stone"], 50)
    game.build_wall(x0, y0, x0 + length - 1, y0)
    g.advance(5, pid=p)
    t = g.Terrain(p)
    tiles = [(x, y0) for x in range(x0, x0 + length)]
    for xy in tiles:
        i = t.tile(*xy)
        with open(f"/proc/{p}/mem", "rb") as mem:
            mem.seek(g.TMS + g.WALL_OWNER + i)
            b = mem.read(1)[0]
        g.ui_write(g.TMS + g.WALL_OWNER + i, (b & ~7) | 1, 1, pid=p)
    return tiles


def _ladder_run(ladder):
    """Skirmish vs the Pig at sdk_level 3, tick 500: four laddermen (raw recruit: setup), a 7-tile wall line owned by
    player 2 (_enemy_line), and the starting archers and spearmen (the climbers) sent 4 tiles south of it. Then set_ladder
    at the line's middle (ladder) or a plain move of the laddermen beside it (control); when a ladder stands (laddermen
    state 3, seen on screen) or after 800 ticks, the climbers are ordered onto that wall tile. Climbers standing on
    wall-bit tiles (height 98 vs ground 8) are tracked every 10 ticks for 1,500 ticks."""
    game = _host_game(LADDER_SCEN, sdk_level=3)
    p = game.pid
    g.advance(500, pid=p)
    for _ in range(4):
        g.queue_command(g.RECRUIT, 29, 0, pid=p)
    tiles = _enemy_line(game, p)
    g.advance(300, pid=p)
    t = g.Terrain(p)
    owners = {game._wall_owner(t.tile(*xy)) for xy in tiles}
    lu = {u["uid"] for u in g.units(p) if u["owner"] == 1 and u["type"] == 29}
    au = {u["uid"] for u in g.units(p) if u["owner"] == 1 and u["type"] in (22, 24)}
    ids = lambda uids: [u["id"] for u in _by_uid(p, uids).values()]
    wx, wy = tiles[len(tiles) // 2]
    game.move(ids(au), wx, wy + 4)
    out = game.set_ladder(ids(lu), wx, wy) if ladder else game.move(ids(lu), wx, wy + 2)
    up, ordered, on = [], None, set()
    for k in range(230):
        g.advance(10, pid=p)
        if not up:
            up = [(u["x"], u["y"]) for u in _by_uid(p, lu).values() if _ushort(p, u["id"], 0x2C0) == 3]
        if ordered is None and (up or k == 80):
            ordered = g.i32(p, g.TICK)
            game.move(ids(au), wx, wy)
        if ordered:
            t = g.Terrain(p)
            on |= {(u["uid"], u["x"], u["y"], t.height[t.tile(u["x"], u["y"])]) for u in _by_uid(p, au).values()
                   if t.logic[t.tile(u["x"], u["y"])] & g.L_WALL}
    return dict(wall=(wx, wy), owners=owners, out=out, up=up, ordered=ordered, on=sorted(on), climbers=len(au))


def cmd_ladder(a):
    """LADDER (plan R10): laddermen given set_ladder against a wall of player 2 raise ladders there (laddermen state 3,
    ladders seen standing on screen) and a climber ordered onto that wall tile stands on the wall top (a wall-bit tile,
    height 98); in the control the same laddermen only walk beside the wall, and the same order leaves every climber on
    the ground."""
    b, c = _ladder_run(True), _ladder_run(False)
    ok = (b["wall"] == c["wall"] and b["owners"] == c["owners"] == {2} and bool(b["up"]) and len(b["on"]) > 0
          and not c["up"] and not c["on"])
    print(f"LADDER {'PASS' if ok else 'FAIL'} wall {b['wall']} (owner {b['owners']}): set_ladder {b['out']} -> ladders up "
          f"at {b['up'][:4]}, climbers ordered at tick {b['ordered']}: {len({x[0] for x in b['on']})} of {b['climbers']} "
          f"stood on the wall top (uid, x, y, tile height) {b['on'][:4]} | control (laddermen moved beside it): ladders "
          f"{c['up']}, ordered at {c['ordered']}: on the wall {c['on'][:4]}")
    sys.exit(0 if ok else 1)


def _tower_run(tower):
    """Skirmish vs the Pig at sdk_level 3: (tower) a siege tower built through build_siege by 4 engineers (raw recruits:
    setup), a 7-tile wall line owned by player 2 (_enemy_line), Arabian swordsmen (mercenary post, gold written: setup)
    staged 6 tiles north of it. The tower is sent at the wall's middle tile with attack_wall (the UI's order: the tower
    selected, a click on the enemy wall queues instruction 23) and docks there (unit state 9); then the swordsmen are
    ordered onto that wall tile. Control: no tower, the same order at the same tick. Swordsmen on wall tiles are tracked."""
    game = _host_game(LADDER_SCEN, sdk_level=3)
    p = game.pid
    r = _g3_engine("siege_tower", game=game) if tower else None
    if not tower:
        game.advance(1300)
    _g2_base(game, ["mercenary_post"])
    game.recruit("arabian_swordsman", min(g.idle_peasants(p), 6))
    tiles = _enemy_line(game, p)
    wx, wy = tiles[len(tiles) // 2]
    g.advance(400, pid=p)
    su = {u["uid"] for u in g.units(p) if u["owner"] == 1 and u["type"] == 75}
    ids = lambda uids: [u["id"] for u in _by_uid(p, uids).values()]
    game.move(ids(su), wx, wy - 6)
    docked, out, tw = None, None, None
    if tower:
        tw = r["e"]
        r["crew"] = _ushort(p, tw["id"], g.U_CREW)
        out = game.attack_wall([tw["id"]], wx, wy)
    for k in range(60):
        g.advance(25, pid=p)
        if tower and docked is None:
            u = _by_uid(p, {tw["uid"]}).get(tw["uid"])
            if u and _ushort(p, u["id"], 0x2C0) == 9:
                docked = (g.i32(p, g.TICK), u["x"], u["y"])
    order_tick = g.i32(p, g.TICK)
    game.move(ids(su), wx, wy)
    on = set()
    for k in range(150):
        g.advance(10, pid=p)
        t = g.Terrain(p)
        on |= {(u["uid"], u["x"], u["y"], t.height[t.tile(u["x"], u["y"])]) for u in _by_uid(p, su).values()
               if t.logic[t.tile(u["x"], u["y"])] & g.L_WALL}
    t = g.Terrain(p)
    return dict(wall=(wx, wy), owners={game._wall_owner(t.tile(*xy)) for xy in tiles}, r=r, out=out, docked=docked,
                order_tick=order_tick, on=sorted(on), swords=len(su))


def cmd_siege_tower(a):
    """SIEGE-TOWER (plan R9): a siege tower built through build_siege pays the game's COSTS row and spawns as unit 58 with
    its crew of 4; sent at a wall of player 2 with attack_wall it docks against it (state 9), and swordsmen ordered onto
    that wall tile stand on the wall top (wall-bit tiles, height 98). Without the tower the same order leaves every
    swordsman on the ground."""
    b, c = _tower_run(True), _tower_run(False)
    r = b["r"]
    paid = r["gold"][0] - r["gold"][1] == r["cost"][4] and r["e"] is not None and r["e"]["type"] == 58 and r.get("crew") == 4
    ok = (paid and b["docked"] is not None and len(b["on"]) > 0 and not c["on"] and b["wall"] == c["wall"]
          and b["owners"] == c["owners"] == {2} and b["swords"] > 0 and c["swords"] > 0)
    print(f"SIEGE-TOWER {'PASS' if ok else 'FAIL'} tent tuple {tuple(r['tuple'])}; gold {r['gold'][0]} -> {r['gold'][1]} = cost "
          f"row {r['cost']} ({paid}); tower (unit {r['e']['type'] if r['e'] else None}) {r['spawn']} ticks after the tent, crew "
          f"{r.get('crew')} | attack_wall {b['out']} -> docked (tick, x, y) {b['docked']} at wall {b['wall']} (owner {b['owners']}); "
          f"{len({x[0] for x in b['on']})} of {b['swords']} swordsmen on the wall top {b['on'][:4]} | no tower: "
          f"{len({x[0] for x in c['on']})} of {c['swords']} on the wall {c['on'][:4]}")
    sys.exit(0 if ok else 1)


SHIELD_SCEN, SHIELD_SPOT = "skirmish-snake-real", (214, 190)  # the Snake posts archers at (225, 182) and (226, 183) from
# the start (G3b probe); this spot is in their range, and the shield stands one tile towards them


def _shield_run(arg):
    """Skirmish vs the Snake at sdk_level 3: a portable shield built through build_siege by 1 engineer (both arms, so the
    timelines match), then the 7 starting spearmen at stand ground walk to SHIELD_SPOT. With the shield (escort) it is
    sent one tile diagonally towards the archers; in the control it stays home. Spearmen hp lost over 600 ticks from the
    first arrival within 3 tiles of the spot."""
    escort, seed = arg
    game = _host_game(SHIELD_SCEN, seed=seed, sdk_level=3)
    p = game.pid
    r = _g3_engine("portable_shield", game=game)
    sh = r["e"]
    sx, sy = SHIELD_SPOT
    su = {u["uid"] for u in g.units(p) if u["owner"] == 1 and u["type"] == 24}
    ids = lambda: [u["id"] for u in _by_uid(p, su).values()]
    game.set_stance(ids(), "stand_ground")
    game.move(ids(), sx, sy)
    if escort:
        game.move([sh["id"]], sx + 1, sy - 1)
    h0, t0 = None, None
    for _ in range(200):
        g.advance(10, pid=p)
        S = _by_uid(p, su)
        if h0 is None and any(_dist((u["x"], u["y"]), (sx, sy)) <= 3 for u in S.values()):
            h0, t0 = sum(u["hp"] for u in S.values()), g.i32(p, g.TICK)
        if t0 and g.i32(p, g.TICK) >= t0 + 600:
            break
    S = _by_uid(p, su)
    u = _by_uid(p, {sh["uid"]}).get(sh["uid"])
    return dict(r=r, crew=_ushort(p, sh["id"], g.U_CREW) if u else None, arrive=t0, lost=(h0 or 0) - sum(v["hp"] for v in S.values()),
                start_hp=h0, shield=(u["x"], u["y"], u["hp"]) if u else None, seed=seed)


def cmd_siege_shield(a):
    """SIEGE-SHIELD (plan R9): a portable shield built through build_siege pays the game's COSTS row (5 gold) and spawns as
    unit 60 with its crew of 1; spearmen it escorts into the Snake's archer range lose less hp over 600 ticks than the
    same spearmen with the shield left at home (3 seeds per arm, medians; the shield itself is hit)."""
    from concurrent.futures import ThreadPoolExecutor
    import statistics
    os.environ.setdefault("BENCH_SIDE", "g3bshield")
    base = os.environ.get("CRUSADER_CONTAINER", "g3bshield")
    def one(arg):
        return subprocess.run([sys.executable, __file__, "shield-one", str(int(arg[0])), str(arg[1])], capture_output=True, text=True,
                              env={**os.environ, "CRUSADER_CONTAINER": f"{base}-{int(arg[0])}-{arg[1]}"}).stdout
    import json as _j
    with ThreadPoolExecutor(3) as ex:
        outs = list(ex.map(one, [(e, sd) for e in (True, False) for sd in (1, 2, 3)]))
    rows = [_j.loads(o.strip().splitlines()[-1]) for o in outs]
    esc = [x for x in rows if x["escort"]]
    ctl = [x for x in rows if not x["escort"]]
    r = esc[0]
    paid = r["paid"] and r["type"] == 60 and r["crew"] == 1
    me, mc = statistics.median(x["lost"] for x in esc), statistics.median(x["lost"] for x in ctl)
    ok = paid and all(x["arrive"] for x in rows) and me < mc and any(x["shield_hp"] < 10000 for x in esc)
    print(f"SIEGE-SHIELD {'PASS' if ok else 'FAIL'} shield: tent tuple {r['tuple']}, gold {r['gold']} cost {r['cost']} paid {paid}, "
          f"unit {r['type']} crew {r['crew']} | escorted: hp lost {[x['lost'] for x in esc]} (median {me}), shield hp "
          f"{[x['shield_hp'] for x in esc]} | shield at home: hp lost {[x['lost'] for x in ctl]} (median {mc})")
    sys.exit(0 if ok else 1)


def cmd_shield_one(a):
    import json as _j
    x = _shield_run((a.escort == 1, a.seed))
    r = x["r"]
    print(_j.dumps(dict(escort=a.escort == 1, seed=a.seed, lost=x["lost"], arrive=x["arrive"], crew=x["crew"],
                        type=r["e"]["type"] if r["e"] else None, tuple=list(r["tuple"]), gold=list(r["gold"]), cost=list(r["cost"]),
                        paid=r["gold"][0] - r["gold"][1] == r["cost"][4], shield_hp=x["shield"][2] if x["shield"] else 0)))
    subprocess.run(["docker", "rm", "-f", CONTAINER], capture_output=True)


FB_SCEN = "defense-siege-real"  # Castle Builder, no AI lord: the scenario's own invasion event brings the infantry to us
FB_SIEGE = {"month": 2, "point": 4, "units": {"spearman": 15, "maceman": 10}}
# A crewed fire ballista fires bolts (effect kind 20) at enemies in its range by itself, so an order adds nothing
# measurable (G3b probes). Counterfactual (user decision 2026-11-06): the same ballista unmanned.


def _fb_run(crewed, seed=1):
    """Castle Builder save at sdk_level 3 with an infantry-only invasion (FB_SIEGE): a fire ballista built through
    build_siege by 2 engineers near the keep; (control) then unmanned, so both arms have the same buildings, units and
    timeline. From when the invaders come within 40 tiles, for 2,000 ticks: invaders killed, and bolts (kind 20)
    launched within 3 tiles of the ballista."""
    game = _host_game(FB_SCEN, seed=seed, sdk_level=3, siege=FB_SIEGE, tick_budget=30000)
    p = game.pid
    r = _g3_engine("fire_ballista", game=game)
    fb = r["e"]
    crew = _ushort(p, fb["id"], g.U_CREW)
    if not crewed:
        game.unman(fb["id"])
    game.advance(50)
    crew_now = _ushort(p, fb["id"], g.U_CREW)
    foes = lambda: [u for u in g.units(p) if u["owner"] not in (0, 1) and u["type"] in (24, 26) and u["hp"] > 0]
    for _ in range(200):
        if [u for u in foes() if _dist((u["x"], u["y"]), (fb["x"], fb["y"])) <= 40]:
            break
        g.advance(100, pid=p)
    m0, tick0 = {u["uid"] for u in foes()}, g.i32(p, g.TICK)
    bolts, seen = 0, set(_effects(p))
    for _ in range(400):
        g.advance(5, pid=p)
        fx = _effects(p)
        bolts += sum(1 for i, f in fx.items() if i not in seen and f[1] == 20 and _dist((f[2], f[3]), (fb["x"], fb["y"])) <= 3)
        seen = set(fx)
    u = _by_uid(p, {fb["uid"]}).get(fb["uid"])
    return dict(r=r, crew=crew, crew_now=crew_now, spot=(fb["x"], fb["y"]), at=(u["x"], u["y"], u["hp"]) if u else None,
                before=len(m0), killed=len(m0 - {m["uid"] for m in foes()}), bolts=bolts, tick0=tick0)


def _costs_bt(pid, bt):
    with open(f"/proc/{pid}/mem", "rb") as mem:
        mem.seek(g.COSTS + bt * 20)
        return struct.unpack("<5i", mem.read(20))


def cmd_siege_fballista(a):
    """SIEGE-FBALLISTA (plan R9): a fire ballista built through build_siege pays the game's COSTS row and spawns as unit 77
    with its crew of 2; crewed, it fires bolts at invading spearmen and macemen (the Castle Builder save's own invasion
    event) and more of them die in 2,000 ticks than with the same ballista unmanned (3 seeds per arm, medians)."""
    import json as _j
    import statistics
    from concurrent.futures import ThreadPoolExecutor
    base = os.environ.get("CRUSADER_CONTAINER", "g3bfb")
    def one(arg):
        return subprocess.run([sys.executable, __file__, "fb-one", str(int(arg[0])), str(arg[1])], capture_output=True, text=True,
                              env={**os.environ, "CRUSADER_CONTAINER": f"{base}-{int(arg[0])}-{arg[1]}"}).stdout
    with ThreadPoolExecutor(3) as ex:
        rows = [_j.loads(o.strip().splitlines()[-1]) for o in ex.map(one, [(o, sd) for o in (True, False) for sd in (1, 2, 3)])]
    b = [x for x in rows if x["order"]]
    c = [x for x in rows if not x["order"]]
    r = b[0]
    paid = r["paid"] and r["type"] == 77 and r["crew"] == 2
    mb, mc = statistics.median(x["killed"] for x in b), statistics.median(x["killed"] for x in c)
    ok = (paid and mb > mc and all(x["crew_now"] == 2 for x in b) and all(x["crew_now"] == 0 for x in c)
          and min(x["bolts"] for x in b) > 0 and max(x["bolts"] for x in c) == 0)
    print(f"SIEGE-FBALLISTA {'PASS' if ok else 'FAIL'} tent tuple {r['tuple']}; gold {r['gold']} cost row {r['cost']}; unit "
          f"{r['type']} crew {r['crew']} ({paid}) | crewed: invaders killed {[x['killed'] for x in b]} of "
          f"{[x['before'] for x in b]} (median {mb}; bolts {[x['bolts'] for x in b]}) | unmanned (crew "
          f"{[x['crew_now'] for x in c]}): killed {[x['killed'] for x in c]} of {[x['before'] for x in c]} (median {mc}; "
          f"bolts {[x['bolts'] for x in c]})")
    sys.exit(0 if ok else 1)


def cmd_fb_one(a):
    import json as _j
    x = _fb_run(a.order == 1, a.seed)
    r = x["r"]
    print(_j.dumps(dict(order=a.order == 1, seed=a.seed, killed=x["killed"], before=x["before"], crew=x["crew"],
                        crew_now=x["crew_now"], bolts=x["bolts"],
                        type=r["e"]["type"] if r["e"] else None, tuple=list(r["tuple"]), gold=list(r["gold"]), cost=list(r["cost"]),
                        paid=r["gold"][0] - r["gold"][1] == r["cost"][4])))
    subprocess.run(["docker", "rm", "-f", CONTAINER], capture_output=True)


TUNNEL_SPOT = (210, 225)  # Rat save: the game takes tunnels here (the Pig, Snake, Saladin and Wolf saves refuse every
# spot with reason 0); a tunneler digs west from it under the Rat's south wall, away from his early patrols (G3b probes)


def _tunnel_run(dig):
    """Skirmish vs the Rat at sdk_level 3: 4 tunnelers (raw recruits: setup); (dig) dig_tunnel at TUNNEL_SPOT, or (control)
    a plain move there. A tunneler digs underground (unit state 3) towards the enemy and is gone when the tunnel collapses.
    Rat wall tiles and building hp are read every 250 ticks up to tick 6,000."""
    game = _g3_game()
    p = game.pid
    g.advance(400, pid=p)
    for _ in range(4):
        g.queue_command(g.RECRUIT, 5, 0, pid=p)
    g.advance(300, pid=p)
    tu = {u["uid"] for u in g.units(p) if u["owner"] == 1 and u["type"] == 5}
    ids = [u["id"] for u in _by_uid(p, tu).values()]
    out = game.dig_tunnel(ids, *TUNNEL_SPOT) if dig else game.move(ids, *TUNNEL_SPOT)
    track, snaps = [], []
    while g.i32(p, g.TICK) < 6000:
        g.advance(250, pid=p)
        for u in _by_uid(p, tu).values():
            if _ushort(p, u["id"], 0x2C0) in (3, 4):
                track.append((g.i32(p, g.TICK), u["x"], u["y"]))
        t = g.Terrain(p)
        walls = {(x, y) for y in range(150, 260) for x in range(120, 200)
                 if t.tile(x, y) is not None and t.logic[t.tile(x, y)] & g.L_WALL and game._wall_owner(t.tile(x, y)) == 2}
        snaps.append((g.i32(p, g.TICK), walls, {b["id"]: b["hp"] for b in g.buildings(p, t) if b["owner"] == 2}))
    return dict(out=out, track=track, snaps=snaps)


def cmd_tunnel(a):
    """TUNNEL (plan R10): tunnelers given dig_tunnel dig underground from the entrance towards the Rat; where the tunnel ends
    it collapses and the Rat's wall or building there loses hp (a wall tile is destroyed: its wall bit clears), while in the
    control (the same tunnelers walked to the spot) that wall still stands at the same tick."""
    d, c = _tunnel_run(True), _tunnel_run(False)
    end = d["track"][-1] if d["track"] else None
    hit, ctl = [], []
    if end:
        near = lambda xy: _dist(xy, end[1:]) <= 3
        before = next(w for tk, w, _ in d["snaps"] if tk >= end[0])
        after = d["snaps"][-1][1]
        hit = sorted(xy for xy in before - after if near(xy))
        cw = next(w for tk, w, _ in c["snaps"] if tk == d["snaps"][-1][0])
        ctl = sorted(xy for xy in hit if xy in cw)
        b0 = next(h for tk, _, h in d["snaps"] if tk >= end[0])
        hit += [f"building {i} hp {b0[i]}->{d['snaps'][-1][2].get(i, 0)}" for i in b0 if d["snaps"][-1][2].get(i, 0) < b0[i]]
    ok = bool(end) and len(hit) > 0 and ctl == [x for x in hit if isinstance(x, tuple)]
    dug = [(tk, x, y) for tk, x, y in d["track"]][::4]
    print(f"TUNNEL {'PASS' if ok else 'FAIL'} dig_tunnel {d['out']}: tunneler underground (tick, x, y) {dug} ... ends at {end}; "
          f"lost there after the collapse: {hit} | control (walked to the spot): those wall tiles still standing at tick "
          f"{c['snaps'][-1][0]}: {ctl}; tunnelers underground {len(c['track'])}")
    sys.exit(0 if ok else 1)


def _refused(fn):
    try:
        fn()
        return "accepted"
    except g.RealGameError as ex:
        return f"refused ({ex})"


def cmd_siege_refuse2(a):
    """SIEGE-REFUSE2: G3b's commands refuse what the UI cannot do and nothing the game does. throw_cow: not an engine, an
    enemy's unit, a portable shield (the Launch Cow button is only on catapult and trebuchet panels). set_ladder: soldiers
    who are not laddermen, your own wall, a tile that is no wall (the ladder cursor shows only over enemy walls).
    dig_tunnel: soldiers who are not tunnelers, a spot the game's placement check refuses (the raw command's own answer
    there is reported). build_siege: a siege tower with 100 gold is refused (150), a portable shield (5) accepted. The
    parity game (camera rules) refuses a cow spot, a wall and a tunnel entrance off screen."""
    import json
    rows, ok = [], True
    game = _g3_game()
    p = game.pid
    game.advance(400)
    for kind, n in ((30, 1), (29, 2), (5, 2)):
        for _ in range(n):
            g.queue_command(g.RECRUIT, kind, 0, pid=p)
    game.advance(300)
    mine = lambda k: [u["id"] for u in g.units(p) if u["owner"] == 1 and u["type"] == k]
    spear, eng, lad, tun = mine(24), mine(30), mine(29), mine(5)
    enemy = next(u["id"] for u in g.units(p) if u["owner"] == 2 and u["type"] in g.UNIT_NAMES)
    keep = next(b for b in g.buildings(p, g.Terrain(p)) if b["owner"] == 1 and b["type"] == "keep")
    site = game.find_sites("portable_shield", 1, [keep["x"] - 12, keep["y"] + 8])[0]
    g.ui_write(g.STOCK + 15 * 4, 100, 4, pid=p)
    tower = _refused(lambda: game.build_siege(eng, "siege_tower", site["x"], site["y"]))
    shield = _refused(lambda: game.build_siege(eng, "portable_shield", site["x"], site["y"]))
    sh = None
    for _ in range(40):
        game.advance(50)
        sh = next((u for u in g.units(p) if u["owner"] == 1 and u["type"] == 60), None)
        if sh:
            break
    t = g.Terrain(p)
    own_wall = next((x, y) for y in range(150, 260) for x in range(200, 260)
                    if t.tile(x, y) is not None and t.logic[t.tile(x, y)] & g.L_WALL and game._wall_owner(t.tile(x, y)) == 1)
    rat_wall = next((x, y) for y in range(150, 260) for x in range(120, 200)
                    if t.tile(x, y) is not None and t.logic[t.tile(x, y)] & g.L_WALL and game._wall_owner(t.tile(x, y)) == 2)
    bad_spot = next((x, 197) for x in range(170, 200) if g.game_refuses("tunnel", x, 197, p) is not None)
    checks = {
        "build_siege siege_tower, 100 gold": (tower, "refused"),
        "build_siege portable_shield, 100 gold": (shield, "accepted"),
        "throw_cow by a spearman": (_refused(lambda: game.throw_cow(spear[0], 200, 200)), "refused"),
        "throw_cow by an enemy unit": (_refused(lambda: game.throw_cow(enemy, 200, 200)), "refused"),
        "throw_cow by a portable shield": (_refused(lambda: game.throw_cow(sh["id"], 200, 200)) if sh else "no shield", "refused"),
        "set_ladder by spearmen": (_refused(lambda: game.set_ladder(spear[:2], *rat_wall)), "refused"),
        f"set_ladder on your own wall {own_wall}": (_refused(lambda: game.set_ladder(lad, *own_wall)), "refused"),
        "set_ladder on open ground (200, 200)": (_refused(lambda: game.set_ladder(lad, 200, 200)), "refused"),
        "dig_tunnel by spearmen": (_refused(lambda: game.dig_tunnel(spear[:2], *TUNNEL_SPOT)), "refused"),
        f"dig_tunnel where the game refuses {bad_spot}": (_refused(lambda: game.dig_tunnel(tun, *bad_spot)), "refused"),
    }
    for k, (got, want) in checks.items():
        good = got.startswith(want)
        ok &= good
        rows.append(f"{k}: {got} {'ok' if good else 'BAD'}")
    n0, _ = g.ui_taps(p)
    g.queue_command(g.PLACE_BUILDING, *bad_spot, *g.TUNNEL, 15, g.select(tun, p), pid=p)
    game.advance(5)
    t = g.Terrain(p)
    rows.append(f"raw tunnel command at {bad_spot}: entrance placed {t.building[t.tile(bad_spot[0] + 1, bad_spot[1] + 1)] > 0}")
    subprocess.run(["docker", "rm", "-f", CONTAINER], capture_output=True)
    import parity
    cold_container()
    pg = parity.ParityGame(json.loads((ROOT / f"bridge/scenarios/{SIEGE_SCEN}.json").read_text()), seed=1)
    pp = pg.pid
    g.advance(400, pid=pp)
    for kind in (29, 29, 5):
        g.queue_command(g.RECRUIT, kind, 0, pid=pp)
    g.advance(300, pid=pp)
    lad2 = [u["id"] for u in g.units(pp) if u["owner"] == 1 and u["type"] == 29]
    tun2 = [u["id"] for u in g.units(pp) if u["owner"] == 1 and u["type"] == 5]
    for k, fn in ((f"parity: set_ladder at the Rat's wall {rat_wall} off screen", lambda: pg.set_ladder(lad2, *rat_wall)),
                  (f"parity: dig_tunnel at {TUNNEL_SPOT} off screen", lambda: pg.dig_tunnel(tun2, *TUNNEL_SPOT))):
        got = _refused(fn)
        good = "not on screen" in got or "on screen" in got
        ok &= good
        rows.append(f"{k}: {got} {'ok' if good else 'BAD'}")
    print(f"SIEGE-REFUSE2 {'PASS' if ok else 'FAIL'} " + " | ".join(rows))
    sys.exit(0 if ok else 1)


def _siege3b_session(sdk):
    """A skirmish-siege-v1 session through the HTTP bridge that uses G3b's commands, SDK calls only: both guilds and a
    dairy farm, engineers, laddermen and a tunneler recruited, build_siege a catapult and a portable shield, throw_cow once
    there is a cow, set_ladder at the Rat's wall nearest his keep's south side, dig_tunnel at the first spot near
    TUNNEL_SPOT the game accepts."""
    sdk.advance(300)
    for name in ("engineers_guild", "tunnelers_guild", "dairy_farm"):
        for s in sdk.find_sites(name, 3):
            try:
                sdk.build(name, s["x"], s["y"])
            except Exception:
                continue
            sdk.advance(50)
            if any(b["type"] == name for b in sdk.state()["buildings"]):
                break
    for kind, n in (("engineer", 3), ("laddermen", 2), ("tunneler", 1)):
        for _ in range(n):
            for _ in range(20):  # one idle peasant at a time, as they reach the campfire
                try:
                    sdk.recruit(kind, 1)
                    break
                except Exception:
                    sdk.advance(50)
    sdk.advance(300)
    mine = lambda t: [u["id"] for u in sdk.state()["units"] if u["owner"] == 1 and u["type"] == t]
    eng = mine("engineer")
    keep = next(b for b in sdk.state()["buildings"] if b["type"] == "keep")
    s = sdk.find_sites("catapult", 1, [keep["x"] - 12, keep["y"] + 8])[0]
    sdk.build_siege(eng[:2], "catapult", s["x"], s["y"])
    s = sdk.find_sites("portable_shield", 1, [keep["x"] - 12, keep["y"] + 16])[0]
    sdk.build_siege(eng[2:], "portable_shield", s["x"], s["y"])
    for x, y in [(TUNNEL_SPOT[0] + dx, TUNNEL_SPOT[1] + dy) for dx in range(0, 16, 3) for dy in range(-12, 13, 4)]:
        try:  # the first spot the game accepts now
            sdk.dig_tunnel(mine("tunneler"), x, y)
            break
        except Exception:
            continue
    rows = sdk.map().splitlines()
    walls = sorted(((x, y) for y in range(150, 260) for x in range(120, 200) if rows[y][x] == "^"),
                   key=lambda w: abs(w[0] - 160) + abs(w[1] - 215))
    for w in walls:
        try:
            sdk.set_ladder(mine("laddermen"), *w)
            break
        except Exception:
            continue
    for _ in range(60):
        sdk.advance(50)
        cat = next((u for u in sdk.state()["units"] if u["owner"] == 1 and u["type"] == "catapult"), None)
        if cat and cat.get("cows"):
            sdk.throw_cow(cat["id"], cat["x"] - 18, cat["y"] + 2)
            break
    sdk.advance(600)


def cmd_siege3b(a):
    """--replay: a skirmish-siege-v1 run (sdk_level 3) whose signed log uses G3b's commands (_siege3b_session) replays,
    command by command from a fresh bridge, to the same month records and match end (film.py compare)."""
    import json
    if not a.replay:
        fail("siege3b: use --replay")
    sdk = fresh_bridge(SIEGE_SCEN, seed=1)
    _siege3b_session(sdk)
    finish_run()
    out = side_log()
    Path("/root/g3b").mkdir(exist_ok=True)
    Path("/root/g3b/siege3b-log.jsonl").write_text("".join(json.dumps(e, sort_keys=True) + "\n" for e in out))
    ok_cmds = [e for e in out if e["kind"] == "command" and e["ok"]]
    used = sorted({e["cmd"] for e in ok_cmds})
    engines = sorted({e["args"].get("engine") for e in ok_cmds if e["cmd"] == "build_siege"})
    print(f"logged run: accepted commands {used}; build_siege engines {engines}", flush=True)
    sdk = fresh_bridge(SIEGE_SCEN, seed=1)
    for e in ok_cmds:
        sdk._call(e["cmd"], **e["args"])
    finish_run()
    log = side_log()
    subprocess.run(["docker", "rm", "-f", SIDE], capture_output=True)
    months = [{k: v for k, v in e.items() if k not in ("prev", "mac")} for e in log if e["kind"] == "event" and e["type"] == "month_end"]
    ends = [{k: v for k, v in e.items() if k not in ("prev", "mac", "seq")} for e in log if e["kind"] == "event" and e["type"] == "match_end"]
    Path("/root/g3b/siege3b-replay.json").write_text(json.dumps(months) + "\n")
    Path("/root/g3b/siege3b-replay.json.events").write_text(json.dumps(ends) + "\n")
    r = subprocess.run([sys.executable, str(ROOT / "tools/film.py"), "compare", "/root/g3b/siege3b-log.jsonl",
                        "/root/g3b/siege3b-replay.json"], capture_output=True, text=True)
    print(r.stdout.strip() or r.stderr[-500:])
    new = {"throw_cow", "set_ladder", "dig_tunnel"} & set(used)
    sys.exit(r.returncode or (0 if len(new) >= 2 and "portable_shield" in engines else 1))


G4_CMDS = ("oxchain", "pitch", "repair", "sleep", "workshop", "foodban", "goodbad", "fear", "econ-refuse", "econ4")
G4_UITAPS = ("build_ox_tether", "build_pitch_rig", "repair", "sleep", "workshop", "food_ban", "goodbad")
G5_CMDS = ("gate", "moat", "walls5", "pitch-fire", "oil", "kpit", "waterpot", "mounted", "tunnel-why", "def-refuse", "def5",
           "crenel-live", "moat-fill", "def5b")
G6_CMDS = ("ally-attack", "ally-goods", "report", "building-info", "merit", "ally6")  # tools/ally_smoke.py
G7_CMDS = ("parity-all", "budget", "redteam7", "campaign7", "campaign-lord", "witness", "author-campaign2")  # tools/g7_smoke.py
MVM_CMDS = ("mvm-hook", "p2-aioff", "p2-place", "p2-tax", "p2-rations", "p2-recruit", "p2-move", "p2-attack", "p2-siege",
            "both-same-tick", "p2-reads", "mvm-determinism", "mvm-symmetry")  # M0 mvm-spike, player 2 through the game's command path (tools/mvm_smoke.py)
G5_UITAPS = ("set_gate", "build_drawbridge", "build_gatehouses", "plan_moat", "unplan_moat", "dig_moat", "fill_moat",
             "low_wall", "crenel", "delete_wall", "pitch_ditch", "build_brazier", "light_pitch", "build_oil_smelter", "oil_duty",
             "pour_oil", "build_killing_pit", "build_dog_cage", "build_water_pot", "mount_mangonel",
             "mount_ballista", "man_mounted")


def _siege_uitap_cmd(action):
    ui, st, key, note = (_troop_uitap if action in ("set_ladder", "dig_tunnel") else _siege_uitap)(action)
    ok = bool(ui) and key is not None and len(ui) == len(st) == 1 and key(ui[0]) == key(st[0]) and "WRONG" not in note
    print(f"UITAP {'PASS' if ok else 'FAIL'} {action}: UI {[tuple(t) for t in ui]} SDK {[tuple(t) for t in st]} (compared "
          f"{[key(t) for t in ui] if key else None} vs {[key(t) for t in st] if key else None}; tribe ids differ by construction); {note}")
    sys.exit(0 if ok else 1)


def cmd_mvm_walls_view(a):
    """Live castle2 wall-view check; requires an isolated container and game image."""
    import mvm_league as league
    from mvm_bots import Castle2Bot
    label = "MVM-WALLS-VIEW"
    base = os.environ.get("CRUSADER_CONTAINER", "")
    side = os.environ.get("BENCH_SIDE") or (base + "r" if base else "")
    if (not base or not side or base == side or
            any(n in {"sc", "rg", "peek8", "g5walls"} for n in (base, side))):
        print(f"{label} FAIL set distinct isolated BENCH_SIDE and CRUSADER_CONTAINER")
        raise SystemExit(1)
    launcher = None
    handle = None
    previous = os.environ.get("BENCH_CONTAINER_ID")
    try:
        launcher = league.DockerLauncher(side)
        env = dict(os.environ, BENCH_MVM_DIAGNOSTICS="1")
        url, tokens, handle = launcher.start("mvm-ltn-v4", 1, "walls-view-smoke", env)
        os.environ["BENCH_CONTAINER_ID"] = handle
        import real_game as game
        players = league._players(url, tokens, False)
        bots = {p: Castle2Bot(p) for p in (1, 2)}
        for _ in range(200):
            for p in (1, 2):
                bots[p].step(players[p])
            result = league._end(players)
            for p in (1, 2):
                bots[p].resolved(result[p])
            if any(r.get("match_over") for r in result.values()):
                raise RuntimeError("match ended before both rings stood")
            if all(b.ring_done for b in bots.values()):
                break
        if not all(b.ring_done for b in bots.values()):
            raise RuntimeError("castle2 rings did not finish")
        terrain = game.Terrain(game.game_pid())
        for p in (1, 2):
            enemy = bots[3 - p]
            left, top, right, bottom = enemy._plan["bounds"]
            points = {(left, top), (left, bottom), (right, top), (right, bottom),
                      ((left + right) // 2, (top + bottom) // 2)}
            observed = set()
            for x, y in points:
                players[p].look(x, y)
                for xw, yw, owner, kind in players[p].state()["enemy"]["walls"]:
                    tile = terrain.tile(xw, yw)
                    if (tile is None or terrain.logic[tile] & (0x2 | game.L_BUILDING)
                            or terrain.building[tile]):
                        raise AssertionError(f"seat {p} sees footprint tile {(xw, yw)}")
                    if owner == 3 - p and kind == "wall" and (xw, yw) in enemy._wall_tiles:
                        observed.add((xw, yw))
            if not observed:
                raise AssertionError(f"seat {p} sees no enemy ring wall")
            print(f"{label} seat {p} ring tiles {len(observed)}")
    except Exception as exc:
        print(f"{label} FAIL {exc!r}")
        raise SystemExit(1)
    finally:
        if previous is None:
            os.environ.pop("BENCH_CONTAINER_ID", None)
        else:
            os.environ["BENCH_CONTAINER_ID"] = previous
        if handle is not None:
            try:
                launcher.stop(handle)
            except Exception as exc:
                print(f"{label} FAIL cleanup: {exc!r}")
                raise SystemExit(1)
    print(f"{label} PASS")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("start")
    sub.add_parser("speed")
    s = sub.add_parser("sites")
    s.add_argument("--negative", action="store_true")
    s.add_argument("--shot")
    m = sub.add_parser("map")
    m.add_argument("--building", action="store_true")
    k = sub.add_parser("sdk")
    k.add_argument("--log", action="store_true")
    k.add_argument("--reject", action="store_true")
    sub.add_parser("docs")
    sub.add_parser("isolation").add_argument("--task", default="econ-food-rate-real")
    orc = sub.add_parser("oracle")
    orc.add_argument("script", nargs="?", default="solve.py")
    orc.add_argument("--task", default="econ-food-rate-real")
    ld = sub.add_parser("load")
    ld.add_argument("--decoys", action="store_true")
    ld.add_argument("--missing", action="store_true")
    ld.add_argument("--save", help="check this save as the crisis start state")
    ld.add_argument("--ai", action="store_true", help="with --save: check it as the skirmish start (the CPU lord plays on)")
    ld.add_argument("--taxtown", help="check this save as the tax-town start state")
    for name in ("purchase", "tax", "eaten"):
        sub.add_parser(name)
    br = sub.add_parser("bribe")
    br.add_argument("--log", action="store_true")
    dm = sub.add_parser("demolish")
    dm.add_argument("--refusals", action="store_true")
    ac = sub.add_parser("author-crisis")
    ac.add_argument("name")
    ac.add_argument("--tax", type=int, default=6)
    ac.add_argument("--rations", type=int, default=4, help="raw rations while eating the granary down (4 = double)")
    ac.add_argument("--demolish", default="apple_orchard,hunters_post")
    ac.add_argument("--months", type=int, default=6)
    ac.add_argument("--stop-food", type=int, default=5)
    ac.add_argument("--stop-popularity", type=float, default=40)
    ac.add_argument("--gold", type=int, default=60)
    ac.add_argument("--save", action="store_true")
    cs = sub.add_parser("coldstart")
    cs.add_argument("n", type=int)
    dt = sub.add_parser("determinism")
    dt.add_argument("n", type=int, nargs="?", default=5)
    dt.add_argument("--task", default="econ-food-rate-real", help="defense-siege-real: 5 oracle runs, unit outcomes compared")
    for name in ("units", "attack", "skirmish", "enemy", "milecon", "mercs", "attack-building", "enemy-lord", "game-score",
                 "market-pump", "lord-order"):
        sub.add_parser(name)
    sub.add_parser("defenses").add_argument("--refusals", action="store_true")
    sub.add_parser("skirmish-picker").add_argument("--ai", default="rat,snake,pig,wolf,saladin,caliph")
    ask = sub.add_parser("author-skirmish")
    ask.add_argument("name")
    ask.add_argument("--ai", default="rat")
    ask.add_argument("--ticks", type=int, default=250)
    sub.add_parser("mission").add_argument("name", choices=sorted(g.MISSIONS))
    sub.add_parser("mission-end")
    ut = sub.add_parser("uitap")
    ut.add_argument("--action", choices=sorted({*UI_ACTIONS, *UNIT_UITAPS, *SIEGE_UITAPS, "siege_ram", *G4_UITAPS, *G5_UITAPS, "ally"}), required=True)
    ut.add_argument("--only", help="ally: comma-separated rows to run (default all)")
    co = sub.add_parser("crew-one")
    co.add_argument("engine", choices=CREW_ENGINES)
    co.add_argument("arm", choices=CREW_ARMS)
    co.add_argument("seed", type=int)
    cr = sub.add_parser("crew")
    cr.add_argument("--n", type=int, default=3)
    cr.add_argument("--jobs", type=int, default=3)
    for name in ("siege-catapult", "siege-treb", "siege-ram", "ammo", "siege-refuse"):
        sub.add_parser(name)
    sub.add_parser("siege3").add_argument("--replay", action="store_true")
    sub.add_parser("uiwrite")
    sub.add_parser("availability").add_argument("--replay", action="store_true")
    sub.add_parser("units2").add_argument("--replay", action="store_true")
    sub.add_parser("siege-spike")
    sub.add_parser("cow")
    sub.add_parser("ladder")
    sub.add_parser("siege-tower")
    sub.add_parser("siege-shield")
    sub.add_parser("siege-fballista")
    sub.add_parser("tunnel")
    sub.add_parser("siege-refuse2")
    sub.add_parser("siege3b").add_argument("--replay", action="store_true")
    for name in G4_CMDS:  # G4 economy and upkeep (tools/econ_smoke.py)
        sub.add_parser(name).add_argument("--replay", action="store_true")
    for name in G5_CMDS:  # G5 castle defences (tools/defence_smoke.py)
        sub.add_parser(name).add_argument("--replay", action="store_true")
    for name in G6_CMDS:  # G6 allies and information (tools/ally_smoke.py)
        sub.add_parser(name).add_argument("--replay", action="store_true")
    for name in G7_CMDS:  # G7 regression and witness (tools/g7_smoke.py)
        x = sub.add_parser(name)
        x.add_argument("--replay", action="store_true")
        x.add_argument("--only", help="parity-all: comma-separated smoke names")
        x.add_argument("--jobs", type=int, default=3)
    for name in MVM_CMDS:  # M0 mvm-spike (tools/mvm_smoke.py)
        sub.add_parser(name)
    fp = sub.add_parser("mvm-queued-footprint")
    for name in ("mvm-referee", "mvm-turns", "mvm-log", "mvm-llm-dry", "mvm-cap",
                 "mvm-visibility", "mvm-rules", "mvm-map", "mvm-result", "mvm-pair", "mvm-walls-view",
                 "mvm-ai-seat", "mvm-events", "mvm-draw", "mvm-llm-tools", "mvm-buy-build", "mvm-trade-truth", "mvm-ranged-attack", "mvm-castle2-ring", "mvm-siege-slice", "mvm-siege-assault", "mvm-siege-engines", "mvm-siege-crew", "mvm-econ-controls", "mvm-econ-reports", "mvm-building-info", *CASTLE_CMDS):
        sub.add_parser(name)
    fo = sub.add_parser("fb-one")
    fo.add_argument("order", type=int)
    fo.add_argument("seed", type=int)
    so = sub.add_parser("shield-one")
    so.add_argument("escort", type=int)
    so.add_argument("seed", type=int)
    for name in ("stance", "stop", "disband", "patrol", "waypoints", "attack-ground", "attack-wall", "guilds", "recruit2", "availability2", "recruit-ui"):
        sub.add_parser(name)
    sg = sub.add_parser("siege")
    sg.add_argument("--nop", action="store_true")
    for name in ("recruit", "move", "trade"):
        sub.add_parser(name).add_argument("--refusals", action="store_true")
    cb = sub.add_parser("calibrate")
    cb.add_argument("policy", choices=["oracle", "naive", "nop"])
    cb.add_argument("n", type=int, nargs="?", default=5)
    cb.add_argument("--seed", type=int)
    cb.add_argument("--task", default="econ-food-rate-real")
    cb.add_argument("--jobs", type=int, default=1, help="runs at once")
    sub.add_parser("drawrate")
    sh = sub.add_parser("shot")
    sh.add_argument("--out", default="/root/fast-ticks/shot.png")
    rn = sub.add_parser("run")
    rn.add_argument("policy", choices=["oracle", "naive", "nop", "replay"])
    rn.add_argument("--task", default="econ-food-rate-real")
    rn.add_argument("--seed", type=int)
    rn.add_argument("--out", help="write the month records (JSON) here")
    for name in ("months", "complete", "integrity"):
        sub.add_parser(name)
    au = sub.add_parser("author")
    au.add_argument("name")
    au.add_argument("--months", type=int, default=10, help="months to let the town run before saving")
    au.add_argument("--gold", type=int, default=500)
    au.add_argument("--plan", default="woodcutter,woodcutter,woodcutter,hunters_post,apple_orchard,hovel,woodcutter,"
                    "apple_orchard,hovel,apple_orchard,woodcutter,hovel,hunters_post,hovel", help="buildings, in order")
    au.add_argument("--grow-tax", type=int, default=0, help="tax level while the town grows")
    au.add_argument("--tax", type=int, default=0, help="tax level for the last --tax-weeks weeks before saving")
    au.add_argument("--tax-weeks", type=int, default=0)
    au.add_argument("--near", help="X,Y: put hovels and woodcutters near here instead of next to the keep and granary")
    au.add_argument("--dry", action="store_true", help="print the town, don't save")
    au.add_argument("--prebuy", help="GOOD:QTY,..: bought (raw BUY) before the plan, e.g. stone for a barracks")
    au.add_argument("--buy", help="GOOD:QTY,..: bought after the growth months, e.g. weapons into the armory")
    a = p.parse_args()
    if a.cmd in G4_CMDS or (a.cmd == "uitap" and a.action in G4_UITAPS):
        import econ_smoke
        getattr(econ_smoke, "cmd_" + (a.cmd if a.cmd != "uitap" else "uitap").replace("-", "_"))(a)
    if a.cmd in G6_CMDS or (a.cmd == "uitap" and a.action == "ally"):
        import ally_smoke
        getattr(ally_smoke, "cmd_" + a.cmd.replace("-", "_"))(a)
    if a.cmd in MVM_CMDS:
        import mvm_smoke
        mvm_smoke.MVM_CMDS[a.cmd](a)
    if a.cmd in ("mvm-referee", "mvm-turns"):
        import mvm_match_smoke
        mvm_match_smoke.run(a.cmd)
        sys.exit(0)
    if a.cmd in ("mvm-log", "mvm-llm-dry"):
        import mvm_match_checks
        mvm_match_checks.run(a.cmd)
        sys.exit(0)
    if a.cmd == "mvm-walls-view":
        cmd_mvm_walls_view(a)
        sys.exit(0)
    if a.cmd == "mvm-queued-footprint":
        cmd_mvm_queued_footprint(a)
        sys.exit(0)
    if a.cmd == "mvm-ranged-attack":
        cmd_mvm_ranged_attack(a)
        sys.exit(0)
    if a.cmd == "mvm-buy-build":
        cmd_mvm_buy_build(a)
        sys.exit(0)
    if a.cmd == "mvm-trade-truth":
        cmd_mvm_trade_truth(a)
        sys.exit(0)
    if a.cmd == "mvm-llm-tools":
        import mvm_llm_tools_smoke
        mvm_llm_tools_smoke.run()
        sys.exit(0)
    if a.cmd == "mvm-building-info":
        cmd_mvm_building_info(a)
        sys.exit(0)
    if a.cmd in ("mvm-castle2-ring", "mvm-siege-slice", "mvm-siege-assault", "mvm-siege-engines", "mvm-siege-crew", "mvm-econ-controls", "mvm-econ-reports"):
        import mvm_siege_smoke
        getattr(mvm_siege_smoke, "cmd_" + a.cmd.replace("-", "_"))(a)
        sys.exit(0)
    if a.cmd in CASTLE_CMDS:
        import mvm_castle_smoke
        getattr(mvm_castle_smoke, "cmd_" + a.cmd.replace("-", "_"))(a)
        sys.exit(0)
    if a.cmd in ("mvm-cap", "mvm-visibility", "mvm-rules"):
        import mvm_more_smokes
        getattr(mvm_more_smokes, "cmd_" + a.cmd.replace("-", "_"))(a)
        sys.exit(0)
    if a.cmd == "mvm-map":
        import mvm_map
        sys.exit(mvm_map.mvm_map())
    if a.cmd == "mvm-result":
        import mvm_result_smoke
        mvm_result_smoke.cmd_mvm_result(a)
        sys.exit(0)
    if a.cmd == "mvm-pair":
        import mvm_pair_smoke
        mvm_pair_smoke.cmd_mvm_pair(a)
        sys.exit(0)
    if a.cmd in ("mvm-ai-seat", "mvm-events", "mvm-draw"):
        import mvm_league_smokes
        getattr(mvm_league_smokes, "cmd_" + a.cmd.replace("-", "_"))(a)
        sys.exit(0)
    if a.cmd in G7_CMDS:
        import g7_smoke
        getattr(g7_smoke, "cmd_" + a.cmd.replace("-", "_"))(a)
    if a.cmd in G5_CMDS or (a.cmd == "uitap" and a.action in G5_UITAPS):
        import defence_smoke
        getattr(defence_smoke, "cmd_" + a.cmd.replace("-", "_"))(a)
    {"start": cmd_start, "speed": cmd_speed, "sites": cmd_sites, "map": cmd_map, "sdk": cmd_sdk, "oracle": cmd_oracle, "author": cmd_author,
     "load": cmd_load, "coldstart": cmd_coldstart, "months": cmd_months, "complete": cmd_complete, "integrity": cmd_integrity,
     "determinism": cmd_determinism, "calibrate": cmd_calibrate, "run": cmd_run, "drawrate": cmd_drawrate, "shot": cmd_shot, "isolation": cmd_isolation, "purchase": cmd_purchase,
     "units": cmd_units, "siege": cmd_siege, "recruit": cmd_recruit, "move": cmd_move, "attack": cmd_attack, "trade": cmd_trade,
     "tax": cmd_tax, "bribe": cmd_bribe, "eaten": cmd_eaten, "demolish": cmd_demolish, "author-crisis": cmd_author_crisis,
     "skirmish": cmd_skirmish, "author-skirmish": cmd_author_skirmish, "enemy": cmd_enemy, "defenses": cmd_defenses,
     "milecon": cmd_milecon, "mercs": cmd_mercs, "attack-building": cmd_attack_building, "game-score": cmd_game_score,
     "market-pump": cmd_market_pump, "enemy-lord": cmd_enemy_lord,
     "mission": cmd_mission, "mission-end": cmd_mission_end, "lord-order": cmd_lord_order, "skirmish-picker": cmd_skirmish_picker,
     "uitap": cmd_uitap, "uiwrite": cmd_uiwrite,
     "availability": cmd_availability, "siege-spike": cmd_siege_spike,
     "stance": cmd_stance, "stop": cmd_stop, "disband": cmd_disband, "patrol": cmd_patrol, "waypoints": cmd_waypoints,
     "attack-ground": cmd_attack_ground, "attack-wall": cmd_attack_wall, "guilds": cmd_guilds, "recruit2": cmd_recruit2, "units2": cmd_units2, "availability2": cmd_availability2, "recruit-ui": cmd_recruit_ui,
     "crew-one": cmd_crew_one, "crew": cmd_crew, "siege-catapult": cmd_siege_catapult, "siege-treb": cmd_siege_treb,
     "siege-ram": cmd_siege_ram, "ammo": cmd_ammo, "siege-refuse": cmd_siege_refuse, "siege3": cmd_siege3, "cow": cmd_cow, "ladder": cmd_ladder, "siege-tower": cmd_siege_tower, "siege-shield": cmd_siege_shield, "shield-one": cmd_shield_one, "siege-fballista": cmd_siege_fballista, "fb-one": cmd_fb_one, "tunnel": cmd_tunnel, "siege-refuse2": cmd_siege_refuse2, "siege3b": cmd_siege3b}.get(a.cmd, lambda a: fail(f"{a.cmd}: not built yet"))(a)
