# Castle defences (G5): what the 1.41 UI sends and what the game does

G5 of the SDK parity program (docs/sdk-parity-program.md). Every tuple below was recorded from the real UI with
`tools/real_smoke.py uitap --action <name>` (xdotool clicks on a slowed skirmish match, bench-bridge's queueCommand ring)
and compared with what the SDK queues for the same action. Live checks are `tools/real_smoke.py <name>`
(tools/defence_smoke.py); each compares against a counterfactual run. New commands exist only at `"sdk_level": 5`
(tasks/skirmish-ai-real-v6).

Addresses are Stronghold Crusader 1.41 (SHC_3BB0A8C1), read in `/root/sc.asm` on crusader-bench. The game command
executors are a table of dwords at 0x00B38E10 indexed by command type (GCT 68 -> 0x4844A0, GCT 45 -> 0x482BB0, ...).

## The castle menu in 1.41

The castle tab (148,748) has four pages: walls (stairs 27, low wall 46, stone wall 25, crenellated wall 26, barracks,
mercenary post, armory), towers (566,668), military buildings (603,668: engineers' guild, mangonel 210, ballista 211,
stables, tunnelers' guild, oil smelter 180) and gates (566,708: small and large stone gatehouse, drawbridge 105, dog cage
312, pitch ditch 99, killing pit 98, brazier 148, and the dig-moat (603,668) and don't-dig (603,706) buttons). The water
pot (342) is on the town tab. There is no wooden gatehouse in 1.41. The gatehouse icons open a second page with the two
orientations (186,688) and (305,688). The Delete tool is the right-hand column's (638,718).

Building types and costs come from the game: mapper -> BuildingType via 0x409370, cost row (wood, stone, iron, pitch,
gold) from BuildingsState.buildingCosts. Footprints from the size table 0x4FA550.

| Name | Mapper | BuildingType | Side | Cost |
|---|---|---|---|---|
| killing_pit | 98 | 67 | 1 | 6 wood |
| pitch ditch | 99 | 68 | 1 | 1 pitch |
| drawbridge | 105 | 49 | 5 | 10 wood |
| gatehouse / gatehouse_turned | 144 / 145 | 46 | 5 | 10 stone |
| large_gatehouse / large_gatehouse_turned | 146 / 147 | 45 | 7 | 20 stone |
| oil_smelter | 180 | 28 | 4 | 10 iron, 100 gold |
| mangonel / ballista (on a tower) | 210 / 211 | 86 / 87 | 0 | 50 gold |
| dog_cage | 312 | 99 | 3 | 10 wood, 100 gold |
| water_pot | 342 | 70 | 4 | 60 gold |
| brazier | 148 | - (a decoration, GCT 69) | 0 | - |

## UI tuples

`(type, p0..p5)`; for unit orders p0 is the tribe the selection makes, which differs by construction.

| Action | UI tuple | SDK | Notes |
|---|---|---|---|
| set_gate | closed (338,730): (45, id, 10, uid); open (391,730): (45, id, 11, uid) | set_gate(id, open) | then the UI writes player +0x4 = 10/11 |
| build gatehouse | (28, x, y, 144/145, 5, 81/80, 0), large (28, x, y, 146/147, 7, 81/80, 0) | build("gatehouse"...) | p4 81 first icon, 80 second |
| build drawbridge | (28, gx, gy+5, 105, 5, 0, 0) south of a gatehouse at (gx, gy) | build("drawbridge") | p4 = 2 * side from 0x4FA2D0 (0 south, 4 north) |
| plan_moat | (21, x, y, 2, 0x40000000, 0) at the tiles the drag crosses | plan_moat(x1, y1, x2, y2) | every 2nd-3rd tile |
| unplan_moat | (21, x, y, 2, 0x40000000, 1) | plan_moat(..., dig=False) | the don't-dig button |
| dig_moat | (36, tribe, 6, x, y, 1000) | dig_moat(ids, x, y) | diggers selected, a click on the plan |
| low_wall | (25, x1, y1, x2, y2, 46, min(2*stone - half, 250)) | build_wall(..., kind="low_wall") | |
| crenel | (25, x1, y1, x2, y2, 26, min(2*stone - half, 250)), dragged over a wall | build_wall(..., kind="crenel") | |
| delete_wall | (41, tile index, 50) | delete_wall(x, y) | walls only; nothing on pitch or a moat plan |
| pitch_ditch | (28, x, y, 99, 1, 15, 0) at every other tile of the drag | build("pitch_ditch", x, y) | |
| build brazier | (69, 1, x*8, y*8, height, 14, 0) on a wall or tower top | build("brazier", x, y) | |
| build oil_smelter | (28, x, y, 180, 4, 15, 0) | build("oil_smelter") | |
| oil_duty | (36, tribe, 15, smelter id, uid) | oil_duty(ids, smelter_id) | engineers selected, a click on the smelter |
| build killing_pit | (28, x, y, 98, 1, 15, 0) | build("killing_pit") | |
| build dog_cage | (28, x, y, 312, 3, 15, 0) | build("dog_cage") | |
| build water_pot | (28, x, y, 342, 4, 15, 0) | build("water_pot") | |
| mount mangonel | (42, (tx+2)*8+4, (ty+2)*8+4, height, 41) | build("mangonel", x, y) | (tx, ty) the tower's corner |
| mount ballista | (42, (tx+2)*8+4, (ty+2)*8+4, height, 61) | build("ballista", x, y) | |

## Gates

GCT 45's executor 0x482BB0 reads (short id, byte state, int uid) and calls 0x4654F0(player, id, state, uid): building
+0x2A3 = the request (10 close, 11 open), a timer at +0x2B8 (10: -1, 11: 600), then 0x41C570 on the gatehouse or
drawbridge it belongs to. The building's update (0x423AB7 and siblings) consumes the request (to 12) and moves the
phase at +0x2A2: 0 open, 1 closing, 2 closed, 3 opening. A close request acts only on an open gate, an open request only
on a closed one. The UI button 0x465480 (panel layout pointer 0x5FCB3C) queues it for the selected building and then
writes your player record +0x4 = the state; the SDK makes the same write with the in-frame op.

Live (GATE): a gatehouse in the south side of a closed ring of own stone wall, 7 spearmen inside: closed, none reached
a point outside in 1500 ticks; open (counterfactual), all 7 did.

## Drawbridge

The UI asks TileMapState 0x4FA2D0(x, y) for the hovered top-left tile: along each side (9 offsets per side at 0xB4AE20)
the gatehouse's 5 (large: 7) tiles must all be the same gatehouse, and the gatehouse's stored placement value (+0x102:
81 or 80, its icon) allows only two sides (81: south and north). It leaves TMS+0x554934 = 0 and TMS+0x554940 = 2 * the
side, which the UI sends as p4 (recorded: south 0, north 4; every other hovered tile refused). The SDK asks the same
function through the game-call op and sends its value; the placement probe alone (checkPlacement with variant 0) also
accepted spots the UI refuses (gatehouse + (2, 6)).

## Gatehouse orientation

The second-page icons send p4 81 and 80 instead of the 15 every other building sends. placeBuilding (0x5162FA) turns
p4 into the placement check's variant (15 -> 0, else p4/2). The 81/80 also depends on the camera rotation (0x4ED7D6:
the view's rotation 2/6 or 0/4); at the bench's fixed view the first icon is 81 and the second 80. The SDK's gatehouse in levels below 5 sends 15 (for G7: it
places, but not with the UI's tuple); level 5 sends the UI's value per orientation.

## Moat

The moat button and a drag queue GCT 21 (executor 0x4813C0 -> the map brush 0x512940, which the editor also uses):
(x, y, brush 2, 0x40000000, flag 0) for the dig plan, flag 1 for don't-dig. The UI stamps wherever the mouse crosses a
tile, so the stamps fall every 2nd or 3rd tile; the SDK stamps every other tile and the drag's last tile. A plan shows
on the map as logic bit 0x4000; the plan costs nothing. Diggers dig it with instruction 6: (36, tribe, 6, x, y, 1000);
dug tiles carry 0x40000000 (the land bit stays set; ground units do not cross it: MOAT).

Filling: the UI's hover (0x4E85E0) offers fill (click action -1, instruction 7 (x, y, 1000), 0x437229) when the tile has
the moat bit and TileMapState 0x500250(tile) finds it in its list at +0x500880; over our own dug moat the cursor was -10
(no fill). The Snake digs a moat early on its save (42 tiles by tick 6251; the Wolf plans 213), the only enemy moat
found so far; a UI fill there has not been recorded yet (the Snake's soldiers stand on it).

## Walls, crenellations, Delete

All wall kinds are GCT 25 (x1, y1, x2, y2, kind, allowance), executor 0x502F30: kind 25 sets the wall bit 0x100 and
raises the tile 90; 46 (low wall) raises it 60; 26 (crenellated) sets 0x100 | 0x200, raises it 98 (68 on a low wall,
0x4F8900) and marks alternate tiles 0x400000. The UI lays crenellations by dragging over existing walls.

The Delete tool sends GCT 41 (tile index, 50): executor 0x4826C0 refunds the percentage (halved for a low wall) through
0x421D70 and removes the wall tile (0x4F9F00); with -1 it removes a decoration instead. Over a pitch tile or a moat plan
the tool shows no cursor and sends nothing: a moat plan is removed with the don't-dig button.

## Pitch, braziers, light

A pitch ditch is a 1x1 building (mapper 99, BuildingType 68, 1 pitch) placed at every other tile of the drag. A brazier
is not a building: like G4's flags it goes on a wall or tower top with GCT 69, kind 14.

Lighting is not a click on the pitch (archers selected and a click on a pitch tile is a plain move). The map-click
dispatcher (0x437xxx) shows click action 12 when archers or Arabian archers are selected (selection counts +0x564 and
+0x5B0, 0x535560) and the mouse is over your own team's brazier within a squared distance of 0x961 (immediate at
0x4355C2) of the selection's lead unit (0x4355C8); the click queues instruction 34 with the brazier's slot in the
table at 0x01FD2290 and that slot's value (0x437098).

## Oil

The smelter has no panel buttons. Engineers selected and a click on it (click action 2) queue instruction 15 (id, uid)
(0x4370F5; the UI checks for BuildingType 28 only to pick a sound). An engineer carrying oil and a click on the ground
queue instruction 20 (x, y) (0x437684).

## Dogs

OpenSHC names GCT 74 ReleaseDogs (executor 0x484A70 -> 0x466430, which lets 4 war dogs, unit type 67, out of the
cage). No UI action in 1.41 sends it: of the 171 calls to queueCommand (0x489100, the only queue entry) none queues 74,
no panel button reachable from the layout tables does, and pressing all over the dog cage's panel (id 88) queues
nothing. The cage releases its dogs by itself: UpdateDogCage (0x4206A0) looks for an enemy unit within 0x3C of the cage
(0x53E440) and sends the dogs it holds (count +0x19A, unit ids from +0x19E) at it. A human cannot release the dogs, so
the SDK has no release_dogs (it would be a power the player lacks).

## Tower engines

The military page's mangonel or ballista icon, then a click on your square or round tower (BuildingType 77/78) on a
tower-top tile (logic 0x10000000) with no unit on it, the tower carrying no engine yet (building +0x295): the UI checks
the price with the game's 0x457B80 and queues GCT 42 at the tower's corner + 2 (0x4453A0). The executor (0x4827E0)
re-checks the price only in matches against computer lords. Each needs a crew of 2 engineers (0x533525).

## Tunnels (G3b's mystery)

checkPlacement (0x5037B0) for mapper 66 (0x5041E6) floods out from the spot with 0x49B5B0 (at most 76 steps; it does
not step onto buildings other than BuildingTypes 74-76, nor onto tiles with logic 0xB1, 0x301000 or 0x40000000) and
refuses the spot with no message unless the flood reaches a wall tile (0x100, not 0x2) or one of those towers belonging
to another team, and it skips wall tiles with logic bit 0x2. A keep's own walls carry 0x2 (the Pig's 50 wall tiles on
his save read 0x502/0x102); walls a lord builds do not. On the Pig, Snake, Saladin and Wolf saves the computer lords have
built no walls yet, so no spot reaches a wall the flood counts and every spot is refused (reason 0); the Rat's save
(skirmish-siege-v1) has 24 built wall tiles, which is why only it accepted tunnels in G3b. The SDK's dig_tunnel asks the
same check (the placement probe), so it accepts and refuses exactly as the game: TUNNEL-WHY shows it spot by spot, before
and after one of our wall lines is handed to the Pig (setup write of its wall-owner byte).

## G5b handler spike

G5b (docs/sdk-parity-program.md) read each mechanism's handler in `/root/sc.asm` before any further live try, then
checked the reading with a probe (tools/probes/g5b_*.py, not shipped smokes).

### Crenellations

The wall line check 0x5029D0 runs both in the UI's drag preview (0x43800B) and at the start of the executor 0x502F30.
For kind 26 it refuses the whole line (no message shown, reason 19 "must be placed next to an existing wall") unless
every tile has an orthogonal neighbour that is a wall without logic 0x2 (0x4F8640; keep walls carry 0x2). The executor
then skips any tile that is already a wall (unless the per-tile byte TMS+0x3290A0, set for keep and rubble tiles, is
non-zero). So 1.41's crenellated wall is a new wall line laid beside a wall: probe, 8 tiles beside a stone row ->
0x300 and 0x400300 alternately ((x + y) odd tiles are the merlons, 0x400000), height +98, 4 stone. Dragged over the wall
itself (what G5 tried) or on open ground away from walls it changes nothing and costs nothing.
Protection is in the projectile code (0x407306): a projectile over a merlon tile is stopped 20 above it, over a crenel
tile 10 above it, so the merlons catch arrows aimed at soldiers behind the crenellated line.
Wall stone is charged in quarter stones by 0x41C190(player, half-stone tiles, quarter-stone tiles, 0): a low-wall tile
costs 1/4 stone, every other kind 1/2, the remainder carried at player +0x2150 (0..3). A line is capped at
0x457E80(player, 4) = min(2 * stone - (carry != 0), 250) tiles for every kind.

### Tower engines (crew)

Nothing about the tower: the man cursor (0x43589A, click action 3) and the man order's executor (0x529A8B) need the
engine to be reachable from a selected engineer, 0x4A5320(player, region[engine tile], region[engineer tile], 1) with
region = the short at 0x01DF70D8 + 2 * tile and a unit's tile at +0xD4. A lone tower's top is its own path region, so G5's
engineers got cursor -10 and man() did nothing. With a stone wall off a tower-top row and stairs reaching the ground (6
asked for a 98-high wall; 5 built, heights 82..18) the region joins and man() (instruction 16) crews the engine (probe:
crew 2 after 1500 ticks). The tower's engine marker is building +0x2A9 (1 mangonel, 2 ballista), set by GCT 42 (0x4827E0).

### Lighting pitch

The table at 0x01FD2290 is the pitch-ditch list, not braziers: TileMapState +0x53F084, 20-byte records 1..count
(+0x552904): tile, serial, owner, x, y, ..., state (+0x10: 0 new, 1 armed, 2 lit, 3 burning, 0xFFFF burnt out), timer.
The light cursor (12, 0x43550A-0x4355C8) appears over a pitch tile of your team when archers or Arabian archers are
selected, the selection's lead stands within 3 tiles of a lit brazier (0x401A50(x, y, height) on the entity manager
0x2350300: kind 14, state 2, height within 45) and the pitch tile is within squared distance 0x961 (49 tiles) of the
lead. The click queues instruction 34 (pitch index, serial) (0x437098). The handler (0x5289A3) sets each archer's target
to the tile; they shoot a burning arrow (projectile 0x5D) without walking. A lit tile burns 20 ticks, lights its
pitch neighbours (height within 25), then burns 200 more (0x511540). G5 hovered the brazier, which is never the target.

