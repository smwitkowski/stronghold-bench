# Crusader reference (real game)

You play the human lord in a real Stronghold Crusader 1.41 skirmish (map "Inches Apart") against one computer
lord, started from a saved game (the task instruction describes the match). The game is paused; it moves only when you call
`advance(ticks)`. Your task has a fixed tick budget counted from the start (`tick` 0); once it is spent,
commands are refused. Month k of the run is exactly ticks 800(k-1) to 800k, whatever the in-game
calendar says. When you stop, the rest of the budget is played out with no commands.

## Python SDK

```python
from crusader import Game, CrusaderError

g = Game.connect()                     # http://game:8000, or $CRUSADER_URL
s = g.state()                          # tick, month, ticks_left, gold, popularity, population, housing,
                                       #   tax, rations, stock {good: count}, date, buildings [{id,type,x,y}]
rows = g.map().splitlines()            # 400 rows x 400 chars; rows[y][x] is tile (x, y); legend below
part = g.map(200, 200, 260, 250)       # only tiles x 200..260, y 200..250 (row 0 is y 200, column 0 is x 200)
g.find_sites("wheat_farm", limit=5, near=(235, 230))  # spots the game accepts now: [{x, y}], nearest
                                       #   first, none overlapping each other or a build you queued
g.build("wheat_farm", x=218, y=231)   # (x, y) is the footprint's top-left tile
g.set_tax(0)                           # -3..8: negative = bribe, 0 = no tax, 1..8 = heavier taxes
g.set_rations("normal")                # none, half, normal, extra, double
g.demolish(building_id=22)             # one of your buildings (ids in state()["buildings"]); not the keep
g.trade("bows", 10)                    # buy at your market (qty > 0) or sell (qty < 0), multiples of 5
g.recruit("archer", 5)                 # soldiers from your barracks (gold, a weapon each, an idle peasant each)
g.recruit("arabian_swordsman", 3)      # mercenaries from your mercenary post (gold and an idle peasant each)
mine = [u["id"] for u in g.state()["units"] if u["owner"] == 1 and u["type"] == "archer"]
g.move(mine, x=250, y=220)             # send these soldiers to a tile, as one group
g.attack(mine, target_id=812)          # order them to attack one enemy soldier (or the enemy lord)
g.attack_building(mine, building_id=40)  # ... or one enemy building
g.build_wall(230, 210, 240, 210)       # a straight line of stone wall, top-left to bottom-right tile
g.build_wall(235, 211, 235, 214, kind="stairs")  # stairs leading up onto one of your walls
g.set_stance(mine, "aggressive")       # stand_ground, defensive or aggressive (the unit panel's stance buttons)
g.stop(mine)                           # stop where they are
g.disband(mine)                        # back to the campfire as peasants (nothing is refunded)
g.patrol(mine, [[240, 210], [240, 225]])  # walk these markers in order and back, over and over (1..9 markers)
g.move(mine, 230, 210, waypoints=[[220, 210]])  # (230, 210) first, then each waypoint in order (9 markers in all)
g.attack_ground(archers, x=160, y=205)  # ranged soldiers keep shooting at that spot
g.attack_wall(mine, x=152, y=218)      # attack an enemy wall tile
g.recruit("engineer", 2)               # also laddermen (engineers' guild), tunneler (tunnelers' guild), monk (cathedral)
g.build_siege(engineers, "catapult", x=220, y=198)  # a siege tent; also trebuchet, battering_ram, siege_tower,
                                       #   portable_shield, fire_ballista; the engineers build it, then crew it
g.man(engineers, engine_id)            # crew one of your engines that is short of crew
g.unman(engine_id)                     # take its crew off (it then takes no orders)
g.buy_ammo(engine_id)                  # 20 shots for a catapult or trebuchet, 10 stone
g.throw_cow(engine_id, x=160, y=205)   # a catapult or trebuchet throws one of your cows there
g.set_ladder(laddermen, x=152, y=218)  # laddermen raise ladders against that enemy wall tile
g.dig_tunnel(tunnelers, x=210, y=225)  # a tunnel entrance (top-left tile); a tunneler digs towards the enemy
g.build("ox_tether", x=226, y=158)      # also pitch_rig (marsh only) and the town menu's good and bad things
g.build("flag_1", x=245, y=204)        # flags and heads go on top of one of your towers or walls
g.repair(building_id)                  # a damaged tower or gatehouse, for the game's wood and stone
g.set_building_active(building_id, False)  # sleep (False) or wake (True): every building of yours of that type
g.set_workshop_product(building_id, "crossbows")  # fletcher bows|crossbows, poleturner spears|pikes, blacksmith maces|swords
g.set_food_allowed("apples", False)    # your people stop (False) or start (True) eating that food from the granary
g.build("gatehouse_turned", x=230, y=218)  # also drawbridge, killing_pit, pitch_ditch, dog_cage, oil_smelter, water_pot
g.build_wall(228, 224, 236, 224, kind="low_wall")  # a lower, cheaper wall
g.set_gate(building_id, False)         # close (False) or open (True) a gatehouse or drawbridge
g.plan_moat(228, 230, 236, 230)        # mark a moat line (dig=False removes the plan); then
g.dig_moat(spearmen, x=230, y=230)     # diggers dig it out
g.delete_wall(x=230, y=224)            # one of your wall tiles
g.build("brazier", x=231, y=224)       # on top of one of your walls or towers; archers beside it can then
g.light_pitch(archers, x=232, y=230)   # shoot a burning arrow into your pitch ditch tile there, which burns
g.oil_duty(engineers, smelter_id)      # engineers work the oil smelter; then
g.pour_oil(engineers, x=232, y=236)    # not available yet: always refused (see below)
g.fill_moat(spearmen, x=240, y=230)    # diggers fill an enemy's dug moat tile back to land
g.build("mangonel", x=251, y=196)      # or "ballista": on top of your square or round tower; man() crews it
g.ally_order(2, "attack", target=3)    # ask your ally (player 2) to attack enemy player 3; also "defend", "cancel"
g.ally_send_goods(2, "wood", 25)       # give your ally goods or gold (multiples of 5)
g.ally_request_goods(2, "stone", 10)   # ask him for goods; refused at once if he will not give them
g.ally_answer(2, True)                 # answer his goods request (state()["allies"]["panel"]): send (True) or refuse
                                       #   (this mission has no allies: every ally_* call is refused)
g.report("popularity")                 # a page of the scribe's book; also fear, religion, army, food, population,
                                       #   stores, weapons, and "merit" (the Order of Merit)
g.building_info(building_id)           # what one of your buildings' panel shows
r = g.advance(800)                     # 1..3000 ticks per call; r["events"] are the events of those ticks
g.events(since=0)                      # month_end, enemy_lord_died, lord_died, match_end, ... (below)
```

