"""Parity view check (run on the droplet from the repo root): on skirmish-ai-parity the agent's state, events, map
and refusals hold nothing the player view hides; look() moves the view; off-screen builds and targets are refused
without saying where things are; select() orders survive a pan; advance() returns events from charged ticks; calls
cost the scenario's ticks. Prints PARITY-CHECK PASS/FAIL."""
import json
import os
import re
import sys

sys.path.insert(0, "tools")
import real_smoke as r  # noqa: E402

os.environ["BENCH_SIDE"] = r.SIDE = os.environ.get("BENCH_SIDE", "rg-parity")
from crusader import CrusaderError  # noqa: E402

if "--refusals" in sys.argv:  # G7: the refusal matrix (plan R21), tools/refusal_matrix.py
    import refusal_matrix  # noqa: E402
    sys.exit(refusal_matrix.main())

COST = json.load(open("bridge/scenarios/skirmish-ai-parity.json"))["parity"]
g = r.fresh_bridge("skirmish-ai-parity")
fails = []


def refused(call, *args, **kw):
    try:
        call(*args, **kw)
        return None
    except CrusaderError as e:
        return str(e)


t0 = g.state()["tick"]
s = g.state()
if s["tick"] - t0 != COST["read_cost"]:
    fails.append(f"a state() call cost {s['tick'] - t0} ticks, not {COST['read_cost']}")
rows = {y: (a, b) for y, a, b in s["view"]["rows"]}
if "game_score" in s:
    fails.append("state() has game_score")
if any("hp" in u or not (u["y"] in rows and rows[u["y"]][0] <= u["x"] <= rows[u["y"]][1]) for u in s["units"]):
    fails.append("a unit off screen or with exact hp")
kx, ky = next((b["x"], b["y"]) for b in s["buildings"] if b["type"] == "keep")
home = [u["id"] for u in s["units"] if u["owner"] == 1 and u["type"] != "lord"]
g.select(home)
v = g.look(kx - 75, ky)
if v["center"][0] is None or abs(v["center"][0] - (kx - 75)) > 2:
    fails.append(f"look centred on {v['center']}")
s = g.state()
enemy = s["enemy"]["buildings"]
if not enemy or any("hp" in b for b in enemy):
    fails.append("no enemy buildings on screen at the enemy castle, or exact hp shown")
if "idle_peasants" in s:
    fails.append("idle_peasants shown with the keep off screen")
rows_map = g.map().splitlines()
if any(rows_map[b["y"]][b["x"]] != "B" for b in enemy):
    fails.append("map() names enemy building types")
err = refused(g.move, None, kx - 70, ky)  # the selection, ordered from the enemy castle's screen
if err:
    fails.append(f"a move of the selection after a pan was refused: {err}")
err = refused(g.build, "hovel", kx + 6, ky + 6) or ""
if "not on screen" not in err:
    fails.append(f"an off-screen build: {err or 'accepted'}")
lord = next((l for l in s["enemy"]["lords"] if l.get("id")), None)
g.look(kx, ky)
if lord:
    err = refused(g.attack, [], lord["id"]) or ""
    if re.search(r"\(\d+,\d+\)", err):
        fails.append(f"an attack on the off-screen enemy lord names a tile: {err}")
else:
    fails.append("the enemy lord was not on screen at his castle (check skipped)")
err = refused(g.recruit, "arabian_swordsman", 1) or ""
if re.search(r"you have -?\d+", err):
    fails.append(f"a recruit refusal states a count: {err}")
t = g.state()["tick"]
g.advance(800 - t % 800 - 5)  # 5 ticks before a month ends
g.state()  # its charge crosses the month end
evs = g.advance(1)["events"]
if not any(e["type"] == "month_end" for e in evs):
    fails.append("advance() did not return the month_end from a charged call")
for e in g.events(0):
    hidden = set(e) & {"food_produced", "tax_receipts", "army", "enemy_army", "game_score"}
    if e["type"] == "month_end" and hidden:
        fails.append(f"month_end shows {sorted(hidden)}")
        break
log = r.side_log()
if not any(e.get("type") == "month_end" and "food_produced" in e for e in log):
    fails.append("the signed log lost month_end's food_produced")
if not any(e.get("kind") == "command" and e.get("charged") for e in log):
    fails.append("no charged ticks in the signed log")
if not any(e.get("kind") == "command" and e.get("cmd") == "look" for e in log):
    fails.append("look is not in the signed log (a replay would lose the camera)")
r.subprocess.run(["docker", "rm", "-f", r.SIDE], capture_output=True)
print("PARITY-CHECK " + ("PASS" if not fails else "FAIL " + "; ".join(fails)))
sys.exit(1 if fails else 0)
