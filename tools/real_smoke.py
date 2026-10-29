"""Smoke checks for the real-game backend. Run on the droplet, from the repo root, as root:

  python3 tools/real_smoke.py start              fresh container -> paused Castle Builder match
  python3 tools/real_smoke.py speed              ticks/s at bridge speed, and ticks per in-game month
  python3 tools/real_smoke.py sites [--shot P]   first find_sites result is accepted, for 5 building types
  python3 tools/real_smoke.py sites --negative   a spot find_sites rejects is refused by the game too
  python3 tools/real_smoke.py map [--building]   ASCII map from game memory (terrain / a placed building)
  python3 tools/real_smoke.py sdk [--log|--reject]  the unchanged SDK against the bridge on the real game
  python3 tools/real_smoke.py docs               agent docs list exactly the buildings build() accepts
  python3 tools/real_smoke.py isolation          the agent container cannot see the game or its log
  python3 tools/real_smoke.py author NAME        build a working economy on Castle Builder and SAVE it as NAME
  python3 tools/real_smoke.py load [--decoys|--missing]  cold container -> the econ save loaded by name
  python3 tools/real_smoke.py coldstart N        N cold containers in a row reach the loaded save
  python3 tools/real_smoke.py months             month buckets are exact 800-tick windows of the budget
  python3 tools/real_smoke.py complete           the collect hook runs out the budget and signs the end
  python3 tools/real_smoke.py integrity          start-record pins match the files; VNC is off
  python3 tools/real_smoke.py determinism        5 runs of identical commands give identical months
  python3 tools/real_smoke.py calibrate POLICY N  N full runs of oracle|naive|nop, raw scores to calibration.json

Each prints one decisive line (PASS/FAIL-style) and exits non-zero on failure.
"""
import argparse
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "bridge"))
import real_game as g  # noqa: E402

CONTAINER = g.CONTAINER


def fail(msg):
    print(msg)
    sys.exit(1)


SAVE = "bench-econ-v2"  # the econ task's authored start state
IMAGE = "crusader-base:1.41"


def cold_container():
    """A brand-new game container from the image (no state from earlier runs, no host mounts)."""
    subprocess.run(["docker", "rm", "-f", CONTAINER, "rg"], capture_output=True)
    subprocess.run(["docker", "run", "-d", "--name", CONTAINER, IMAGE], check=True, capture_output=True)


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


SIDE = "rg"  # a real-game bridge sidecar started by these checks


def fresh_bridge(scenario="econ-food-rate-real", key="smoke-key", seed=None):
    subprocess.run(["docker", "rm", "-f", CONTAINER, SIDE], capture_output=True)
    subprocess.run(["docker", "run", "-d", "--name", SIDE, "-p", "127.0.0.1:8000:8000", "-e", f"SCENARIO={scenario}",
                    "-e", f"BENCH_LOG_KEY={key}", *(["-e", f"SEED={seed}"] if seed else []), "crusader-base:1.41"],
                   check=True, capture_output=True)
    import urllib.request
    g.wait_for(lambda: urllib.request.urlopen("http://127.0.0.1:8000/health", timeout=2).status == 200, 240, "bridge health")
    sys.path.insert(0, str(ROOT / "sdk"))
    from crusader import Game
    return Game.connect("http://127.0.0.1:8000")


def side_log():
    import json
    out = subprocess.run(["docker", "exec", SIDE, "cat", "/var/lib/bench/log.jsonl"], capture_output=True, text=True, check=True).stdout
    return [json.loads(line) for line in out.splitlines()]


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
        seen = 0
        while seen < 2:
            sdk.advance(10)
            seen = sum(1 for e in sdk.events() if e["type"] == "month_end")
        m = [e for e in sdk.events() if e["type"] == "month_end"][-1]
        st = g.read_state(g.game_pid())
        same = (m["popularity"] == st["popularity"] and m["population"] == st["population"]
                and m["game_tick"] == st["tick"] and m["gold"] == st["stock"]["gold"])
        print("LOG-MATCHES-GAME" if same else f"LOG FAIL month_end {m} vs game {st}")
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
    """Author the working-economy start state: a fresh Castle Builder match, a small staffed town grown
    through the game's own commands, some gold, then the game's SAVE command. Copies the .sav out."""
    pid = fresh_match()
    t = g.Terrain(pid)
    for name in ("keep", "granary"):
        site = t.find_sites(name, 1)[0]
        g.build(name, site["x"], site["y"], pid)
        g.advance(40, pid)
        t = g.Terrain(pid)
    plan = (["woodcutter"] * 3 + ["hunters_post", "apple_orchard", "hovel", "woodcutter", "apple_orchard",
            "hovel", "apple_orchard", "woodcutter", "hovel", "hunters_post", "hovel"])
    costs = {"woodcutter": 3, "hovel": 6, "apple_orchard": 5, "hunters_post": 5}
    while plan:
        wood = g.read_state(pid)["stock"]["wood"]
        if wood >= costs[plan[0]]:
            site = g.Terrain(pid).find_sites(plan[0], 1)[0]
            g.build(plan[0], site["x"], site["y"], pid)
            g.advance(20, pid)
            if placed(pid, site["x"], site["y"]):
                plan.pop(0)
            continue
        g.advance(200, pid)
    g.advance(a.months * g.TICKS_PER_MONTH, pid)
    g.write_i32(pid, g.STOCK + 4 * g.GOODS["gold"], a.gold)
    g.advance(20, pid)
    st = g.read_state(pid)
    kinds = [b["type"] for b in g.buildings(pid, g.Terrain(pid)) if b["owner"] == 1]
    print("state", {k: st[k] for k in ("tick", "population", "housing", "popularity")}, st["stock"], sorted(kinds))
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


