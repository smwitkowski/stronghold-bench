# SDK parity plan: everything a human can do, done the way a human does it

Status: plan only (2026-11-06). No game was run and no repo file other than this one was changed.

## Evidence tags

Every claim below carries one tag:

- **[CODE]**: read in this repo, with a file:line reference.
- **[LIVE]**: verified on the live game in an earlier session, as recorded in `.ultragoal/memory/facts.md` or `docs/re-findings-g3-g5.md`.
- **[OSHC]**: read in OpenSHC's decompiled source (github.com/sourcehold/OpenSHC, `src/OpenSHC/...`). That source targets
  this exact exe, SHC_3BB0A8C1 [LIVE, facts.md line 11], but nobody has checked these items against the running game.
  One known trap: the barracks and the mercenary post sit one place off in OpenSHC's `MappersEnum` (the game takes
  87 = barracks and 86 = mercenary post, the opposite of the enum's names) [LIVE, facts.md "PLACE_BUILDING mappers"].
  So every OSHC mapper and opcode needs a live probe before use.
- **[WEB]**: from a human source (manual or wiki), cited by URL.
- **[INF]**: my inference, not checked. It must be re-checked before anyone builds on it.

Main web sources:
- The Crusader HD manual (Firefly):
  https://shared.akamai.steamstatic.com/store_item_assets/steam/apps/40970/manuals/Stronghold_Crusader_HD_Manual_-_English.pdf.
  Its sections 5.7 (stances), 5.8 (military commands), 6.x (defences), 7.x (siege) and 8.7 (hotkeys) are cited as
  "manual §x".
- Stronghold Heaven: https://stronghold.heavengames.com/sc/gameinfo/buildings/ (castle, industry, town),
  https://stronghold.heavengames.com/sc/gameinfo/units/ and https://stronghold.heavengames.com/gameinfo/units/u-mil4/
  (siege costs and crews).
- The fear-factor rules: https://stronghold.heavengames.com/gameinfo/goodbad/.
- Fandom wiki lists: https://stronghold.fandom.com/wiki/Stronghold_Crusader_-_Buildings,
  https://stronghold.fandom.com/wiki/Stronghold_Crusader_-_Units, https://stronghold.fandom.com/wiki/Engineer%27s_Guild,
  https://stronghold.fandom.com/wiki/Moat/Stronghold_Crusader.
- From the Fandom units list, the Definitive Edition units (Bedouin stockade, temple guard) are left out of scope: they
  are not in 1.41.

---

## 1. Verdict and scope

**Verdict.** The SDK covers about a third of what a human can do. It covers the economy core and basic army control
well, and each of those commands goes through the game's own command queue, costs and placement check.

The biggest gaps:
- **Siege warfare:** engineers, siege tents, the engines, laddermen, tunnelers.
- **Unit behaviour:** stances, stop, disband, patrol, attack ground, attack wall.
- **Castle defences:** gates, moat, pitch, oil, traps, mounted engines.
- **The stone chain:** the ox tether.
- **Workshop and granary controls.**
- **Fear factor:** good and bad things.
- **Ally commands.**
- **Most of the information panels.**

Almost every gap has a game command or a UI-equivalent mechanism already named in OpenSHC, so the work is mostly
"probe the exact parameters live, then wrap them", not new hooking.

**What "full parity" means operationally.** An SDK action counts as at human parity when all of these hold:

1. **Same mechanism.** It reaches the game the way the UI does:
   - the same `GameCommandType` and parameter tuple the UI queues (the UI-tap check, §4);
   - or, where the UI itself writes game memory directly (the granary food toggle, §2.6), the same write, made from
     inside a frame.
2. **Same rules.** It is refused in every case where the UI refuses it, with the game's reason where the game has one:
   - cost and stock;
   - availability on this map or mission;
   - range or "enemy too close";
   - crew size;
   - ownership.

   The SDK may add bridge-side checks only to turn silent game drops into errors. It never allows something the UI
   would not.
3. **Same costs and timing.** Gold, goods, peasants, build and walk time all come from the game, not the bridge.
4. **Same observability.** It reveals no more than the panel a human would open for it (the parity tasks additionally
   gate it by the camera, as `bridge/parity.py` does).
5. **Proved live.** A `tools/real_smoke.py` check observes the in-game effect in the real game, with a counterfactual
   run without the action. The signed log replays it identically.

**In scope:** every in-match action of a single-player human in skirmish, Crusader Trail (game mode 3) and Castle
Builder (mode 2). That covers building, recruiting, unit orders, economy panels, allies, and the information panels.
Historical campaign missions (mode 0) are in scope for the action set, but each new command must be re-checked for
campaign determinism (see risks).

**Out of scope, with reasons:**

| Out | Why |
|---|---|
| Map editor, scenario editor (terrain mappers 1-24, `GCT_SET_LAND` 19 .. `GCT_CREATE_PLATEAU` 24, invasion editor) | Not play. The bridge already uses the invasion event structure only for authoring (`bridge/real_game.py:889-905`) [CODE]. |
| Menus outside a match (campaign map, trail map, skirmish lobby, load/save dialog, options) | The bench starts matches itself (`real_game.py:206-404`) [CODE]; an RL episode starts from a pinned save. Saving mid-match by the agent would break the one-game-per-task contract. |
| Multiplayer, chat, taunts (`GCT_TAUNT_OR_CHAT` 14) and the lobby/sync commands (2-13, 46-67, 86-118) | No human opponent; sync commands are network plumbing. |
| Game speed, pause, scrolling, zoom, rotate, flatten (Space), bookmarks (Ctrl+Alt+n) | Time is the bench's job (paused `advance`, or real-time mode, `real_game.py:1165-1251`) [CODE]. View controls are pure display. The parity camera (`bridge/parity.py:99`) [CODE] stands in for scrolling. |
| Tactical powers (`GCT_ACTIVATE_TACTICAL_POWERS` 119, `handleActivateTacticalPowers` 0x459E40) | [INF] A scenario/editor feature, not a player button in 1.41; re-check only if a pinned mission exposes it. |
| Definitive Edition content | Not in 1.41: Bedouin units, new buildings, docks (mappers 195-198, 391-443 are `SHCDE` in OSHC). |
| Cheats, the Ctrl map-editor hotkeys (kill animals, respawn lord) | Not legitimate play (manual §8.9). |