`state()["units"]` lists every soldier and lord on the map: `{"id", "type", "owner", "x", "y", "hp"}`, where
owner 1 is you and owner 2 the Snake; `x, y` is the tile. Your own lord is in this list (type "lord", owner 1),
so leave him out of attack orders unless you mean it; a unit with hp 0 is dying. `state()["enemy"]` shows what you can see of the Snake
(a skirmish shows the whole map): `"lords"` `[{"owner", "alive", "id", "x", "y", "hp"}]` and `"buildings"`
`[{"id", "type", "x", "y", "owner", "hp", "max_hp"}]`; keeps have hp and max_hp 0: they cannot be damaged, so
the Snake is beaten by killing his lord. `state()["lord_alive"]` is False once your lord has died. Unit ids can
be reused after a unit dies, so read them fresh before giving orders. `state()["idle_peasants"]` is how many peasants
wait at the campfire and could be recruited now (peasants still walking in do not count). `state()["game_score"]` is
your score so far and its parts (`score`, the game's own `game_score` that also counts market sales, `gold_earned`,
`market_sales`, `building_points`, `kill_points`, `lord_kills`, `months`). `state()["game_over"]` becomes
"match won" or "match lost" when the game ends the match; after that every command is refused.

`events(since)` takes an event's `seq` number, not a tick: `advance()` returns `next_since`, the value that gets
only newer events, and `since=0` gets them all.

Every illegal command raises `CrusaderError` with the reason. The same commands are tools on the
`crusader` MCP server (`ascii_map` is `g.map()`).

## Army and market

