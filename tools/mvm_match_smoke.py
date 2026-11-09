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
            payload = json.load(response)
            return (400 if "error" in payload else response.status), payload
    except urllib.error.HTTPError as error:
        return error.code, json.load(error)


def run(name):
    side, container = os.environ.get("BENCH_SIDE"), os.environ.get("CRUSADER_CONTAINER")
    generated = {side, container, side + "-simultaneous"} if side and container else set()
    if not side or not container or len(generated) != 3 or generated & {"sc", "rg", "peek8", "g5walls"}:
        print(f"{name.upper()} FAIL explicitly set distinct BENCH_SIDE and CRUSADER_CONTAINER, not reserved names")
        raise SystemExit(1)
    checks = []
    def check(label, ok, detail):
        checks.append(bool(ok))
        print(f"{label} {'PASS' if ok else 'FAIL'} {detail}", flush=True)
    container_ids = []
    failed = True

    def start_container(container_name):
        created = subprocess.run(["docker", "run", "-d", "--name", container_name, "-p", "127.0.0.1::8000",
                        "-e", "SCENARIO=mvm-rush-v1", "-e", "SEED=1", "-e", "BENCH_LOG_KEY=smoke-key",
                        "-e", "BENCH_MVM_DIAGNOSTICS=1",
                        "-e", "BENCH_TURN_TIMEOUT=" + ("10" if name == "mvm-turns" else "180"),
                        "-e", "BENCH_P1_TOKEN=" + TOKENS[0], "-e", "BENCH_P2_TOKEN=" + TOKENS[1],
                        os.environ.get("BENCH_IMAGE", "crusader-base:1.41")], check=True, capture_output=True, text=True)
        container_id = created.stdout.strip()
        if not container_id:
            raise RuntimeError("docker did not return a container ID")
        container_ids.append(container_id)
        port = subprocess.run(["docker", "port", container_id, "8000"], capture_output=True, text=True, check=True).stdout.split()[0]
        url = "http://" + port
        deadline = time.monotonic() + 240
        while True:
            try:
                with urllib.request.urlopen(url + "/health", timeout=2):
                    return url
            except (OSError, urllib.error.URLError):
                if time.monotonic() >= deadline:
                    raise RuntimeError(f"bridge health did not start for {container_name} within 240s")
                time.sleep(1)

    try:
        url = start_container(side)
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
        if name == "mvm-referee":
            def turn():
                with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
                    fs = [pool.submit(call, url, "end_turn", token) for token in TOKENS]
                    return [f.result() for f in fs]

            # Both seats must have an independent camera and event stream. Camera
            # movement is checked with actual own-unit positions, not fixed map coordinates.
            states = [one[1]["result"], two[1]["result"]]
            lords = [next((u for u in s.get("units", []) if u.get("type") == "lord"), None)
                     for s in states]
            camera = []
            for token, lord in zip(TOKENS, lords):
                camera.append(call(url, "look", token, x=lord["x"], y=lord["y"]) if lord else None)
            views = [c[1].get("result", {}) if c and c[0] == 200 else {} for c in camera]
            check("PLAYER-CAMERAS", all(isinstance(v, dict) and "rows" not in v
                                        and isinstance(v.get("units"), list)
                                        and isinstance(v.get("buildings"), list) for v in views),
                  f"own-lord views={views}; counterfactual internal camera rows or missing view objects")
            # Point each view at the other lord and require the enemy unit to
            # become visible; an implementation that hides every enemy is not
            # a working fog-of-war view. Opposing coordinates come from that
            # player's own state, not from an unredacted spectator endpoint.
            enemy_looks = [call(url, "look", TOKENS[i], x=lords[1-i]["x"], y=lords[1-i]["y"])
                           if lords[1-i] else None for i in (0, 1)]
            seen = [call(url, "state", token) for token in TOKENS]
            visible = [bool(lords[1-i] and seen[i][0] == 200 and any(
                u.get("id") == lords[1-i]["id"] for u in seen[i][1].get("result", {}).get("units", [])))
                       for i in (0, 1)]
            check("ENEMY-IN-VIEW", all(v and enemy_looks[i] and enemy_looks[i][0] == 200 for i, v in enumerate(visible)),
                  f"looks={enemy_looks}, visible={visible}; counterfactual suppressing all enemy units")
            # Looking at stationary enemies must not itself generate a new alert.
            with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
                idle = [f.result() for f in [pool.submit(call, url, "end_turn", token) for token in TOKENS]]
            idle_results = [r[1].get("result", {}) for r in idle]
            check("IDLE-ENEMY-VIEW", all(visible) and all(r[0] == 200 for r in idle)
                  and all(r.get("ticks_run") == 200 and not r.get("early_stop") for r in idle_results),
                  f"visible={visible}, turns={idle}; counterfactual camera movement triggers an alert")
            ev = [call(url, "events", token, since=0) for token in TOKENS]
            check("PLAYER-EVENT-READS", all(e[0] == 200 and isinstance(e[1].get("result"), list) for e in ev),
                  f"events={ev}; counterfactual missing per-player events")

            # Use the game's placement probe, and require an actual successful
            # result plus a newly visible own building, not merely queue acceptance.
            # Leave P2's camera at the enemy lord: site finding must search
            # P2's home territory independently of the current camera.
            p1_mercenary = call(url, "find_sites", TOKENS[0], building="mercenary_post", limit=5)
            check("P1-MERCENARY-SITES", p1_mercenary[0] == 200 and bool(p1_mercenary[1].get("result")),
                  f"sites={p1_mercenary}; counterfactual legal sites hidden by probe limit")
            sites = call(url, "find_sites", TOKENS[1], building="granary", limit=5)
            check("P2-FIND-SITES", sites[0] == 200 and bool(sites[1].get("result")),
                  f"sites={sites}; counterfactual empty search")
            placement_diagnostics = call(url, "mvm_diagnostics", TOKENS[1], action="placement", building="granary")
            print(f"PLACEMENT-DIAGNOSTICS {placement_diagnostics}", flush=True)
            keep = next((b for b in states[1].get("buildings", []) if b.get("type") == "keep"), None)
            before_ids = {b["id"] for b in states[1].get("buildings", [])}
            # Probe a hovel near P2's keep independently of the granary search.
            candidates = ([{"x": keep["x"] + dx, "y": keep["y"] + dy}
                           for dx, dy in ((-8, 0), (8, 0), (0, -8), (0, 8),
                                          (-12, -12), (12, -12), (-12, 12), (12, 12))]
                          if keep else [])
            queued = None
            build_attempts = []
            first_turn = None
            after_build = None
            for site in candidates:
                call(url, "look", TOKENS[1], x=site["x"], y=site["y"])
                queued = call(url, "build", TOKENS[1], building="hovel", **site)
                pair = turn()
                if first_turn is None:
                    first_turn = pair
                after_build = call(url, "state", TOKENS[1])
                results = pair[1][1].get("result", {}).get("results", [])
                build_attempts.append({"site": site, "queued": queued, "results": results})
                if results and results[0].get("ok") and any(
                        b.get("id") not in before_ids and b.get("type") == "hovel"
                        for b in after_build[1].get("result", {}).get("buildings", [])):
                    break
            if first_turn is None:
                first_turn = turn()
                after_build = call(url, "state", TOKENS[1])
            turn_ticks = [t[1].get("result", {}).get("ticks_run", 0) for t in first_turn]
            check("REFEREE-CLOCK", all(t[0] == 200 for t in first_turn) and turn_ticks[0] > 0
                  and turn_ticks[0] == turn_ticks[1] and after_build[0] == 200
                  and after_build[1].get("result", {}).get("tick", t0) > t0,
                  f"ticks={turn_ticks}, state tick={after_build[1].get('result', {}).get('tick')}; counterfactual paused or unequal clocks")
            new_buildings = [b for b in after_build[1].get("result", {}).get("buildings", [])
                             if b.get("id") not in before_ids and b.get("type") == "hovel"]
            check("P2-BUILD", bool(new_buildings and any(
                attempt["queued"][0] == 200 and attempt["results"] and attempt["results"][0].get("ok")
                for attempt in build_attempts)),
                  f"find_sites={sites}, keep={keep}, attempts={build_attempts}, new={new_buildings}; "
                  "counterfactual queued or refused without building")
            event_lists = [t[1].get("result", {}).get("events") for t in first_turn]
            event_safe = all(isinstance(es, list) and all(
                isinstance(e, dict) and e.get("player") == i + 1
                for e in es) for i, es in enumerate(event_lists))
            check("PER-PLAYER-TURN-EVENTS", all(t[0] == 200 for t in first_turn) and event_safe,
                  f"turn events={event_lists}; counterfactual missing events or opposite player's event")

            # Attack P1's lord with P2's own troops. This makes early stopping
            # observable rather than accepting an idle, untriggered alert check.
            troops = [u["id"] for u in states[1].get("units", []) if u.get("type") not in ("lord", "peasant")]
            if lords[0]:
                call(url, "look", TOKENS[1], x=lords[0]["x"], y=lords[0]["y"])
                call(url, "look", TOKENS[0], x=lords[0]["x"], y=lords[0]["y"])
            attack = call(url, "attack", TOKENS[1], unit_ids=troops, target_id=lords[0]["id"]) if troops and lords[0] else None
            triggered = None
            attack_result = None
            origins = call(url, "mvm_diagnostics", TOKENS[1], action="units")
            print(f"ATTACK-UNIT-ORIGINS {origins}", flush=True)
            for index in range(12):
                pair = turn()
                positions = [call(url, "state", token) for token in TOKENS]
                attacker_units = positions[1][1].get("result", {}).get("units", [])
                target_units = positions[0][1].get("result", {}).get("units", [])
                target = next((u for u in target_units if lords[0] and u.get("id") == lords[0]["id"]), None)
                distances = [{"id": u.get("id"), "x": u.get("x"), "y": u.get("y"),
                              "distance": round(((u["x"] - target["x"]) ** 2 + (u["y"] - target["y"]) ** 2) ** 0.5, 2)}
                             for u in attacker_units if u.get("id") in troops and target and "x" in u and "y" in u]
                diagnostics = call(url, "mvm_diagnostics", TOKENS[1], action="units")
                print(f"ATTACK-SLICE index={index} returns={pair} target={target} "
                      f"attacker_distances={distances} units={diagnostics}", flush=True)
                if attack_result is None:
                    attack_result = pair[1][1].get("result", {}).get("results", [])
                if all(t[0] == 200 for t in pair):
                    a, b = (t[1].get("result", {}) for t in pair)
                    if a.get("early_stop") and b.get("early_stop") and 25 <= a.get("ticks_run", 0) < 200 and a.get("ticks_run") == b.get("ticks_run") and bool(a.get("alert")) != bool(b.get("alert")):
                        triggered = (a, b)
                        break
                else:
                    break
            event_observed = bool(triggered and any(
                e.get("type") == "match_alert" and e.get("player") == i + 1
                for i, result in enumerate(triggered) for e in result.get("events", [])))
            check("ATTACK-EARLY-ALERT", bool(attack and attack[0] == 200 and attack_result and attack_result[0].get("ok") and triggered and event_observed),
                  f"attack={attack}, result={attack_result}, triggered={triggered}; counterfactual no staged attack or shared early stop")

            # Logs are the authority on which seat was executed first.
            raw_log = subprocess.run(["docker", "exec", side, "cat", "/var/lib/bench/log.jsonl"], capture_output=True, text=True, check=True).stdout
            entries = [json.loads(line) for line in raw_log.splitlines() if line.strip()]
            slices = [e for e in entries if e.get("kind") == "slice"]
            alternating = len(slices) >= 2 and all(e.get("first_player") == 1 + ((1 + e["slice"]) % 2) for e in slices)
            check("FIRST-PLAYER-ALTERNATION", alternating,
                  f"seed=1 slices={[(e.get('slice'), e.get('first_player')) for e in slices]}; counterfactual fixed first player")
        if name == "mvm-turns":
            rejected = call(url, "advance", TOKENS[0], ticks=1)
            check("NO-ADVANCE", rejected[0] >= 400, f"advance response {rejected} (counterfactual direct advance)")
            with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
                quiet = [f.result() for f in [pool.submit(call, url, "end_turn", token) for token in TOKENS]]
            quiet_results = [r[1].get("result", {}) for r in quiet]
            check("QUIET-SLICE", all(r[0] == 200 for r in quiet)
                  and all(r.get("ticks_run") == 200 and not r.get("early_stop") for r in quiet_results),
                  f"returns={quiet}; counterfactual civilian transitions or half-map trigger early stop")
            t0 = call(url, "state", TOKENS[0])[1]["result"]["tick"]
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
            # P1 queues a change but never ends the turn. P2's end_turn must
            # resolve after the deadline, without executing P1's stale command.
            queued = call(url, "set_tax", TOKENS[0], level=3)
            before_timeout = call(url, "state", TOKENS[0])
            skip = call(url, "end_turn", TOKENS[1])
            after_timeout = call(url, "state", TOKENS[0])
            before_tax = before_timeout[1].get("result", {}).get("tax")
            after_tax = after_timeout[1].get("result", {}).get("tax")
            timeout_log = subprocess.run(["docker", "exec", side, "cat", "/var/lib/bench/log.jsonl"],
                                         capture_output=True, text=True, check=True).stdout
            timeout_entries = [json.loads(line) for line in timeout_log.splitlines() if line.strip()]
            recorded_timeout = any(e.get("kind") == "timeout" and e.get("player") == 1 for e in timeout_entries)
            check("TIMEOUT-DROPS-QUEUE", queued[0] == skip[0] == after_timeout[0] == 200
                  and before_tax == after_tax and before_tax != 3 and recorded_timeout,
                  f"queued={queued}, end={skip}, tax before/after={before_tax}/{after_tax}; "
                  "counterfactual timed-out command executes")
            if skip[0] == 200:
                skip2 = call(url, "end_turn", TOKENS[1])
                forfeited = call(url, "end_turn", TOKENS[1])
                report = json.dumps(forfeited).lower()
                check("THREE-TIMEOUT-FORFEIT", skip2[0] == 200 and forfeited[0] >= 400
                      and "forfeit" in report and ("1" in report or "player one" in report),
                      f"second={skip2}, third={forfeited}; counterfactual no player-1 forfeit")
            else:
                check("THREE-TIMEOUT-FORFEIT", False, "first timeout did not resolve; later checks skipped")

            # A new match with neither player calling end_turn must not award
            # either seat a win when both reach the forfeit threshold together.
            url = start_container(side + "-simultaneous")
            # Do not call end_turn while the third deadline is still open: that
            # would reset one seat's consecutive timeout count. Observe the log.
            deadline = time.monotonic() + 90
            timeout_slices = {1: set(), 2: set()}
            timeout_history = []
            while time.monotonic() < deadline:
                raw = subprocess.run(["docker", "exec", container_ids[-1], "cat", "/var/lib/bench/log.jsonl"],
                                     capture_output=True, text=True)
                if raw.returncode == 0:
                    for line in raw.stdout.splitlines():
                        try:
                            entry = json.loads(line)
                        except json.JSONDecodeError:
                            continue  # A concurrent append may leave a partial final line.
                        if entry.get("kind") == "timeout" and entry.get("player") in timeout_slices:
                            timeout_slices[entry["player"]].add(entry.get("slice"))
                            detail = (entry.get("slice"), entry["player"], entry.get("timeouts"))
                            if detail not in timeout_history:
                                timeout_history.append(detail)
                if all(len(slices) >= 3 for slices in timeout_slices.values()):
                    break
                time.sleep(1)
            recorded_both = (all(len(slices) >= 3 and None not in slices for slices in timeout_slices.values())
                             and timeout_slices[1] == timeout_slices[2])
            simultaneous = call(url, "end_turn", TOKENS[0]) if recorded_both else None
            report = json.dumps(simultaneous).lower()
            check("SIMULTANEOUS-TIMEOUT-VOID", recorded_both and simultaneous[0] >= 400
                  and "match over" in report and "void" in report and "winner" not in report,
                  f"per-seat timeout slices={timeout_slices}, counter history={timeout_history}, response={simultaneous}; "
                  "counterfactual fewer than three timeouts per seat or either player wins")
        print(f"{name.upper()} {'PASS' if all(checks) else 'FAIL'} {sum(checks)}/{len(checks)} checks")
        if not all(checks):
            raise SystemExit(1)
        failed = False
    except Exception as exc:
        print(f"{name.upper()} FAIL {type(exc).__name__}: {exc}")
        raise SystemExit(1)
    finally:
        for container_id in reversed(container_ids):
            if failed:
                tail = subprocess.run(["docker", "logs", "--tail", "100", container_id],
                                      capture_output=True, text=True)
                print(f"CONTAINER-LOG {container_id}\n{tail.stdout}{tail.stderr}", flush=True)
            removed = subprocess.run(["docker", "rm", "-f", container_id], capture_output=True, text=True)
            if removed.returncode:
                print(f"CONTAINER-CLEANUP FAIL {container_id}: {removed.stderr}", flush=True)
                failed = True
        if failed:
            raise SystemExit(1)