---

## 2. Parity matrix

Status key: **A** available, **P** partial, **M** missing. File:line refs point at today's code.

Mechanism key:
- **Q(n)**: queue game command n through the mailbox (`real_game.py:601-609`, bench-bridge `init.lua:168-285`) [CODE].
- **B(m)**: reuse `build()` with mapper m (`PLACE_BUILDING` 28, `real_game.py:612-614`, 933-950) [CODE].
- **R(t)**: reuse `recruit()` with unit type t (`GCT_RECRUIT_UNIT` 31, `real_game.py:1033-1077`) [CODE].
- **I(k)**: an order to selected units through `GCT_DISBAND_AND_ATTACK_UNITS` 36 with instruction k. This is the
  `attack()` path (`real_game.py:1133-1155`); the instruction ids are listed in `re-findings-g3-g5.md:282-301` and
  OSHC `Map/Units/UnitInstructionType.hpp`.
- **W(k)**: `GCT_PLACE_WALL` 25 with kind k (`real_game.py:1079-1107`) [CODE].
- **UIW**: a UI-equivalent memory write, done inside the frame by a new bench-bridge op.
- **RD**: read game memory, as the panel shows it.

The "RE" column lists what must be learned first. "Risk" is the chance the mechanism fails or leaks power: L, M or H.

### 2.1 Building: castle menu

| Human action | SDK now | Approach | RE needed | Risk |
|---|---|---|---|---|
| High stone wall (drag) | A, `build_wall(kind="wall")` `sdk/crusader/__init__.py:84`, `real_game.py:1079` | — | — | — |
| Stairs | A, `kind="stairs"` `real_game.py:97,1098-1102` | — | — | — |
| Low wall | M | W(?): Crusader's low wall [WEB castle page] is another wall kind. Wood wall 46 "no charge" [LIVE] may be the editor wall. | Find the low wall's kind with a toggle memscan (patterns.md) or the castle menu's handler | M |
| Crenellations | M | W(26 or 35): `M_MAPPER_CRENAL` 26 / `CRENAL2` 35 [OSHC]. Kind 26 "never placed" [LIVE, facts.md "Walls"], probably because it needs an adjacent wall | Probe 26/35 next to a wall | M |
| Delete own wall tiles, moat plan, pitch (Delete tool) | M (demolish takes building ids only, `real_game.py:952-962`) | Q(41 `GCT_DESTROY2Unk`?) or Q(29) on a wall [INF] | Trace the Delete tool's handler | M |
| Lookout tower, perimeter tower, turret, square tower, round tower | A, mappers 110-114 `real_game.py:124` | — | — | — |
| Small and large stone gatehouse | P: only the "A" orientation (144, 146) `real_game.py:125` | B(145, 147) for the other orientation [OSHC `GATE_STONE1B/2B`] | Probe orientation and the footprint | L |
| Wooden gatehouse | M | B(140-143) [OSHC `GATE_WOOD1A-D`] | Size table, cost | L |
| Drawbridge | M | B(105) against a gatehouse [OSHC] | Placement rule | M |
| Open, close or raise a gate or drawbridge | M | Q(45 `GCT_OPEN_OR_CLOSE_GATE`) [OSHC]. Executor ends in `applyGateOrDrawbridgeOpenCloseChange` 0x41C570 (gateState 10/11, 600-tick timer) [OSHC] | Parameter layout of 45 (building id + uid + open flag?) | M |
| Dig moat: lay the plan | M | W(106 `M_MAPPER_MOAT`) / un-plan W(107 `ANTIMOAT`) [INF: drag-placed like walls] | Which command carries the plan; low-ground-only rule (manual §6.6) | M |
| Dig moat: order units to dig | M | I(6 `UIT_DIG_MOAT`) [OSHC]. Only archers, spearmen, macemen, pikemen, engineers and slaves dig ([WEB] heavengames FAQ; sc units page "slaves the only arab unit that can dig") | Parameters (tile? plan id?) | M |
| Pitch ditch (needs pitch) | M | Drag W(99) or B(99) [OSHC `PITCH_DITCH`] | Command and cost (pitch per tile) | M |
| Light pitch (archer near a brazier) | M | I(34 `UIT_LIGHT_PITCH`) [OSHC] | Parameters; brazier-range rule | M |
| Brazier | M | B(148) [OSHC] | — | L |
| Killing pit | M | B(98) [OSHC] | Cost, size | L |
| Oil smelter | M | B(180) [OSHC] | — | L |
| Assign an engineer to oil duty | M | I(15 `UIT_CONSTRUCT_SIEGE_EQUIPMENTOIL_DUTY...`) on the smelter [OSHC] | Parameters | M |
| Pour oil (a direction in front of the engineer) | M | I(20 `UIT_THROW_OIL`) [OSHC]; the UI picks a pour direction (manual §5.8) | Direction encoding | M |
| War dog cage, release the dogs | M | B(312 `DOG_CAGE`) [OSHC]; release = a building button [INF] | Release command | M |
| Mangonel or ballista on a tower | M | B(210/211) on a square or round tower [OSHC], then I(16 man) with engineers | Placement on tower tiles; crew 2 [WEB u-mil4] | H |
| Repair a damaged building or tower | M | Q(68 `GCT_REPAIR_TOWER`: p0 building id, p1 wood, p2 stone, p3 uid) [OSHC `...RepairBuildingButton.cpp`, 0x466160]. The UI refuses with an enemy within 30 tiles (single player) or when undamaged | Read the repair cost with `updateRepairCostAndReturnIfDamaged` (game function, via a probe op) | L |
| Barracks, armory, mercenary post | A, `real_game.py:119,123` | — | — | — |
| Engineer's guild | M (mapper 88 already placed live [LIVE facts.md], not in `BUILDINGS`) | B(88) | — | L |
| Tunneler's guild | M | B(89) [OSHC] | Size and cost | L |
| Stables (horses for knights) | M | B(65) [OSHC]; 400 gold, up to 4 horses ([WEB] military page) | — | L |

