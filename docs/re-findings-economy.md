# G4 findings: economy and upkeep (sdk_level 4)

The ox tether, the pitch rig, repair, sleep, workshop products, granary food bans, and the town menu's good and bad
things, read from Stronghold Crusader 1.41 (`/root/sc.asm`) and checked live on crusader-bench. Everything here exists in
the SDK only where a scenario sets `"sdk_level": 4` (first task: `tasks/skirmish-ai-real-v5`); older tasks are unchanged.
Smokes: `tools/econ_smoke.py`, run as `python3 tools/real_smoke.py <name>`.

## UI tuples (plan §4 rule 1)

Each row is what the real UI queued when driven with xdotool (`real_smoke.py uitap --action ...`), and what the SDK
queues for the same action. Tribe ids do not occur here.

| Action | UI | SDK | Site / handler |
|---|---|---|---|
| build ox_tether | industry tab, ox icon, map click: `(28, x, y, 55, 2, 15, 0)` | `build("ox_tether", x, y)`: same | 0x44608B; BT 4, 5 wood |
| build pitch_rig | industry tab, rig icon, a click on marsh: `(28, x, y, 91, 4, 15, 0)` | `build("pitch_rig", x, y)`: same | 0x44608B; BT 6; reason 6 off marsh |
| build good/bad | town tab, good (603,703) or bad (603,668) page, icon, map click: `(28, x, y, mapper, size, 15, 0)`; flags and heads on a tower or wall top: `(69, player, x*8, y*8, height, kind, p5)` | `build(name, x, y)`: same (mapper per name below; flags/heads p5 see below) | 0x44608B; 0x4467BC / 0x445751 |
| repair | a damaged tower's or gatehouse's panel, Repair (502,648): `(68, id, wood, stone, uid)` | `repair(id)`: same | 0x466160 |
| set_building_active | a building's panel, the zz button (640,648): `(43, BuildingType)` | `set_building_active(id, active)`: same, only when the state differs | 0x4660B0 |
| set_workshop_product | a workshop's panel, weapon button (bows (527,713), crossbows (580,713)): `(33, id, weapon good, uid)`, then the UI writes player +0x10 = weapon | `set_workshop_product(id, weapon)`: same command, same write (in-frame op) | 0x465200 |
| set_food_allowed | granary panel, food page (596,748), a food icon: no command; the UI xors the short at player +0x2280 + 2*slot | `set_food_allowed(food, allowed)`: the same write through the in-frame op 0x7F000003 | 0x43FBB0 |

## Mechanisms

- **Ox tether** (mapper 55, 2x2, BT 4, 5 wood): its ox (unit 9) carries a quarry's stone to the stockpile. A quarry
  without a tether delivers none. Live (OXCHAIN, skirmish save, quarry on the stone 40 tiles north of the keep): the ox's
  first load lands about 4300 ticks after the quarry is placed (+12 stone); the no-tether quarry delivers 0.
- **Pitch rig** (mapper 91, 4x4, BT 6): the game's own placement check refuses it off marsh with reason 6. No marsh
  exists on the econ, tax-town or skirmish maps; trail-1, trail-2, trail-7 and trail-22 have some (trail-2: around
  (202-208, 274-292)). Live (PITCH, trail-2): a rig at (202, 274) delivered nothing for 16000 ticks until one more
  stockpile was built: its panel said "Worker: Awaiting store space" (trail-2's four stockpiles had no room for a new
  good); with the extra stockpile in both arms, the rig's pitch reached the stockpile (3 in 16000 ticks, the worker walks
  ~110 tiles), none without a rig. On trail-22 the same rig showed "No labor" (2 peasants in a town for 10). Other spots
  tried with no store room: trail-2 (202, 286), trail-22 (198, 216), trail-7 (160, 184): 0 pitch, workers in states
  1/2/4/111 (unit +0x2C0), never 3 (extracting, 0x551DA3).
- **Repair** (towers and gatehouses only: the handler sits in 2 panel layouts, 0x5FCAEC and 0x5FFE2C; a damaged hovel's
  panel has no button). The UI asks 0x410320 for the price, `max(1, (max_hp - hp) * cost / max_hp)` for wood and for
  stone from the building cost table (0 when that cost is 0), and 0x4A15B0(owner, x, y, r) whether an enemy unit is
  within r tiles (squared distance < r²): **r = 30, or 15 when 0x0191DD80 != 0 (a match against computer lords)**. Then
  GCT 68. The executor (0x466260) restores full hp and charges the wood and stone *the command carries*; it does not
  check enemies. So the raw command repairs with the enemy near, and for any price it is given (live: a tower repaired
  with the enemy at 26.9 tiles for 1 wood). The SDK computes the price with the game's own function and refuses as the UI
  does. Live radius checks: in Castle Builder (siege save, an invasion walking in) refusals inside 30 tiles, accepted
  from 32; in the skirmish (0x0191DD80 = 99) an enemy soldier put 9 tiles from the tower: refused (0x4A15B0 with 15 says
  1), at 22 tiles: accepted (with 15: 0, with 30: 1). An owner-byte flip does not make a unit count as an enemy here (the
  game keeps its own per-player list, player +0xD00 / count +0x2088).
