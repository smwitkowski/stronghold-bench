"""G6 probe: the ally AI's attack machine after an accepted order (Jackal) vs none: target 0x115E9D0, state 0x115E99C,
site 0x115E990, attack counter 0x115F71C, timer 0x115F768, every 20 ticks for 2 months from month 9. Not a smoke."""
import json, sys
sys.path[:0] = ["tools", "bridge"]
import ally_smoke as a
g = a.g

for t, r in zip((4, None), a._parallel(a.ai_arm, [[4], [None]])):
    print("ORDER", t, r["panel"])
    states = {}
    for row in r["rows"]:
        states[row[2]] = states.get(row[2], 0) + 1
    print("  state counts", states, "targets", sorted({row[1] for row in r["rows"]}), "sites", sorted({row[3] for row in r["rows"]})[:8],
          "attack counter", r["rows"][0][4], "->", r["rows"][-1][4])
    print("  every 8th", r["rows"][::8])
