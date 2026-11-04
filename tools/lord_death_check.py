"""What does the game do in trail-3 (a team mission) when our lord dies? Sends our lord alone at the Scorpion, waits for
lord_died (the lord attacks the nearest enemy soldier each step; the Scorpion himself sits behind walls), then plays 3 more months and reports whether the game ended the match (and how). Paused mode.
python3 tools/lord_death_check.py
Historical: since 2026-11-03 the bridge refuses orders to your lord in missions, so this no longer kills him (every
attack is refused), and without orders the trail-3 lord lives all 24 months. Its result (lord died at tick 11900, no
match end 3 months later) predates that rule and is kept in verifier/test_score.py."""
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import real_smoke as rs  # noqa: E402

rs.SIDE = "lord-death"
sdk = rs.fresh_bridge("trail-3")
s = sdk.state()
me = next(u for u in s["units"] if u["owner"] == 1 and u["type"] == "lord")
died = None
for _ in range(47):  # up to 24 months in 400-tick steps
    s = sdk.state()
    lord = next((u for u in s["units"] if u["id"] == me["id"]), me)
    foes = [u for u in s["units"] if u["owner"] in (3, 4)]
    target = min(foes, key=lambda u: (u["x"] - lord["x"]) ** 2 + (u["y"] - lord["y"]) ** 2)
    try:
        sdk.attack([me["id"]], target["id"])
    except Exception as e:  # noqa: BLE001  (our lord is gone: no longer a live unit)
        print("attack refused:", e)
    r = sdk.advance(400)
    ev = sdk.events()
    died = died or next((e for e in ev if e["type"] == "lord_died"), None)
    if died or r["game_over"]:
        break
print("lord_died", died and died["tick"], "game_over", r["game_over"])
for _ in range(6):  # 3 more months
    if r["game_over"] or r["ticks_left"] <= 0:
        break
    r = sdk.advance(min(400, r["ticks_left"]))
ev = sdk.events()
end = next((e for e in ev if e["type"] == "match_end"), None)
print("LORD-DEATH", {"lord_died": died and died["tick"], "match_end": end and {k: end[k] for k in ("result", "tick") if k in end},
                     "game_over": r["game_over"], "tick": r["tick"]})
subprocess.run(["docker", "rm", "-f", rs.SIDE], capture_output=True)
