"""The economy tasks offer only build, demolish, set_tax and set_rations (their docs say so): trade, recruit, move and
attack are refused, so food cannot be bought and baked into "delivered" bread. G2's unit commands and buildings exist only
in tasks whose scenario has sdk_level 2 (skirmish-ai-real-v3), not in v1 or v2; G3a's siege commands and engine names
only at sdk_level 3 (skirmish-siege-v1, skirmish-ai-real-v4, trail-3-v3), as are G3b's (throw_cow, set_ladder,
dig_tunnel, and the siege tower, portable shield and fire ballista). G4's (repair, set_building_active, set_workshop_product,
set_food_allowed, and the ox tether, pitch rig, good and bad things) only at sdk_level 4 (skirmish-ai-real-v5). G5's (set_gate,
plan_moat, dig_moat, fill_moat, delete_wall, light_pitch, oil_duty, pour_oil, the new defence buildings and wall kinds)
only at sdk_level 5 (skirmish-ai-real-v6). G6's (ally_order, ally_send_goods, ally_request_goods, ally_answer, report,
building_info, and state()['allies']['panel']) only at sdk_level 6 (trail-3-v4, and the level-6 ladder rungs
skirmish-ai-real-v7, skirmish-{pig,snake,saladin,wolf}-real-v3 and trail-{1,2,4,6}-v3).
python3 tools/allow_check.py"""
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import real_smoke as rs  # noqa: E402
from crusader import CrusaderError  # noqa: E402  (real_smoke puts the SDK on the path)

import os  # noqa: E402
# The sidecar is the container name this check is given (BENCH_SIDE, as real_smoke, or CRUSADER_CONTAINER); it only
# ever removes that one container (G5 verifier: a fixed name could hit another session's game).
rs.SIDE = os.environ.get("BENCH_SIDE") or os.environ.get("CRUSADER_CONTAINER") or "allowck"
out = []
for task in ("econ-food-rate-real", "crisis-recovery-real", "econ-tax-floor-real"):
    sdk = rs.fresh_bridge(task)
    for name, call in (("trade", lambda: sdk.trade("flour", 5)), ("recruit", lambda: sdk.recruit("archer", 1)),
                       ("move", lambda: sdk.move([1], 200, 200)), ("attack", lambda: sdk.attack([1], 2))):
        try:
            call()
            out.append((f"{task} {name} refused", False))
        except CrusaderError as e:
            out.append((f"{task} {name} refused", "not available in this task" in str(e)))
    sdk.set_tax(0)
    out.append((f"{task} set_tax works", True))
    subprocess.run(["docker", "rm", "-f", rs.SIDE], capture_output=True)
# G2 (sdk_level 2): the unit-panel commands exist only where the scenario offers them. v1 and v2 do not register them
# (the bridge answers "unknown command"), so their tool lists and texts stay as they were; v3 offers them.
G2_CALLS = {"set_stance": lambda sdk: sdk.set_stance([1], "sideways"), "stop": lambda sdk: sdk.stop([]),
            "disband": lambda sdk: sdk.disband([]), "patrol": lambda sdk: sdk.patrol([], []),
            "attack_ground": lambda sdk: sdk.attack_ground([], 0, 0), "attack_wall": lambda sdk: sdk.attack_wall([], 0, 0),
            "move waypoints": lambda sdk: sdk.move([], 0, 0, waypoints=[[1, 1]])}
# G3a (sdk_level 3): build_siege, man, unman and buy_ammo, and siege engines in state()['units'], only at level 3.
G3_CALLS = {"build_siege": lambda sdk: sdk.build_siege([], "catapult", 0, 0), "man": lambda sdk: sdk.man([], 1),
            "unman": lambda sdk: sdk.unman(-1), "buy_ammo": lambda sdk: sdk.buy_ammo(-1),
            # G3b (sdk_level 3): the new commands and engine names (offered: refused for the bad arguments, never "unknown")
            "throw_cow": lambda sdk: sdk.throw_cow(-1, 0, 0), "set_ladder": lambda sdk: sdk.set_ladder([], 0, 0),
            "dig_tunnel": lambda sdk: sdk.dig_tunnel([], 0, 0),
            **{f"build_siege {e}": (lambda e: lambda sdk: sdk.build_siege([], e, 0, 0))(e)
               for e in ("siege_tower", "portable_shield", "fire_ballista")}}
# G4 (sdk_level 4): the economy and upkeep commands and the new building names (refused for bad arguments, never unknown)
G4_CALLS = {"repair": lambda sdk: sdk.repair(-1), "set_building_active": lambda sdk: sdk.set_building_active(-1, True),
            "set_workshop_product": lambda sdk: sdk.set_workshop_product(-1, "bows"),
            "set_food_allowed": lambda sdk: sdk.set_food_allowed("rocks", True)}