### Pouring oil

The pot is unit +0x388 (short). An engineer on oil duty waits in state 9; the smelter's worker boils oil from pitch in
the stockpile (state 12 fetch, 13 carry, 0x6D boil; smelter oil stock at building +0x150) and, at the end of its pour
animation (0x4161F0), sets the pot of the waiting engineer who claimed the smelter's slot (+0x2B4); one oil per pot.
The pour cursor (11, 0x535680) needs only engineers selected and at least one carrying a pot. Instruction 20 (x, y)
sends them; at the target the pour (0x565BE7) clears the pot and spawns effect 8 at the tile. G5's smelter had no
pitch to boil, so no pot was ever filled.

### Water pots

A water pot (BuildingType 70) puts 3 units of type 53 beside itself (probe: they appear within 400 ticks of placing it
and stand idle, state 2). The fire-fighting code was not found statically (building types dispatch through jump
tables); its effect is measured live (WATERPOT).

### Filling a moat

The moat list (TileMapState +0x500870, 16-byte records: tile, x, y, owner byte +0xC, depth +0xD, kind +0xE 1 plan /
2 dug, claims +0xF; count at +0x53F070) keeps dug tiles, ours too, which is why 0x500250 answered there. The cursor
(0x4354AE) needs diggers selected (0x535980); a dug tile sends instruction 7, a plan tile instruction 6. The units'
work loop (0x5111D0) digs only own-team plan entries (mode 1) and fills only another team's dug entries (mode 2); each
fill step (0x5113F0) lowers the depth and at 0 sets the tile back to land (height 8, 0x40000000 cleared).

