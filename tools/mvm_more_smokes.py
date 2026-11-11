"""Live referee checks, dispatched by real_smoke; never run without isolated container names."""
import concurrent.futures
import os
import subprocess
import time
import urllib.error
import urllib.request

from mvm_match_smoke import TOKENS


def _run(label, check, scenario="mvm-rush-v1"):
    names = [os.environ.get("BENCH_SIDE") or (os.environ.get("CRUSADER_CONTAINER", "") + "r"), os.environ.get("CRUSADER_CONTAINER")]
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
                              "-e", "SCENARIO=" + scenario, "-e", "SEED=1",
                              "-e", "BENCH_LOG_KEY=smoke-key",
                              "-e", "BENCH_P1_TOKEN=" + TOKENS[0],
                              "-e", "BENCH_P2_TOKEN=" + TOKENS[1],
                              os.environ.get("BENCH_IMAGE", "crusader-base:1.41")],
                             check=True, capture_output=True, text=True).stdout.strip()
        if not cid:
            raise RuntimeError("docker did not return a container ID")
        os.environ["BENCH_CONTAINER_ID"] = cid  # host-side memory reads (real_game.game_pid) see only this game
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
        players = [Game.connect(url, token=token) for token in TOKENS]
        check(players, test)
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


def _run_matches(label, matches, scenario="mvm-rush-v1"):
    names = [os.environ.get("BENCH_SIDE") or (os.environ.get("CRUSADER_CONTAINER", "") + "r"), os.environ.get("CRUSADER_CONTAINER")]
    if any(not n or n in {"sc", "rg", "peek8", "g5walls"} for n in names) or names[0] == names[1]:
        print(f"{label} FAIL set distinct isolated BENCH_SIDE and CRUSADER_CONTAINER")
        raise SystemExit(1)
    checks = []
    def test(name, condition, detail=""):
        checks.append(bool(condition))
        print(f"{label} {name} {'PASS' if condition else 'FAIL'} {detail}")
    previous_cid = os.environ.get("BENCH_CONTAINER_ID")
    try:
        for match_name, check in matches:
            cid = None
            cleanup_ok = True
            try:
                cid = subprocess.run(["docker", "run", "-d", "--name", names[0], "-p", "127.0.0.1::8000",
                                      "-e", "SCENARIO=" + scenario, "-e", "SEED=1",
                                      "-e", "BENCH_LOG_KEY=smoke-key",
                                      "-e", "BENCH_P1_TOKEN=" + TOKENS[0],
                                      "-e", "BENCH_P2_TOKEN=" + TOKENS[1],
                                      os.environ.get("BENCH_IMAGE", "crusader-base:1.41")],
                                     check=True, capture_output=True, text=True).stdout.strip()
                if not cid:
                    raise RuntimeError("docker did not return a container ID")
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
                            raise RuntimeError("bridge health did not start within 240s")
                        time.sleep(1)
                from crusader import Game
                players = [Game.connect(url, token=token) for token in TOKENS]
                check(players, test)
            except Exception as exc:
                test(f"{match_name}-execution", False, repr(exc))
            finally:
                if cid:
                    try:
                        cleanup = subprocess.run(["docker", "rm", "-f", cid], capture_output=True, text=True)
                        cleanup_ok = cleanup.returncode == 0
                        test(f"{match_name}-cleanup", cleanup_ok, f"exit={cleanup.returncode}")
                    except Exception as exc:
                        cleanup_ok = False
                        test(f"{match_name}-cleanup", False, repr(exc))
            if not cleanup_ok:
                break
    finally:
        if previous_cid is None:
            os.environ.pop("BENCH_CONTAINER_ID", None)
        else:
            os.environ["BENCH_CONTAINER_ID"] = previous_cid
    ok = bool(checks) and all(checks)
    print(f"{label} {'PASS' if ok else 'FAIL'} {sum(checks)}/{len(checks)} assertions")
    if not ok:
        raise SystemExit(1)


def _turn(players, ticks=200):
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(p.end_turn, max_ticks=ticks) for p in players]
        return [f.result() for f in futures]


def _refused(fn):
    from crusader import CrusaderError
    try:
        fn()
    except CrusaderError as exc:
        return str(exc)
    return ""