G4_NAMES = ("ox_tether", "pitch_rig", "maypole", "gallows", "flag_1", "heads")
# G5 (sdk_level 5): the castle-defence commands, building names and wall kinds
G5_CALLS = {"set_gate": lambda sdk: sdk.set_gate(-1, True), "plan_moat": lambda sdk: sdk.plan_moat(0, 0, 1, 1),
            "dig_moat": lambda sdk: sdk.dig_moat([], 0, 0), "fill_moat": lambda sdk: sdk.fill_moat([], 0, 0),
            "delete_wall": lambda sdk: sdk.delete_wall(-1, -1), "light_pitch": lambda sdk: sdk.light_pitch([], 0, 0),
            "oil_duty": lambda sdk: sdk.oil_duty([], -1), "pour_oil": lambda sdk: sdk.pour_oil([], 0, 0)}
# G6 (sdk_level 6): allies and information
G6_CALLS = {"ally_order": lambda sdk: sdk.ally_order(99, "attack", 3), "ally_send_goods": lambda sdk: sdk.ally_send_goods(99, "wood", 5),
            "ally_request_goods": lambda sdk: sdk.ally_request_goods(99, "wood", 5), "ally_answer": lambda sdk: sdk.ally_answer(99, True),
            "report": lambda sdk: sdk.report("bogus"), "building_info": lambda sdk: sdk.building_info(-1)}
G5_NAMES = ("gatehouse_turned", "drawbridge", "killing_pit", "pitch_ditch", "dog_cage", "oil_smelter", "water_pot", "brazier",
            "mangonel", "ballista")
for task, offered, offered3, offered4, offered5, offered6 in (
        ("skirmish-ai-real", False, False, False, False, False), ("skirmish-ai-real-v2", False, False, False, False, False),
        ("skirmish-ai-real-v3", True, False, False, False, False), ("skirmish-siege-v1", True, True, False, False, False),
        ("skirmish-ai-real-v4", True, True, False, False, False), ("trail-3-v3", True, True, False, False, False),
        ("skirmish-ai-real-v5", True, True, True, False, False), ("skirmish-ai-real-v6", True, True, True, True, False),
        ("trail-3-v4", True, True, True, True, True),
        # ladders-level6: every rung of both level-6 ladders offers every command
        *((t, True, True, True, True, True) for t in ("skirmish-ai-real-v7", "skirmish-pig-real-v3", "skirmish-snake-real-v3",
                                                       "skirmish-saladin-real-v3", "skirmish-wolf-real-v3", "trail-1-v3",
                                                       "trail-2-v3", "trail-4-v3", "trail-6-v3"))):
    sdk = rs.fresh_bridge(task)
    for names, on in ((G4_NAMES, offered4), (G5_NAMES, offered5)):
        for name in names:
            try:
                sdk.build(name, 0, 0)
                got = "accepted"
            except CrusaderError as e:
                got = str(e)
            out.append((f"{task} build {name} {'offered' if on else 'absent'} ({got[:60]})",
                        got != "accepted" and ("unknown building" in got) != on))
    for kind in ("low_wall", "crenel"):
        try:
            sdk.build_wall(0, 0, 0, 0, kind=kind)
            got = "accepted"
        except CrusaderError as e:
            got = str(e)
        out.append((f"{task} build_wall {kind} {'offered' if offered5 else 'absent'} ({got[:60]})",
                    got != "accepted" and ("kind must be one of" in got) != offered5))
    for calls, on in ((G2_CALLS, offered), (G3_CALLS, offered3), (G4_CALLS, offered4), (G5_CALLS, offered5), (G6_CALLS, offered6)):
        for name, call in calls.items():
            try:
                call(sdk)
                got = "accepted"
            except CrusaderError as e:
                got = str(e)
            absent = "unknown command" in got or "unexpected keyword" in got
            known = "unknown engine" not in got
            out.append((f"{task} {name} {'offered' if on else 'absent'} ({got[:60]})",
                        absent != on and got != "accepted" and (known or not on)))
    if offered3:  # G7 (open list): the engine name is read before the unit ids, so the name rows above test the name
        try:
            sdk.build_siege([], "bogus_engine", 0, 0)
            got = "accepted"
        except CrusaderError as e:
            got = str(e)
        out.append((f"{task} build_siege bogus_engine refused by name ({got[:60]})", "unknown engine" in got))
    if task.startswith("trail-3") or task == "trail-6-v3":  # G6: the Allies panel's fields in state() only at level 6
        panel = "panel" in sdk.state().get("allies", {})
        out.append((f"{task} state()['allies']['panel'] {'present' if offered6 else 'absent'}", panel == offered6))
    if task == "trail-3-v3":  # the gated siege trail task runs in the image: build_siege offered, the mission's lords listed
        lords = [l["owner"] for l in sdk.state()["enemy"]["lords"]]
        out.append((f"{task} live: build_siege offered, enemy lords {lords}", bool(lords)))
    if task in ("skirmish-ai-real-v3", "skirmish-siege-v1", "skirmish-ai-real-v4"):  # a catapult by raw commands: listed only at level 3
        pid = rs.g.game_pid()
        sdk.advance(400)
        for _ in range(2):
            rs.g.queue_command(rs.g.RECRUIT, 30, 0, pid=pid)
        sdk.advance(300)
        eng = [u["id"] for u in rs.g.units(pid) if u["owner"] == 1 and u["type"] == 30]
        rs.g.queue_command(rs.g.PLACE_BUILDING, 223, 202, 190, 3, 15, rs.g.select(eng, pid=pid), pid=pid)
        sdk.advance(800)
        spawned = any(u["type"] == 39 and u["owner"] == 1 for u in rs.g.units(pid))
        listed = any(u["type"] == "catapult" for u in sdk.state()["units"])
        out.append((f"{task} a catapult in the game {spawned}, in state() {listed}", spawned and listed == offered3))
    try:
        sdk.build("engineers_guild", 0, 0)
        got = "accepted"
    except CrusaderError as e:
        got = str(e)
    out.append((f"{task} engineers_guild {'known' if offered else 'unknown'} ({got[:60]})", ("unknown building" in got) != offered))
    subprocess.run(["docker", "rm", "-f", rs.SIDE], capture_output=True)