## Live checks (tools/defence_smoke.py, crusader-bench, 2026-11-07)

- GATE PASS: 7 spearmen in a closed own-wall ring with a gatehouse; closed (phase 2): 0 reached the outside point in
  1500 ticks; open: 7.
- MOAT (planning, digging, blocking) PASS: the plan cost nothing (gold, wood, stone unchanged); 4 spearmen dug a 3-tile
  gap in 600 ticks; 0 of 4 crossed it, 4 of 4 crossed the same gap without the moat. Filling not yet shown live.
- KPIT PASS: 25 pits on the ring tiles nearest a scripted invasion: 366 invader steps on pit tiles, 15000 hp lost and 7
  deaths there; without pits the same tiles saw 48 steps, no hp lost.
- TUNNEL-WHY PASS: see Tunnels; the SDK matches the game at all 24 spot checks.
- DEF-REFUSE PASS: 21 refusals the UI makes (wrong unit types, wrong buildings, no drawbridge off the gate axis, no
  engine off a tower top, no iron for a smelter, no brazier on open ground, ...) and 6 off-screen refusals.
- Walls (WALLS5 run): a stone wall line gains 90 height for half a stone a tile; a low wall 60 for about a sixth of that
  (1 stone for 6 tiles); deleting one own wall tile removed it and refunded 0 stone (50% of half a stone).

