# Match reference

## Turns and visibility

The game is paused while both seats read and queue orders. Reads cost no orders. Both seats call `end_turn`; their orders resolve in the same paused frame, then the game advances up to 200 ticks. Alerts can cut the slice short after at least 25 ticks. A queue acknowledgement is not proof that the game executed an order. A build can return refused after time moves with "the game did not place it". Each seat has a limit of 12 orders per 200-tick turn; a wall line or moat drag is one order, while move counts 1 plus its waypoints. A shorter `end_turn(max_ticks)` reduces the cap to max(2, ceil(12 * ticks / 200)).

Each seat has a camera moved with `look(x, y)`. Own units and economy remain visible; enemy details are limited to the camera. Elsewhere the minimap shows anonymous enemy dots and buildings as anonymous blocks. Enemy walls in view appear in `state`; the ASCII map renders walls without ownership. IDs in observations identify units and buildings for orders. `select` picks units; a null unit list in an applicable command uses that selection.

Construction, wall lines, moat plans and moat digging are restricted to the owner's half, divided by the perpendicular bisector of the two keep centres. During peace, `peace_ticks_left` reports remaining ticks. Attacks, attack_ground, attack_wall, attack_building, dig_tunnel, throw_cow, set_ladder and fill_moat are refused; moves and patrols must remain in the owner's half.

The surviving lord wins when the opposing lord dies. At the tick cap, skirmish scores excluding market sales decide the winner; scores within 5% are a draw. The score is ((gold earned − market sales) / 10 + 100 × building points + kill points) × (1 + lord kills / 4) × 200 / (200 + months); it is zero if the starting lord dies.

The model is skipped on alert-shortened slices until at least 150 game ticks have passed since its last call, unless an alert reports damage to its lord. One model turn can span several slices; unit orders persist.

## Economy and buildings

The scenario sets 2,000 starting gold per side. Starting gold and goods are equal for both seats and shown in `state` (`gold`, `stock`) at turn 0.

Buys need the appropriate store already built at the start of the turn: a granary for food, a stockpile for stockpile goods, or an armory for weapons. A store queued this turn counts next turn. A trade the game does not fully complete comes back refused. A market buy needs free stockpile room. Rations control food consumption and popularity; taxes exchange popularity for gold, while negative taxes spend gold for popularity. Food variety contributes to popularity. Population needs housing and idle peasants supply workers and recruits. Granary food bans control which stored foods are eaten. A quarry needs an ox tether to deliver stone. A pitch rig needs marsh and stockpile room. Workshops make weapons for the armory.

Building costs charged by the game on execution (unlisted resources cost zero). Same-turn market trades are credited in queue order, like the game. Source: BuildingsState.buildingCosts from crusader-base:1.41, read 2026-11-12.