def cmd_mvm_cap(a):
    def check(players, test):
        for number, p in enumerate(players, 1):
            queued = [p.set_tax(0) for _ in range(12)]
            test(f"p{number}-twelve", all(q.get("queued") for q in queued), "12 orders accepted")
            error = _refused(lambda: p.set_tax(0))
            test(f"p{number}-over-cap", "cap" in error.lower(), f"13th rejected: {error}")
            test(f"p{number}-reads-free", isinstance(p.state(), dict), "state after full queue")
        results = _turn(players)
        for number, result in enumerate(results, 1):
            test(f"p{number}-no-carry", len(result.get("results", [])) == 12, "exactly 12 results")
        test("next-slice", players[0].set_tax(0).get("queued") is True, "new slice accepts command")
        _turn(players)
        # A short request can arrive after queuing; excess orders must be refused
        # at resolution, rather than silently executing or carrying over.
        for p in players:
            for _ in range(3):
                p.set_tax(0)
        short = _turn(players, ticks=25)
        for number, result in enumerate(short, 1):
            entries = result.get("results", [])
            test(f"p{number}-short-cap", len(entries) == 3 and
                 all(e.get("ok") is True for e in entries[:2]) and
                 entries[2].get("ok") is False and "cap" in entries[2].get("error", "").lower(),
                 f"25 ticks permits two orders; third refused: {entries}")
        for number, p in enumerate(players, 1):
            own = p.state().get("units", [])
            unit = next((u for u in own if u.get("owner") == number), None)
            if not unit:
                test(f"p{number}-waypoint-cap", False, "no own unit available")
                continue
            x, y = unit["x"], unit["y"]
            queued = p.move([unit["id"]], x, y, waypoints=[[x, y]] * 10)
            p.set_tax(0)
            error = _refused(lambda: p.set_tax(0))
            test(f"p{number}-waypoint-cap", bool(queued.get("queued")) and "cap" in error.lower(),
                 f"move with 10 waypoints costs 11, then one tax fills cap; extra rejected: {error}")
        _turn(players)
    _run("MVM-CAP", check)


def cmd_mvm_visibility(a):
    def check(players, test):
        states = [p.state() for p in players]
        for n, (p, own, other) in enumerate(zip(players, states, states[::-1]), 1):
            keep = next(b for b in other["buildings"] if b["type"] == "keep")
            before = p.state()
            other_view = players[2-n].state().get("view")
            p.look(keep["x"], keep["y"])
            after = p.state()
            visible = after.get("enemy", {}).get("buildings", [])
            test(f"p{n}-enemy-in-view", any(b["id"] == keep["id"] for b in visible), "enemy keep visible when looked at")
            test(f"p{n}-camera-independent", players[2-n].state().get("view") == other_view, "opponent camera unchanged")
            test(f"p{n}-no-enemy-economy", not any(k in after.get("enemy", {}) for k in ("gold", "stock", "popularity", "score", "camera", "think_time", "command_count")), "enemy economy and activity absent")
            if not any(b["id"] == keep["id"] for b in before.get("enemy", {}).get("buildings", [])):
                test(f"p{n}-offscreen", True, "enemy keep absent before look")
            else:
                test(f"p{n}-offscreen", False, "enemy keep was already in initial view; no offscreen counterfactual")
    _run("MVM-VISIBILITY", check)


def cmd_mvm_rules(a):
    def check(players, test):
        states = [p.state() for p in players]
        for n, (p, own, other) in enumerate(zip(players, states, states[::-1]), 1):
            keep = next(b for b in own["buildings"] if b["type"] == "keep")
            foreign = next(b for b in other["buildings"] if b["type"] == "keep")
            test(f"p{n}-gold", own.get("gold") == 2000, f"initial gold={own.get('gold')}")
            sites = p.find_sites("hovel", limit=1)
            test(f"p{n}-own-site", bool(sites), f"own-half legal hovel sites: {sites}")
            # Keep result positions fixed even when no candidate was found.
            site = sites[0] if sites else {"x": keep["x"], "y": keep["y"]}
            p.build("hovel", site["x"], site["y"])
            p.build("hovel", foreign["x"], foreign["y"])
            p.demolish(foreign["id"])
            p.demolish(keep["id"])
            for label, building in (("foreign-repair", foreign), ("own-keep-repair", keep)):
                error = _refused(lambda: p.repair(building["id"]))
                test(f"p{n}-{label}", "not supported" in error.lower(),
                     f"repair refused symmetrically at submission: {error}")
            units = [u for u in other.get("units", []) if u.get("owner") == 3-n]
            error = _refused(lambda: p.select([units[0]["id"]])) if units else ""
            test(f"p{n}-foreign-unit", bool(error), f"foreign selection rejected: {error}" if units else "no foreign unit exposed; cannot test")
            error = _refused(lambda: p._call("state", tribe_id=3-n))
            test(f"p{n}-tribe-id", "tribe" in error.lower(), f"client tribe_id rejected: {error}")
        results = _turn(players)
        for n, result in enumerate(results, 1):
            rs = result.get("results", [])
            entry = rs[0] if rs else {}
            test(f"p{n}-own-build", entry.get("ok") is True, str(entry))
            for i, name in enumerate(("enemy-half", "foreign-building", "own-keep"), 1):
                entry = rs[i] if i < len(rs) else {}
                test(f"p{n}-{name}", entry.get("ok") is False, str(entry))
    _run("MVM-RULES", check)
