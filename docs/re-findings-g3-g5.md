# Reverse-engineering findings for G3–G5 (Crusader 1.41, SHC_3BB0A8C1)

Research only, 2026-10-28. Nothing here was tested on a running game. Every claim has a source:

- `asm 0xADDR`: the full objdump of the exe (`/root/sc.asm` on the droplet), read at that address.
- `exe 0xADDR`: bytes read from `/root/games/crusader/Stronghold Crusader.exe` with `od`. `.text`, `.rdata`
  and `.data` all map at file offset = VA - 0x400000 (`objdump -h`; `.data` is 0x5E0000 bytes of raw data
  from 0x5B6000).
- `OpenSHC path`: sourcehold/openshc at commit 74b6ced (2026-10-28), under `src/OpenSHC/`.
- **INFERRED** marks a reading I could not pin down fully. G3–G5 should check each one live before
  depending on it.

Conventions: "player p record" = `PlayerData` at `0x0115BDF8 + p*0x39F4` (DAT_GameState 0x0112B0B8 +
playerDataArray 0x30D40; `Globals/DAT_GameState.hpp`, `Game/GameStateStructures.hpp`). This matches
`PLAYER = 0x0115F7EC` for p = 1 in `bridge/real_game.py`. Field offsets below are relative to that record.
Every command executor reads its parameters from p0..p5 at 0x01997FB8. The executing player is
`0x01A275D8`; the local player is `0x01A275DC`. `serializeOrDeserializeCommandParameter` (0x004805D0) is
called as `(ptr, byteSize, …)`, so the byte sizes below come from each executor's calls.

Useful shared addresses:

| What | Address | Source |
|---|---|---|
| BuildingsState (this for building fns) | 0x00F98520; record i at 0x00F98534 + i*0x32C | bridge/real_game.py; asm 0x482003 |
| building.type / owner / uid | +0xD2 short / +0xD6 short / +0xD8 int | asm 0x482009 (`0xF9860C` = uid), init.lua |
| UnitsState | 0x01387F38 | asm 0x480EE9; `Map/Units/UnitsState.hpp` |
| TribesState | 0x01667F78; tribe i at +0x28 + i*0x334 | asm 0x535B6A; `Map/Units/TribesState.hpp` |
| MapPropertiesState | 0x01653858 | `Globals/DAT_MapPropertiesState.hpp`; asm 0x45CFA0 |
| TroopValueState | 0x01763348 | asm 0x4C1423 |
| MapAndTimeState (GameState+0x516D4) | 0x0117C78C | `Game/GameStateStructures.hpp` |
| monthChanged / weekChanged flags | 0x0117CAC4 / 0x0117CACC (GameState+0x51A0C / +0x51A14) | `Game/State/MapAndTimeState.hpp` +0x338/+0x340; asm 0x45BFA6, 0x45CCA4 |
| difficulty | 0x0117D56C (MapAndTime+0xDE0) | MapAndTimeState.hpp; asm 0x4C5C3E |
| gameOver | 0x0117D500 (MapAndTime+0xD74) | MapAndTimeState.hpp; asm 0x48665B |
| armySizeLimit | 0x0117EF5C (MapAndTime+0x27D0) | MapAndTimeState.hpp; asm 0x464F08 |
| playerIsAlive short[9] | 0x0117EF40 (MapAndTime+0x27B4) | MapAndTimeState.hpp; asm 0x4866B7 |

---

## 1. Real tax receipts and real food consumption

### Tax: `GameStateStructures::updateTaxing` 0x0045BF50

- thiscall, ecx = DAT_GameState 0x0112B0B8, no arguments, plain `ret`. Called once per game week: the tick
  calls it at 0x45CCD5 only when weekChanged (GameState+0x51A14) != 0 (asm 0x45CCA4..0x45CCD5).
