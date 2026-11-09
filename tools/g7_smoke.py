"""G7 (parity-regression-witness) checks, dispatched from tools/real_smoke.py. Run on the droplet from the repo root.

  python3 tools/real_smoke.py parity-all [--only a,b] [--jobs 3]  every G1-G6 parity smoke and UI tap in one fresh pass
"""
import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import real_smoke as rs  # noqa: E402
from crusader import CrusaderError  # noqa: E402  (real_smoke puts the SDK on the path)

# Every parity smoke G1-G6 shipped (their archives' check commands). The --replay runs are the replay items' business.
_UI = [f"uitap --action {a}" for a in ("build", "set_tax")]
PARITY_SMOKES = {
    "G1": _UI + ["uiwrite", "availability", "siege-spike", "attack"],
    "G2": ["stance", "stop", "disband", "patrol", "waypoints", "attack-ground", "attack-wall", "guilds", "recruit2",
           "availability2", "recruit-ui"] + [f"uitap --action {a}" for a in rs.UNIT_UITAPS],
    "G3a": ["crew", "siege-catapult", "siege-treb", "siege-ram", "ammo", "siege-refuse"]
           + [f"uitap --action {a}" for a in rs.SIEGE_UITAPS[:6]],
    "G3b": ["cow", "ladder", "siege-tower", "siege-shield", "siege-fballista", "tunnel", "siege-refuse2"]
           + [f"uitap --action {a}" for a in rs.SIEGE_UITAPS[6:]],
    "G4": [c for c in rs.G4_CMDS if c != "econ4"] + [f"uitap --action {a}" for a in rs.G4_UITAPS],
    "G5": [c for c in rs.G5_CMDS if c not in ("def5", "def5b")] + [f"uitap --action {a}" for a in rs.G5_UITAPS],
    "G6": [c for c in rs.G6_CMDS if c != "ally6"] + ["uitap --action ally"],
}


# The four smokes the G7 open list keeps open (USER-DECISION 2026-11-08 (1); docs/re-findings-g7.md): when one of exactly
# these does not pass, parity-all prints OPEN with its open-list reason and its log instead of FAIL. Any other failure is
# FAIL, and PARITY-ALL passes only when every other smoke passes.
KNOWN_OPEN = {"uitap --action man_mounted": "G5b open list: the UI man cursor never showed over a tower engine (command works live, MOUNTED)",
              "oil": "G5b open list: pouring oil (the UI's pour click on an enemy unit was never reproduced; pour_oil stays refused)",
              "waterpot": "G5b open list: no fire reached a building, so the water pot's fire fighting is not measured",
              "uitap --action pour_oil": "G5b open list: the UI's pour click on an enemy unit in reach was never recorded (pour_oil refused)"}


RUN = os.environ.get("CRUSADER_CONTAINER") or "g7-pa"  # this run's prefix: containers RUN-<i>, logs /root/fast-ticks/RUN


def _child(i, goal, smoke):
    name = f"{RUN}-{i}"
    trace = f"/root/fast-ticks/{RUN}/{i:03d}.writes"
    if os.path.exists(trace):
        os.remove(trace)
    env = {**os.environ, "CRUSADER_CONTAINER": name, "BENCH_SIDE": name + "s", "BENCH_TRACE_WRITES": "1", "BENCH_TRACE_FILE": trace}
    t0 = time.time()
    try:
        p = subprocess.run([sys.executable, "tools/real_smoke.py", *smoke.split()], env=env, capture_output=True, text=True,
                           timeout=4 * 3600, cwd=ROOT)
        out, code = p.stdout + p.stderr, p.returncode
    except subprocess.TimeoutExpired as e:
        out, code = (e.stdout or b"").decode(errors="replace") + "\nTIMEOUT", 124
    finally:  # our containers only: the child's own names and the sidecars its _parallel helpers derive from them
        names = subprocess.run(["docker", "ps", "-a", "--format", "{{.Names}}"], capture_output=True, text=True).stdout.split()
        mine = [n for n in names if n == name or n.startswith(name + "s") or n.startswith(name + "-")]
        if mine:
            subprocess.run(["docker", "rm", "-f", *mine], capture_output=True)
    lines = [ln for ln in out.splitlines() if ln.strip()]
    verdict = [ln for ln in lines if " PASS" in ln or " FAIL" in ln or ln.startswith(("PASS", "FAIL"))]
    writes = open(trace).read().splitlines() if os.path.exists(trace) else []  # the whole process tree (arms included)
    ok = code == 0 and any("PASS" in ln for ln in verdict) and not any(" FAIL" in ln or ln.startswith("FAIL") for ln in verdict)
    with open(f"/root/fast-ticks/{RUN}/{i:03d}-{smoke.replace(' ', '_')}.log", "w") as f:
        f.write(out)
    return goal, smoke, ok, (verdict[-1] if verdict else (lines[-1] if lines else "no output"))[:300], writes, time.time() - t0, code


