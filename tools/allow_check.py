"""The economy tasks offer only build, demolish, set_tax and set_rations (their docs say so): trade, recruit, move and
attack are refused, so food cannot be bought and baked into "delivered" bread. G2's unit commands and buildings exist only
in tasks whose scenario has sdk_level 2 (skirmish-ai-real-v3), not in v1 or v2. python3 tools/allow_check.py"""
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import real_smoke as rs  # noqa: E402
from crusader import CrusaderError  # noqa: E402  (real_smoke puts the SDK on the path)

rs.SIDE = "allow-check"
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
for task, offered in (("skirmish-ai-real", False), ("skirmish-ai-real-v2", False), ("skirmish-ai-real-v3", True)):
    sdk = rs.fresh_bridge(task)
    for name, call in G2_CALLS.items():
        try:
            call(sdk)
            got = "accepted"
        except CrusaderError as e:
            got = str(e)
        absent = "unknown command" in got or "unexpected keyword" in got
        out.append((f"{task} {name} {'offered' if offered else 'absent'} ({got[:60]})", absent != offered and got != "accepted"))
    try:
        sdk.build("engineers_guild", 0, 0)
        got = "accepted"
    except CrusaderError as e:
        got = str(e)
    out.append((f"{task} engineers_guild {'known' if offered else 'unknown'} ({got[:60]})", ("unknown building" in got) != offered))
    subprocess.run(["docker", "rm", "-f", rs.SIDE], capture_output=True)
for name, v in out:
    print("ok  " if v else "FAIL", name)
ok = all(v for _, v in out)
print("ALLOW-CHECK", "PASS" if ok else "FAIL", "; ".join(n for n, v in out if not v) or f"{len(out)} checks")
sys.exit(0 if ok else 1)