- For p = 1..8 that have a keep (+0x94 > 0) and a campground (+0x1D4 > 0) (asm 0x45BF63..0x45BF75):
  - taxesSetting (+0x2188) < 3: `taxBribeMonthlyAccumulator` (+0x2144) += `calculateTaxBribeExpenseForPlayer(p,
    setting, currentPopulation(+0x2180))` (0x00459140; formula `(5-setting)*pop/2`, or 0 if gold <= 0;
    `Game/GameStateStructures/calculateTaxBribeExpenseForPlayer.cpp`) (asm 0x45BF8A..0x45BF8F).
  - setting > 3: `taxIncomeMonthlyAccumulator` (+0x2158) += `calculateTaxIncomeForPlayer(p, setting, pop)`
    (0x00459080, thiscall, 3 args) (asm 0x45BF9E..0x45BFA3). Setting 3 adds nothing.
  - On a month change only (monthChanged at GameState+0x51A0C, asm 0x45BFA6):
    - tax = accumulator/10. **Gold += tax at asm 0x45BFD9** (`add eax,[esi-0x1C7C]`, i.e.
      currentResources[15] at +0x50C), and the cumulative global `0x01A27060[p]` += tax (asm 0x45BFE2).
    - bribe = bribe accumulator/10; gold -= bribe (asm 0x45BFEC), clamped at 0 (asm 0x45BFF2).
    - `lastMonthsIncomeTax` (+0x2154) = tax (asm 0x45C00E); `lastMonthsBribeTax` (+0x2140) = bribe
      (asm 0x45C004). Both accumulators are zeroed. Field names: `Game/Player/PlayerData.hpp`.
    - `lastMonthsGold` (+0x2248) / `beforeLastMonthsGold` (+0x224A) are shifted (asm 0x45BFFD..0x45C01E),
      and `marketGold` (+0x54) is zeroed (asm 0x45C025).
- So tax gold reaches the treasury once per game month (accumulated weekly). For player 1 the clean
  per-month reading is `lastMonthsIncomeTax` at **0x01161940** (0x0115F7EC + 0x2154). It is overwritten every
  game month, so read it after each month edge.
- Do not use `0x01A27060[p]` as "tax". Market sales also add to it (ProcessBuyOrSell, asm 0x465EF0), and so
  do AI sales (asm 0x4CBFBC). It is the "gold earned" statistic that `ComputeSkMasterScore` 0x004D5780 reads
  (asm 0x4D5785).
- Recommended instrument: a 6-byte hook at **0x0045BFD9** (`01 86 84 E3 FF FF`, add eax,[esi-0x1C7C]).
  At that point edi = player and eax = the tax gold added, so it can add eax to a `tax_receipts[edi]`
  counter, replay the instruction and jump to 0x45BFDF. A second hook at 0x45BFEC (`29 86 84 E3 FF FF`) with
  eax = bribe gives `bribes_paid[edi]`. The bridge's months are task-relative 800-tick buckets, and game
  month edges fall at ticks ≡ 2 mod 800 (facts.md). A counter avoids attributing receipts to the wrong
  bucket.

### Food: `GameStateStructures::processFoodConsumption` 0x00458AD0

- thiscall, ecx = 0x0112B0B8, no arguments, `ret`. Called every tick from the second half of the tick at
  0x45CFE8, the part that is skipped while paused (asm 0x45CFE6). It returns at once when the game mode at
  0x01FE7D78 is 1 or 6 (asm 0x458AD0..0x458AE3).
- For p = 1..8 with a keep and a campground (asm 0x458B10..0x458B22), using fields from
  `Game/Player/PlayerData.hpp`:
  - If `foodTypesInStock` (+0x20A0) <= 0, then `foodTypesCurrentlyEaten` (+0x20A8) = 0 and nothing is eaten
    (asm 0x458B28..0x458B37).
  - `foodClockSpeed` (+0x20B0) = currentPopulation (+0x2180) * 3 (asm 0x458B3F..0x458B48). It is scaled by
    rationsSetting (+0x218C): 0 → 0, 1 → /2, 2 → ×1, 3 → ×3/2, 4 → ×2 (jump table 0x458D38; asm
    0x458B7F..0x458BB5).
  - `foodClock` (+0x20B4) += speed. When it exceeds 15000 (0x3A98), it is reset to 0 and the next food type in
    stock is chosen round-robin by `foodTypeToBeEatenNext` (+0x20AC: 0 bread, 1 cheese, 2 meat, 3 apples;
    counts at +0x208C..+0x2098). **Exactly one unit is eaten** with
    `BuildingsState::processResourceLoss(player, resourceType, 1, 0)` (0x0041BD70, thiscall ecx = 0x00F98520,
    4 args, `ret 0x10`, asm 0x41BDBF). resourceType is 10, 11, 12 or 13 (asm 0x458CA8..0x458D06,
    0x458D22..0x458D35).
  - `foodStorageLevel` (+0x2190) = days-of-food display (asm 0x458BBD..0x458BDC). It is not consumption.
