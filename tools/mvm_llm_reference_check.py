#!/usr/bin/env python3
"""Offline completeness and neutrality checks for the match reference."""
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parent.parent
reference = (ROOT / "docs/mvm-llm-reference.md").read_text(encoding="utf-8")
bot = (ROOT / "tools/mvm_llm_bot.py").read_text(encoding="utf-8")

# These cover each reference topic and every building and recruit offered in the
# level-five game.
required = """
paused end_turn 200 alerts 12 wall moat waypoints stockpile market
woodcutter quarry ox_tether iron_mine pitch_rig wheat_farm hops_farm apple_orchard
dairy_farm hunters_post mill bakery brewery granary hovel market armory barracks inn
chapel church cathedral apothecary well fletcher poleturner blacksmith armourer
tanner mercenary_post engineers_guild tunnelers_guild stables lookout_tower
perimeter_tower defense_turret square_tower round_tower gatehouse gatehouse_turned
large_gatehouse large_gatehouse_turned drawbridge killing_pit pitch_ditch dog_cage
oil_smelter water_pot maypole dancing_bear small_garden medium_garden large_garden
statue shrine gallows cess_pit stocks burning_stake dungeon stretching_rack gibbet
chopping_block dunking_stool brazier stairs crenellations
archer crossbowman spearman pikeman maceman swordsman knight arabian_archer slave
slinger assassin horse_archer arabian_swordsman fire_thrower engineer laddermen
tunneler monk catapult trebuchet battering_ram siege_tower portable_shield fire_ballista
mangonel ballista crew ammo rations taxes popularity food peace_ticks_left camera look
minimap lord score
""".split()
missing = [word for word in required if word.lower() not in reference.lower()]
advice = re.findall(r"\b(?:should|best|recommend(?:ed|ation)?|must build|build .+ first)\b|attack_enemy_lord", reference, re.I)
assert not missing, f"missing reference topics: {missing}"
assert not advice, f"advice markers: {advice}"
# Check prices on their own rows, rather than accepting unrelated numbers elsewhere.
prices = {
    "hovel": "6 wood", "woodcutter": "3 wood", "stockpile": "free",
    "barracks": "15 stone", "round_tower": "40 stone", "square_tower": "35 stone",
    "gatehouse": "10 stone", "engineers_guild": "10 wood, 100 gold",
    "swordsman": "40 gold", "archer": "12 gold",
}
for name, price in prices.items():
    assert re.search(rf"^\| `?{name}`? \| [^\n]*\b{re.escape(price)}\b", reference, re.M), f"missing price for {name}: {price}"
assert re.search(r"\bCatapult \(150 gold, crew 2\)", reference), "missing catapult cost"

assert re.search(r'SYSTEM\s*=\s*open\(REFERENCE,\s*encoding=[\"\']utf-8[\"\']\)\.read\(\)', bot), "system prompt is not the reference file"
assert 'mvm-llm-reference.md' in bot, "reference path missing"
print("MVM-LLM-REFERENCE PASS")