- **Sleep**: the button sends the building's *type*. 0x4660F0 toggles a byte per type at player +0x2194 (1 = asleep)
  and 0x40F750 copies it to every building of that type: the game sleeps or wakes all your buildings of that type at
  once. Sleeping workers leave (they become idle peasants). Live (SLEEP, econ save, 5 woodcutters): asleep, 0 wood in two
  months against 19 awake; woken, the workers come back from the campfire and the first load lands about 7 months
  (~5600 ticks) later, then 12 a load (108 in 16 months).
- **Workshop product**: GCT 33 sets the building's next product (+0x290); the UI only offers a weapon whose button flag
  is on (GameCore 0x01FE7E70..84: crossbows, pikes, swords, bows, spears, maces), and then notes it at player +0x10. The
  raw command does not check the flag (live: it switches the product with the crossbow flag off). Live (WORKSHOP, econ
  save): switched to crossbows, the fletcher delivered 1 crossbow and no bows in 10 months; unswitched, 1 bow and no
  crossbows (its first piece lands ~9 months after it is placed).
- **Granary food bans**: single-player only (0x0191DD80 is 0 or 99). Slots: bread 0, cheese 1, meat 2, apples 3 (good
  index - 10; each UI icon flips exactly that slot, live). The granary panel's food page (596,748) shows meat (310,693),
  cheese (385,693), bread (467,697), apples (546,695); the five plates on the main page are the rations (GCT 35, 0..4).
  The SDK also needs a granary of yours (no panel without one). Live (FOODBAN, tax-town save): banned apples are not eaten
  for two months with 34-43 in stock, unbanned 6 and 2; stock change == delivered - eaten in every month and food.
- **Good and bad things**: mappers (rotation keys change the mapper to another of the same BuildingType, size and cost;
  these are the ones the UI sends first): maypole 175 (BT 65, 25 gold), dancing_bear 324 (103, 20), small_garden 160 /
  medium_garden 166 / large_garden 169 (all BT 66, 30), statue 314 (100, 30), shrine 318 (101, 30); gallows 176 (62, 50),
  cess_pit 301 (91, 40), stocks 177 (63, 45), burning_stake 305 (92, 45), dungeon 307 (94, 40), stretching_rack 308 (95,
  45), gibbet 306 (93, 50), chopping_block 310 (97, 45), dunking_stool 311 (98, 40). Each adds 1 to the player's good
  count (+0x2130) or bad count (+0x212C); OpenSHC has those two the other way round.
- **Flags and heads on spikes** are not buildings: mappers 120-123 and 129 have size 0, and the UI places them on top of
  one of your towers or walls with GCT 69 (player, x*8, y*8, the top's height from TileMapState 0x4FFBA0(tile, player),
  kind, p5). Flags: kind = mapper - 110, p5 = the player. Heads: kind 15, p5 = a variant counter (0x01FE7C24) the UI then
  re-rolls from the *cosmetic* RNG index; the SDK sends the current counter and does not re-roll (looks only). A placed
  decoration sets bit 0x1000 in the tile layer at TileMapState +0x301C80, and the UI (and the SDK) then refuse another
  there. They cost no gold, and in 1.41 they do not change the good or bad counts (live, placed by the SDK and by the UI
  alike): they are looks, not part of the fear factor.
- **Fear factor**: level at player +0x2134, its popularity term at +0x2118. Live (FEAR, econ save, 34 people): 12 bad
  things -> level -4, popularity term -100; over 4 months wood per woodcutter 12.8 against 9.6 and apples per farmer
  4.33 against 3.0 in the run without them (same workers).

## Bench-bridge

G4 adds op 0x7F000004: call a game function inside a frame at the mailbox point, as a UI handler does (p0 address, p1
this, p2..p5 stack arguments; eax kept at "game call at"). The SDK uses it for the UI's own repair price and enemy check
and for the decoration height. Module pins were refreshed in every task.

## Open for G7 (refusal matrix)

The sleep handler 0x4660B0 sits in 24 panel layouts. `set_building_active` accepts any of your buildings of a type below
91 except the keep (the executor's own limit); whether every such type's panel shows the zz button is not mapped yet. If
some does not, the SDK allows a sleep the UI cannot do there.
