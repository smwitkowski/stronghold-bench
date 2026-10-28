# Crusader reference (real game)

You play the human lord in a real Stronghold Crusader 1.41 match (Castle Builder, map "A Mighty Oasis").
The game is paused; it moves only when you call `advance(ticks)`. One in-game month is 800 ticks.
Your task has a fixed tick budget; once it is spent, commands are refused.

## Python SDK

```python
from crusader import Game, CrusaderError

g = Game.connect()                     # http://game:8000, or $CRUSADER_URL
s = g.state()                          # tick, month, ticks_left, gold, popularity, population, housing,
                                       #   tax, rations, stock {good: count}, date, buildings [{id,type,x,y}]
rows = g.map().splitlines()            # 400 rows x 400 chars; rows[y][x] is tile (x, y); legend below
g.find_sites("wheat_farm", limit=5, near=(235, 230))  # legal top-left corners, nearest first
g.build("wheat_farm", x=218, y=231)   # (x, y) is the footprint's top-left tile
g.set_tax(0)                           # -3..8: negative = bribe, 0 = no tax, 1..8 = heavier taxes
g.set_rations("normal")                # none, half, normal, extra, double
g.advance(800)                         # 1..3000 ticks per call
g.events(since=0)                      # month_end (food produced, popularity, ...), build_refused, game_over
```

Every illegal command raises `CrusaderError` with the reason. The same commands are tools on the
`crusader` MCP server (`ascii_map` is `g.map()`). Not available on the real game yet: `demolish`,
`trade`, `recruit`, `move`, `attack`.

A build is checked against the map and your stock when you call it, then placed by the game itself
when time next moves. If the game still refuses it, a `build_refused` event appears after `advance`.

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
into bread before anyone can eat it. "Food produced" in a month counts food delivered to the granary.
