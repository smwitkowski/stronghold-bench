#!/usr/bin/env python3
"""Offline checks for the frozen peace scenario and schedules."""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

def load(path):
    return json.loads((ROOT / path).read_text())

old = load("bridge/scenarios/mvm-ltn-peace-v3.json")
new = load("bridge/scenarios/mvm-ltn-peace-v4.json")
assert new == {**old, "mvm": {**old["mvm"], "draw_at_cap": True}}
rows = load("tools/schedules/codex-peace.json")
assert len(rows) == 10
for seed in range(1, 6):
    pair = [r for r in rows if r["seed"] == seed]
    assert len(pair) == 2
    for row, label, p1, p2 in zip(pair, ("sol", "luna"), ("gpt-6.1-sol", "gpt-6-luna"), ("gpt-6-luna", "gpt-6.1-sol")):
        assert row == {"match_id": f"cdx-peace-s{seed}-{label}-p1", "unit_id": f"cdx-peace-s{seed}", "seed": seed, "scenario": "mvm-ltn-peace-v4", "p1": "llm:codex/" + p1, "p2": "llm:codex/" + p2}
assert load("tools/schedules/codex-peace-first3.json") == [r for r in rows if r["seed"] <= 3]
pc = load("tools/schedules/pc-peace.json")
assert len(pc) == 2
for row, label, p1, p2 in zip(pc, ("rush", "castle2"), ("rush", "castle2"), ("castle2", "rush")):
    assert row == {"match_id": f"pc-peace-s1-{label}-p1", "unit_id": "pc-peace-s1", "seed": 1, "scenario": "mvm-ltn-peace-v4", "p1": p1, "p2": p2}
print("MVM-PEACE-SCHEDULES PASS")