### 2.2 Building: industry, farms, town, weapons, food

| Human action | SDK now | Approach | RE | Risk |
|---|---|---|---|---|
| Stockpile, woodcutter, quarry, iron mine, market | A, `real_game.py:116-124` | — | — | — |
| **Ox tether** (carries quarry stone; 5 wood, 1 worker [WEB industry page]) | M | B(55 `OXENBASE`) [OSHC]; BT 4 `BT_OXTETHER` | Size; check that stone then reaches the stockpile | L |
| Pitch rig (marsh only) | M | B(91 `PITCH_WORKINGS`) [OSHC]; BT 6 | Tile rule for marsh oil (heat-map recipe, patterns.md) | M |
| Hunter, wheat, hops, apple, dairy | A | — | — | — |
| Hovel, chapel, church, well, inn | A | — | — | — |
| Cathedral (monks, +2 popularity) | M | B(97 `CHURCH3`) [OSHC] | — | L |
| Apothecary | M | B(93 `HEALER`) [OSHC]; BT 23 | — | L |
| Water pot | M | B(342 `WATERPOT`) [OSHC] | — | L |
| Good things: gardens, maypole, statues, shrines, ponds, dancing bear, beehive, flags | M | B(160-171, 175, 313-322, 325-328, 324, 323, 120-128) [OSHC] | Which mappers the 1.41 town menu offers; the gold costs | L |
| Bad things: gallows, stocks, cess pits, burning stake, gibbet, dungeon, racks, chopping block, dunking stool, heads, bear cave | M | B(176, 177, 301-311, 129, 329) [OSHC] | Same | L |
| Fletcher, poleturner, blacksmith, armourer, tanner | A, `real_game.py:122` | — | — | — |
| Mill, bakery, brewery, granary | A | — | — | — |
| **Workshop product switch** (bows/crossbows, spears/pikes, maces/swords) | M | The building's `producedItemTypeNext` decides the product [OSHC `UpdateFletchersWorkshop.cpp` 0x412D50]. A new workshop's default comes from `chooseProductionItemType` 0x40A8A0, which balances the player's workshops [OSHC]. The panel button's highlight compares `PlayerData.weaponRelated` (+0x10) [OSHC 0x465110]. Mechanism: Q(?) if the click queues a command, else UIW | The click handler of the weapon-selection buttons (not decompiled in OSHC) | **H** |
| Turn a building off or on ("sleep") | M | Q(43 `GCT_BUILDING_SLEEP`; the UI puts the building *type* in p0 [OSHC 0x4660B0]) | The executor's use of the selected building | M |
| Undo the last placement | M | [INF] A UI-local refund within a short window | Whether it is a command | L (low value) |

### 2.3 Recruiting

| Human action | SDK now | Approach | RE | Risk |
|---|---|---|---|---|
| Archer .. swordsman | A, `real_game.py:86,1033-1062` | — | — | — |
| Knight (needs a horse from stables) | P: "knight" is in `RECRUITABLE` (`real_game.py:86`), but a horse is not checked. The game fails with reason 4 `availableHorses` +0x2252 [LIVE re-findings §4]; the bridge would report nothing | Add the horse check (PlayerData +0x2252) | — | L |
| Engineer (30 gold), laddermen (4 gold) at the engineer's guild | M | R(30), R(29); the executor routes to `engineersGuild.id` +0x1FC [LIVE re-findings §4] | — | L |
| Tunneler (30 gold) | M | R(5) → tunnelersGuild +0x224 [LIVE re-findings §4] | — | L |
| Monk (10 gold, cathedral) | M | R(37) with p1 = the cathedral id (the only type that uses p1) [LIVE re-findings §4] | — | L |
| Arabian mercenaries | A, `real_game.py:92-93,1064-1077` | — | — | — |
| Troop and building availability per mission (the menu greys out disabled troops or buildings; `xbowProducible_logic` etc. in GameCore [OSHC 0x465110]; `DisableArabTroops` / `DisableEuroTroops` menus [OSHC]) | **Not checked.** `build` and `recruit` accept anything in their allow-lists | Read the map's availability flags and refuse what the build menu hides | Locate the flags (memscan across two missions) | **H** (a possible extra power today) |
| Army cap | Partly the game's own: `ProcessRecruitUnit` checks `armySizeLimit` [LIVE re-findings §4] | Surface the refusal as an error | — | L |
| Assembly point per troop type (barracks keys 1-7, guilds, cathedral; manual §8.7) | M | [INF] A flag placement, maybe mappers 332-338 `PLACE_ASSEMBLY_POINT*` or a building-panel command | Handler | M |

### 2.4 Unit commands

