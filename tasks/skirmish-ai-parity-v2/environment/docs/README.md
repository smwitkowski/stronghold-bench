# Crusader reference (real game)

You play the human lord in a real Stronghold Crusader 1.41 skirmish (map "Inches Apart") against one computer
lord, started from a saved game (the task instruction describes the match). The game is paused; it moves only when you call
`advance(ticks)`. Your task has a fixed tick budget counted from the start (`tick` 0); once it is spent,
commands are refused. Month k of the run is exactly ticks 800(k-1) to 800k, whatever the in-game
calendar says. When you stop, the rest of the budget is played out with no commands.

## Player view

This task shows the game as a player at the screen sees it, and lets you act only as a player could.

- **Every call costs game time.** Each call except `advance` first lets game time pass, as looking and clicking take
  time for a player: 10 ticks to look (`state`, `events`, `map`, `find_sites`, `look`), 20 ticks for a command, and
  2 more ticks for each extra item (each `find_sites` candidate asked for, each soldier recruited, each lot of 5
  traded). The game runs during those ticks, as it does during `advance`, and they come out of your tick budget.
  `advance()` returns every event since the previous `advance`, including those of charged ticks.
- **A camera.** You see in detail only what is on screen: a diamond about 75 tiles across (the game's own view at
  1024x768). `look(x, y)` moves the camera so tile (x, y) is in the middle. `state()["view"]` is the view:
  `center` and `rows`, a list of `[y, x0, x1]` (in map row y, tiles x0..x1 are on screen). The match starts with the
  camera on your keep.
- **What needs the camera.** These must be on screen when you call them, as a player has to click them:
  - the whole footprint of a `build`, and both ends of a `build_wall`;
  - the building you `demolish`;
  - the keep for `set_tax`, and a granary for `set_rations`.
  `find_sites` only looks on screen, nearest the middle of the view first (or `near`).
- **What you always have.** The terrain map (`map()`; it names your own buildings, while everyone else's show as
  `B` blocks, as on the minimap) and your own buildings (`state()["buildings"]`), which a player knows from the
  minimap and their own memory. A building counts as on screen when any of its tiles is. Also the numbers the game's panels show: gold, popularity (the whole
  number on the book), population, housing, tax, rations, stock and the date.
- **Soldiers on screen.** `state()["units"]` lists only the units on screen, with `health` (percent of a full bar, in
  steps of 10, at least 10 while alive) instead of exact hp. Off screen there are only the minimap's dots: `state()["minimap"]` is a list of
  `[x, y, owner]`, one per 4x4 tile cell holding soldiers or lords (x, y is the cell's top-left tile), with no ids,
  types or counts.
- **Orders need the screen too.** To recruit, your barracks or mercenary post must be on screen, and to trade, your market. The soldiers you give
  `move` or `attack` must be on screen or selected: `select(unit_ids)` selects soldiers on screen, the selection stays
  while the camera moves, and `move(None, x, y)` / `attack(None, ...)` order it (`state()["selected"]` counts it).
  The target of an attack must be on screen. A move's destination may be anywhere, like a click on the minimap.
- **Enemy on screen.** `state()["enemy"]["buildings"]` lists only the enemy buildings on screen, with `health` (keeps
  have none: they cannot be damaged). `state()["enemy"]["lords"]` always says whether each lord is alive, and gives
  its id and tile only while it is on screen.
- **Idle peasants show only while your keep, and its campfire, is on screen** (`state()["idle_peasants"]`).
- The skirmish score is not shown during the match, just as the game shows it only on its end screen; `match_end`
  gives it.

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
r = g.advance(800)                     # 1..3000 ticks per call; r["events"] are the events of those ticks
g.look(240, 200)                      # centre the camera on tile (240, 200)
g.select(mine); g.look(160, 200); g.attack(None, target_id=812)  # select, pan, order
g.events(since=0)                      # month_end, enemy_lord_died, lord_died, match_end, ... (below)
```

`state()["units"]` lists the soldiers and lords on screen: `{"id", "type", "owner", "x", "y", "health"}`, where
owner 1 is you and owner 2 the Rat; `x, y` is the tile. Your own lord is in this list when on screen (type "lord",
owner 1), so leave him out of attack orders unless you mean it; a unit with health 0 is dying. `state()["enemy"]`:
`"lords"` `[{"owner", "alive", "id", "x", "y"}]` (id and tile only on screen) and `"buildings"`
`[{"id", "type", "x", "y", "owner", "health"}]` on screen; keeps have no health: they cannot be damaged, so the
Rat is beaten by killing his lord. `state()["lord_alive"]` is False once your lord has died. Unit ids can
be reused after a unit dies, so read them fresh before giving orders. `state()["idle_peasants"]` (only while your keep
is on screen) is how many peasants wait at the campfire and could be recruited now (peasants still walking in do not
count). `state()["game_over"]` becomes "match won" or "match lost" when the game ends the match; after that every
command is refused.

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

`month_end` closes each 800-tick month: `month`, `tick`, and the `population`, `popularity`, `gold`,
`food_stock` (food in your granaries), `tax`, `rations` and `lord_alive` the game shows at that tick.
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
