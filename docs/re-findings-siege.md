# Siege lifecycle (S1, parity program G1)

Live on crusader-bench, 2026-11-06, Crusader 1.41 (SHC_3BB0A8C1), skirmish save `bench-skirmish-v1` (vs the Rat).
Proof: `python3 tools/real_smoke.py siege-spike` prints `SIEGE-SPIKE PASS` (raw commands only, with a no-order
counterfactual that also moves the engine with its builders sent away). UI tuples come from bench-bridge's queueCommand ring (`ui tap at 0x...`, `real_game.ui_taps`).

## Tent command
- A human selects engineers, presses the mallet button (bottom-middle of the unit panel), picks an engine and clicks the
  map. The UI queues **PLACE_BUILDING (28)**, not GCT_SIEGE_TENT (42):
  `(28, x, y, mapper, 3, 15, tribe)`, queued at 0x44608B (the same site as any building), e.g.
  `(28, 225, 204, 190, 3, 15, 1249)`. p5 is the selected engineers' tribe id (0 for ordinary buildings).
- Mappers (OpenSHC MappersEnum, unshifted here): 190 catapult (the one probed live), 191 trebuchet?, 192 siege tower,
  193/194 the others, 358 fire ballista? All have a 3x3 footprint (size table 0x4FA550). Only 190 was placed live.
- The same raw tuple from the bridge's mailbox, with the tribe from the bridge's own select (GCT 15, 16), places the tent:
  the placement check `checkPlacement` (probe 0x7F000002) accepts the spot like any 3x3 building.
- GCT 42 is something else: its only two UI queue sites (0x445428, 0x4455EB) are building-panel code that sends
  p3 = 0x29 (41, mangonel) or 0x3D (61, ballista). It is probably the tower-mounted engines (P5).

## Gold
- The price is a building cost like any other: the PLACE_BUILDING cost gate (0x457B80) maps the mapper to a BuildingType
  (0x409370) and reads `BuildingsState.buildingCosts` (0x01124CF4 = real_game.COSTS) at that type. Mapper 190 maps to
  BT 80 (catapult): (wood, stone, iron, pitch, gold) = (0, 0, 0, 0, 150). BT 81-83 are also 150 gold (83 = siege tower,
  OpenSHC). BT 29 (the tent itself) is a 10-wood row that this path does not charge.
- The 150 gold leaves the treasury on the first tick after the command (1941 -> 1791), the same tick as a building.
- No further gold is charged when the engine spawns.

## Engine spawn
- The tent appears at once. The catapult arrives as a unit (type 39, owner 1, hp 10000) on the tent's top-left tile:
  ~300 ticks after the UI placement and 450 ticks after the raw one (the engineers first walk to the tent). It is an ordinary
  unit in the unit array (`real_game.units`), so `state()["units"]` can list it once `UNIT_NAMES` names type 39.
- It takes tribe orders like a soldier: `select([catapult id])` then GCT 36 `(tribe, 9, building id, building uid)`
  made it shoot a Rat orchard 29 tiles away (hp 100 -> 40 within 200 ticks, destroyed by tick ~2700) without moving.
  Counterfactual (same seed, no order): the orchard stayed at 100 for the same 1200 ticks.

## Crew
- After the engine spawns, the two engineers who built the tent park next to it in unit state 5 (+0x2C0).
- **Whether that is crewing is not settled.** On the same seed, with the builders sent away first (states 1/2, about
  25 tiles off), the catapult still moved 12 tiles on a raw move order (also in `siege-spike`), and it still hit an
  ordered target. Its first hit came ~900 ticks after the order instead of ~150 with the builders parked beside it; one
  run each, so that delay may be a crew effect (slower firing without crew) or noise. The parked builders did not follow
  it when it moved.
