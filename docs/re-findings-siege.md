# Siege lifecycle (S1, parity program G1)

Live on crusader-bench, 2026-11-06, Crusader 1.41 (SHC_3BB0A8C1), skirmish save `bench-skirmish-v1` (vs the Rat).
Proof: `python3 tools/real_smoke.py siege-spike` prints `SIEGE-SPIKE PASS` (raw commands only, with a no-order
counterfactual). UI tuples come from bench-bridge's queueCommand ring (`ui tap at 0x...`, `real_game.ui_taps`).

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
- The engineers who build the tent crew the engine themselves: both builders stand next to it with unit state
  (+0x2C0) 5 from the moment it spawns. No separate crew command is needed for a fresh engine, as for a human.
- The UI's crew order (static read, 0x437143..0x437165): with engineers selected and the cursor over an own engine
  (cursor mode 3), GCT 36 `(tribe, 16, unit id, unit uid)` via queueDisbandAndAttackCommand4Params; the next mode
  (0x437171..0x437199) sends `(tribe, 17, unit id, unit uid, edi)`. These match OpenSHC UIT_MAN_SIEGE_EQUIPMENT = 16 and
  UIT_EXIT_SIEGE_EQUIPMENT = 17.
- Open: sent raw, `(tribe, 16, catapult id, uid)` had no visible effect, both on two fresh engineers (state 105 at the
  campfire) and on the original builders after they had been moved away (state 2). In the live UI, clicking the
  catapult with two engineers selected selected the catapult (GCT 15, 16) instead. And with its builders moved away, an
  ordered catapult still hit the target, only later (first hit ~900 ticks after the order instead of ~150). So what a
  crew does, and when the game accepts a man order, is not settled. A focused probe of the instruction-16 handler
  (relayTribeInstruction 0x5371E0 -> TribesState 0x527C80) is the first step of G3.

## Verdict
Verdict: P3 is wrapper work.
- **Wrapper work:** the tent is PLACE_BUILDING with the engineers' tribe in p5, the price is the game's own cost
  table, the engine is a normal unit, and the existing select + GCT 36 orders drive it.
- **One focused spike, not deeper hooking:** man/unman (instructions 16/17) and crew-size semantics. G3 should start
  with a ring-recorded UI man order on an engine that has lost its crew.
- **Still to probe live before wrapping:** the other mappers (191-194, 358), ammo (M_MAPPER_BUY_AMMO 293), cows
  (UIT 22) and the shield/ram/tower behaviours.

## Side findings (for G2 and the bridge)
- GCT_RECRUIT_UNIT (31) with type 30 makes engineers with **no engineers' guild** (the guild id was 0). The bridge must
  check the guild (player +0x1FC), as it already checks the barracks.
- UI input is not processed on paused frames (bench-bridge returns early from them), so UI taps need time running:
  `real_smoke.ui_clock` runs real-time ticks at speed 40 with every frame drawn.
