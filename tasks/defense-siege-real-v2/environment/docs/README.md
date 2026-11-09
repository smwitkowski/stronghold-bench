# Crusader reference (real game)

You play the human lord in a real Stronghold Crusader 1.41 match (Castle Builder, map "A Mighty Oasis"),
started from a saved game (the task instruction describes the town). The game is paused; it moves only when you call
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
mine = [u["id"] for u in g.state()["units"] if u["owner"] == 1 and u["type"] == "archer"]
g.move(mine, x=250, y=220)             # send these soldiers to a tile, as one group
g.attack(mine, target_id=812)          # order them to attack one enemy soldier
g.attack_building(mine, building_id=40)  # ... or one enemy building (the attackers here have none)
g.build_wall(230, 210, 240, 210)       # a straight line of stone wall, top-left to bottom-right tile
g.build_wall(235, 211, 235, 214, kind="stairs")  # stairs leading up onto one of your walls
r = g.advance(800)                     # 1..3000 ticks per call; r["events"] are the events of those ticks
g.events(since=0)                      # month_end, siege_arrived, siege_defeated, lord_died, ... (below)
```

`state()["units"]` lists every soldier and lord on the map: `{"id", "type", "owner", "x", "y", "hp"}`, where
owner 1 is you and owner 2 the attackers; `x, y` is the tile. `state()["lord_alive"]` is False once your lord
has died (the game raises a new lord at the keep, but the run's lord is dead). Unit ids can be reused after a
unit dies, so read them fresh before giving orders. `state()["idle_peasants"]` is how many peasants wait at the
campfire (each recruit needs one).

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
- `move(unit_ids, x, y)`, `attack(unit_ids, target_id)` and `attack_building(unit_ids, building_id)`: the ids must be
  your own live soldiers (or your lord); the target must be a live enemy soldier, or an enemy building. In this task
  the attackers are a marching force with no buildings, so `attack_building` has nothing to target here (it is
  offered as in every real task and refuses any id that is not an enemy building). Orders take effect when time next
  moves. Soldiers also fight enemies that come near them on their own.
- `build_wall(x1, y1, x2, y2, kind)`: a straight horizontal or vertical line (`x1 == x2` or `y1 == y2`) of up to 100
  tiles of stone wall (kind "wall"), or up to 12 tiles of stairs (kind "stairs") whose first tile is next to one of
  your walls, so soldiers can climb onto it. Every tile must be free (no building, unit, wall, water or rock). Half a
  stone per tile; the bridge refuses a line you cannot pay for in full. The game builds the line (and takes its
  stone) at the next frame that runs commands (when you queue another command or time moves), so `state()` can show
  the stone a moment later than you ordered it. Stone promised to other builds of the same pause is not set aside: if
  the stone runs out, the game stops the line short and a `build_refused` event says how many tiles it built. Towers
  and gatehouses are buildings (below).
- `trade(good, qty)`: you need a market. Buying is in lots of 5 at the game's price; selling takes stock in the
  game's lot sizes (5 at a time below 50 in stock, 10 below 100, 20 below 200, otherwise 50), so the amount
  must add up exactly. Gold is not a tradeable good. Bought food is never counted as food produced. Goods go to your stores (food to
  the granary, weapons and armour to the armory, the rest to the stockpile); when there is no room the game buys
  nothing and keeps your gold.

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
`build_refused` / `demolish_refused` mean the game itself refused a build (`reason` says why) or demolish you queued
(for a wall line: `tiles` ordered and `built`).
`game_over` means the town was abandoned.

Siege events are checked every 50 ticks from the unit array: `siege_arrived` (the attackers are on the map:
`attackers`, `units` by type), `siege_defeated` (none of them is alive any more) and `lord_died` (your lord is
dead).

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
`m` market, `q` quarry, `i` inn, `o` well, `c` chapel or church, `B` other buildings (barracks, armory).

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