- `recruit(unit, count)`: archer, crossbowman, spearman, pikeman, maceman or swordsman, 1..50 at a time. You need
  a barracks; each soldier costs the game's gold price (archer 12, crossbowman 20, spearman 8, pikeman 20,
  maceman 20, swordsman 40) and takes one weapon from the armory (bows, crossbows, spears, pikes, maces, swords;
  crossbowmen and macemen also leather_armor, pikemen and swordsmen metal_armor) and one idle peasant from the
  campfire. The game takes the gold and weapons when time next moves; each soldier appears at the barracks
  about 40 ticks later, when its peasant has walked there.
- Mercenaries: `recruit` also hires arabian_archer (75 gold), slave (5), slinger (12), assassin (60), horse_archer (80),
  arabian_swordsman (80) or fire_thrower (100) at your mercenary post, for gold and an idle peasant each, no weapons.
- Weapons are made by workshops from goods your workers carry in: a fletcher makes bows (wood), a poleturner spears
  (wood), a blacksmith maces (iron), an armourer metal armour (iron), a tanner leather armour (from dairy cows). An iron
  mine must stand on iron ore. Workshops take their worker's peasant like any building; the weapons go to the armory.
- `move(unit_ids, x, y)`, `attack(unit_ids, target_id)` and `attack_building(unit_ids, building_id)`: the ids must be
  your own live soldiers (or your lord); the target must be a live enemy soldier or lord, or an enemy building. Orders
  take effect when time next moves. Soldiers also fight enemies that come near them on their own.
- The unit panel's buttons, for your own live soldiers (`unit_ids` as for move): `set_stance` (stand_ground: they hold
  their spot; defensive; aggressive: they go after enemies that come near), `stop`, `disband` (they become peasants
  again; not your lord), `patrol(unit_ids, points)` (they walk the markers in order and back, until given another
  order) and `move(..., waypoints=[[x, y], ...])` (they walk (x, y) and then each waypoint, and stay at the last; at
  most 9 markers in all, as in the game). `attack_ground(unit_ids, x, y)` ("attack here"): ranged soldiers only (archers,
  crossbowmen, slingers, horse archers, Arabian archers, fire throwers) keep shooting at that spot from where they stand;
  while they do, they pay less attention to enemies elsewhere than idle archers.
  `attack_wall(unit_ids, x, y)`: the tile must be part of an enemy's wall (walls show as `^`).
- More recruits: engineer (30 gold) and laddermen (4 gold) need an engineers' guild, tunneler (30 gold) a tunnelers'
  guild, monk (10 gold) a cathedral; each takes an idle peasant, no weapons. A knight (barracks: 40 gold, a sword and
  metal armour) also needs a horse: stables breed them, one at a time, a few each.
- Siege engines (`build_siege(engineer_ids, engine, x, y)`): the mallet button of your engineers. A siege tent (3x3, top-left
  at (x, y)) goes up where the game would place a building; the game takes the engine's gold when time next moves
  (catapult, trebuchet, battering_ram, siege_tower and fire_ballista 150 gold, portable_shield 5). The engineers walk
  there, build the engine and become its crew: catapult 2, trebuchet 3, battering_ram 4, siege_tower 4, portable_shield
  1, fire_ballista 2 engineers. An engine with less than its full crew takes no orders, does not move and does not shoot;
  `man(engineer_ids, engine_id)` sends engineers to crew one that is short, `unman(engine_id)` takes its crew off.
  Engines appear in `state()["units"]` by name (yours with `ammo` for catapults and trebuchets, and `cows` while you have
  cows); `move`, `attack`, `attack_building` and `attack_wall` take engine ids like soldiers.