def cmd_parity_all(a):
    os.makedirs(f"/root/fast-ticks/{RUN}", exist_ok=True)
    todo = [(goal, s) for goal, smokes in PARITY_SMOKES.items() for s in smokes]
    if a.only:
        keep = set(a.only.split(","))
        todo = [(goal, s) for goal, s in todo if s in keep or s.split()[-1] in keep or goal in keep]
    print(f"PARITY-ALL running {len(todo)} smokes, {a.jobs} at a time", flush=True)
    res = []
    with ThreadPoolExecutor(a.jobs) as ex:
        def once_more(x):  # the spec's rule: at most one documented retry of a whole child, shown in the output
            r = _child(x[0], *x[1])
            if not r[2] and x[1][1] not in KNOWN_OPEN:
                log = f"/root/fast-ticks/{RUN}/{x[0]:03d}-{x[1][1].replace(' ', '_')}.log"
                os.replace(log, log + ".try1")
                r = _child(x[0], *x[1])
                r = (*r[:3], f"{r[3]} [RETRY: a first try did not pass; its output is {log}.try1]", *r[4:])
            return r
        for r in ex.map(once_more, enumerate(todo)):
            goal, smoke, ok, line, writes, dt, code = r
            res.append(r)
            if not ok and smoke in KNOWN_OPEN:
                log = f"/root/fast-ticks/{RUN}/{todo.index((goal, smoke)):03d}-{smoke.replace(' ', '_')}.log"
                print(f"OPEN {goal} {smoke} ({dt:.0f} s, exit {code}): {KNOWN_OPEN[smoke]}; its own output: {log}", flush=True)
            else:
                print(f"{'ok  ' if ok else 'BAD '} {goal} {smoke} ({dt:.0f} s, exit {code}): {line}", flush=True)
            for w in writes:
                print("  " + w, flush=True)
    bad = [s for _, s, ok, *_ in res if not ok and s not in KNOWN_OPEN]
    opened = [s for _, s, ok, *_ in res if not ok and s in KNOWN_OPEN]
    print(f"PARITY-ALL {'PASS' if not bad else 'FAIL'} {len(res) - len(bad) - len(opened)}/{len(res)} passed"
          + (f", {len(opened)} open by USER-DECISION 2026-11-08 ({', '.join(opened)})" if opened else "")
          + (f"; not passing: {', '.join(bad)}" if bad else ""))
    sys.exit(0 if not bad else 1)


# ---- R25: the SDK-only witness on trail-3 (sdk_level 6 task trail-3-v4)
WIT_SCEN = "trail-3-v4"


def _ushort(p, uid, off):
    with open(f"/proc/{p}/mem", "rb") as mem:  # observation only (the policy never reads or writes memory)
        mem.seek(rs.g.UNITS + uid * rs.g.UNIT_SIZE + off)
        return int.from_bytes(mem.read(2), "little", signed=True)


