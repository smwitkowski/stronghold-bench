# Building and troop availability per map (S2, parity program G1)

Live on crusader-bench, 2026-11-06, Crusader 1.41 (SHC_3BB0A8C1). Proof: `python3 tools/real_smoke.py availability`
prints `AVAILABILITY PASS`; `availability --replay` prints `REPLAY-SAME PASS`.

## Answer
**The game does not refuse buildings or troops a map's menu hides. Only the UI hides them, so the SDK must refuse them.**
- Live probe on campaign-1 (`bench-campaign1-v1`): raw PLACE_BUILDING
  commands for a mill (mapper 74) and a well (330), both flagged unavailable, were placed by the game (like the offered
  hovel). The game also charged them with an empty treasury: player 1's gold went 0 -> -30 (the well's 30 gold).
- Static read: `MapPropertiesState::isMapperAvailable` (0x4BB010) has two callers, both UI: 0x438BEA (map click) and the
  build-menu item enable 0x4668F0 (0x4668FA). The PLACE_BUILDING executor (0x481F37 -> placeBuilding 0x5162D0 ->
  checkPlacement 0x5037B0) never calls it.
- No code in the recruit executors (ProcessRecruitUnit 0x464EF0, euroRecruit 0x52E960, nonEuroRecruit 0x52EC10) reads the
  troop flags. Their only readers are UI panel code (0x4434EB.., barracks / mercenary panels), map-properties code
  (0x4B7..0x4BB) and code at 0x42C6.. / 0x4C66.. (editor and AI).
- And on the skirmish save the hunter's post, hidden from the human (the farm tab shows dairy, orchard, wheat and hops;
  the Castle Builder econ save shows the hunter's post too), was accepted by the SDK and placed by the game
  (`availability` smoke, skirmish-ai-real v1).
- Before this goal every task's SDK accepted hidden items: the hunter's post on every skirmish task (the five ladder
  rungs, skirmish-ai-parity and its two ablations, caliph) and on trail 1-8, and 27 buildings on campaign-1.

## Flags
MapPropertiesState at 0x01653858 (OpenSHC `Map/MapPropertiesState.hpp`), loaded from the map/save:
- **Buildings:** `short [380]` at +0x228, indexed by mapper (the PLACE_BUILDING building id).
  `isMapperAvailable(mapper)` returns it, with special cases: mappers 0xB2/0xB3 and 0x3C..0x40 in game mode 1 (the
  editor); 0x138 is off when 0x0191DD80 is set (not 0x63) and 0x0117EF6C != 0; **0x4E (hunter's post) is off whenever
  0x0191DD80 != 0 and 0x0117EF84 == 0**. 0x0191DD80 reads 99 in skirmish and trail matches (0 in Castle Builder), so the
  hunter's post is hidden there although its +0x228 flag is 1. Always ask the game's function, not the array.
- `buildingAvailability short[100]` at +0x15C is the editor's view of the same thing (all 1 except on campaign-1).
- **Barracks troops:** `short [7]` at +0x582: archer, crossbowman, spearman, pikeman, maceman, swordsman, knight (index =
  unit type - 22).
- **Mercenaries:** `short [7]` at +0x590, taken here in unit-type order 70..76 (OpenSHC `SEC_MercRecruitable`).
  INFERRED: no shipped map hides a mercenary, so the order is unchecked live.
- **Weapons producible** (`short [6]`: crossbow, bow, pike, spear, sword, mace) at +0x59E. On campaign-1 they read
  [1, 0, 1, 0, 1, 0]. Workshops are G4's scope; nothing reads them here.

Every shipped save, asked live through the game's function (`tools/availability_audit.py`): Castle Builder saves (econ,
crisis, tax, siege) and trail 22 hide nothing; every skirmish save (Rat, Pig, Snake, Saladin, Wolf, Caliph) and trail 1-8
hide the hunter's post; campaign-1 hides 27 of the bridge's buildings: armory, armourer, bakery, barracks, blacksmith, brewery, chapel, church,
dairy farm, defense turret, fletcher, gatehouse, hops farm, inn, iron mine, keep, large gatehouse, lookout tower,
mercenary post, mill, perimeter tower, poleturner, round tower, square tower, tanner, well and wheat farm. Its troop
flags are all 1, but with no barracks or mercenary post nothing can be recruited anyway.

## What the bridge does now
- The placement probe 0x7F000002 also calls the game's `isMapperAvailable` and leaves the result in its slot (+8).
  `game_refuses(..., menu=True)` returns `HIDDEN` first, so `build` and `find_sites` refuse with "this mission's build
  menu does not offer it". `recruit` checks the troop flags (`troop_offered`).
- The gate is opt-in (scenario `"availability": true`, `Game.menu`), so every old task version stays frozen
  (GUARD: `scripts/reproduce.sh` 24/24 identical). Each affected task has a gated `-v2` (same save, scenario
  `<name>-v2`, agent docs say what the menu hides): tasks/skirmish-{ai,pig,saladin,snake,wolf}-real-v2,
  tasks/skirmish-ai-parity{,-nocam,-nocost}-v2, tasks-dev/skirmish-caliph-real-v2, tasks-dev/trail-{1..8}-v2,
  tasks-dev/trail-1-rt-v2 and tasks-dev/campaign-1-v2.
- Fresh calibration: each -v2 re-ran the policies and run counts its v1 has in calibration.json (3 nop runs where v1 has
  none); expected.json's baseline and oracle come from those runs. The reference bots never build a hunter's post, so the
  numbers repeat v1's. trail-1-rt-v2 runs in real time (an hour per run, not replayable) and has no calibration, like v1.
- v1 bug seen on the way: tasks-dev/trail-4..8 `docker-compose.yaml` all set `SCENARIO: trail-3` (their expected.json
  and the smoke runs use the right scenario). Left frozen; the -v2 copies point at their own scenario.

## Campaign-1 notes
- Player 1 has no keep and no stockpile at the start. The starting goods (40 wood, 20 fruit) wait for a stockpile.
- With the bridge running fast, the build tabs stay greyed for at least 4,000 ticks (the campaign's opening message
  panel 0x01FE7D20 = 48 is real-time paced; see the timed-flag notes in failures.md). A human sees the menu only later.
  Campaign mode is G7's scope.
- campaign-1-v2 calibration: the metric is win/lose (`mission_outcome`, oracle 1.0 = won, as in v1). Fresh nop runs
  (3, `real_smoke.py calibrate nop 3 --task campaign-1-v2`) all score 0.0 with identical month records. There is no
  winning reference bot for campaign-1 (v1 never had one either).