def cmd_load(a):
    cold_container()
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


def cmd_calibrate(a):
    import json
    sys.path.insert(0, str(ROOT / "verifier"))
    from score import METRICS
    task = ROOT / "tasks/econ-food-rate-real"
    exp = json.loads((task / "tests/expected.json").read_text())
    # --seed: the seed sweep (scenario seed override; the task itself keeps its fixed seed)
    out = task / ("tests/seed_sweep.json" if a.seed else "tests/calibration.json")
    cal = json.loads(out.read_text()) if out.exists() else {}
    slot = f"{a.policy}@{a.seed}" if a.seed else a.policy
    script = {"oracle": task / "solution/solve.py", "naive": task / "solution/naive.py", "nop": None}[a.policy]
    for i in range(a.n):
        t0 = time.time()
        fresh_bridge(seed=a.seed)
        if script:
            r = subprocess.run([sys.executable, str(script)], capture_output=True, text=True,
                               env={"PYTHONPATH": str(ROOT / "sdk"), "CRUSADER_URL": "http://127.0.0.1:8000"})
            if r.returncode:
                fail(f"{a.policy} failed: {r.stderr[-500:]}")
        finish_run()
        log = side_log()
        months = [e for e in log if e["kind"] == "event" and e["type"] == "month_end"]
        firsts = {}
        for e in log:
            if e["kind"] == "event":
                firsts.setdefault(e["type"], e)
        raw, gate = METRICS[exp["metric"]](months, firsts, log[0], exp["params"])
        if a.seed and log[0]["seed"] != a.seed:
            fail(f"start record seed {log[0]['seed']} != {a.seed}")
        cal.setdefault(slot, []).append(round(raw if gate else 0.0, 4))
        out.write_text(json.dumps(cal, indent=1) + "\n")
        print(f"{a.policy} run {i + 1}: raw {raw:.3f} gate {gate} pop {months[-1]['population']} "
              f"{time.time() - t0:.0f}s", flush=True)
    print(f"CALIBRATED {slot} {cal[slot]}")


def cmd_isolation(a):
    """The real task's agent image, run next to a live game, sees neither the log dir nor the game process."""
    fresh_bridge()
    env = ROOT / "tasks/econ-food-rate-real/environment"
    subprocess.run(["docker", "build", "-q", "-t", "g1-agent-env", str(env)], check=True, capture_output=True)
    def agent(cmd):
        return subprocess.run(["docker", "run", "--rm", "g1-agent-env", "sh", "-c", cmd], capture_output=True, text=True)
    sees_log = agent("ls /var/lib/bench").returncode == 0
    sees_game = "Crusader" in agent("cat /proc/[0-9]*/cmdline 2>/dev/null | tr '\\0' ' '").stdout
    print("ISOLATED" if not sees_log and not sees_game else f"ISOLATION FAIL log={sees_log} game={sees_game}")
    sys.exit(0 if not sees_log and not sees_game else 1)


def cmd_oracle(a):
    """Play the real task's oracle against a fresh bridge and print each month (for calibration)."""
    fresh_bridge()
    t0 = time.time()
    r = subprocess.run([sys.executable, str(ROOT / f"tasks/econ-food-rate-real/solution/{a.script}")],
                       env={"PYTHONPATH": str(ROOT / "sdk"), "CRUSADER_URL": "http://127.0.0.1:8000"},
                       capture_output=True, text=True)
    print(f"oracle exit {r.returncode} in {time.time() - t0:.0f}s {r.stderr[-400:]}")
    for e in side_log():
        if e["kind"] != "event":
            continue
        if e["type"] == "month_end":
            print(e["month"], "food", e["food_produced"], e["produced"], "pop", e["population"], "popularity", e["popularity"],
                  "stock", e["food_stock"])
        else:
            print(e["type"], {k: v for k, v in e.items() if k not in ("prev", "mac", "kind")})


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
for name in ("docs", "isolation"):
    sub.add_parser(name)
orc = sub.add_parser("oracle")
orc.add_argument("script", nargs="?", default="solve.py")
ld = sub.add_parser("load")
ld.add_argument("--decoys", action="store_true")
ld.add_argument("--missing", action="store_true")
cs = sub.add_parser("coldstart")
cs.add_argument("n", type=int)
dt = sub.add_parser("determinism")
dt.add_argument("n", type=int, nargs="?", default=5)
cb = sub.add_parser("calibrate")
cb.add_argument("policy", choices=["oracle", "naive", "nop"])
cb.add_argument("n", type=int, nargs="?", default=5)
cb.add_argument("--seed", type=int)
for name in ("months", "complete", "integrity"):
    sub.add_parser(name)
au = sub.add_parser("author")
au.add_argument("name")
au.add_argument("--months", type=int, default=10, help="months to let the town run before saving")
au.add_argument("--gold", type=int, default=500)
a = p.parse_args()
{"start": cmd_start, "speed": cmd_speed, "sites": cmd_sites, "map": cmd_map, "sdk": cmd_sdk, "oracle": cmd_oracle, "author": cmd_author,
 "load": cmd_load, "coldstart": cmd_coldstart, "months": cmd_months, "complete": cmd_complete, "integrity": cmd_integrity,
 "determinism": cmd_determinism, "calibrate": cmd_calibrate, "isolation": cmd_isolation}.get(a.cmd, lambda a: fail(f"{a.cmd}: not built yet"))(a)