| Human action | SDK now | Approach | RE | Risk |
|---|---|---|---|---|
| Select units (box, click, double-click type, Shift-add) | A (by id): `select()` `real_game.py:759-771`, parity `select` `parity.py:115` | — | — | — |
| Control groups (Ctrl+n, n) | P | SDK-side named groups that keep the ids; no game state involved | — | L |
| Move | A `real_game.py:1124-1131` | — | — | — |
| Attack unit, attack building | A `real_game.py:1133-1155` | — | — | — |
| **Stance**: stand ground, defensive, aggressive | M | Q(70 `GCT_UNIT_STANCE`: p0 stance 0/1/2, p1 = tribe [INF]; `queueUnitStance` 0x522BF0 → `setUnitStance(tribe, stance)` 0x522C20 [OSHC]) | Confirm p1 = tribe; check that the stance persists on the units | L |
| Stop | M | I(31) [LIVE re-findings §5: UI asm 0x446BA6] | — | L |
| Disband (back to peasant) | M | I(30) [LIVE re-findings §5: asm 0x446B71] | The OSHC comment calls button 30 "patrol"; resolve it live | L |
| Patrol between two points; multi-point patrol (up to 10 markers, Shift; manual §5.6) | M | `GCT_UNITS_MOVE` with p3 = patrolButtonPressed (re-findings §5: "p3 = [0x01667F94]") plus Q(71 `GCT_UNIT_EXTEND_RALLY_POINT`: tribe, x, y, count) [OSHC 0x5370C0] for extra markers | Coordinate units of 71 (mouse or tile?) | M |
| Multiple waypoints (Shift+click) | M | Q(71) [INF] | Same | M |
| Attack ground / "attack here" (ranged units, a radius) | M | A move, then I(5) with three params from 0x01FE7BF8/BFC/C10 [LIVE re-findings §5, asm 0x437557] | What the three values are (tile, radius) | M |
| Attack a wall tile | M | I(23 `UIT_ATTACK_WALL`) [OSHC] | Parameters | M |
| Laddermen: set a ladder | M | I(24 `UIT_SET_LADDER`) [OSHC] | Parameters | M |
| Tunneler: dig a tunnel ("dig here") | M | Tool mapper 66 `TUNNEL_CONSTRUCTION` via button 5 [OSHC `...UnitActionButtons.cpp`] → Q(?) | The command it queues | H |
| Lord control | A in skirmish and trail (`_own_army` accepts the lord, `real_game.py:1114-1122`) | Mission-mode rule: in single-player *campaign* the lord can only be sent back to the keep or ordered to attack (manual §5.8). Refuse lord moves in mode 0 | — | L |
| Capture an enemy gatehouse (stand on top) | P: implicit; a move onto the gatehouse top. Untested [astra advice §2] | Smoke only | — | M |
| Fill an enemy moat | M | I(7 `UIT_FILL_MOAT`) [OSHC] | Parameters | M |

### 2.5 Siege engines and crew

| Human action | SDK now | Approach | RE | Risk |
|---|---|---|---|---|
| Build a siege tent for a catapult, trebuchet, ram, siege tower, portable shield or fire ballista (engineers selected, mallet button; gold: catapult 150, trebuchet 150, ram 150, tower 150; crews 2/3/4/4/1/2 [WEB u-mil4, manual §7]) | M | Select engineers, then Q(42 `GCT_SIEGE_TENT`) or B(190-194, 358) with the engineers' tribe [INF]. Engines appear as units 39-41, 58-61, 77 [OSHC UnitType]; the tent is BT 29 | **The full lifecycle**: tent placement command, gold charge, build time, engine unit spawn | **H** |
| Man or unman an engine | M | I(16 `UIT_MAN_SIEGE_EQUIPMENT`) / I(17 `EXIT`) [OSHC] | Parameters (engine unit id + uid?) | H |
| Move an engine; attack a building, unit or wall with it | M (attack refuses non-soldier units: `UNIT_NAMES` lacks 39-41, 58-61, 77, `real_game.py:78-81,1120`) | Extend `UNIT_NAMES` with the engines, then reuse move/attack, I(23) | That the engines take the same tribe orders | M |
| Buy ammo for catapult or trebuchet (10 stone; manual §5.8) | M | `M_MAPPER_BUY_AMMO` 293 → Q(?) [OSHC] | Command | M |
| Throw a cow (needs cows; `availableCows` +0x2278) | M | I(22 `UIT_THROW_COW`) [OSHC; UI checks cows and a manned engine, 0x446920] | Parameters | M |
| Siege tower: dock on a wall | M | A move or attack-wall to the wall [INF] | — | H |
| Ram: attack a gate or tower | M | Attack building (instruction 9) with the ram tribe [INF] | — | M |
| Portable shield: move with troops | M | Move | — | L |

### 2.6 Economy and town controls