- `buy_ammo(engine_id)`: a catapult or trebuchet starts with 20 shots, one per shot; 10 stone buys 20 more.
- `throw_cow(engine_id, x, y)`: a crewed catapult or trebuchet throws one of your cows (a dairy farm's cattle) at the
  spot; the carcass lies where it lands. With no cows it is refused.
- `attack_wall` with a siege tower: it rolls to that enemy wall and docks against it; your soldiers can then climb onto
  the wall over it. `set_ladder(unit_ids, x, y)`: laddermen raise ladders against that enemy wall tile, and soldiers
  ordered onto the wall climb them. A portable shield shelters soldiers behind it from arrows. A crewed fire ballista shoots
  fire bolts at enemies in its range by itself.
- Allies (the horn button, "Talk to Allies"). `ally_order(ally, order, target=None)`: "attack" an enemy player (target),
  "defend" your castle, or "cancel" his orders. A computer ally decides when time next moves: he agrees only when his
  army is strong enough, and then `state()["allies"]["panel"]` shows his order (`{"attack": player}` or "defend");
  otherwise it stays None. `ally_send_goods(ally, good, qty)`: goods (or gold) leave your stock and enter his when time
  next moves, as much as his stores can take. `ally_request_goods(ally, good, qty)`: you need room for them; he never
  gives gold and keeps a reserve of each good, and refuses at once otherwise. `state()["allies"]["panel"]` also lists,
  per ally, the goods he asked you for (`request`: `{"good", "qty"}` or None); `ally_answer(ally, accept)` sends them
  or refuses.
  This mission has no allies: you fight alone, so every `ally_*` call is refused with "player N is not your ally;
  allies: []" and `state()` has no `allies` key. `report` and `building_info` work as described below.
- Information. `report(page)` returns the numbers on a page of the scribe's book: "popularity" (each factor and
  "coming_month", in popularity points per month), "fear", "religion", "army", "food", "population" (the monthly
  graph), "stores", "weapons"; "merit" is the Order of Merit (each lord's gold and troops). `building_info(id)`
  returns what one of your buildings' panel shows (for example a granary's food units and months of supply, a
  workshop's status line, a gatehouse's or tower's hp); other players' buildings have no panel.
- `dig_tunnel(unit_ids, x, y)`: tunnelers' "Dig Tunnel Here": a tunnel entrance with its top-left tile at (x, y), where
  the game allows one. A tunneler digs underground towards the nearest enemy wall or building; the tunnel collapses under
  it and destroys that wall tile or damages the building.
- Economy and upkeep. `build("ox_tether", x, y)` (2x2, 5 wood): its ox carries a quarry's stone to your stockpile; a
  quarry with no tether delivers no stone. `build("pitch_rig", x, y)` (4x4) only on marsh. Good things (maypole,
  dancing_bear, small_garden, medium_garden, large_garden, statue, shrine, flag_1..flag_4) and bad things (gallows,
  cess_pit, stocks, burning_stake, dungeon, stretching_rack, gibbet, chopping_block, dunking_stool, heads) cost gold;
  enough of one kind for your town's size moves the fear factor: bad things make people work harder and cost popularity,
  good things the other way round. Flags and heads go on top of one of your towers or walls.
- `repair(building_id)`: one of your damaged towers or gatehouses goes back to full hp for the game's price in wood and
  stone (more damage, more stone). Refused while an enemy is near it (15 tiles in a match against computer lords).
- `set_building_active(building_id, active)`: the building panel's sleep button. The game puts every building of yours
  of that building's type to sleep (its workers leave; it makes nothing) or wakes them all.
- `set_workshop_product(building_id, weapon)`: what a workshop makes from its next piece of work.
- `set_food_allowed(food, allowed)`: the granary's food toggles; a food your people may not eat stays in the granary.
- Castle defences. Gatehouses come in two orientations (`gatehouse`/`gatehouse_turned`, `large_gatehouse`/
  `large_gatehouse_turned`); a `drawbridge` (5x5, 10 wood) goes in front of a gatehouse's gate. `set_gate(id, open)`: a
  closed gate or raised drawbridge stops every unit, yours too. `build_wall(..., kind="low_wall")` is a lower wall
  (60 instead of 90 high) for a quarter stone a tile; `kind="crenel"` is the castle menu's crenellated wall, a taller
  wall line laid beside an existing wall (every tile must touch a wall that is not a keep's; tiles that are already wall
  stay as they are). `delete_wall(x, y)` removes one of your wall tiles (the game refunds part of its stone).
- Moats: `plan_moat(x1, y1, x2, y2, dig=True)` marks a straight line of moat (free; `dig=False` removes the plan there),
  and `dig_moat(unit_ids, x, y)` sends archers, spearmen, pikemen, macemen, engineers or slaves to dig the plan; a dug
  moat stops ground units.
- Traps and fire: `killing_pit` (1x1, 6 wood) hurts enemies who walk over it; `pitch_ditch` (1x1, 1 pitch) burns when
  lit: put a `brazier` on top of one of your walls or towers, stand archers within 3 tiles of it (on the wall), and
  `light_pitch(archers, x, y)` with one of your pitch tiles within 49 tiles of the first archer: they shoot a burning
  arrow into it; it burns, sets the pitch next to it alight and hurts whoever stands in it.
  A `dog_cage` (10 wood, 100 gold) lets its war dogs out by itself when an enemy comes near; there is no command for it.
  A `water_pot` (60 gold) is the town's fire-fighting building. `oil_smelter` (10 iron, 100 gold):
  `oil_duty(engineers, smelter_id)`: one engineer boils oil from the pitch in your stockpile and fills a pot for each
  waiting engineer. `pour_oil` is not available yet: the bridge always refuses it (pouring is not reproduced).
  `build("mangonel" | "ballista", x, y)` (50 gold) on a tile of your square or round tower; `man(engineers, engine_id)`
  crews it with 2 engineers, who must be able to walk up: a wall joined to the tower with stairs down to the ground.
  `fill_moat(unit_ids, x, y)`: diggers fill an enemy's dug moat tile until it is land again (not your own moat).
- `build_wall(x1, y1, x2, y2, kind)`: a straight horizontal or vertical line (`x1 == x2` or `y1 == y2`) of up to 100
  tiles of stone wall (kind "wall"), or up to 12 tiles of stairs (kind "stairs") whose first tile is next to one of
  your walls, so soldiers can climb onto it. Every tile must be free (no building, unit, wall, water or rock). Half a
  stone per tile; the bridge refuses a line you cannot pay for in full. Unlike buildings, the game builds a wall line
  (and takes its stone) as soon as you order it, before time moves. Towers and gatehouses are buildings (below).
- `trade(good, qty)`: you need a market. Buying is in lots of 5 at the game's price; selling takes stock in the
  game's lot sizes (5 at a time below 50 in stock, 10 below 100, 20 below 200, otherwise 50), so the amount
  must add up exactly. Gold is not a tradeable good. Bought food is never counted as food produced. Goods go to your stores (food to
  the granary, weapons and armour to the armory, the rest to the stockpile); when there is no room the game buys
  nothing and keeps your gold.

This mission's build menu does not offer every building (in the game you would not see them; on this map the hunter's post): `build` and
`find_sites` refuse those with "this mission's build menu does not offer it", and `recruit` refuses troops the
mission does not offer.