- Recommended instrument: a hook at **0x00458D00**, where the four eat paths join (`53` push ebx;
  `B9 20 85 F9 00` mov ecx,0xF98520; 6 bytes). There ebx = player and [esp] = resourceType (10..13), already
  pushed with amount 1 and flag 0. Add 1 to `eaten[ebx][[esp]]`, replay `push ebx; mov ecx,0xF98520` and jump
  to 0x458D06. This counts only peasants eating. Other food losses (applyFoodLossPercentageToPlayer
  0x0041C240, market sales, recruiting) do not pass through this site (asm: the call at 0x458D06 is the only
  processResourceLoss call in 0x458AD0..0x458D37).

---

## 2. Demolish: GCT_DESTROY_BUILDING (29)

- Executor: `Synchrony::Commands::ClickDestroyBuilding` 0x00481F40 (address from OpenSHC
  `Synchrony/Commands.func.hpp`). It deserializes (asm 0x481F9D..0x481FEB):
  - p0: **building id**, 2 bytes, sign-extended.
  - p1: **refund percent**, 1 byte (p1 is zeroed first, so it is unsigned 0..255).
  - p2: **building uid**, 4 bytes. It must equal building+0xD8 (`0x00F9860C + id*0x32C`), or nothing happens
    (asm 0x482009..0x482015).
- What it does: it finds attached buildings of the same owner with `BuildingsState::findParticularBuilding`
  0x0041BA00 (type 0x31) and destroys them first. Then it calls
  `BuildingsState::giveBackResourceForDestroyedBuilding(id, executingPlayer, p1)` 0x00421D70 (thiscall,
  `ret 0xC`; p1 is used as a percentage, `*2/100` math at asm 0x421DD8). The refund is skipped when
  building+0x288 (0xF987BC) != 0. Finally it calls `BuildingsState::destroyBuilding(id)` 0x0041A7A0
  (asm 0x48204B..0x482180).
- **No ownership check in the executor**: only the uid is compared. The executing player gets the refund
  (asm 0x482059, 0x4820FB). The bridge must check building+0xD6 == player before queueing.
- How the UI fills it:
  - Building-panel destroy confirmation, `WallAndPitchState::confirmAndQueueDestructionCommand` 0x005118C0
    (OpenSHC `Map/WallAndPitchState/confirmAndQueueDestructionCommand.cpp`): p0 = id, **p1 = 100**,
    p2 = buildings[id].uid.
  - Map demolish tool (asm 0x438AD3..0x438B31): **p1 = 50** (0x32), p0 = hovered building id
    (0x01FE7B5C), and p2 = uid from 0xF9860C. A negative hovered id is mapped through a table at 0x01FD2290
    (asm 0x438AF3..0x438B01). The p1 = -1 branch at 0x438AC7 goes to GCT 41 (DESTROY2Unk), not 29.