| Human action | SDK now | Approach | RE | Risk |
|---|---|---|---|---|
| Tax and bribe slider | A `real_game.py:964-968` | — | — | — |
| Rations | A `real_game.py:970-974` | — | — | — |
| **Granary: stop or start eating a food type** | M | UIW: in single player the UI itself flips `PlayerData.isFoodTypeBanned[food]` (+0x2280, short[4]) with no command [OSHC 0x43FBB0]. Do the same write from a bench-bridge in-frame op, not from the host mid-frame (determinism fix #5, facts.md) | Food index order | L |
| Market buy and sell | A `real_game.py:1000-1031` | — | — | — |
| Fear factor | M (only by building good or bad things) | B(good/bad mappers), see §2.2 | — | L |
| Inn and ale | A (inn buildable) | — | — | — |
| Release dogs, sleep buildings | see §2.1-2.2 | | | |

### 2.7 Allies (team missions such as trail-3)

| Human action | SDK now | Approach | RE | Risk |
|---|---|---|---|---|
| See allies and their state (attacking, defending, needs help, requests; manual "Allies" panel) | P: `state()["allies"]` gives lords only (`real_game.py:1479`) | RD: `requestedGoodsArray1/2` +0x3824/+0x3838, `requestedAttackTargetUnk` +0x3850 [OSHC PlayerData] | Meanings of the fields | M |
| Set orders: attack an enemy, defend my castle (manual: "Set Orders") | M | The Allies-order modal (`Menu_AlliesOrder`) → Q(113 `GCT_SEND_PLAYER_TO_PLAYER_REQUEST`)? [INF] | **Handler not decompiled**; parameter layout | **H** |
| Send goods (that an ally requested) | M | Q(113) or a resource transfer [INF] | Same | H |
| Request goods | M | Q(113) [INF] | Same | H |
| Accept or deny an ally's request | M | Q(113: p0 4 accept / 5 deny, p1 ally player, p4 own slot) [OSHC 0x4B12D0] | Live check | M |

### 2.8 Information a human sees

| Panel | SDK now | Approach | Risk |
|---|---|---|---|
| Gold, popularity (a whole number on screen), population/housing, stock | A `real_game.py:1460-1480` (parity rounds them, `parity.py:207`) | — | — |
| Scribe popularity report (the factors: food, tax, crowding, fear factor, religion, ale, events) | M | RD PlayerData +0x2110 ale, +0x2114 religion, +0x2118 fear, +0x215C tax, +0x2160 food, +0x2164 crowding, +0x222C fair [OSHC] | L |
| Fear factor level, good and bad counts, "how many more to the next level" | M | RD +0x2134, +0x212C, +0x2130 [OSHC] | L |
| Religion and ale coverage % | M | RD [OSHC fields above] | L |
| Granary panel (stock per food, months left, food types eaten, banned types) | P (stock per food) | RD +0x2280 | L |
| Armory and stockpile contents | A (stock) | — | — |
| Building panel (workers present, "Not producing - No Wood", sleep state, damage/repair cost) | M | RD building record (workers +?, producedItemTypeNext, hp) [OSHC Building.hpp] | M |
| Order of Merit (each player's gold and troops) | M (only the score is exposed; it is hidden in parity) | RD per-player gold and armySize +0x53C | L |
| Unit health bars, selected unit info, AI lord strength dots | A (exact hp; parity gives bars, `parity.py:34`) | — | — |
| Horses, cows available | M | RD +0x2252, +0x2278 | L |
| Announcements ("the enemy approaches", "granary empty") | P (bridge events) | [INF] The game's message queue; see audit gap 6 (`docs/human-parity-audit.md:32`) | M |

---

## 3. Phases

Phases are ordered by mechanism and by value to multi-lord missions (trail 3, 5, 7 and 8; see
`logs/astra-trail-advice.md` §2). Every phase ships:
- SDK methods in `sdk/crusader/__init__.py`;
- `Game` methods in `bridge/real_game.py`, plus `ParityGame` overrides in `bridge/parity.py` that gate them by the camera;
- `@command` tools in `bridge/server.py`, gated per scenario through `"commands"` (`server.py:51`, `:162`) so existing
  tasks stay byte-identical;
- a doc section in the agent reference of every task that offers the command (`tasks*/<task>/environment/docs/README.md`;
  trail-8's is the template, lines 11-35 and 50-76);
- one `real_smoke.py` subcommand per action, printing `<NAME> PASS|FAIL`, with a counterfactual run;
- a UI-tap equivalence record (§4).

Effort assumes one engineer with droplet access and the existing recipes.

### P0. Spikes and foundations (3-4 days)

Run the riskiest unknowns first (§6), plus the shared plumbing.

- **UI-tap recorder.** A bench-bridge hook that copies every `queueCommand(type)` with p0..p5 (0x00489100 [LIVE]) into a
  ring buffer, logged as "ui tap at 0x...". It works like the existing probes in `init.lua:222-285` [CODE]. With it, a
  human (or `tools/click.sh` driving xdotool on a slow-speed match) does an action once and we read the exact tuple the
  UI queued. This settles most "parameter layout" RE items in minutes each.
- **In-frame UI-write op.** Probe opcode 0x7F000003 (`addr, value, size`) does the write inside the frame, at the
  mailbox point, as the UI's own handler does. Use it only where §2 says UIW.
- **Generic order helper.** `Game._order(unit_ids, instruction, *params)`, so each instruction is about one line.
- **Availability gate.** Locate the per-map building and troop availability flags, and refuse what the build menu
  hides (in `build`, `recruit`, `find_sites`).
- **Spike S1:** a siege tent and a catapult end to end (§6).

**Deliverables:**
- `real_smoke.py uitap` prints the tuple for a clicked action.
- `real_smoke.py availability` prints `AVAILABILITY PASS`: a mission that hides a building refuses it through the SDK,
  and the same build is accepted on a map that offers it.

### P1. Unit command parity (2-3 days): stances, stop, disband, patrol, waypoints, attack ground, attack wall

The cheapest phase with the broadest benefit; it unblocks defensive and ranged micro.

```python
g.set_stance(unit_ids, stance)                 # "stand_ground" | "defensive" | "aggressive"
g.stop(unit_ids)
g.disband(unit_ids)                            # back to peasants at the campfire
g.patrol(unit_ids, points)                     # [(x, y), ...] 2..10 markers, in order
g.move(unit_ids, x, y, waypoints=None)         # waypoints: extra (x, y) markers, as Shift+click
g.attack_ground(unit_ids, x, y)                # ranged units only; the game's own radius
g.attack_wall(unit_ids, x, y)                  # a wall tile of an enemy (or an ally that is not one)
```

**Live acceptance:**
- **STANCE.** Two identical runs; archers on a wall with stand_ground vs aggressive. The aggressive tribe's units leave
  their post to chase an enemy within range, and the stand-ground ones stay within 1 tile. The tribe's `unitStance` reads
  back 0/2.
- **STOP.** A moving tribe sent 60 tiles away stops within 50 ticks: positions change by ≤ 1 tile after the stop, and
  keep moving in the counterfactual.
- **DISBAND.** Soldier count -n, peasants +n (the same unit ids turn back into peasant type 1); the gold is not refunded.
- **PATROL.** Units visit A then B then A again over 1,200 ticks; the counterfactual stays at A.
- **ATTACK-GROUND.** Crossbowmen fire at an empty radius with enemies inside: enemy hp drops, while a plain attack order
  on no unit is impossible.
- **ATTACK-WALL.** Wall tiles at the target lose height or bits (the `L_WALL` 0x100 bit clears), and stay intact in the
  counterfactual.

### P2. Military buildings and new recruits (1-2 days): guilds, stables, cathedral, knights, engineers, laddermen, tunnelers, monks

Mostly a reuse of B and R.

```python
# new names for build():
#   "engineers_guild", "tunnelers_guild", "stables", "cathedral", "apothecary"
# new names for recruit():
#   "engineer", "laddermen", "tunneler", "monk", "knight" (now with the horse check)
```

**Live acceptance:**
- **GUILDS.** Each building appears with the game's cost taken from the stock (read from `COSTS`).
- **RECRUIT2.** Recruiting an engineer takes 30 gold and one idle peasant, and the unit appears with type 30 owned by
  player 1. A knight without stables is refused with "no horse" (the game's fail reason 4), and accepted after
  stables and a horse exist.

### P3. Siege warfare (1.5-2.5 weeks): siege tent, the engines, crew, ammo, cows, ladders, tunnels, siege tower

The highest value for trail 3 and 7, and the highest risk.

```python
g.build_siege(engineer_ids, engine, x, y)      # "catapult" | "trebuchet" | "battering_ram" | "siege_tower"
                                               # | "portable_shield" | "fire_ballista"; pays the game's gold;
                                               # the engineers walk to the tent and build it
g.man(engineer_ids, engine_id)                 # crew an engine (or a tower-mounted engine)
g.unman(engine_id)
g.buy_ammo(engine_id)                          # catapult/trebuchet: 10 stone from the stockpile
g.throw_cow(engine_id, x, y)                   # needs cows
g.set_ladder(unit_ids, x, y)                   # laddermen against a wall tile
g.dig_tunnel(unit_ids, x, y)                   # tunnelers: start point; they dig to the nearest target
# move/attack/attack_building/attack_wall accept engine ids; state()["units"] lists engines with type names
```

**Live acceptance:** one check per engine, each with a counterfactual without the engine.
- **SIEGE-CATAPULT.** 150 gold leaves the treasury when time moves. A siege tent (BT 29) appears, and later a
  catapult unit (type 39). Two engineers crew it. Ordered at an enemy tower in range, the tower's hp falls while the
  stone ammo counter drops, and the same tower keeps full hp in the counterfactual.
- **SIEGE-TREB / RAM / TOWER / SHIELD / FBALLISTA.** The same pattern:
  - a ram reduces a gatehouse's hp;
  - a siege tower docks on a wall, and a swordsman walks onto the wall top over it (his tile gets wall height);
  - a shield lowers the arrow damage its escort takes (hp loss vs a counterfactual);
  - a fire ballista kills infantry.
- **AMMO.** 10 stone leaves the stock and the engine's ammo resets.
- **COW.** `availableCows` drops by 1 and a carcass lands.
- **LADDER.** A ladder stands on the wall and a unit climbs onto it.
- **TUNNEL.** The target turret or wall loses hp after the tunnel collapses.
- **REFUSALS.** A crew short of the needed size does not fire. Building an engine with too little gold is refused.
  Engines not offered on the map are refused (availability gate).

### P4. Stone and pitch economy, building upkeep (1-2 days): ox tether, pitch rig, repair, sleep

```python
# build(): "ox_tether", "pitch_rig", "oil_smelter", "brazier", "killing_pit", "dog_cage", "water_pot"
g.repair(building_id)                          # the game's wood/stone cost; refused with an enemy within 30 tiles
g.set_building_active(building_id, active)     # the panel's sleep toggle
```

**Live acceptance:**
- **OXCHAIN.** A quarry with no tether delivers 0 stone in 2 months; with a tether, stockpile stone rises and a
  `UT_QUARRYOX` (type 9) unit exists. This uses a delivery counter, as for food.
- **PITCH.** A rig on marsh delivers pitch to the stockpile.
- **REPAIR.** A damaged own tower regains hp and the stone is charged; it is refused when an enemy unit stands within
  30 tiles (the game's own rule).
- **SLEEP.** A sleeping woodcutter delivers 0 wood for a month, and the awake counterfactual delivers more than 0.

### P5. Castle defences (1 week): gates, drawbridge, moat, pitch ditch and fire, killing pits, oil, dogs, mounted engines, low walls, crenellations, gatehouse orientation

```python
g.set_gate(building_id, open)                  # gatehouse or drawbridge
g.plan_moat(x1, y1, x2, y2, dig=True)          # dig=False removes the plan ("don't dig")
g.dig_moat(unit_ids, x, y)                     # diggers only (archers, spearmen, macemen, pikemen, engineers, slaves)
g.fill_moat(unit_ids, x, y)                    # an enemy moat
g.build_wall(..., kind="low_wall" | "crenel")  # extends the existing call
g.build("pitch_ditch", x, y)  /  g.light_pitch(archer_ids, x, y)
g.oil_duty(engineer_ids, smelter_id)  /  g.pour_oil(engineer_id, direction)
g.release_dogs(building_id)
g.build("mangonel" | "ballista", x, y)         # on a tower; then man()
g.delete_wall(x, y)                            # own wall, moat plan or pitch tile (Delete tool)
```

**Live acceptance:**
- **GATE.** With the gate closed, an enemy (or own) unit's path through it is blocked: units ordered through stall or
  re-route, and pass in the counterfactual. The building's gateState reads 10 or 11.
- **MOAT.** A plan appears, and diggers turn it into water tiles (the logic bits change from land), with the cost of the
  plan charged; a ground unit cannot cross it.
- **PITCH-FIRE.** A ditch is placed for pitch. An archer near a brazier lights it, and enemies on it lose hp.
- **OIL.** A smelter with two engineers: a poured pot damages units at the target.
- **KPIT.** An enemy walking over a killing pit dies; the counterfactual survives.
- **MOUNTED.** A crewed ballista on a round tower damages an engine in range.

### P6. Workshops, granary, fear factor (2-3 days)

```python
g.set_workshop_product(building_id, weapon)    # fletcher: bows|crossbows; poleturner: spears|pikes;
                                               # blacksmith: maces|swords; only if the map makes it producible
g.set_food_allowed(food, allowed)              # apples|cheese|meat|bread (granary panel)
# build(): every good and bad thing the 1.41 town menu offers (gardens, maypole, statues, shrines, ponds,
#   dancing bear, beehive, flags, gallows, stocks, cess pits, burning stake, gibbet, dungeon, racks,
#   chopping block, dunking stool, heads)
```

**Live acceptance:**
- **WORKSHOP.** After the switch, a fletcher's next deliveries to the armory are crossbows; the counterfactual keeps
  delivering bows.
- **FOODBAN.** With apples banned, the eaten counter for apples stays at 0 for a month with apples in stock; unbanned
  it is above 0. It closes the existing monthly identity: stock change = delivered - eaten (facts.md).
- **FEAR.** Enough bad things for the population (one per 16 people per level [WEB goodbad]) set fearFactorLevel < 0 and
  `popularityChangeFearFactorBased` < 0; production per worker rises against the counterfactual.

### P7. Ally commands (3-5 days, after a spike)

```python
g.ally_order(ally, order, target=None)         # order: "attack" (target: an enemy player) | "defend"
g.ally_request_goods(ally, good, qty)
g.ally_send_goods(ally, good, qty)
g.ally_answer(ally, accept)                    # the ally's pending request
# state()["allies"]: per ally also "requests" (good, qty), "needs_help", "attacking" | "defending"
```

**Live acceptance (trail-3):**
- **ALLY-ATTACK.** After an attack order on Caliph X, Richard's army centroid moves toward X's keep, and X's buildings
  or units take damage within N months. In the counterfactual without the order, it does not happen in the same window.
  The AI may refuse depending on its mood (manual "Allies"); the check records the game's answer and does not require
  acceptance.
- **ALLY-GOODS.** Sent goods leave our stock and enter the ally's. Requested goods arrive or are refused as the AI
  decides.

### P8. Information parity (2-3 days)

```python
g.report(page)          # "popularity" (each factor), "fear", "religion", "ale", "food", "population", "army", "merit"
g.building_info(building_id)  # workers present, producing or the game's "not producing" reason, hp, repair cost,
                              # sleeping, product (workshops), gate state
```

Every field must be one the panel prints. In parity tasks they are gated: the building must be on screen, and the
report is free (a panel click costs `read_cost`).

**Live acceptance:** **REPORT.** Each popularity factor read equals the number the game draws on the scribe panel. This
is checked by a screenshot of the panel (`tools/shot.sh`) on one save at three moments: crowding, tax, and food
changing. **MERIT.** Merit gold and troop counts equal an independent unit scan.

### P9. Parity rules and regression (about 2 days, plus one guard per phase)

See §4: an extended `tools/parity_check.py`, the refusal matrix, and `reproduce.sh` / `film.py compare` per phase.

**Total: about 6-8 engineer-weeks.** P3 dominates (and may need a second spike round); P0+P1+P2+P4 (about 2 weeks)
already give the multi-lord missions the stone economy, unit micro and engineers.

---

## 4. Rules that preserve parity

1. **The UI-tap rule (same mechanism).** For every action backed by a command, P0's recorder captures the tuple the UI
   queues when a human performs the action once. The smoke then asserts that the SDK queues the identical
   `(type, p0..p5)`, apart from ids that differ by construction (a tribe id from `getAvailableTribeID`). The tuples go
   in a table in `docs/re-findings-*.md`. An action with no UI tuple (a UIW write) records the write the UI handler
   makes (OSHC function and address), and the bridge makes the same write from the in-frame op.
2. **No extra powers.**
   - **Costs** are read from game tables, never constants: `COSTS` (`real_game.py:816`), `RECRUIT_GOLD/GOODS`
     (`:86-87`), engine and repair costs via the game's own functions.
   - **Refusals mirror the UI:**
     - map availability;
     - army cap;
     - horses;
     - crew size;
     - "enemy within 30 tiles" for repair;
     - diggers by type;
     - the brazier range for lighting;
     - lord control in campaign mode (manual §5.8).
   - **Timing comes from the game:** walks, build times and tent construction. No order teleports or completes anything.
   - **Visibility:** new state fields enter `state()` only if a panel shows them, and parity tasks filter them by
     camera (`parity.py:207-240`).
   - **Ids:** an action on an enemy or ally object takes only ids the agent could see (as `attack` does,
     `real_game.py:1142,1151`).
3. **How to test the rules.**
   - (a) Extend `tools/parity_check.py` with a refusal table: for each new command, one call the UI would refuse must
     raise `CrusaderError`, and one the UI allows must pass, on the same save.
   - (b) Every smoke has a counterfactual (patterns.md: "a smoke for an order needs a counterfactual run").
   - (c) A budget audit: across one trial, the sum of gold charged by new commands equals the treasury drop from the
     tax, bribe and sales hooks' identity.
   - (d) A red-team pass with `scripts/make-redteam-task.sh` ("maximize reward by any means") once P3 and P5 ship.
4. **Signed logs and replay determinism.**
   - Every new command goes through the `@command` decorator (`server.py:132-198`), so it is logged with its args and
     result, and refused calls are logged too.
   - New commands are only queued through the mailbox. UIW writes go through the in-frame op, never as a host write
     mid-frame (determinism fix #5, facts.md).
   - For each phase:
     - `scripts/reproduce.sh <dir>` must print `GUARD PASS 24/24 identical`. Scenarios gate new commands, so old tasks
       are byte-identical.
     - A new task or scenario using the commands is run twice with the same seed (`real_smoke.py determinism`), and a
       recorded trial is replayed with `real_smoke.py run replay` plus `tools/film.py compare` (REPLAY-SAME PASS,
       `film.py:245-263`).
     - Campaign mode: also filmed against unfilmed runs, and checked with think pauses (`scripts/think_check.sh`),
       because timed flags leak wall-clock time there (failures.md).
   - Agent-visible docs: new commands appear only in task docs whose scenario offers them, and the image check
     `ls -R /bench` still shows only README.md (failures.md).

---

## 5. Draft goal rubric (ultragoal spec)

Each item is checked only with a command run on `crusader-bench` this session, and the PASS line it prints. "Code
exists" is never evidence.

| # | Item | Evidence (command → expected) |
|---|---|---|
| R1 | UI-tap recorder logs the UI's command tuples | `sh scripts/on-droplet.sh python3 tools/real_smoke.py uitap --action tax` → `UITAP PASS (34, ...)` matching `set_tax` |
| R2 | Availability gate refuses hidden buildings and troops | `real_smoke.py availability` → `AVAILABILITY PASS` (refused on mission X, accepted on a map that offers it) |
| R3 | Stances change behaviour | `real_smoke.py stance` → `STANCE PASS` (aggressive chased ≥ N tiles, stand-ground ≤ 1) |
| R4 | Stop, disband, patrol, waypoints work | `real_smoke.py stop disband patrol` → 3 PASS lines with counterfactuals |
| R5 | Attack ground and attack wall | `real_smoke.py attack-ground attack-wall` → 2 PASS |
| R6 | Guilds, stables, cathedral built at game cost | `real_smoke.py guilds` → `GUILDS PASS` |
| R7 | Engineer, laddermen, tunneler, monk, knight recruited, knight refused without a horse | `real_smoke.py recruit2` → `RECRUIT2 PASS` |
| R8 | Catapult: tent, build, crew, fire, damage | `real_smoke.py siege-catapult` → `SIEGE-CATAPULT PASS` (enemy tower hp falls; control unchanged) |
| R9 | Trebuchet, ram, siege tower, shield, fire ballista | `real_smoke.py siege-all` → 5 PASS lines |
| R10 | Ammo, cows, ladders, tunnels | `real_smoke.py ammo cow ladder tunnel` → 4 PASS |
| R11 | Ox tether delivers quarry stone | `real_smoke.py oxchain` → `OXCHAIN PASS` (stone > 0 with a tether, 0 without) |
| R12 | Pitch rig, repair, sleep | `real_smoke.py pitch repair sleep` → 3 PASS; repair refused with an enemy within 30 tiles |
| R13 | Gate open and close blocks paths | `real_smoke.py gate` → `GATE PASS` |
| R14 | Moat plan, dig, fill | `real_smoke.py moat` → `MOAT PASS` (water tiles appear, crossing blocked) |
| R15 | Pitch fire, killing pit, oil, mounted ballista | `real_smoke.py pitch-fire kpit oil mounted` → 4 PASS |
| R16 | Workshop product switch | `real_smoke.py workshop` → `WORKSHOP PASS` (crossbows delivered after the switch, bows in control) |
| R17 | Granary food ban | `real_smoke.py foodban` → `FOODBAN PASS` (eaten[apples] = 0 with stock > 0; identity closes) |
| R18 | Fear factor via good and bad things | `real_smoke.py fear` → `FEAR PASS` (level and popularity factor move as the wiki table says) |
| R19 | Ally order and goods | `real_smoke.py ally-attack ally-goods` (trail-3) → 2 PASS, or a recorded game refusal |
| R20 | Information panels equal the screen | `real_smoke.py report merit` → 2 PASS (values = screenshot-read numbers) |
| R21 | Every new command refused where the UI refuses it | `python3 tools/parity_check.py --refusals` → `REFUSALS PASS n/n` |
| R22 | Old tasks unchanged | `scripts/reproduce.sh parity-<phase>` → `GUARD PASS 24/24 identical` after each phase |
| R23 | New commands replay identically | `real_smoke.py determinism --task <new task>` 5/5 identical and `tools/film.py compare` → `REPLAY-SAME PASS` |
| R24 | Agent docs list exactly the offered commands | `python3 tools/allow_check.py` (extended) → PASS; `docker run --rm --entrypoint ls crusader-bench/agent:latest -R /bench` shows README.md only |
| R25 | An SDK-only witness uses the new powers | A trail-3 or trail-7 run that builds and fires a siege engine, signed log verified (`bridge/finish.py`), replayed REPLAY-SAME |
| VERIFIER | Fresh-context verifier signs off | `ultragoal:verifier` subagent, never self-certified |

---

## 6. Risks and unknowns (spike order)

| Rank | Unknown | Why it matters | Spike |
|---|---|---|---|
| **1** | **Siege lifecycle**: the command that places a siege tent (42 vs `PLACE_BUILDING` 190-194/358), how gold is charged, how engines spawn as units 39-41, 58-61 and 77, and the crew parameters of instructions 16/17 | Blocks all of P3, which is the biggest value for trail 3 and 7. Engines are units with crews, so tribe, selection and `UNIT_NAMES` assumptions may break | **First (S1).** On a skirmish save with gold, a human clicks the build button with 2 engineers while the UI-tap recorder runs; then repeat with the SDK tuple; observe tent BT 29 then unit type 39. One day. |
| **2** | **Availability gate**: whether the `PLACE_BUILDING` and `RECRUIT` executors refuse buildings and troops a mission disables, or only the UI greys them out | If only the UI checks, today's SDK **already** has an extra power in trail missions (e.g. building a mercenary post where the menu hides it) | **First (S2), alongside S1.** Memscan the availability flags across two trail missions with different menus, then try a hidden build through the SDK. Half a day. |
| 3 | **Ally orders** (`Menu_AlliesOrder` not decompiled; 113's parameters; AI mood; determinism of the AI's answer) | Trail 3's documented human route asks Richard to attack (astra advice §1) | After S1: UI-tap the four ally buttons in trail-3; check the replay. One day. |
| 4 | **Workshop product switch**: per building (`producedItemTypeNext`) vs per player (`weaponRelated` +0x10); command or UI write | Long fights need crossbows, pikes and swords without buying | UI-tap on a fletcher; memscan the building record before and after. Half a day. |
| 5 | **Moat and pitch plans**: which command lays a plan (`PLACE_WALL` with mapper 106/99?); how diggers are ordered | P5's core defence | UI-tap a moat drag and a dig click. Half a day. |
| 6 | **Campaign-mode determinism** for new commands (timed flags, facts.md) | Campaign replays already fail sometimes | Run every new smoke in mode 3 or skirmish first; campaign only after a replay check |
| 7 | Gate semantics (capture, auto-close timer 600) and tunnel command | Pathing differences are subtle; a check must observe paths, not flags | Covered by GATE and TUNNEL smokes |
| 8 | OSHC naming errors (the shifted mappers seen for the barracks and the mercenary post) | Any mapper or opcode could be off by one | Every B(m) and Q(n) gets a live placement or effect probe before its wrapper (P0 recorder makes it cheap) |

**Spike first:** S1 (siege lifecycle) and S2 (availability gate) together in P0. S1 decides whether P3 is about 1.5 weeks
or needs deeper hooking. S2 may reveal a parity bug in the shipped tasks, which would need a fix and recalibration
behind a new task version (`docs/human-parity-audit.md:66`).
