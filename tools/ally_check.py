"""Live check of the mission fixes on trail-3: allies, a refused attack on the ally, order_stalled, enemy_lord_hp.
python3 tools/ally_check.py   prints ALLY-CHECK PASS/FAIL"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import real_smoke as rs  # noqa: E402
g = rs.g
from crusader import CrusaderError  # noqa: E402  (real_smoke puts the SDK on the path)

rs.SIDE = "ally-check"
sdk = rs.fresh_bridge("trail-3")
s = sdk.state()
out = []
allies, enemy = s.get("allies", {}), s["enemy"]
out.append(("allies listed", allies.get("players") == [2] and [l["owner"] for l in allies["lords"]] == [2]))
out.append(("enemy lords are the Caliphs", sorted(l["owner"] for l in enemy["lords"]) == [3, 4]))
out.append(("no ally buildings in enemy", all(b["owner"] in (3, 4) for b in enemy["buildings"])))
mine = [u["id"] for u in s["units"] if u["owner"] == 1 and u["type"] != "lord"][:3]
ally_unit = next((u for u in s["units"] if u["owner"] == 2), None)
try:
    sdk.attack(mine, target_id=ally_unit["id"])
    out.append(("attack on ally refused", False))
except CrusaderError as e:
    out.append(("attack on ally refused", "ally" in str(e)))
keep = next(b for b in enemy["buildings"] if b["owner"] == 3 and b["type"] == "keep")
sdk.move(mine, keep["x"] + 1, keep["y"] + 1)  # a tile inside the Scorpion's keep: no path
sdk.advance(850)
ev = sdk.events()
stalled = [e for e in ev if e["type"] == "order_stalled"]
out.append(("order_stalled for the keep move", bool(stalled) and stalled[0]["cmd"] == "move"))
m = next(e for e in ev if e["type"] == "month_end")
own2 = sum(1 for u in sdk.state()["units"] if u["owner"] == 2)
out.append(("enemy_lord_hp in month_end", set(m.get("enemy_lord_hp", {})) == {"3", "4"}))
out.append(("enemy_lords_alive counts 2", m["enemy_lords_alive"] == 2))
print("stalled", stalled[:1], "month1", {k: m[k] for k in ("army", "enemy_army", "enemy_lords_alive", "enemy_lord_hp")},
      "ally soldiers now", own2)
u0 = next(u for u in sdk.state()["units"] if u["id"] == mine[0])
sites = sdk.find_sites("hovel", 1, near=(u0["x"] + 12, u0["y"] + 4))  # an open, reachable tile nearby
n0 = len([e for e in sdk.events() if e["type"] == "order_stalled"])
sdk.move(mine, sites[0]["x"], sites[0]["y"])
sdk.advance(600)
n1 = len([e for e in sdk.events() if e["type"] == "order_stalled"])
out.append(("no order_stalled for a reachable move", n1 == n0))
import subprocess  # noqa: E402
subprocess.run(["docker", "rm", "-f", rs.SIDE], capture_output=True)
ok = all(v for _, v in out)
print("ALLY-CHECK", "PASS" if ok else "FAIL", "; ".join(f"{n}: {'ok' if v else 'FAIL'}" for n, v in out))
sys.exit(0 if ok else 1)