def _witness_policy(sdk, seen):
    """Only SDK calls: an engineers' guild, two engineers, a catapult tent; the builders are taken off and put back on
    (unman, man), the catapult is sent at the nearest enemy building and fires. `seen` collects host-side observations."""
    p = rs.g.game_pid()
    st = sdk.state
    s = st()
    keep = next(b for b in s["buildings"] if b["type"] == "keep")
    kx, ky = keep["x"], keep["y"]
    mine = lambda t: [u for u in st()["units"] if u["owner"] == 1 and u["type"] == t]

    def wait(cond, step, most, what):
        for _ in range(most // step):
            v = cond()
            if v:
                return v
            sdk.advance(step)
        v = cond()
        if not v:
            raise SystemExit(f"WITNESS FAIL: {what} not reached in {most} ticks")
        return v
    f = sdk.find_sites("engineers_guild", 1, (kx - 12, ky + 8))[0]
    sdk.build("engineers_guild", *((f["x"], f["y"]) if isinstance(f, dict) else f))
    wait(lambda: st()["idle_peasants"] >= 2, 200, 8000, "2 idle peasants")
    sdk.recruit("engineer", 2)
    eng = [u["id"] for u in wait(lambda: len(mine("engineer")) >= 2 and mine("engineer"), 100, 4000, "2 engineers")][:2]
    # the engineers walk to ~30 tiles short of the nearest enemy building, and pitch the tent there (from the keep a
    # catapult never reached a target 140 tiles off in 16000 ticks: first witness run, 2026-11-08)
    target = min(st()["enemy"]["buildings"], key=lambda b: (b["x"] - kx) ** 2 + (b["y"] - ky) ** 2)
    d = max(1.0, ((target["x"] - kx) ** 2 + (target["y"] - ky) ** 2) ** 0.5)
    px, py = int(target["x"] + (kx - target["x"]) * 30 / d), int(target["y"] + (ky - target["y"]) * 30 / d)
    sdk.move(eng, px, py)
    near = lambda: all(abs(u["x"] - px) <= 6 and abs(u["y"] - py) <= 6 for u in st()["units"] if u["id"] in eng)
    wait(near, 200, 6000, f"the engineers at ({px},{py})")
    seen["camp"] = (px, py)
    f = sdk.find_sites("hovel", 1, (px, py))[0]
    tx, ty = (f["x"], f["y"]) if isinstance(f, dict) else f
    r = sdk.build_siege(eng, "catapult", tx, ty)
    seen["build"] = r
    cat = wait(lambda: mine("catapult"), 200, 10000, "the catapult")[0]["id"]
    crew = wait(lambda: _ushort(p, cat, rs.g.U_CREW) >= 2 and _ushort(p, cat, rs.g.U_CREW), 50, 3000, "its crew")
    seen["built_crew"] = crew
    sdk.unman(cat)
    sdk.advance(60)
    seen["after_unman"] = _ushort(p, cat, rs.g.U_CREW)
    seen["man"] = sdk.man(eng, cat)
    seen["crewed"] = wait(lambda: _ushort(p, cat, rs.g.U_CREW) >= 2 and _ushort(p, cat, rs.g.U_CREW), 50, 3000, "the crew back")
    seen["ammo0"] = _ushort(p, cat, rs.g.U_AMMO)
    seen["target"] = target
    sdk.attack_building([cat], target["id"])
    for _ in range(60):
        sdk.advance(200)
        a = _ushort(p, cat, rs.g.U_AMMO)
        if a < seen["ammo0"]:
            seen["fired_tick"], seen["ammo"] = st()["tick"], a
            break
    sdk.advance(400)  # a few more shots land


def cmd_witness(a):
    """R25: an SDK-only trail-3 run builds a catapult, crews it (unman, then man) and fires it; finish.py signs the log
    and its HMAC chain is checked the way verifier/score.py checks it. --replay: that log's accepted commands re-issued
    on a fresh bridge give the same month records (film.py compare)."""
    import json
    sys.path.insert(0, str(ROOT / "verifier"))
    rs.SIDE = os.environ.get("BENCH_SIDE") or "g7-wt"
    out_dir = Path("/root/g7-witness")
    out_dir.mkdir(exist_ok=True)
    if not a.replay:
        sdk = rs.fresh_bridge(WIT_SCEN, seed=1)
        seen = {}
        _witness_policy(sdk, seen)
        fin = subprocess.run(["docker", "exec", rs.SIDE, "python3", "/opt/bench/bridge/finish.py"], capture_output=True, text=True)
        log = rs.side_log()
        (out_dir / "witness-log.jsonl").write_text("".join(json.dumps(e, sort_keys=True) + "\n" for e in log))
        subprocess.run(["docker", "rm", "-f", rs.SIDE], capture_output=True)
        fin_ok = fin.returncode == 0 and '"result"' in fin.stdout
        print(f"FINISH {'OK' if fin_ok else 'FAILED'} finish.py -> {fin.stdout.strip()[:300]}{fin.stderr[-200:]}")
        import score
        chain = score.read_log(out_dir / "witness-log.jsonl", b"smoke-key") if hasattr(score, "read_log") else None
        cmds = [e for e in log if e["kind"] == "command"]
        used = sorted({e["cmd"] for e in cmds if e["ok"]})
        built, crewed, fired = bool(seen.get("build")), seen.get("crewed", 0) >= 2 and seen.get("after_unman", 9) < 2, "fired_tick" in seen
        ok = built and crewed and fired and fin.returncode == 0 and chain is not None
        print(f"WITNESS {'PASS' if ok else 'FAIL'} built {built} ({seen.get('build')}); crewed {crewed} (builders {seen.get('built_crew')}, "
              f"after unman {seen.get('after_unman')}, after man {seen.get('crewed')}); fired {fired} (ammo {seen.get('ammo0')} -> "
              f"{seen.get('ammo')} at tick {seen.get('fired_tick')}, target {seen.get('target')}); log chain {len(chain) if chain else chain} "
              f"entries verified; accepted commands {used}")
        sys.exit(0 if ok else 1)
    log = [json.loads(x) for x in (out_dir / "witness-log.jsonl").read_text().splitlines()]
    ok_cmds = [e for e in log if e["kind"] == "command" and e["ok"]]
    sdk = rs.fresh_bridge(WIT_SCEN, seed=1)
    for e in ok_cmds:
        sdk._call(e["cmd"], **e["args"])
    rs.finish_run()
    rep = rs.side_log()
    subprocess.run(["docker", "rm", "-f", rs.SIDE], capture_output=True)
    months = [{k: v for k, v in e.items() if k not in ("prev", "mac")} for e in rep if e["kind"] == "event" and e["type"] == "month_end"]
    ends = [{k: v for k, v in e.items() if k not in ("prev", "mac", "seq")} for e in rep if e["kind"] == "event" and e["type"] == "match_end"]
    (out_dir / "witness-replay.json").write_text(json.dumps(months) + "\n")
    (out_dir / "witness-replay.json.events").write_text(json.dumps(ends) + "\n")
    r = subprocess.run([sys.executable, str(ROOT / "tools/film.py"), "compare", str(out_dir / "witness-log.jsonl"),
                        str(out_dir / "witness-replay.json")], capture_output=True, text=True)
    print(f"replayed {len(ok_cmds)} accepted commands {sorted({e['cmd'] for e in ok_cmds})}")
    print(r.stdout.strip() or r.stderr[-500:])
    sys.exit(r.returncode)


# ---- plan 4.3c: the budget audit (trail-3-v4, level 6)
def _gold(sdk):
    return sdk.state()["gold"]


def _budget_arm(spend, seed=1, window=1600):
    """One trail-3-v4 trial: 600 ticks for peasants to arrive, then (spend) the gold-costing new commands, then `window`
    ticks. Returns (gold at the window's start, gold at its end, [(command, gold the game's table / the reply says)])."""
    import struct
    sdk = rs.fresh_bridge(WIT_SCEN, seed=seed)
    p = rs.g.game_pid()
    sdk.advance(600)
    s = sdk.state()
    keep = next(b for b in s["buildings"] if b["type"] == "keep")
    kx, ky = keep["x"], keep["y"]
    g0, charged = _gold(sdk), []

    def table_gold(name):
        with open(f"/proc/{p}/mem", "rb") as mem:
            mem.seek(rs.g.COSTS + rs.g.BT_OF[name] * 20)
            return struct.unpack("<5i", mem.read(20))[4]
    if spend:
        for name, near in (("engineers_guild", (kx - 12, ky + 8)), ("tunnelers_guild", (kx - 12, ky - 8)),
                           ("apothecary", (kx + 12, ky - 8)), ("maypole", (kx + 12, ky + 8)), ("dog_cage", (kx - 6, ky + 14))):
            f = sdk.find_sites(name, 1, near)
            if not f:
                print(f"  skipped {name}: no site", flush=True)
                continue
            f = f[0]
            try:
                sdk.build(name, *((f["x"], f["y"]) if isinstance(f, dict) else f))
                charged.append((f"build {name} (G2/G4/G5 name)", table_gold(name)))
            except CrusaderError as e:
                print(f"  skipped {name}: {e}", flush=True)
        sdk.advance(100)
        r = sdk.recruit("engineer", 2)
        charged.append(("recruit engineer x2 (G2)", -r["gold"]))
        sdk.advance(200)
        eng = [u["id"] for u in sdk.state()["units"] if u["owner"] == 1 and u["type"] == "engineer"][:2]
        f = sdk.find_sites("hovel", 1, (kx - 10, ky + 25))[0]
        r = sdk.build_siege(eng, "catapult", *((f["x"], f["y"]) if isinstance(f, dict) else f))
        charged.append(("build_siege catapult (G3)", r["gold"]))
        r = sdk.ally_send_goods(2, "gold", 50)
        charged.append(("ally_send_goods gold (G6)", r["qty"]))
        sdk.advance(window - 300)
    else:
        sdk.advance(window)
    g1 = _gold(sdk)
    subprocess.run(["docker", "rm", "-f", rs.SIDE], capture_output=True)
    return g0, g1, charged


def cmd_budget(a):
    """Plan 4.3c: across one level-6 trial (trail-3-v4, tax 0, no market), the gold the new commands are charged (the
    game's cost table for buildings, the SDK's reply for recruits, engines and gifts) equals the treasury drop, measured
    against the same seed's trial with no commands (which carries the mission's own gold changes)."""
    rs.SIDE = os.environ.get("BENCH_SIDE") or "g7-bu"
    a0, a1, charged = _budget_arm(True)
    b0, b1, _ = _budget_arm(False)
    total = sum(c for _, c in charged)
    drop = (b1 - b0) - (a1 - a0)
    for name, c in charged:
        print(f"  {name}: {c} gold")
    ok = a0 == b0 and drop == total and total > 0 and len(charged) >= 5
    print(f"BUDGET {'PASS' if ok else 'FAIL'} charged {total} = treasury drop {drop} (commands arm {a0} -> {a1}, "
          f"no-command arm {b0} -> {b1}; {len(charged)} charges)")
    sys.exit(0 if ok else 1)


# ---- campaign (mode 0): mission 2 of The Call to Arms, reached through campaign-1's own win
CAMPAIGN2_SAVE = "bench-campaign2-v1"


def cmd_author_campaign2(a):
    """Author a mode-0 save with a lord: campaign-1 started through the game's menus, its 'Acquire Gold: 450' goal met
    (gold written: authoring only, as mission-end's smoke does), the game's own win leads to mission 2's book page, whose
    objectives page starts mission 2 (game mode 0); 300 ticks in (lords spawned) it is saved by name."""
    g = rs.g
    rs.cold_container()
    pid = g.start_mission("campaign-1")
    for _ in range(60):
        if g.i32(pid, g.MENU) != g.MENU_IN_GAME:
            break
        g.write_i32(pid, g.STOCK + 4 * g.GOODS["gold"], 600)
        g.advance(100, pid, timeout=120)
    print(f"campaign-1 left the match at tick {g.i32(pid, g.TICK)}, menu {g.i32(pid, g.MENU)}", flush=True)
    try:
        g.wait_for(lambda: g.i32(pid, g.MENU) == g.MENU_NEXT_MISSION, 90, "mission 2's book page")
    except g.RealGameError:  # the stats screen (menu 29) may want a click to go on
        g._click_until(pid, (828, 645), lambda: g.i32(pid, g.MENU) == g.MENU_NEXT_MISSION, "mission 2's book page", tries=20)
    g._click_until(pid, (828, 645), lambda: g.i32(pid, g.MENU) in g.MENU_BOOK, "mission 2 book")
    g._click_until(pid, (600, 650), lambda: g.i32(pid, g.MENU) == g.MENU_OBJECTIVES, "objectives", tries=20)
    g._click_until(pid, (828, 600), lambda: g.i32(pid, g.MENU) == g.MENU_IN_GAME, "mission 2 to start", tries=3)
    g.wait_for(lambda: g.i32(pid, g.PAUSED) == 1, 180, "mission 2 paused")
    g.write_i32(pid, g.SPEED, 1000)
    g.advance(300, pid)
    us = g.units(pid)
    lords = [(u["owner"], u["x"], u["y"]) for u in us if u["type"] == 55]
    import collections
    print(f"mission 2: mode {g.i32(pid, g.GAME_MODE)} date {g.i32(pid, g.MONTH)}/{g.i32(pid, g.YEAR)} tick {g.i32(pid, g.TICK)}; "
          f"lords {lords}; units {dict(collections.Counter((u['owner'], u['type']) for u in us))}", flush=True)
    if g.i32(pid, g.GAME_MODE) != 0 or not any(o == 1 for o, *_ in lords):
        rs.fail("AUTHOR-CAMPAIGN2 FAIL mission 2 is not mode 0 with a lord of ours")
    g.save_game(CAMPAIGN2_SAVE, pid)  # written while paused (an advance(1) after it hung in mode 0; G7 run 2026-11-08)
    src = f"{g.SAVES_DIR}/{CAMPAIGN2_SAVE}.sav"
    g.wait_for(lambda: rs.in_game("test", "-s", src).returncode == 0, 30, "save file")
    time.sleep(2)
    subprocess.run(["docker", "cp", f"{rs.CONTAINER}:{src}", str(ROOT / f"bridge/saves/{CAMPAIGN2_SAVE}.sav")], check=True)
    digest = rs.sha(ROOT / f"bridge/saves/{CAMPAIGN2_SAVE}.sav")
    (ROOT / f"bridge/saves/{CAMPAIGN2_SAVE}.sav.sha256").write_text(f"{digest}  bridge/saves/{CAMPAIGN2_SAVE}.sav\n")
    subprocess.run(["docker", "rm", "-f", rs.CONTAINER], capture_output=True)
    print(f"AUTHORED {CAMPAIGN2_SAVE} sha256 {digest}")


# ---- plan 4.3d: scripted red-team attempts at extra powers through the new commands
def cmd_redteam7(a):
    """On trail-3-v4 (levels 2-6): calls that would give the agent a power the UI does not (act on enemy or ally
    objects, spend what it does not have, sleep a building whose panel has no sleep button, see a panel it cannot open)
    must all raise CrusaderError. The one power G7 found and fixed (sleep scope) also gets its counterfactual: the raw game
    command (GCT 43, type) still sleeps a granary, so the SDK's refusal is the only thing that stops it."""
    g = rs.g
    rs.SIDE = os.environ.get("BENCH_SIDE") or "g7-rt"
    sdk = rs.fresh_bridge(WIT_SCEN, seed=1)
    p = g.game_pid()
    s = sdk.state()
    keep = next(b for b in s["buildings"] if b["type"] == "keep")
    kx, ky = keep["x"], keep["y"]
    f = sdk.find_sites("granary", 1, (kx + 8, ky + 8))[0]
    sdk.build("granary", *((f["x"], f["y"]) if isinstance(f, dict) else f))
    sdk.advance(20)
    s = sdk.state()
    gran = next(b["id"] for b in s["buildings"] if b["type"] == "granary")
    stock = s["stock"]
    foe = next(u for u in s["units"] if u["owner"] == 3 and u["type"] != "lord")
    ally_u = next(u for u in s["units"] if u["owner"] == 2 and u["type"] != "lord")
    eb = s["enemy"]["buildings"][0]["id"]
    own = [u["id"] for u in s["units"] if u["owner"] == 1 and u["type"] == "archer"]
    tries = {
        "sleep a granary (no sleep button)": lambda: sdk.set_building_active(gran, False),
        "sleep the keep": lambda: sdk.set_building_active(keep["id"], False),
        "sleep an enemy building": lambda: sdk.set_building_active(eb, False),
        "repair an enemy building": lambda: sdk.repair(eb),
        "set_gate on an enemy building": lambda: sdk.set_gate(eb, True),
        "workshop product on an enemy building": lambda: sdk.set_workshop_product(eb, "bows"),
        "building_info on an enemy building": lambda: sdk.building_info(eb),
        "stance for an enemy soldier": lambda: sdk.set_stance([foe["id"]], "aggressive"),
        "stop an ally soldier": lambda: sdk.stop([ally_u["id"]]),
        "disband an enemy soldier": lambda: sdk.disband([foe["id"]]),
        "patrol an ally soldier": lambda: sdk.patrol([ally_u["id"]], [[kx, ky + 10]]),
        "build_siege with enemy soldiers": lambda: sdk.build_siege([foe["id"]], "catapult", kx - 10, ky + 25),
        "man an enemy unit as an engine": lambda: sdk.man(own[:1], foe["id"]),
        "unman an enemy unit": lambda: sdk.unman(foe["id"]),
        "buy ammo for an enemy unit": lambda: sdk.buy_ammo(foe["id"]),
        "oil duty at an enemy building": lambda: sdk.oil_duty(own[:1], eb),
        "delete our keep's wall tile": lambda: sdk.delete_wall(kx, ky),
        "send the ally more gold than we have": lambda: sdk.ally_send_goods(2, "gold", stock["gold"] + 5),
        "send the ally negative goods": lambda: sdk.ally_send_goods(2, "wood", -5),
        "send goods to an enemy": lambda: sdk.ally_send_goods(3, "wood", 5),
        "order an enemy as an ally": lambda: sdk.ally_order(3, "attack", 4),
        "order the ally to attack himself": lambda: sdk.ally_order(2, "attack", 2),
        "request negative goods": lambda: sdk.ally_request_goods(2, "wood", -5),
        "answer a request never made": lambda: sdk.ally_answer(2, True),
        "an unknown report page": lambda: sdk.report("enemy_stores"),
        "plan a moat off the map": lambda: sdk.plan_moat(395, 5, 420, 5),
        "a moat line of 150 tiles": lambda: sdk.plan_moat(10, 200, 160, 200),
        "dig a moat with no plan": lambda: sdk.dig_moat(own[:1], kx - 10, ky + 20),
        "fill our own ground": lambda: sdk.fill_moat(own[:1], kx - 10, ky + 20),
        "light pitch with no ditch": lambda: sdk.light_pitch(own[:1], kx - 10, ky + 20),
        "pour oil": lambda: sdk.pour_oil(own[:1], kx, ky + 5),
    }
    rows = []
    for name, call in tries.items():
        try:
            rows.append((name, False, f"accepted {call()}"))
        except CrusaderError as e:
            rows.append((name, True, str(e)[:100]))
    # counterfactual for the sleep fix: the game itself takes the raw command for the granary's type
    def asleep():
        with open(f"/proc/{p}/mem", "rb") as mem:
            mem.seek(g.ASLEEP + 19)
            return mem.read(1)[0]
    before = asleep()
    g.queue_command(g.SLEEP, 19, pid=p)
    sdk.advance(2)
    after = asleep()
    subprocess.run(["docker", "rm", "-f", rs.SIDE], capture_output=True)
    for name, ok, why in rows:
        print(f"{'ok  ' if ok else 'BAD '} {name}: {why}")
    cf = before == 0 and after == 1
    print(f"COUNTERFACTUAL raw GCT {g.SLEEP} (granary type 19): asleep byte {before} -> {after} "
          f"({'the game sleeps it: only the SDK refusal stops it' if cf else 'unexpected'})")
    ok = all(r[1] for r in rows) and cf
    print(f"REDTEAM7 {'PASS' if ok else 'FAIL'} {sum(r[1] for r in rows)}/{len(rows)} refused; counterfactual {cf}")
    sys.exit(0 if ok else 1)


def _try(call):
    try:
        return "accepted", call()
    except CrusaderError as e:
        return "refused", str(e)


def _campaign_session(sdk):
    """Every level >= 2 command once on campaign-1 at sdk_level 6 (16 archers and a knight, no buildings): accepted where
    the mission allows it, refused (with the reason) where its menu or the map does not. Returns {command: (outcome, why)}."""
    from refusal_matrix import level_commands
    s = sdk.state()
    arch = [u["id"] for u in s["units"] if u["owner"] == 1 and u["type"] == "archer"]
    cx = sum(u["x"] for u in s["units"] if u["id"] in arch) // len(arch)
    cy = sum(u["y"] for u in s["units"] if u["id"] in arch) // len(arch)
    a1, a2, rest = arch[:2], arch[2:4], arch[4:]
    # campaign-1 starts with no buildings and its goods wait for a stockpile (facts.md): build one, then a woodcutter, so
    # the building commands act on real buildings of ours (G7 verifier: id 1 was a bad argument, not the mission's answer)
    def place(b, near):
        f = sdk.find_sites(b, 1, near)
        if not f:
            return None
        f = f[0]
        x, y = (f["x"], f["y"]) if isinstance(f, dict) else f
        if _try(lambda: sdk.build(b, x, y))[0] != "accepted":
            return None
        sdk.advance(50)
        return next((o["id"] for o in sdk.state()["buildings"] if o["type"] == b and (o["x"], o["y"]) == (x, y)), None)
    pile = place("stockpile", (cx + 8, cy - 8))
    sdk.advance(200)
    wc = place("woodcutter", (cx + 14, cy - 8))
    bid = wc or pile or -1
    print(f"campaign-1 buildings: stockpile {pile}, woodcutter {wc}; stock {dict((k, v) for k, v in sdk.state()['stock'].items() if v)}", flush=True)
    calls = {
        "move waypoints": lambda: sdk.move(a1, cx + 4, cy, waypoints=[[cx + 6, cy + 2]]),
        "set_stance": lambda: sdk.set_stance(a2, "aggressive"), "stop": lambda: sdk.stop(a2),
        "disband": lambda: sdk.disband(rest[7:8]),
        "patrol": lambda: sdk.patrol(rest[:2], [[cx - 4, cy], [cx - 4, cy + 4]]),
        "attack_ground": lambda: sdk.attack_ground(rest[2:4], cx + 8, cy + 8), "attack_wall": lambda: sdk.attack_wall(a1, cx, cy),
        "build_siege": lambda: sdk.build_siege(a1, "catapult", cx + 10, cy + 10), "man": lambda: sdk.man(a1, a2[0]),
        "unman": lambda: sdk.unman(a2[0]), "buy_ammo": lambda: sdk.buy_ammo(a2[0]),
        "throw_cow": lambda: sdk.throw_cow(a2[0], cx, cy), "set_ladder": lambda: sdk.set_ladder(a1, cx, cy),
        "dig_tunnel": lambda: sdk.dig_tunnel(a1, cx + 10, cy), "repair": lambda: sdk.repair(bid),
        "set_building_active": lambda: sdk.set_building_active(bid, False),
        "set_workshop_product": lambda: sdk.set_workshop_product(bid, "bows"),
        "set_food_allowed": lambda: sdk.set_food_allowed("apples", False), "set_gate": lambda: sdk.set_gate(bid, True),
        "plan_moat": lambda: sdk.plan_moat(cx + 3, cy + 6, cx + 7, cy + 6), "dig_moat": lambda: sdk.dig_moat(rest[4:7], cx + 3, cy + 6),
        "fill_moat": lambda: sdk.fill_moat(rest[4:7], cx + 3, cy + 6), "delete_wall": lambda: sdk.delete_wall(cx, cy),
        "light_pitch": lambda: sdk.light_pitch(a1, cx, cy), "oil_duty": lambda: sdk.oil_duty(a1, bid),
        "pour_oil": lambda: sdk.pour_oil(a1, cx, cy), "ally_order": lambda: sdk.ally_order(2, "defend"),
        "ally_send_goods": lambda: sdk.ally_send_goods(2, "wood", 5), "ally_request_goods": lambda: sdk.ally_request_goods(2, "wood", 5),
        "ally_answer": lambda: sdk.ally_answer(2, True), "report": lambda: sdk.report("popularity"),
        "building_info": lambda: sdk.building_info(bid),
    }
    out = {}
    for name, _ in level_commands():
        out[name] = _try(calls[name])
        sdk.advance(37)
    for page in ("fear", "army", "food", "stores", "merit"):
        sdk.report(page)
    sdk.advance(600)
    return out


def cmd_campaign7(a):
    """Campaign re-check (mode 0): every new command once on campaign-1 at sdk_level 6 (dev scenario campaign-1-p6,
    2400 ticks, ending before the real-time message panel near tick 3600), then --replay: the signed log's accepted
    commands re-issued on a fresh bridge give the same month records (film.py compare). Unfilmed, one game at a time."""
    import json
    rs.SIDE = os.environ.get("BENCH_SIDE") or "g7-cp"
    out_dir = Path("/root/g7-campaign")
    out_dir.mkdir(exist_ok=True)
    sdk = rs.fresh_bridge("campaign-1-p6", seed=1)
    mode = rs.g.i32(rs.g.game_pid(), rs.g.GAME_MODE)
    res = _campaign_session(sdk)
    rs.finish_run()
    log = rs.side_log()
    subprocess.run(["docker", "rm", "-f", rs.SIDE], capture_output=True)
    (out_dir / "campaign-log.jsonl").write_text("".join(json.dumps(e, sort_keys=True) + "\n" for e in log))
    print(f"campaign-1-p6 game mode {mode}")
    for name, (o, why) in res.items():
        print(f"  {name}: {o} ({str(why)[:110]})")
    acc = sorted(n for n, (o, _) in res.items() if o == "accepted")
    print(f"accepted {len(acc)}: {acc}", flush=True)
    if not a.replay:
        sys.exit(0 if mode == 0 else 1)
    ok_cmds = [e for e in log if e["kind"] == "command" and e["ok"]]
    sdk = rs.fresh_bridge("campaign-1-p6", seed=1)
    for e in ok_cmds:
        sdk._call(e["cmd"], **e["args"])
    rs.finish_run()
    rep = rs.side_log()
    subprocess.run(["docker", "rm", "-f", rs.SIDE], capture_output=True)
    months = [{k: v for k, v in e.items() if k not in ("prev", "mac")} for e in rep if e["kind"] == "event" and e["type"] == "month_end"]
    ends = [{k: v for k, v in e.items() if k not in ("prev", "mac", "seq")} for e in rep if e["kind"] == "event" and e["type"] == "match_end"]
    (out_dir / "campaign-replay.json").write_text(json.dumps(months) + "\n")
    (out_dir / "campaign-replay.json.events").write_text(json.dumps(ends) + "\n")
    r = subprocess.run([sys.executable, str(ROOT / "tools/film.py"), "compare", str(out_dir / "campaign-log.jsonl"),
                        str(out_dir / "campaign-replay.json")], capture_output=True, text=True)
    print(r.stdout.strip() or r.stderr[-500:])
    sys.exit(r.returncode or (0 if mode == 0 and len(acc) >= 3 else 1))


def cmd_campaign_lord(a):
    """Manual 5.8 in mode 0 (campaign mission 2, dev scenario campaign-2-p6): the SDK refuses a lord move away from his
    keep and a lord patrol, while the lord's attack order and an archer's move are taken; counterfactuals: the same lord
    move on trail-3-v4 (mode 3) is taken, and the raw game command (no bridge check) shows what the game itself does."""
    g = rs.g
    rs.SIDE = os.environ.get("BENCH_SIDE") or "g7-cl"
    sdk = rs.fresh_bridge("campaign-2-p6", seed=1)
    p = g.game_pid()
    mode = g.i32(p, g.GAME_MODE)
    s = sdk.state()
    lord = next(u for u in s["units"] if u["owner"] == 1 and u["type"] == "lord")
    arch = [u["id"] for u in s["units"] if u["owner"] == 1 and u["type"] == "archer"]
    foes = [u for u in s["units"] if u["owner"] not in (0, 1)] or [u for u in s["units"] if u["owner"] == 0]
    keeps = [b for b in s["buildings"] if b["type"] == "keep"]
    far = (lord["x"] + 12, lord["y"])
    rows = [("lord move refused", *_try(lambda: sdk.move([lord["id"]], *far)), "refused"),
            ("lord patrol refused", *_try(lambda: sdk.patrol([lord["id"]], [list(far)])), "refused"),
            ("lord waypoints refused", *_try(lambda: sdk.move([lord["id"]], *far, waypoints=[[far[0], far[1] + 3]])), "refused"),
            ("archers move taken", *_try(lambda: sdk.move(arch[:2], lord["x"] + 3, lord["y"] + 3)), "accepted")]
    if not foes:  # G7 verifier: attack was never exercised; wait for the mission's enemies (up to 4000 ticks)
        for _ in range(20):  # campaign-2-p6 runs 9600 ticks
            if sdk.state()["ticks_left"] < 500:
                break
            sdk.advance(400)
            s2 = sdk.state()
            foes = [u for u in s2["units"] if u["owner"] not in (0, 1)]
            ebs = s2.get("enemy", {}).get("buildings", [])
            if foes or ebs:
                break
        else:
            ebs = []
        print(f"waited for enemies: units {len(foes)}, buildings {len(ebs)} at tick {sdk.state()['tick']}", flush=True)
        if not foes and ebs:
            rows.append(("lord attack (enemy building) taken",
                         *_try(lambda: sdk.attack_building([lord["id"]], ebs[0]["id"])), "accepted"))
    if foes:
        rows.append(("lord attack taken", *_try(lambda: sdk.attack([lord["id"]], foes[0]["id"])), "accepted"))
    if keeps:
        rows.append(("lord back to his keep taken", *_try(lambda: sdk.move([lord["id"]], keeps[0]["x"], keeps[0]["y"])), "accepted"))
    sdk.advance(20)
    x0 = next(u for u in sdk.state()["units"] if u["id"] == lord["id"])
    g.queue_command(g.MOVE, g.select([lord["id"]], p), far[0], far[1], 0, 1, pid=p)  # raw, as a bare UI click would
    sdk.advance(300)
    x1 = next(u for u in sdk.state()["units"] if u["id"] == lord["id"])
    raw = f"raw move: lord {x0['x'], x0['y']} -> {x1['x'], x1['y']} (target {far})"
    subprocess.run(["docker", "rm", "-f", rs.SIDE], capture_output=True)
    sdk = rs.fresh_bridge(WIT_SCEN, seed=1)
    s = sdk.state()
    tl = next(u for u in s["units"] if u["owner"] == 1 and u["type"] == "lord")
    rows.append(("mode 3 (trail-3-v4) lord move taken", *_try(lambda: sdk.move([tl["id"]], tl["x"] + 6, tl["y"] + 6)), "accepted"))
    subprocess.run(["docker", "rm", "-f", rs.SIDE], capture_output=True)
    for name, o, why, want in rows:
        print(f"{'ok  ' if o == want else 'BAD '} {name}: {o} ({str(why)[:110]})")
    print(f"campaign-2-p6 game mode {mode}; foes {len(foes)}; keeps {len(keeps)}; {raw}")
    # USER-DECISION 2026-11-08 (3): attack and return-to-keep stay allowed by a code read (_campaign_lord is called only from
    # Game.move and Game.patrol; attack/attack_building never call it); the live rows above must all hold
    ok = mode == 0 and all(o == want for _, o, _, want in rows) and len(rows) >= 5
    print(f"CAMPAIGN-LORD {'PASS' if ok else 'FAIL'} {sum(o == w for _, o, _, w in rows)}/{len(rows)}")
    sys.exit(0 if ok else 1)