A build is checked when you call it against the map, your stock, the builds you queued in this pause and the
game's own placement rules (the check the game itself makes before it places a building; the error gives the
game's reason, for example that a new granary must touch an existing granary). The game places it when time
next moves. If the spot is no longer free by then (a peasant walked onto it), a `build_refused` event with a
`reason` appears in what `advance` returns.
A demolish is removed by the game when time next moves; the game refunds half of the building's cost,
as its own demolish tool does.

## Events

`month_end` closes each 800-tick month: `month`, `tick`, `food_produced` (food your workers delivered
to the granary that month) and `produced` (the same by food type), `food_eaten` (food your peasants
actually ate that month) and `eaten` (by type), `tax_receipts` (tax gold the game paid into your
treasury that month) and `bribes_paid` (bribe gold the game took out of your treasury that
month; negative tax levels are bribes), plus `population`, `popularity`, `gold`, `food_stock`, `tax` and `rations` read
from the game at that tick, and `army` (your live soldiers), `enemy_army` (live attackers) and `lord_alive`.
In this task month_end also carries `enemy_buildings`, `enemy_lords_alive` and `game_score` (as in state()).
`build_refused` / `demolish_refused` mean the game itself refused a build (`reason` says why) or demolish you queued (for a wall line:
`tiles` asked, `built` placed); a unit standing on the spot when the game places it is the usual reason.

Lords are checked every 50 ticks from the unit array: `lord_died` (your lord is dead) and `enemy_lord_died`
(`player`: the computer lord is dead). `match_end` (`result` "won" or "lost", `winner`, `game_score`) comes when the
game itself ends the match, a little after a lord dies; the run ends at that tick.

## Score

