"""G6 probe, approach 4: 5000 gold sent to the ally at the start, attack order on the Scorpion from month 3 asked
again monthly until he agrees, vs the same gift and no order; 18 months. Not a smoke."""
import json, sys
sys.path[:0] = ["tools", "bridge"]
import ally_smoke as a
for t, r in zip((3, None), a._parallel(a.attack_arm, [[3, 3, 18, 400, 5000, True], [None, 3, 18, 400, 5000, False]])):
    print("ORDER", t, r.get("gold"), r["panel"], flush=True)
    for x in r["samples"]:
        print("  ", json.dumps(x), flush=True)