- Bridge recipe: p0 = id, p1 = 100 (or 50 to match the map tool), p2 = int at 0x00F9860C + id*0x32C, then
  queueCommand(29). Like PLACE_BUILDING, it applies once ticks run (INFERRED from the executor running in
  the tick's command phase).

---

## 3. Market: GCT_BUY_OR_SELL (38) and keeping purchases out of production

### Command and action

- Executor `ClickBuyOrSell` 0x00482620: p0 = **buyOrSell** (1 byte: 0 buy, 1 sell), p1 = **resourceType**
  (1 byte, zeroed first). It calls `Actions::ProcessBuyOrSell(executingPlayer, p0, p1)` (cdecl, caller pops
  0xC) (asm 0x482661..0x4826B3).
- UI (`MenuItemActionHandler_BuildingAndStatusMenu_BuySellMenuButtonsAndHands`, 0x00467040, queue at asm
  0x4672CC): p0 = 0 or 1 (esi), p1 = `marketSelectedResourceType` (+0x28, 0x0115BE20 + p*0x39F4). The UI
  plays error messages for an empty stock or missing gold first.
- `Actions::ProcessBuyOrSell` 0x00465E60 (signature `void __cdecl (int playerID, int buyOrSell,
  ResourceType)`, OpenSHC `Synchrony/Actions.hpp`; body from asm 0x465E60..0x465F1D):
  - **Buy** (p0 = 0): price = `buyAndSalesPriceArray[res].buyPrice` (GameState+0x51F1C + res*8 = 0x0117CFD4;
    getter 0x00458890), the price of a lot of 5. If gold (+0x50C) >= price, it calls
    `BuildingsState::processResourceGain(player, res, 5)` (0x0041C310, thiscall, `ret 0xC`). Only if that
    succeeds: gold -= price and `marketGold` (+0x54) -= price. A purchase is always 5 units.
  - **Sell** (p0 = 1): requires currentResources[res] >= 0. amount = 0x00458940(p, res), which is
    stock < 5 → all of it, < 50 → 5, < 100 → 10, < 200 → 20, otherwise 50 (asm 0x458940..0x458989).
    gold += (salesPrice/5)*amount (0x0045B7F0; salesPrice at 0x0117CFD8 + res*8). The same amount is added
    to `0x01A27060[p]` and `marketGold`, then `processResourceLoss(p, res, amount, 0)`.
  - **No marketplace check** anywhere in the executor or the action. The UI gets there only from the
    marketplace panel, so the bridge must require `marketplace.id` (+0x1AC) != 0 and a tradeable resource
    (`GameStateStructures::isResourceTypeTradeable`,
    `Game/GameStateStructures/isResourceTypeTradeable.cpp`).

### Which store purchased goods go through

- `processResourceGain(player, res, amount)` 0x0041C310 picks the store with 0x0040BFD0(res) (asm
  0x41C33F):
  - store type 0x28 → it adds straight to currentResources (asm 0x41C34D);
  - 0x0B → `addResourceToArmory` 0x0041BCA0;
  - **0x13 (granary) → `BuildingsState::addResourceToGranary(res, player, amount)` 0x0041BC10** (asm 0x41C396);
  - anything else → stockpile loops that call `addResourceToStockpile` directly (asm 0x41C43A, 0x41C50B).
- `addResourceToGranary` has **exactly one caller**, processResourceGain at 0x41C396 (`grep -c "call
  0x41bc10"` = 1 in sc.asm). It deposits one unit at a time through
  `addResourceToStockpile(…, apply = 1)` at **asm 0x41BC68, return address 0x0041BC6D**.
- So bench-bridge's granary counter (hook on 0x0041BB30) **currently counts purchased food**, and every other
  processResourceGain food arrival too. processResourceGain's other callers:
  giveBackResourceForDestroyedBuilding 0x00421D70 (refunds), ProcessAllyRequestingGoods 0x004AD7C0 /
  ProcessAllyGoodsRequest 0x004ADDD0 (ally transfers), the TutorialBox handler 0x004BCEC0,
  AICState::buyGoods 0x004CC000, and WallAndPitchState::destroyWall/destroyPitch 0x00500E20/0x00500EE0
  (callers found by grep, named by nearest OpenSHC function).
- **Fix**: in the deposit stub, after `pushad` the return address is at [esp+0x20]. Skip the count when
  `[esp+0x20] == 0x0041BC6D`. That excludes every purchase, refund, transfer and gift into a granary, and
  keeps worker deliveries, which call 0x41BB30 from unit code and never through 0x41BC10. The two
  processResourceGain stockpile sites (returns 0x0041C43F and 0x0041C510) should get the same filter if
  stockpile goods are ever counted.

---

## 4. Recruiting: GCT_RECRUIT_UNIT (31)

- Executor `ClickRecruitUnit` 0x004821E0: p0 = **unitType** (1 byte), p1 = **building id** (2 bytes,
  zeroed first). It calls `Actions::ProcessRecruitUnit(executingPlayer, p0, p1)` 0x00464EF0 (cdecl, 3 args)
  (asm 0x482221..0x482273).
- `ProcessRecruitUnit` (asm 0x464EF0..0x465036):
  - Troop cap: does nothing unless `+0x3904 (count_2) + armySize (+0x53C) < armySizeLimit (0x0117EF5C)`.
  - It routes to `UnitsState::nonEuroRecruit(type, buildingID, player, 0)` 0x0052EC10 or `euroRecruit`
    0x0052E960 (both thiscall ecx = 0x01387F38, `ret 0x10`; the 4th argument 0 = really recruit, nonzero =
    check only):
    - engineer 30, laddermen 29 → engineersGuild.id (+0x1FC); tunneler 5 → tunnelersGuild.id (+0x224);
    - **monk 37 → p1** (the only type that uses p1; the UI sets it to the selected building 0x0112655C, asm
      0x466E71);
    - Arabian 70..76 → mercenaryPost.id (+0x24C);
    - everything else → euroRecruit with barracks.id (+0x15C).
- UI queue sites (all `push 0x1F`): barracks 0x00467330 and mercenary post 0x00467500 set only p0; the
  engineer/monk portraits 0x00466E7E set p0 and p1; the tunneler portrait is 0x00466FB1 (handler names from
  OpenSHC `UI::MenuItems::BuildingAndStatusMenu::*`).
- Unit type ids: OpenSHC `Map/Units/UnitType.hpp`. Recruitable ones: 22 archer, 23 crossbowman, 24 spearman,
  25 pikeman, 26 maceman, 27 swordsman, 28 knight, 29 laddermen, 30 engineer, 5 tunneler, 37 monk,
  70 Arabian archer, 71 slave, 72 slinger, 73 assassin, 74 horse archer, 75 Arabian swordsman,
  76 fire thrower. Lord is 55.
- European costs (`euroRecruit`, asm 0x52E960..0x52EBFE):
  - gold = int table at 0x00AB9114[type-22] (exe 0xAB9114): archer 12, crossbow 20, spear 8, pike 20,
    mace 20, sword 40, knight 40.
  - weapons/armour = 4 ints per type at 0x00B55260 + (type-22)*16 (exe 0xB55260); one unit of each listed
    resource is removed: archer bow (17); crossbow crossbow (18) + leather armour (23); spear spear (19);
    pike pike (20) + metal armour (24); mace mace (21) + leather (23); sword sword (22) + metal (24);
    knight sword (22) + metal (24) + **horse** (slot 4 = -1 → needs `availableHorses` +0x2252 > 0).
    Resource ids: `Game/Resources/ResourceType.hpp`.
  - It also needs an idle peasant of the player at the campfire: unit type 1, logicalState 2, owner = p;
    otherwise the fail reason is 3 (asm 0x52EA96..0x52EB14).
  - Fail reason is written to UnitsState+0x60C (`euroUnitAcquisitionFailReason`): 1 gold, 2 resource (id in
    +0x610), 3 no peasant, 4 no horse.
- Non-European gold costs (`nonEuroRecruit`, asm 0x52EC10..0x52EC8B): engineer 30, tunneler 30, laddermen 4,
  monk 10, Arabian archer 75, slave 5, slinger 12, assassin 60, horse archer 80, Arabian swordsman 80,
  fire thrower 100.
- Exploit note: gold is checked and spent inside the recruit functions, so the executor cannot overdraw.
  It never checks that the player owns the building passed in p1, though; only monks use p1.

---

## 5. Units and unit commands

### Unit array

- `UnitsState` 0x01387F38 (`Map/Units/UnitsState.hpp`):
  - +0 `maxUnitCount` = loop bound; slots run 1..maxUnitCount-1, and every game loop starts at 1 (asm
    0x535B1A..0x535B88);
  - +4 `unitCount`;
  - +0x74 `selectedUnitsBitFlags[400]` = **0x01387FAC**;
  - `units[2500]` at +0x614 = **0x0138854C**, stride **0x490**.
- Unit fields (`Map/Units/Unit.hpp`; the asm loops confirm the ones marked *):

| field | offset | notes |
|---|---|---|
| isSelected | +0x34 short | * asm 0x535B5F (UI selection flag) |
| logicalState | +0x8C short | * 2 = ULS_NORMAL (alive and active), 0 invisible/free, 3 remove, 4 transitioning (`UnitLogicState.hpp`); asm 0x535B38 |
| unitType | +0x8E short | * asm 0x52EAA7 (`Map/Units/UnitType.hpp`) |
| owner | +0x96 short | * asm 0x535B50 |
| uid | +0x98 int | * asm 0x48A992 (lord check), 0x43702A |
| ifSelectedThenPlayerID | +0xB2 short | * set by the select executor, asm 0x535C24 |
| x, y (tile) | +0xC4, +0xC6 short | READ only (OpenSHC) |
| state | +0x2C0 short | * asm 0x52EACC |
| healthPercentage | +0x2D4 short | READ |
| tribeID | +0x2D8 short | READ |
| health / maxHealth | +0x3C8 / +0x3CC int | READ |

### GCT_UNITS_SELECT (16)

- Executor `MakeUnitSelection` 0x00480E60: it serializes **400 bytes from 0x01387FAC** (the selection
  bitset) and p0 (**2 bytes = tribe id**), then calls `UnitsState::playerMakeUnitSelection(executingPlayer,
  p0)` 0x00535BC0 (asm 0x480EA5..0x480EEE).
- `playerMakeUnitSelection` marks only units with logicalState == 2, +0x2A0 == 0, **owner == executing
  player** and a set bit (`TribesState::unitIsSelectedByPlayer` 0x00522550) (asm 0x535BE1..0x535C44).
- Bit layout: unit i ↔ word[i>>4] bit (i & 15), using mask table 0x00B4D780 = 1<<n (exe 0xB4D780). That is a
  little-endian bit string, so byte i>>3 bit (i&7).
- How the UI fills it: `UnitsState::createTribeFromSelectedUnits` 0x00535B00 (asm 0x535B00..0x535BB4):
  1. clears the 400 bytes (fillMemory 0x004718C0);
  2. calls `TribesState::addUnitToSelected(i)` 0x00522520 for each own selected unit;
  3. sets `tribe = TribesState::getAvailableTribeID(localPlayer)` 0x00522720 (thiscall ecx = 0x01667F78, 1 arg,
     `ret 4`; it marks the tribe slot used);
  4. sets `[0x01667F78]` (TribesState.DAT_CurrentTribeID) = p0 = tribe, then queueCommand(16).
- Bridge recipe: zero 0x01387FAC..+400; set the bits for chosen own units; call getAvailableTribeID from the
  frame stub; store the result in p0 and in [0x01667F78]; queue 16; then use the same tribe id in 17/36.

### GCT_UNITS_MOVE (17)

- Executor `ClickMoveUnit` 0x00480F00 (asm 0x480F87..0x48103E):
  - p0 tribe (2 bytes), p1 x (2), p2 y (2), p3 (1 byte, sign-extended), p4 (1 byte, sign-extended);
  - it calls `UnitsState::giveTribeMoveInstructionHumans(p0, p1, p2, p3, p4)` 0x00537070 (`ret 0x14`);
  - that clears or sets a flag at tribe+0x218 (0x01668190 + tribe*0x334), set when p4 bit 7 is on, and calls
    `TribesState::giveTribeMoveInstruction(tribe, x, y, p3, 1, p4 & 0x7F)` 0x005263A0 (asm 0x537070..0x5370B7).
- UI: `UnitsState::giveMoveCommand(tribe, x, y, p3, p4)` 0x00536E30 fills p0..p4 in order and queues 17
  (asm 0x536E44..0x536E70). The main click (asm 0x43739E..0x4373F7) passes:
  - tribe = [0x01667F78];
  - x, y = hovered tile [0x021AEC3C], [0x021AEC40];
  - p3 = [0x01667F94] (TribesState.patrolButtonPressed, normally 0);
  - **p4 = 1**, or 0x81 for a second click on the same tile within 500 ms. INFERRED: ebp = 1 from the last
    assignment at asm 0x436C6F.
- **No owner check on the tribe id** in this executor. INFERRED risk: a bridge that passes arbitrary tribe ids
  could move enemy tribes, so it should use only tribe ids it got from its own select.

### GCT_DISBAND_AND_ATTACK_UNITS (36)

- Executor `ClickGiveUnitsInstruction` 0x00482420 (asm 0x4824A5..0x482543):
  - p0 tribe (2 bytes), p1 instruction (1 byte), p2, p3, p4 (4 bytes each);
  - it calls `UnitsState::relayTribeInstruction(p0..p4)` 0x005371E0, which jumps to TribesState 0x00527C80
    with ecx = 0x01667F78.
- Queue helpers `UnitsState::queueDisbandAndAttackCommand{2,3,4,5}Params` 0x00537100 / 0x00537130 /
  0x00537160 / 0x005371A0 write p0..p(n-1) in order and queue 36
  (`Map/Units/UnitsState/queueDisbandAndAttackCommand4Params.cpp`).
- Instruction ids: `Map/Units/UnitInstructionType.hpp` (4 attack unit, 5 attack land, 9 attack building,
  23 attack wall, 30 disband, 31 stop, …).
- UI and AI fills:
  - **Attack unit**: (tribe, 4, targetUnitId, targetUnitUid, 0), and the UI checks the uid against unit+0x98
    first (asm 0x43701C..0x437042). The target id and uid come from 0x01FE7C00/0x01FE7C04.
  - **Attack building**: (tribe, 9, buildingId, buildingUid). The AI does this at asm 0x4CF9BD..0x4CF9D4; a UI
    path at asm 0x4374D7..0x4374FF sends 36 (0x24) as the instruction with the same id/uid layout.
  - **Attack land**: a move (giveMoveCommand(tribe, x, y, 0, 0)) followed by (tribe, 5, [0x01FE7BF8],
    [0x01FE7BFC], [0x01FE7C10]) (asm 0x437557..0x4375A4).
  - **Disband**: (tribe, 30) (asm 0x446B71..0x446B7E). **Stop**: (tribe, 31) (asm 0x446BA6).

---

## 6. Scripted siege without an AI lord; reading its end and the lord's death

### The game's own mechanism: scenario invasion events

- Events live in `MapPropertiesState` 0x01653858 (`Map/MapPropertiesState.hpp`): `eventsCount` +0x5AC and
  `scenarioEvents[200]` at +0x5B0, each 0xE4 bytes (`InGameEventUnionVersion`).
- Header (`Game/ScenarioEvents/IngameEventHeader.hpp`): month +0, year +4, type +8, done +0xC (short).
- `MapPropertiesState::processSingleplayerEvents` 0x004C31A0 runs every tick (call at asm 0x45CFA5, ecx =
  0x01653858). It runs in single player unless the game mode at 0x01FE7D78 is 1 or 6 (asm 0x4C31E7..0x4C31FD).
- For each event with (year > event.year, or year == event.year and month >= event.month) and done == 0
  (asm 0x4C3650..0x4C3691), it dispatches on the type:
  - **1 = invasion** (asm 0x4C369D..0x4C36A4 → 0x4C5A47);
  - 2 = message;
  - 3 = scenario event (conditions and actions).
- Invasion body (asm 0x4C5A47..0x4C5DF0), with event fields relative to the event's own +0:
  - The invader player is **event+0x84 + 2** (OpenSHC calls this field `crusaderArabian`; asm 0x4C5AC0,
    0x4C5D74). So the attackers belong to player slot 2.., which has no keep or lord in an invasion map.
  - The wave index 0x01793A50 is advanced (1..49). `TroopValueState::initializeAttackWaveSlot(wave, point)`
    0x00518180 (thiscall ecx = 0x01763348, `ret 8`) is called with point = event+0x78. That stores
    point-1 in 0x017A9C60[wave], and 0 or out-of-range points pick a random point (asm 0x518258..0x518285).
    The wave's player byte is 0x01793C48[wave].
  - Unit counts: event+0x14 + k*4 for k = 0..23 (`IngameInvasionEventItemContent.units[24]`), scaled by
    difficulty 0x0117D56C (0 → 50 %, 1 → 100 %, 2 → 140 %, 3 → 200 %; asm 0x4C5C3E..0x4C5C7F).
  - Category k → (tribeType, unitType), from jump table 0x004C623C (exe) and the cases at asm
    0x4C5B13..0x4C5C36:
    - 0 (3, archer 22), 1 (7, xbow 23), 2 (5, spear 24), 3 (6, pike 25), 4 (9, mace 26), 5 (8, sword 27),
      6 (10, knight 28), 7 (4, ladder 29), 8 (11, engineer 30), 14 (12, monk 37), 15 (2, tunneler 5);
    - 16..22 (25..31, Arabian units 70..76);
    - siege engines 9 catapult, 10 trebuchet, 11 ram, 12 tower, 13 shield and 23 fire ballista are only
      added to counters at 0x01793C7A.. (asm 0x4C5C81..0x4C5D12), not spawned here.
  - Each category is split into groups and spawned with **`TribesState::spawnUnitsIntoNewTribe(counter,
    tribeType, x, y, player, unitType, 0, count, 0)`** 0x00523030 (thiscall ecx = 0x01667F78; signature in
    `Map/Units/TribesState.hpp`) at asm 0x4C5D8B..0x4C5D90.
  - x, y come from `signpostsMapEdge[point][j]` at 0x0117F1E4/0x0117F1E8 + (point*50 + j)*16
    (MapAndTime+0x2A58, `Game/State/MapAndTimeState.hpp`), with j cycling below
    `signpostsMapEdgeDataCounter` 0x0117EDDC.
  - The attack itself is run by TroopValueState's attack-wave logic (`updateActiveAttackWaveState` 0x0051D730,
    `decideAndExecuteTribeAttackAction` 0x0051D2B0, …), keyed by the wave slot. **No AI lord or AIC is
    involved.** INFERRED from the call graph; not watched live.
  - The map editor's "trigger invasion" button runs the same spawn immediately:
    `MapPropertiesState::spawnInvasionEventAttackWave` 0x004C13F0 (thiscall ecx = 0x01653858, no args) on the
    staging copy at MapPropertiesState+0x145E0/+0x145F0 (asm 0x4C17B6..0x4C17BB).