- **The UI's crew order**, read statically from 0x437143..0x437165: with engineers selected and the cursor over an own
  engine (cursor mode 3), it sends GCT 36 `(tribe, 16, unit id, unit uid)` via queueDisbandAndAttackCommand4Params. The
  next mode (0x437171..0x437199) sends `(tribe, 17, unit id, unit uid, edi)`. These match OpenSHC
  UIT_MAN_SIEGE_EQUIPMENT = 16 and UIT_EXIT_SIEGE_EQUIPMENT = 17.
- **Open: sent raw, `(tribe, 16, catapult id, uid)` had no visible effect** on:
  - fresh engineers (state 105);
  - the moved-away builders (state 2), which did not walk back.

  In the live UI, clicking the catapult with two engineers selected selected the catapult (GCT 15, 16) instead. What
  crew does in 1.41 (fire rate? range? nothing for a catapult?) and when the game accepts a man order is not settled.
  G3 should start with a focused spike: ring-record a UI man order where the cursor shows the man icon, and read the
  instruction-16 handler (relayTribeInstruction 0x5371E0 -> TribesState 0x527C80).
- **Settled in G3a:** see "Crew (G3a)" below. The raw man order did nothing because the catapult already had its full
  crew; the builders sent away stayed its crew.

## Verdict
Verdict: P3 is wrapper work.
- **Wrapper work:** the tent is PLACE_BUILDING with the engineers' tribe in p5, the price is the game's own cost
  table, the engine is a normal unit, and the existing select + GCT 36 orders drive it.
- **One focused spike, not deeper hooking:** crew. The engine moved and fired without engineers beside it in these
  runs (one each), so what crew changes is unknown; man/unman (instructions 16/17) and crew-size refusals need that spike before the parity rule
  "a crew short of the needed size does not fire" can be written.
- **Still to probe live before wrapping:** the other mappers (191-194, 358), ammo (M_MAPPER_BUY_AMMO 293), cows
  (UIT 22) and the shield/ram/tower behaviours.

## Side findings (for G2 and the bridge)
- GCT_RECRUIT_UNIT (31) with type 30 makes engineers with **no engineers' guild** (the guild id was 0). The bridge must
  check the guild (player +0x1FC), as it already checks the barracks.
- UI input is not processed on paused frames (bench-bridge returns early from them), so UI taps need time running:
  `real_smoke.ui_clock` runs real-time ticks at speed 40 with every frame drawn.

# G3a: siege engines core (parity program, 2026-11-06)
Live on crusader-bench, skirmish save `bench-skirmish-v1` at `"sdk_level": 3` (scenario `skirmish-siege-v1`). Commands:
`build_siege`, `man`, `unman`, `buy_ammo`; move, attack and attack_building take engine ids at level 3, and `state()`
lists your and enemy engines by name (yours with `ammo` for catapults and trebuchets, as their panel shows). Below level 3
none of this exists (allow_check), so v1, v2 and v3 tasks are unchanged.