| Building | Cost |
| --- | --- |
| `apothecary` | 20 wood, 150 gold |
| `apple_orchard` | 5 wood |
| `armory` | 5 wood |
| `armourer` | 20 wood, 100 gold |
| `bakery` | 10 wood |
| `barracks` | 15 stone |
| `blacksmith` | 20 wood, 200 gold |
| `brewery` | 10 wood |
| `burning_stake` | 45 gold |
| `cathedral` | 1000 gold |
| `cess_pit` | 40 gold |
| `chapel` | 250 gold |
| `chopping_block` | 45 gold |
| `church` | 500 gold |
| `dairy_farm` | 10 wood |
| `dancing_bear` | 20 gold |
| `defense_turret` | 15 stone |
| `dog_cage` | 10 wood, 100 gold |
| `drawbridge` | 10 wood |
| `dungeon` | 40 gold |
| `dunking_stool` | 40 gold |
| `engineers_guild` | 10 wood, 100 gold |
| `fletcher` | 20 wood, 100 gold |
| `gallows` | 50 gold |
| `gatehouse` | 10 stone |
| `gatehouse_turned` | 10 stone |
| `gibbet` | 50 gold |
| `granary` | 5 wood |
| `hops_farm` | 15 wood |
| `hovel` | 6 wood |
| `hunters_post` | 5 wood |
| `inn` | 20 wood, 100 gold |
| `iron_mine` | 20 wood |
| `killing_pit` | 6 wood |
| `large_garden` | 30 gold |
| `large_gatehouse` | 20 stone |
| `large_gatehouse_turned` | 20 stone |
| `lookout_tower` | 10 stone |
| `market` | 5 wood |
| `maypole` | 25 gold |
| `medium_garden` | 30 gold |
| `mercenary_post` | 10 wood |
| `mill` | 20 wood |
| `oil_smelter` | 10 iron, 100 gold |
| `ox_tether` | 5 wood |
| `perimeter_tower` | 10 stone |
| `pitch_ditch` | 1 pitch |
| `pitch_rig` | 20 wood |
| `poleturner` | 10 wood, 100 gold |
| `quarry` | 20 wood |
| `round_tower` | 40 stone |
| `shrine` | 30 gold |
| `small_garden` | 30 gold |
| `square_tower` | 35 stone |
| `stables` | 20 wood, 400 gold |
| `statue` | 30 gold |
| `stockpile` | free |
| `stocks` | 45 gold |
| `stretching_rack` | 45 gold |
| `tanner` | 10 wood, 100 gold |
| `tunnelers_guild` | 10 wood, 100 gold |
| `water_pot` | 60 gold |
| `well` | 30 gold |
| `wheat_farm` | 15 wood |
| `woodcutter` | 3 wood |

A brazier costs nothing and stands on an own wall or tower. A wall tile uses approximately half a stone and a low wall tile a quarter stone, with fractional carry; the game may return some stone after laying a line. Stairs touch an own wall. Crenellations are laid over walls. Towers hold defenders; square and round towers can mount a mangonel or ballista for 50 gold, crew 2. Gates open and close; a drawbridge is placed on a gatehouse axis. Moats are planned then dug, and block ground units. Pitch ditches can be lit by archers using a brazier. Engineers can take oil duty at an oil smelter. Killing pits damage units standing on them; dog cages release dogs automatically near enemies.

## Units and siege

Recruiting consumes idle peasants and gold. Barracks recruits also require weapons in an armory; knights require a horse. European recruits cost gold and one of each listed weapon or armor item.

| Unit | Recruitment | Role |
| --- | --- | --- |
| archer | barracks, 12 gold, bow | ranged |
| crossbowman | barracks, 20 gold, crossbow and armor | ranged |
| spearman | barracks, 8 gold, spear | melee |
| pikeman | barracks, 20 gold, pike and armor | melee |
| maceman | barracks, 20 gold, mace and armor | melee |
| swordsman | barracks, 40 gold, sword and armor | melee |
| knight | barracks, 40 gold, sword, armor and horse | mounted melee |
| arabian_archer | mercenary post, 75 gold | ranged |
| slave | mercenary post, 5 gold | melee and fire |
| slinger | mercenary post, 12 gold | ranged |
| assassin | mercenary post, 60 gold | melee, scales walls |
| horse_archer | mercenary post, 80 gold | mounted ranged |
| arabian_swordsman | mercenary post, 80 gold | melee |
| fire_thrower | mercenary post, 100 gold | ranged fire |
| engineer | engineers_guild, 30 gold | constructs and crews engines; oil duty |
| laddermen | engineers_guild, 4 gold | places ladders against enemy walls |
| tunneler | tunnelers_guild, 30 gold | digs tunnels toward enemy walls |
| monk | cathedral, 10 gold | melee |

Engineers build siege engines at a tent. Engines with no crew cannot take orders, and moving engines require their full crew. Catapult (150 gold, crew 2) and trebuchet (150 gold, crew 3) throw projectiles; a catapult starts with 20 shots. `buy_ammo` spends 10 stone for 20 shots for either engine; `throw_cow` consumes a cow. `battering_ram` (150 gold, crew 4) batters buildings. `siege_tower` (150 gold, crew 4) carries attackers to walls. `portable_shield` (5 gold, crew 1) provides mobile cover. `fire_ballista` (150 gold, crew 2) fires incendiary shots. Tower-mounted mangonels and ballistas are separate from mobile engines.
