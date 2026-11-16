# MVM peace behaviour measure

Declare this measure before playing a peace game. For each finished match and each seat, label the seat by its policy and report population, unspent gold, counts of buildings in the three categories below, own wall tiles and keep enclosure. Report the latest sample at or before tick 4,800 and the latest sample at the end. The JSON includes the actual sample tick for each source. If a match ends earlier, the first checkpoint is its latest available sample. A wall tile is one wall, stair or crenel tile owned by the seat; low walls and normal walls cannot be distinguished in the available layer. Counts include surviving buildings only, not construction orders or buildings already destroyed. Keeps are not counted in categories. An unknown telemetry building name is an error.

## Enclosure

Use the dynamic replay terrain layer and building footprints at the checkpoint. A keep is enclosed if no walkable tile adjacent to its footprint is reachable from a walkable map-edge source. Flood `#` terrain tiles connected to off-map cells through `#` tiles; sources are walkable tiles adjacent to that outside-connected blocked region or directly adjacent to off-map cells. An empty source set is an error. Each snapshot reports the source count as `sources`. Off-map, water, ground marked unwalkable by logic bit 0x80, walls of any owner, dug moats, towers and gatehouses are blocked. Gatehouses count as closed. Other buildings are walkable for this measure. This is a terrain-logic proxy, not a claim that the engine's pathfinder will agree in every case. Only water and the known impassable ground bit 0x80 are treated as blocked natural terrain; other placement-only flags, including farmland and trees, are assumed walkable because their pathfinding effects are not established.

The replay screen grid is staggered and every game tile occupies two horizontal cells. Use the left cell as the tile's node. Its four tile neighbours are (u-1,v-1), (u+1,v-1), (u-1,v+1), (u+1,v+1). These correspond to the four orthogonal neighbours on the underlying tile grid; connecting horizontal screen cells or additional diagonal tile neighbours would change the topology and create false leaks.

## Categories

- Economy: hovel, woodcutter, iron_mine, hunters_post, stockpile, bakery, brewery, granary, quarry, inn, market, well, wheat_farm, hops_farm, apple_orchard, dairy_farm, mill, chapel, church, apothecary, cathedral, ox_tether, pitch_rig, gallows, stocks, maypole, garden, cess_pit, burning_stake, gibbet, dungeon, stretching_rack, chopping_block, dunking_stool, statue, shrine, dancing_bear.
- Military: mercenary_post, barracks, armory, fletcher, blacksmith, poleturner, armourer, tanner, engineers_guild, tunnelers_guild, stables, oil_smelter.
- Defence: large_gatehouse, gatehouse, lookout_tower, perimeter_tower, defense_turret, square_tower, round_tower, drawbridge, killing_pit, pitch_ditch, water_pot, dog_cage.

## First events and missing turns

First accepted attack is the start tick of the signed command’s slice for the first successful attack, attack_ground, attack_wall, attack_building, dig_tunnel, throw_cow, set_ladder, fill_moat or attack_enemy_lord. First opponent observed HP loss is the first sampled reduction in HP of the opponent's surviving units or buildings with the same ID in consecutive samples. It is **not proof of damage inflicted by the reporting seat**: damage sources are not recorded. Samples can miss a loss or death between samples and only bound when it occurred. A missing event is `null`.

Lost turns are not inferred from telemetry. The head-to-head analysis counts `LOST TURN` lines per match and seat against that seat's signed-log or trace turn count; shares above 5% are excluded from that analysis. Behaviour output itself retains finished matches regardless of lost turns.

The peace check takes per-match scripted play stdout using `--play-log MATCH_ID=PATH` for refusal evidence. Accepted orders come from the signed match log. The results row's `orders.refused` count provides context, but does not identify attack-type refusals by itself.

## Commands

```sh
python3 tools/mvm_behaviour.py --run RUN --telemetry TELEMETRY_DIR
python3 tools/mvm_behaviour.py --run RUN --telemetry TELEMETRY_DIR --expect-enclosed POLICY --expect-open POLICY
python3 tools/mvm_behaviour_check.py
```

The optional expectation flags may be repeated. They check the final sample and fail if a requested policy is absent or any of its final enclosures differs. The signed match logs are verified using the run's `log.key`; the telemetry must come from a verified replay and include the new terrain and building-HP layers. Older telemetry without those layers cannot support this measure.