## UI tuples (G3a)
Recorded with `real_smoke.py uitap --action <a>` (bench-bridge's queueCommand ring, UI sites in the exe); the SDK queues the
same tuple apart from the tribe id, which differs by construction.

| Action | UI route (1024x768, seen live) | UI tuple, queue site | SDK |
|---|---|---|---|
| build_siege catapult | engineers selected, mallet (178,742), icon (135,703) "Catapult 150", map click | (28, x, y, 190, 3, 15, tribe), 0x44608B | `build_siege(ids, "catapult", x, y)` |
| build_siege trebuchet | same, icon (178,703) "Trebuchet 150" | (28, x, y, 191, 3, 15, tribe) | `build_siege(ids, "trebuchet", x, y)` |
| build_siege battering_ram | same, icon (135,742) "Battering Ram 150" | (28, x, y, 193, 3, 15, tribe) | `build_siege(ids, "battering_ram", x, y)` |
| man | engineers selected, man cursor (green V; click action 3) over your engine that needs crew, click | (36, tribe, 16, engine id, uid), 0x537192 | `man(ids, engine_id)` |
| unman | click your engine to select it, exit cursor (three green arrows; action 4) over it, click | (36, tribe, 17, engine id, uid, 0), 0x5371DC | `unman(engine_id)` |
| buy_ammo | catapult selected, panel button (178,742) | (86, engine id), 0x4449C9 | `buy_ammo(engine_id)` |

The mallet menu's other icons: (218,703) "Siege Tower 150", (178,742) "Portable Shield 5", (218,742) "Fire ballista 150"
(G3b).

## Engines (G3a)
| Engine | Mapper | BuildingType (cost row, 0x409370) | Unit type | hp | Crew (0x5334A0) |
|---|---|---|---|---|---|
| catapult | 190 | 80 (150 gold) | 39 | 10000 | 2 |
| trebuchet | 191 | 81 (150 gold) | 40 | 12000 | 3 |
| siege tower | 192 | 82 (150 gold) | 58 | 240000 | 4 |
| battering ram | 193 | 83 (150 gold) | 59 | 150000 | 4 |
| (shield?) | 194 | 84 | ? | ? | 1 (unit 60) |
| (fire ballista?) | 358 | 54 | ? | ? | 2 (unit 77) |

- 190-193 were placed live (probe and smokes); 194 and 358 only read from the exe. OpenSHC's names were wrong again: 192
  is the siege tower, 193 the ram (the UI's ram icon queues 193).
- Gold leaves on the first tick, as for any building. The engine spawns on the tent's top-left tile ~430-580 ticks later.
  The selected engineers who built it become its crew (unit state 5 beside it). Spare engineers stay idle (a trebuchet
  from 4 engineers: 3 crew, 1 idle).
- Ammo: a catapult starts with 20 shots (unit +0x362), and each shot takes one. The panel button queues GCT 86, which runs
  0x465F20. If the player has 10 stone (stock index 4), it takes them (0x41BD70) and adds 20 shots; otherwise it does
  nothing. Both numbers are immediates there, and the game makes no engine-type check. The UI makes two checks before it
  queues (0x44495C..0x4449C4): 0x536400 counts the selected own catapults and trebuchets (types 39 and 40), and with
  under 10 stone the UI plays its refusal (0x471720) and queues nothing. The SDK refuses other engines and less than 10
  stone the same way.
- A ram ordered at a building (instruction 9) walks to it and batters it: the Rat's gatehouse fell 1000 -> 250
  (SIEGE-RAM).

## Crew (G3a)
**Handler.** relayTribeInstruction 0x5371E0 -> TribesState 0x527C80 switches on instruction - 3 (byte table 0x52A234,
jump table 0x52A1E8): instruction 16 -> 0x529A8B, 17 -> 0x529CB2.
- **16 (man).** It checks the engine's uid (p2) and asks 0x5334A0 for the crew still needed: the size by unit type minus
  crew (+0x3B4). Sizes: catapult 2, trebuchet 3, ram 4, siege tower 4, shield 1, fire ballista 2, mangonel and ballista 2.
  If 0 are needed, nothing happens. That was G1's no-op: the catapult already had its 2 builders as crew. Otherwise each
  live engineer of the tribe (type 30, +0x2A0 == 0) is sent to a free tile beside the engine (0x53D3D0), given state 101
  and instruction 16 with the engine id (+0x39C/+0x39E), and taken out of the tribe, until enough are sent.
- **17 (unman).** It checks the uid, sets the engine's state to 6 and releases every crew member in its list (+0x314,
  count +0x3B4). They get state 0x6D and are placed around the engine; the crew count becomes 0.
- **Gates.** The order path drops any order to an engine with crew 0 (0x5287F6). A catapult moves only with exactly 2
  crew, a ram or siege tower with 4, a shield with 1 and a fire ballista with 2 (0x526856). The trebuchet and the
  tower-mounted engines are exempt because they never move.
- **UI (0x4358B8..0x4359A3).** With engineers selected, hovering your engine that needs crew sets click action 3 (man
  cursor). Hovering an engine that has crew, with it selected or with engineers selected, sets action 4 (exit cursor).
  So the UI never sends man to a full engine.

**Crew is all or nothing (live).**
- After an unman, one engineer sent to a catapult that needs 2 takes the order (+0x39C = 16) but waits. Crew stays 0 for
  600 ticks, and a move order does nothing (the catapult stays at (223,202)).
- When the second engineer is sent, both board (crew 2, state 5), and the same move order then walks it 8 tiles.
- A trebuchet tent built by only 2 engineers (3 needed) spawns the trebuchet with crew 0.
- So a short crew is the same as no crew, and the game enforces it itself. The SDK makes no short-crew refusal of its
  own. `man` refuses only an engine with its full crew (the UI offers no man click there), and `build_siege` accepts any
  number of engineers.

**Measured** (`real_smoke.py crew`, 2026-11-06, seeds 1-3 per cell; prints `CREW PASS n=3 per arm`). Each engine is built
through build_siege by exactly its crew size of engineers, then one arm is applied:
- **crewed:** as built.
- **sent_away:** the builders walked ~25 tiles off with a move order.
- **unmanned:** unman.
- **short:** unman, then man with one engineer fewer than needed.

The catapult and trebuchet are then ordered at the nearest enemy building for 2400 ticks; a catapult then gets a move
order 8 tiles west. The ram is ordered at the Rat's gatehouse for 4000 ticks. Shots are the engine's own ammo used; first
shot and first hit are ticks after the order; "moved" is tiles. Per-seed values are in order of seeds 1, 2, 3.

| Engine | Arm | Crew | First shot / first hit (median) | Shots / gatehouse hp lost | Moved |
|---|---|---|---|---|---|
| catapult | crewed | 2, 2, 2 | 120, 120, 120 (120) | 18, 16, 18 (18) | 8, 0, 8 (8) |
| catapult | sent_away | 2, 2, 2 | 160, 160, 160 (160) | 18, 15, 9 (15) | 8, 0, 8 (8) |
| catapult | unmanned | 0, 0, 0 | never | 0, 0, 0 | 0, 0, 0 |
| catapult | short | 0, 0, 0 | never | 0, 0, 0 | 0, 0, 0 |
| trebuchet | crewed | 3, 3, 3 | 260, 260, 260 (260) | 2, 8, 8 (8) | (static) |
| trebuchet | sent_away | 3, 3, 3 | 260, 260, 260 (260) | 6, 6, 7 (6) | (static) |
| trebuchet | unmanned | 0, 0, 0 | never | 0, 0, 0 | (static) |
| trebuchet | short | 0, 0, 0 | never | 0, 0, 0 | (static) |
| battering_ram | crewed | 4, 4, 4 | 1750, 1750, 1750 (1750) | 500, 400, 1000 (500) | 61, 61, 61 (61) |
| battering_ram | sent_away | 4, 4, 4 | 1750, 1750, 1750 (1750) | 750, 450, 1000 (750) | 70, 61, 61 (61) |
| battering_ram | unmanned | 0, 0, 0 | never | 0, 0, 0 | 0, 0, 0 |
| battering_ram | short | 0, 0, 0 | never | 0, 0, 0 | 0, 0, 0 |

Notes on the table:
- Shot counts stop when the target falls, and accuracy is random, so they vary by seed. First shot is the clean measure.
- The catapult's 0-tile move on seed 2 happens in both of its manned arms, so it comes from that seed's path, not from
  crew.
- Hit-based numbers from target hp (G1's "~900 vs ~150 ticks", and this goal's first batch) were noise: buildings also
  lose hp to other units.

**Verdict per engine:**
- **Catapult:** crew matters, through the crew count only. With crew 0 it never shoots and does not move. That is the case
  after an unman and with a short crew, because a short crew never boards. Builders who walked away stay its crew, so it
  keeps shooting and moving; its first shot then comes 40 ticks later (160 vs 120 on every seed).
- **Trebuchet:** the same gate (crew 0: no shots). Builders walked away change nothing measurable: first shot 260 in both
  arms, and shot counts within the seed spread (8 vs 6).
- **Battering ram:** the same gate (crew 0: it never moves or batters). Builders walked away change nothing measurable:
  first hit 1750 in both arms, and the same path length.
- **For the SDK:** man, unman and a full crew are what the game checks. The game itself enforces short crews by leaving
  the engine uncrewed, so there is no extra refusal (SIEGE-REFUSE shows man with 1 of 2 engineers accepted, crew 0, the
  catapult staying put).


# G3b: siege engines, assault (parity program, 2026-11-06)
Live on crusader-bench at `"sdk_level": 3`. New commands `throw_cow`, `set_ladder`, `dig_tunnel`; `build_siege` takes
`siege_tower`, `portable_shield` and `fire_ballista`. Below level 3 none of this exists (allow_check). Tasks that offer it:
`tasks/skirmish-ai-real-v4` and `tasks-dev/trail-3-v3`.

## UI tuples (G3b)
Recorded with `real_smoke.py uitap --action <a>` (bench-bridge's queueCommand ring); the SDK queues the same tuple apart from
the tribe id.

| Action | UI route (1024x768, seen live) | UI tuple, queue site | SDK |
|---|---|---|---|
| build_siege siege_tower | engineers selected, mallet (178,742), icon (218,703), map click | (28, x, y, 192, 3, 15, tribe), 0x44608B | `build_siege(ids, "siege_tower", x, y)` |
| build_siege portable_shield | same, icon (178,742) "Portable Shield 5" | (28, x, y, 194, 3, 15, tribe) | `build_siege(ids, "portable_shield", x, y)` |
| build_siege fire_ballista | same, icon (218,742) | (28, x, y, 358, 3, 15, tribe) | `build_siege(ids, "fire_ballista", x, y)` |
| throw_cow | catapult selected, panel button "Launch Cow" (218,742, the cow count drawn on it), map click | (36, tribe, 22, x, y, 15), 0x5371DC | `throw_cow(engine_id, x, y)` |
| set_ladder | laddermen selected, ladder cursor (click action 5) over an enemy wall, click | (36, tribe, 24, wall tile index), 0x537159 | `set_ladder(ids, x, y)` |
| dig_tunnel | tunnelers selected, panel "Dig Tunnel Here" (135,742), map click | (28, x, y, 66, 3, 15, tribe), 0x44608B | `dig_tunnel(ids, x, y)` |
| siege tower to a wall | tower selected, cursor over an enemy wall (click action 6), click (probe, Pig save) | (36, tribe, 23, wall tile index), 0x537159 = attack wall | `attack_wall([tower], x, y)` |
| fire ballista at a unit | ballista selected, an enemy soldier (click action 10), click (probe, invasion save) | (36, tribe, 4, target id, uid), 0x5371DC = attack | `attack([ballista], target_id)` |

## Engines (G3b, live)
| Engine | Mapper | BuildingType (cost row) | Unit | hp | Crew | Spawn after the tent |
|---|---|---|---|---|---|---|
| siege tower | 192 | 82 (150 gold) | 58 | 240000 | 4 | ~550-580 ticks |
| portable shield | 194 | 84 (5 gold) | 60 | 10000 | 1 | ~430 |
| fire ballista | 358 | 54 (150 gold) | 77 | 10000 | 2 | ~430 |

## Mechanisms
- **Siege tower** (SIEGE-TOWER PASS). A plain move onto a wall tile is ignored. The UI order is attack wall (instruction 23):
  the tower rolls up and docks against the wall (unit state 9, beside it). Swordsmen then ordered onto that wall tile
  stand on the wall top (wall-bit tiles, height 98 against ground 8): 3 of 6 vs 0 of 6 without the tower.
- **Portable shield** (SIEGE-SHIELD PASS). Spearmen escorted into the Snake's posted archers' range (the shield one tile
  towards them) lost 46000/53000/50000 hp in 600 ticks vs 52500/59500/59500 with the shield left home (seeds 1-3); the
  shield itself is hit (hp 10000 -> 6990..8430).
- **Cows** (COW PASS). Instruction 22 is handled with 5 (attack here) at 0x528756: for catapults and trebuchets (types
  39/40) with player cows (`availableCows`, int at player +0x2278) > 0 it stays 22, otherwise it becomes a plain stone
  shot (0x52887A). Cows are a dairy farm's cattle: the farm creates unit 51 (0x416C3B) and adds 1. The throw removes one
  cow unit and the count (0x569066..0x56909A) and launches effect kind 23 (effects array 0x2350300, records of 0xE8 from
  +0x3C; kind short +2, state +0, tile x/y shorts 14/15); where it lands, carcass records (kind 22) lie. The UI's button
  (0x446ABB) arms the throw only with cows and a crewed engine; the SDK refuses without cows; the raw game fires stones.
- **Ladders** (LADDER PASS). Instruction 24 -> 0x52951B, laddermen (29) only, parameter the wall tile index. Laddermen
  carry ladders (state 103) and raise them against the wall (state 3, seen standing on screen). Climbers ordered onto
  the wall tile then stand on it (5 of 12; control 0).
- **Tunnels** (TUNNEL PASS). "Dig Tunnel Here" places a tunnel entrance, PLACE_BUILDING mapper 66 (BT 85), with the
  tunnelers' tribe; one tunneler enters (states 7/8), digs underground (state 3, ~1 tile per 50 ticks) towards the enemy
  and the tunnel collapses where it ends: the Rat's wall tile (163,220) was destroyed; in the control it stands.
  The game's placement check accepts tunnel spots on the Rat save but refuses every spot (reason 0) on the Pig, Snake,
  Saladin and Wolf saves (same map, same availability flags 66/89); cause not found. A raw tunnel command at a refused
  spot places nothing.
- **Fire ballista: blocked, for the manager.** It builds, crews and costs as in the table, and the UI's attack order on
  a soldier is the SDK's attack. But a crewed fire ballista fires bolts (effect kind 20, launched within 3 tiles of it,
  never present without a ballista) at enemies in its range by itself: on an infantry invasion the launches were
  identical with and without an order, and kills 11/11/11 vs 10/14/10. Ordered at the Pig's macemen out of its range
  (tent 36 tiles away) it killed none, vs 2 without the order. The rubric's "ordered kills more than no order" cannot
  separate an engine that fires on its own; a "no ballista" or unmanned counterfactual would. Five approaches are in the
  goal's decision journal.

## Test setups
- The Rat's early rush (tick ~2700) and the Pig's macemen at his walls kill laddermen and climbers before they climb.
  LADDER and SIEGE-TOWER use a 7-tile wall line of ours handed to player 2 through its wall-owner byte (TileMapState
  +0x2C6E50, low 3 bits = owner - 1; setup by in-frame writes, like the gold writes of other smokes): an enemy wall with no
  defenders, no stairs and no way round onto it.
- `+0x2D4` in a unit is not its height (climbers on the ground read 100); "on the wall top" is a wall-bit tile.

## Trail task choice
trail-3 over trail-7: at the start trail-3's two enemy lords hold 150 wall tiles (players 3 and 4: 75 each) against
trail-7's 50 (25 each, the keep blocks), and trail-3 has an ally. `tasks-dev/trail-3-v3` = trail-3-v2 + `"sdk_level": 3`.