## Decided (user, 2026-11-07, "Split")

- Dogs: no UI action releases them (see Dogs), so the SDK has no release_dogs.
- Delete tool: walls only, as in 1.41; a moat plan is removed with plan_moat(dig=False), pitch cannot be deleted.

## G5b live checks (tools/defence_smoke.py, crusader-bench, 2026-11-07)

- MOUNTED PASS: two round towers east of the keep, each with a 5-tile wall off a tower-top row and stairs to the ground;
  a mangonel and a ballista put up through build(); man() accepted and crews 2 and 2; the crewed engines cycle through
  their shot states (mangonel 113, ballista 2/4/8/114) and the scripted invasion lost 14 men against 9 with the same
  engines uncrewed (crew 0, state 6 throughout). Without the wall and stairs man() is refused (the UI's -10).
- PITCH-FIRE PASS: 30 pitch ditch tiles on the ring nearest the invasion, 4 archers on a wall beside a brazier (or, as
  the game allows, beside any lit fire entity of kind 14 such as the keep's campfire): light_pitch accepted, the ditch
  went through states 2 and 3, invaders lost 7100 hp on pitch tiles; unlit, the same tiles: 0.
- MOAT-FILL PASS: a dug moat across a gap in a wall ring; fill_moat on it refused while it is ours; its moat-list entries
  handed to player 2 (setup: owner byte); fill_moat by 4 spearmen accepted, the 3 tiles land again after 600 ticks and
  4 of 4 spearmen crossed; the same enemy moat unfilled: 0 crossed.
- REPLAY-SAME (def5b): a v6 run whose signed log has a crenellated wall line and man() on a tower mangonel accepted
  replays to the same months.
- UITAP fill_moat PASS: the UI's fill click and fill_moat queue (36, tribe, 7, x, y, 1000) (fill cursor -1; it has no
  team check of its own, only the units' fill work does).
- WALLS5 PASS (now also the reply): a stone wall line 3 stone and the SDK said 3; a low wall line 1 stone and it said 1.
- CRENEL-LIVE: the crenellated wall itself works through build_wall(kind="crenel") (bits 0x300/0x400300, +98 height,
  the game's stone, equal to the SDK's reply), but no protection was measured in four designs: archers on the crenel
  tiles (6 vs 4 hits of ~1000), a row facing the wrong axis, rows in front of settled invaders (the game refuses walls
  near enemies), and crenellated rows on both sides of the archers' stone row (21322 hp lost with crenels and without).

## Open (after G5b; moved to G7 by the user's decision of 2026-11-07)

- UI taps for light_pitch (cursor 0 over the pitch tile with the archers selected on their wall) and man_mounted
  (cursor -1, never the man cursor 3, over the tower engine) were not recorded; both commands work live (PITCH-FIRE,
  MOUNTED).

- Crenellations' protection: not measured (above). The only crenel/merlon read in combat code found so far is the
  projectile landing height (0x407306); no hit or damage code reads 0x200 or 0x400000.
- Pouring oil (OIL): the pot is unit +0x388 and the smelter fills it for a waiting engineer (state 9) once it has boiled
  pitch (probe: first pot after ~1500 ticks). The UI's pour cursor (11) is in the attack-a-unit branch (0x4357FD): a
  click on an ENEMY unit within the carrier's reach, which then calls 0x537160 and enters an aiming mode (20). Tried: (1)
  instruction 20 at the invaders' middle and (2) on calm ground: the carrier stays in state 9 with his pot (the order is
  stored at +0x39C but never taken up); (3) the UI over the ground: a move; (4) the UI over one of our spearmen handed to
  player 2: still treated as ours (cursor 2/-1); (5) the UI on the invasion save: no invader came within reach in the
  window. pour_oil stays refused.
- Water pots (WATERPOT): a water pot puts 3 type-53 units beside it; a hovel ringed by 19 lit pitch tiles lost 1 hp with
  a pot and 0 without (burning pitch does not set buildings alight), so the fire-fighting effect is not measured yet.