Your reward is the score the task instruction describes, in the game's own units, as it is: no scaling, no
ceiling, and no reference solution in the formula. A run that breaks the task's rule (its gate) scores 0.

## Map legend

| Char | Meaning | Char | Meaning |
| --- | --- | --- | --- |
| `.` | open ground: buildable, not farmable | `,` | fertile grass: buildable and farmable |
| `~` | water or off-limits ground | `^` | blocked: trees, rock, or other obstacles |
| `f` | farmland already in use | ` ` | outside the map |
| `K` | your keep | | |

Other buildings show as: `h` hovel, `w` woodcutter, `p` hunter's post, `a` apple orchard,
`d` dairy farm, `j` hops farm, `n` mill, `k` bakery, `b` brewery, `g` granary, `s` stockpile,
`m` market, `q` quarry, `i` inn, `o` well, `c` chapel or church, `B` other buildings (barracks, armory, workshops,
towers, gatehouses, enemy buildings). Wall tiles show as `^` (blocked).

## Buildings you can build

Size is the side of the square footprint. Costs are read from the game. Farms need every tile of their
footprint on fertile grass (`,`). Buildings need peasants to work them; new peasants arrive while
popularity is high and there is housing.

| Building | Size | Cost |
| --- | --- | --- |
| woodcutter | 3 | 3 wood |
| stockpile | 5 | free |
| hovel | 4 | 6 wood |
| quarry | 6 | 20 wood |
| wheat_farm | 9 | 15 wood |
| hops_farm | 9 | 15 wood |
| apple_orchard | 11 | 5 wood |
| dairy_farm | 10 | 10 wood |
| mill | 3 | 20 wood |
| bakery | 4 | 10 wood |
| brewery | 4 | 10 wood |
| market | 5 | 5 wood |
| barracks | 4 | 15 stone |
| armory | 4 | 5 wood |
| hunters_post | 3 | 5 wood |
| granary | 4 | 5 wood |
| inn | 5 | 20 wood, 100 gold |
| chapel | 6 | 250 gold |
| church | 9 | 500 gold |
| well | 3 | 30 gold |
| iron_mine | 4 | 20 wood (on iron ore only) |
| fletcher | 4 | 20 wood, 100 gold |
| poleturner | 4 | 10 wood, 100 gold |
| blacksmith | 4 | 20 wood, 200 gold |
| armourer | 4 | 20 wood, 100 gold |
| tanner | 4 | 10 wood, 100 gold |
| mercenary_post | 4 | 10 wood |
| lookout_tower | 3 | 10 stone |
| perimeter_tower | 4 | 10 stone |
| defense_turret | 5 | 15 stone |
| square_tower | 6 | 35 stone |
| round_tower | 6 | 40 stone |
| gatehouse | 5 | 10 stone |
| large_gatehouse | 7 | 20 stone |
| engineers_guild | 5 | 10 wood, 100 gold |
| tunnelers_guild | 5 | 10 wood, 100 gold |
| stables | 6 | 20 wood, 400 gold |
| cathedral | 13 | 1000 gold |
| apothecary | 6 | 20 wood, 150 gold |

Nothing can be built too close to enemy soldiers or buildings. find_sites only offers spots that pass the
game's own placement check.

## Taxes

Tax is collected every week from each peasant at the current level and paid into the treasury once a month;
bribes (levels -3..-1) are taken out the same way. Higher taxes bring more gold and lower popularity every
week; bribes cost gold and raise it. When popularity falls below 50, peasants start to leave.

## Food

Peasants eat apples, cheese, meat and bread from the granary. Rations above normal and more food
types raise popularity; empty granaries and taxes lower it. Wheat must be milled into flour and baked
into bread before anyone can eat it. "Food produced" in a month counts food delivered to the granary;
eating does not reduce it.

- Food counts only once a worker delivers it to a granary, so food needs a granary. A new granary must touch an
  existing one (the game refuses it elsewhere).
- When your granaries are full, workers stop delivering (the game's "granary is now full" message) and food
  produced stalls; another granary gives room.
- Buildings packed around the keep, the granary or the stockpile can block the workers' paths and stop
  deliveries; leave room to walk.
- Farms deliver in batches, so a month with little or no food from a new farm is normal.