# G7 (plan R24): every task's agent docs name exactly the commands its scenario offers (levels from bridge/server.py, the
# view's look/select, a "commands" allowlist), read statically from each task's docs/README.md and docker-compose SCENARIO.
import glob, json, re  # noqa: E401,E402
from refusal_matrix import level_commands  # noqa: E402
BASE = {"state", "ascii_map", "find_sites", "events", "build", "demolish", "set_tax", "set_rations", "trade", "recruit", "move",
        "attack", "attack_building", "build_wall", "advance"}  # registered for every scenario (server.py, top level)
READS = {"state", "events", "look", "ascii_map", "find_sites", "report", "building_info", "advance"}
LEVELS = dict(level_commands())
docs_rows = set()
# Recorded, versioned gap (USER-DECISION 2026-11-08 (2), docs/re-findings-g7.md): defense-siege-real (frozen) never named
# attack_building and build_wall, which reached every scenario with f1150c9 after it shipped; defense-siege-real-v2 ships
# the same game with complete docs and must be exact. Only this frozen row may carry the gap, and only these commands.
KNOWN = {"defense-siege-real": {"attack_building", "build_wall"}}
FIXED_IN = {"defense-siege-real": "defense-siege-real-v2"}
for readme in sorted(glob.glob(str(rs.ROOT / "tasks*/*/environment/docs/README.md"))):
    task = Path(readme).parts[-4]
    if task.endswith(("-redteam", "-probe")):
        continue  # generated red-team/probe copies (scripts/make-redteam-task.sh, gitignored) are not shipped tasks
    m = re.search(r"SCENARIO:\s*(\S+)", (Path(readme).parents[1] / "docker-compose.yaml").read_text())
    sc = json.loads((rs.ROOT / f"bridge/scenarios/{m.group(1)}.json").read_text())
    par = sc.get("parity")
    offered = BASE | {n for n, lv in LEVELS.items() if lv <= sc.get("sdk_level", 1)} | (
        {"look", "select"} if par and par.get("view", True) else set())
    if sc.get("commands") is not None:
        offered = {c for c in offered if c in READS or c in sc["commands"]}
    txt = Path(readme).read_text()
    docs = {{"map": "ascii_map"}.get(n, n) for n in re.findall(r"\bg\.(\w+)\(", txt)} - {"connect"}
    if re.search(r"g\.move\([^)]*waypoints=", txt):
        docs.add("move waypoints")
    extra, missing = sorted(docs - offered), sorted(offered - docs - KNOWN.get(task, set()))
    gap_ok = task not in KNOWN or (KNOWN[task] <= offered - docs  # the gap is real and recorded, and its v2 exists
                                   and (rs.ROOT / "tasks" / FIXED_IN[task] / "environment/docs/README.md").exists())
    out.append((f"{task} docs exact ({m.group(1)}, level {sc.get('sdk_level', 1)}: {len(docs)} documented"
                + (f"; recorded versioned gap {sorted(KNOWN[task])}, fixed in {FIXED_IN[task]}" if task in KNOWN else "")
                + (f"; extra {extra}" if extra else "") + (f"; undocumented {missing}" if missing else "") + ")",
                not extra and not missing and gap_ok))
    docs_rows.add(task)
if "defense-siege-real-v2" not in docs_rows:
    out.append(("defense-siege-real-v2 docs exact row present", False))
for name, v in out:
    print("ok  " if v else "FAIL", name)
ok = all(v for _, v in out)
print("ALLOW-CHECK", "PASS" if ok else "FAIL", "; ".join(n for n, v in out if not v) or f"{len(out)} checks")
sys.exit(0 if ok else 1)
