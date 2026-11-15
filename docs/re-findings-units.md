# RE findings: unit commands, guilds and recruits (SDK parity G2)

Live on crusader-bench, 2026-11-06, Stronghold Crusader 1.41 (exe sha256 3bb0a8c1…), skirmish save
bench-skirmish-v1 ("Inches Apart" vs the Rat) at 1024x768. Every tuple below was read from bench-bridge's
queueCommand ring (G1's UI-tap recorder) after an xdotool click in the real UI on a slowed match
(`tools/real_smoke.py uitap --action <name>`), and the SDK (bridge `Game`, `sdk_level` 2) queues the same tuple.
p0 is the tribe id, which `getAvailableTribeID` hands out anew for every selection (1249, 1241, ... counting down),
so it differs by construction and is not compared. Ring slots past the parameters a queue helper writes keep stale
values from the previous command (for example p4 of a 71 right after a move); only the written parameters are compared.

## Unit panel (soldiers selected)

| Button | Screen (x, y) | What it does |
|---|---|---|
| stand ground / defensive / aggressive | (135, 655) / (180, 655) / (218, 655) | queues 70 at once |
| disband (four red arrows) | (135, 703) | queues 36 instruction 30 at once |
| stop (hand) | (178, 703) | queues 36 instruction 31 at once |
| patrol (red U arrow, tooltip "Patrol") | (218, 703) | queues nothing; sets TribesState.patrolButtonPressed 0x01667F94 = 1, used by the next map click |
| attack here (bottom left; ranged soldiers) | (135, 742) | queues nothing; the next map click sends the order |

## Tuples

| Action | UI tuple (type, p0..) | Queued at | SDK |
|---|---|---|---|
| set_stance | (70, tribe, stance): 0 stand ground, 1 defensive, 2 aggressive | 0x522C0F (queueUnitStance) | `set_stance(ids, "stand_ground" \| "defensive" \| "aggressive")` |
| stop | (36, tribe, 31) | 0x53711F | `stop(ids)` |
| disband | (36, tribe, 30) | 0x53711F | `disband(ids)` |
| patrol | (17, tribe, x, y, 1, 1) for the first marker, then (71, tribe, x, y, n) per Shift+click, n = 2, 3, ... | 0x536E75 / 0x5370F2 | `patrol(ids, [[x, y], ...])` |
| waypoints | (17, tribe, x, y, -1, 1) when Shift is held from the first click, then (71, tribe, x, y, n) | 0x536E75 / 0x5370F2 | `move(ids, x, y, waypoints=[[x, y], ...])` |
| attack_ground | (17, tribe, x, y, 0, 0) then (36, tribe, 5, x, y, 15) | 0x536E75 / 0x5371DC | `attack_ground(ids, x, y)` |
| attack_wall | (36, tribe, 23, tile index) on a click with the wall cursor ([0x01FE7BE0] == 6) | 0x537159 | `attack_wall(ids, x, y)`, tile index = rowStart[y] + x |

Notes:
- Stance is per tribe: setUnitStance 0x522C20 writes the short at TribesState 0x01667F78 + 0x2E0 + tribe*0x334.
- Marker logic (click handler, asm 0x4372AF..0x437413): with Shift held ([0xF224F0]) and the marker count
  [0x01667F98] == 1, a click is a move whose p3 is patrolButtonPressed (1) or -1, and the count becomes 2; later
  Shift+clicks queue 71 with the count (queueing at 0x5370C0) and add 1; at 10 the count is set back to 9, so the 9th
  marker is replaced: at most 9 markers. A click without Shift is a plain move ((17, tribe, x, y, p3, 1) with p3 =
  patrolButtonPressed, usually 0) and sets the count to 2.
- Seen live: a plain click then Shift+clicks queue 71 markers too, but the soldiers stop at the first point and never
  walk them. Shift held from the first click (p3 = -1) walks every marker in order and stops at the last; with the
  patrol button (p3 = 1) the soldiers walk the markers and back for good (unit state 101 while patrolling). So the SDK
  sends waypoints the way that works: Shift from the first click.
- Attack here: the move goes first with p3 = p4 = 0, then instruction 5 with the tile and the value at 0x01FE7C10 (15
  in every UI tap). The spearmen's attack-here button queued nothing; the SDK takes ranged soldiers only.
- Attack wall: instruction 23 carries one value, the wall tile's index [0x021AEC48] (the hovered object), not the
  ground tile under the cursor; the click handler sends it when [0x01FE7BE0] == 6 (asm 0x4371E6: esi = 6 + 0x11).
  Other map-click instructions in the same handler, not used yet: 0x22 (34), 15, 16 (man siege equipment, G3), 17, 24
  (set ladder), 7 and 6 (with 1000), 22, 20, 35.

## Attack a unit (mvm-truth)

The r3 UI comparison was invalid: the click did not have a confirmed unit hover, so its move order cannot establish a unit-click mismatch. See the R2b evidence below.

**Supervisor-supplied executable analysis; live UI click unconfirmed.** The hover logic is at `0x4355FD..0x43584F`, the click logic at `0x43700E..0x437042`, the reference at `0x536A60`, and the jump table at `0x4378E0`/`0x4378FC`. The reference unit is selected by type priority `22, 38, 23, 70, 74, 72, 76, 77, 39, 40, 41, 61, 24, 25, 26, 27, 28, 5, 29, 30, 37, 71, 73, 75, 55, 58, 59, 60`; within a type, the smallest unit ID wins.

The squared-distance (`d2`) thresholds are 2916 for types 22, 23, 70, 74 and 77; 5625 for type 39; 7225 for types 40 and 61; 4900 for type 41; 484 for type 72; and 121 for type 76. The default branch retains its existing behavior because further checks remain unresolved. The click queues command 36 / instruction 4 only when the cursor is 10; otherwise it queues MOVE to the target tile.

## Ranged attack orders (R2b)

The supervisor's executable analysis shows that an enemy-unit click queues `(36, tribe, 4, id, uid, 0)` only for hover cursor 10; the reference unit's squared tile distance must be within its type's threshold. For archers and crossbows the threshold is 2916 (54 tiles). Otherwise the click queues move (17). In paused MVM games the bridge mirrors that distance rule; non-MVM frozen tasks retain 36/4 at every distance because applying the rule there changed skirmish results (guard 16/24 identical). Move ranged units into shooting range first, as the model reference and attack tool advise; the rule does not solve standing inside 54 tiles but outside shooting range.

In `ranged-r3-2`, the supervisor's live far-case old-bridge 36/4 attack closed 0.00 tiles in 200 ticks, while the UI click's move closed 16.50; the melee control closed 12.95. In `ranged-r4t2`, at about 43 tiles, 36/4 closed -0.50 tiles while move closed 15.32 in 200 ticks. The previously reported far-case 16.47 closure was a bridge move under the new rule, not a 36/4 attack. The live UI unit click was **not confirmed**: hover was blocked by the target's building tile, and the final fixture found no clear target.

## Buildings (G2): mapper and side from UI placements

| Building | Menu | Mapper, side | BuildingType |
|---|---|---|---|
| engineers' guild | castle > military (218, 688) | 88, 5 | 24 |
| tunnelers' guild | castle > military (520, 690) | 89, 5 | 25 |
| stables | castle > military (440, 690) | 65, 6 | 35 |
| cathedral | town (380, 690) | 97, 13 | 38 |
| apothecary | town (460, 690) | 93, 6 | 23 |

Placement tuple as for every building: (28, x, y, mapper, side, 15, 0) at 0x44608B. Costs come from the game's cost
table at the BuildingType (`real_smoke.py guilds`).

## Recruits (G2)

- Recruit command 31 (type, p1). Engineer 30 and laddermen 29 come from the engineers' guild, tunneler 5 from the
  tunnelers' guild, monk 37 from a cathedral. Gold in UnitsState::nonEuroRecruit 0x52EC10 (computed per type in its
  code): engineer 30, laddermen 4, tunneler 30, monk 10.
- UI queue sites: the engineers' guild and cathedral portraits (0x466E7E) set p0 = type and p1 = the selected building
  [0x0112655C]; the tunnelers' guild portrait (0x466FB1) sets only p0. Each first asks nonEuroRecruit in check-only
  mode (4th argument 1) and checks the army cap (0x0117EF5C). These panels are the only places the UI recruits these
  types, so without the building a human has no button: the SDK refuses. The game itself does not check (G1: engineers
  recruited with no guild).
- Knight 28 (barracks): euroRecruit needs a horse, availableHorses at player +0x2252 (fail reason 4). Stables breed
  horses: about one every 400 ticks, up to 4 per stables (live: 0 -> 4 over 2,000 ticks).
- Player record: engineers' guild id +0x1FC, tunnelers' guild id +0x224; no stables or cathedral id field (the ids
  appear only in per-type lists near +0xD12..+0xD1C).
