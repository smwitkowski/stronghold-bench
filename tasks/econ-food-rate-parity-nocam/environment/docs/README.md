# Crusader reference (real game)

You play the human lord in a real Stronghold Crusader 1.41 match (Castle Builder, map "A Mighty Oasis"),
started from a saved game (the task instruction describes the town). The game is paused; it moves only when you call
`advance(ticks)`. Your task has a fixed tick budget counted from the start (`tick` 0); once it is spent,
commands are refused. Month k of the run is exactly ticks 800(k-1) to 800k, whatever the in-game
calendar says. When you stop, the rest of the budget is played out with no commands.

## Time

- **Every call costs game time.** Each call except `advance` first lets game time pass, as looking and clicking take
  time for a player: 10 ticks to look (`state`, `events`, `map`, `find_sites`), 20 ticks for a command, and
  2 more ticks for each extra item (each `find_sites` candidate asked for, each soldier recruited, each lot of 5
  traded). The game runs during those ticks, as it does during `advance`, and they come out of your tick budget.
  `advance()` returns every event since the previous `advance`, including those of charged ticks.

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
r = g.advance(800)                     # 1..3000 ticks per call; r["events"] are the events of those ticks
g.events(since=0)                      # month_end, build_refused, demolish_refused, game_over (below)
```

`events(since)` takes an event's `seq` number, not a tick: `advance()` returns `next_since`, the value that gets
only newer events, and `since=0` gets them all.

Every illegal command raises `CrusaderError` with the reason. The same commands are tools on the
`crusader` MCP server (`ascii_map` is `g.map()`). Not available on the real game yet: `trade`,
`recruit`, `move`, `attack`.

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
from the game at that tick. `build_refused` / `demolish_refused` mean the game itself refused a build (`reason` says why) or
demolish you queued. `game_over` means the town was abandoned.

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
`m` market, `q` quarry, `i` inn, `o` well, `c` chapel or church.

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
| hunters_post | 3 | 5 wood |
| granary | 4 | 5 wood |
| inn | 5 | 20 wood, 100 gold |
| chapel | 6 | 250 gold |
| church | 9 | 500 gold |
| well | 3 | 30 gold |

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
