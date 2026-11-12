# Match reference

## Turns and visibility

The game is paused while both seats read and queue orders. Reads cost no orders. Both seats call `end_turn`; their orders resolve in the same paused frame, then the game advances up to 200 ticks. Alerts can cut the slice short after at least 25 ticks. A queue acknowledgement is not proof that the game executed an order. Each seat has a limit of 12 orders per 200-tick turn; a wall line or moat drag is one order, while move counts 1 plus its waypoints. A shorter `end_turn(max_ticks)` reduces the cap to max(2, ceil(12 * ticks / 200)).

Each seat has a camera moved with `look(x, y)`. Own units and economy remain visible; enemy details are limited to the camera. Elsewhere the minimap shows anonymous enemy dots and buildings as anonymous blocks. Enemy walls in view appear in `state`; the ASCII map renders walls without ownership. IDs in observations identify units and buildings for orders. `select` picks units; a null unit list in an applicable command uses that selection.

Construction, wall lines, moat plans and moat digging are restricted to the owner's half, divided by the perpendicular bisector of the two keep centres. During peace, `peace_ticks_left` reports remaining ticks. Attacks, attack_ground, attack_wall, attack_building, dig_tunnel, throw_cow, set_ladder and fill_moat are refused; moves and patrols must remain in the owner's half.

The surviving lord wins when the opposing lord dies. At the tick cap, skirmish scores excluding market sales decide the winner; scores within 5% are a draw.

## Economy and buildings

A market buy needs free stockpile room: a queued buy can otherwise do nothing. Rations control food consumption and popularity; taxes exchange popularity for gold, while negative taxes spend gold for popularity. Food variety contributes to popularity. Population needs housing and idle peasants supply workers and recruits. Granary food bans control which stored foods are eaten. A quarry needs an ox tether to deliver stone. A pitch rig needs marsh and stockpile room. Workshops make weapons for the armory.

Building names accepted at this level, grouped by function (costs are charged from the game's building cost table on execution):

- Resources and food: `woodcutter`, `stockpile`, `quarry`, `ox_tether` (5 wood), `iron_mine`, `pitch_rig`, `wheat_farm`, `hops_farm`, `apple_orchard`, `dairy_farm`, `hunters_post`, `mill`, `bakery`, `brewery`, `granary` (5 wood).
- Town and military: `hovel`, `market`, `armory`, `barracks`, `inn`, `chapel`, `church`, `cathedral`, `apothecary`, `well`, `fletcher`, `poleturner`, `blacksmith`, `armourer`, `tanner`, `mercenary_post` (10 wood), `engineers_guild` (10 wood and 100 gold), `tunnelers_guild`, `stables`.
- Defences: `lookout_tower`, `perimeter_tower`, `defense_turret`, `square_tower`, `round_tower`, `gatehouse` and `gatehouse_turned` (10 stone), `large_gatehouse` and `large_gatehouse_turned` (20 stone), `drawbridge` (10 wood), `killing_pit` (6 wood), `pitch_ditch` (table cost 1 pitch), `dog_cage` (10 wood and 100 gold), `oil_smelter` (10 iron and 100 gold), `water_pot` (60 gold).
- Town decorations: `maypole` (25 gold), `dancing_bear` (20), `small_garden`, `medium_garden`, `large_garden`, `statue`, `shrine` (30 each); `gallows` (50), `cess_pit` (40), `stocks` (45), `burning_stake` (45), `dungeon` (40), `stretching_rack` (45), `gibbet` (50), `chopping_block` (45), `dunking_stool` (40).

Other building prices are read from the running game's cost table; numeric prices are not specified here. A brazier costs nothing and stands on an own wall or tower. A wall tile uses approximately half a stone and a low wall tile a quarter stone, with fractional carry; the game may return some stone after laying a line. Stairs touch an own wall. Crenellations are laid over walls. Towers hold defenders; square and round towers can mount a mangonel or ballista for 50 gold, crew 2. Gates open and close; a drawbridge is placed on a gatehouse axis. Moats are planned then dug, and block ground units. Pitch ditches can be lit by archers using a brazier. Engineers can take oil duty at an oil smelter. Killing pits damage units standing on them; dog cages release dogs automatically near enemies.

## Units and siege

Recruiting consumes idle peasants and gold. Barracks recruits also require weapons in an armory; knights require a horse. The game reads European unit gold and equipment prices from its own recruit tables; numeric prices are not specified here.

| Unit | Recruitment | Role |
| --- | --- | --- |
| archer | barracks, bow | ranged |
| crossbowman | barracks, crossbow and armor | ranged |
| spearman | barracks, spear | melee |
| pikeman | barracks, pike and armor | melee |
| maceman | barracks, mace and armor | melee |
| swordsman | barracks, sword and armor | melee |
| knight | barracks, sword, armor and horse | mounted melee |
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