- **Two ways to get a fixed force at a fixed time:**
  - **(a) Author the event into the save.** Before GCT_SAVE, write one event at
    `0x01653858 + 0x5B0 + eventsCount*0xE4`: header {month, year, type = 1, done = 0}, units[k] counts,
    +0x78 = invasion point (1-based), +0x84 = invader index. Then increment eventsCount.
    - It fires at the first tick of that game month, so the timing is month-exact rather than tick-exact.
    - It needs the map to have invasion points/signposts (0x0117EDDC > 0) and a save format that keeps
      scenario events. INFERRED: .sav stores MapPropertiesState events, since custom scenarios keep their
      invasions across save/load. Check live.
  - **(b) Spawn from the bridge on a given tick.** From the tick or frame stub, reproduce the inline code:
    1. bump 0x01793A50;
    2. call `initializeAttackWaveSlot(wave, point)` and set byte 0x01793C48[wave] = player;
    3. call `spawnUnitsIntoNewTribe(…)` for each group.

    This is tick-exact and needs no save change. The risk is whether TroopValueState then drives that wave
    the same way (its per-wave arrays are reset in initializeAttackWaveSlot, asm 0x518187..0x518247). Lower-level
    spawners, if the wave AI is not wanted: `TribesState::spawnUnitsAroundLocation(1, x, y, player, unitType,
    count)` 0x00523240 (`ret 0x18`, returns the tribe id; used by `handleActivateTacticalPowers` 0x00459E40 at
    asm 0x459EEE) and `UnitsState::spawnUnit(player, color, microX, microY, height, unitType)` 0x0053E440
    (OpenSHC signature). Units from those have no attack order; give them one by calling
    relayTribeInstruction 0x005371E0 directly, since queued commands always run as the local player.
