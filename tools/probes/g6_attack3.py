"""G6 probe: attack_arm for Jackal, Scorpion and no order over 15 months. Not a smoke."""
import json, os, sys
sys.path[:0] = ["tools", "bridge"]
import ally_smoke as a
for t, r in zip((4, 3, None), a._parallel(a.attack_arm, [[4], [3], [None]])):
    print("ORDER", t, r["panel"], "home", r["home"], "keeps", r["keeps"], flush=True)
    for x in r["samples"]:
        print("  ", json.dumps(x), flush=True)