- Determinism: (a) runs inside the game's own tick. For (b), make the calls from the tick hook, not on
  paused frames, so the RNG use stays in step with the seeded tick.

### Siege end (all attackers dead)

- Ground truth: scan units 1..[0x01387F38]-1. Count owner (+0x96) == invader player, logicalState (+0x8C)
  == 2, and unitType a military type (22..30, 5, 37, 39..41, 58..61, 70..77). Zero alive after the spawn tick
  means the siege is over. Same layout as `real_game.py` uses for buildings.
- Cheaper reading: invader `armySize` (+0x53C of that player's record). Unit update routines add to it
  (e.g. asm 0x53C330, 0x54477B, 0x5459DB). INFERRED to be recounted each tick; check it against the scan
  before relying on it.
- `MapPropertiesState` also has `enemyTroopValueTotal/Surviving/Lost` (+0x145C0/+0x145C4/+0x145C8), used for
  mission scoring. Their update site was not traced.

### Lord death

- `PlayerData.lordID` (+0x21F8) and `lordUID` (+0x21FC) (`Game/Player/PlayerData.hpp`). The game's own check
  is `units[lordID].uid == lordUID` (asm 0x48A986..0x48A998, 0x48B617..0x48B629). For player 1 these are
  0x011619E4 / 0x011619E8 (0x0115F7EC + 0x21F8/+0x21FC).
- Lord dead = lordID == 0, or units[lordID].uid != lordUID, or logicalState != 2, or health (+0x3C8) <= 0
  (the last two are READ from OpenSHC field names). `lordKilledByPlayerID` (+0x2210) records the killer.
- Single-player end flag: `gameOver` 0x0117D500 (MapAndTime+0xD74). checkSkirmishGameDefeat 0x00486600 reads
  it at asm 0x48665B. INFERRED: it is set on mission defeat or victory. `playerIsAlive` short[9] at
  0x0117EF40 is written by the same function (asm 0x48667A..0x4866B7); its meaning in single player is
  unclear.

---

## Not found / not verified

- Nothing here has been checked on the live game: G1 owns the droplet's containers and ports. Every hook site
  and recipe above needs one live smoke before use.
- The `calculateTaxIncomeForPlayer` (0x00459080) formula was not decoded. It is not needed if receipts are
  read from +0x2154 or the 0x45BFD9 hook.
- Unit x/y units: OpenSHC calls +0xC4/+0xC6 "x, y" next to micro positions at +0xB6/+0xB8. That they are
  tile coordinates is INFERRED, not seen in a store path.
- TribesState 0x00527C80 (where command 36 ends up) was not read, so whether it checks the tribe's owner is
  unknown. Tried: only the executor and the queue helpers.
- How the invasion wave's units are driven after the spawn (TroopValueState 0x0051xxxx) was not traced
  instruction by instruction.
- Whether a .sav made from a skirmish or free-build start keeps scenario events (option 6a), and whether the
  bench map has invasion points (0x0117EDDC), was not checked.
- What the `spawnUnitsIntoNewTribe` "counter" (first) argument means: the scheduled path passes a per-player
  running count (asm 0x4C5D3C..0x4C5D54), but its use inside 0x00523030 was not read.
- 0x01FE7B5C (hovered building id) and 0x021AEC3C/40 (hovered tile) sit in structs OpenSHC has not mapped.
  Their meaning is inferred from use.
