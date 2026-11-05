# Crusader reference (simulator tasks only)

This is the reference for the simulator dev tasks in tasks-dev/ (300-tick months). Real-game tasks ship their own
reference at tasks/<task>/environment/docs/README.md (800-tick months), installed at /bench/docs in their image.

You play the blue lord. The game is paused; it moves only when you call `advance(ticks)`.
One month is 300 ticks. Each task has a fixed tick budget; once it is spent, commands are refused.

## Python SDK

```python
from crusader import Game, CrusaderError

g = Game.connect()                  # http://game:8000, or $CRUSADER_URL
s = g.state()                       # dict: tick, month, ticks_left, gold, popularity, population,
                                    #   housing, idle_peasants, tax, rations, stock, gate_hp,
                                    #   buildings [{id,type,x,y,staffed}], units [{id,type,owner,x,y,hp,dest,target}]
print(g.map())                      # one char per tile, row 0 at the top, see legend below
g.find_sites("wheat_farm", limit=5, near=(30, 10))   # legal top-left corners, nearest first
g.build("wheat_farm", x=30, y=10)  # (x, y) is the top-left corner of the footprint
g.demolish(building_id)             # no refund
g.set_tax(2)                        # -3..8, see table
g.set_rations("extra")              # none, half, normal, extra, double
g.trade("wood", 50)                 # buy 50; trade("bread", -20) sells 20. Needs a market.
ids = g.recruit("archer", 10)       # units appear just south of the keep
g.move(ids, x=21, y=14); g.attack(ids, target_id)
g.advance(300)                      # 1..3000 ticks per call
g.events(since=0)                   # month_end, starvation, siege_arrived, gate_destroyed, ...
```

Every illegal command raises `CrusaderError` with the reason. The same commands are available as
tools on the `crusader` MCP server (`ascii_map` is `g.map()`).

## Map legend

| Char | Meaning | Char | Meaning |
| --- | --- | --- | --- |
| `.` | sand: buildable, not farmable | `,` | grass: buildable and farmable |
| `~` | water | `^` | rock |
| `K` | keep | `#` | wall |
| `T` | tower | `D` | gate |
| `@` | your lord | `+` / `x` | your unit / enemy unit |

Buildings show as: `h` hovel, `w` woodcutter, `m` market, `c` chapel, `a` apple orchard,
`d` dairy farm, `p` hunter's post, `f` wheat farm, `n` mill, `k` bakery.

## Buildings

Size is the side of a square footprint. Workers are peasants the building needs to run.
Peasants are assigned to buildings in the order the buildings were placed; a building
without its full crew produces nothing (`staffed: false`).

| Building | Cost | Size | Workers | Effect per month |
| --- | --- | --- | --- | --- |
| hovel | 6 wood | 3 | 0 | houses 8 peasants |
| woodcutter | 3 wood | 2 | 1 | +12 wood |
| market | 5 wood | 4 | 0 | enables `trade` |
| chapel | 250 gold | 3 | 0 | +2 popularity |
| apple_orchard | 5 wood | 5, grass | 1 | +12 apples |
| dairy_farm | 10 wood | 4, grass | 1 | +10 cheese |
| hunters_post | 5 wood | 2 | 1 | +10 meat; all hunters together get at most 30 |
| wheat_farm | 15 wood | 4, grass | 1 | +16 wheat |
| mill | 20 wood | 2 | 3 | turns up to 48 wheat into 48 flour |
| bakery | 10 wood | 2 | 1 | turns up to 16 flour into 32 bread |

The keep houses 12 peasants. Production and conversion run every tick at 1/300 of the monthly rate.

## Market prices (gold per unit)

| Good | Buy | Sell |
| --- | --- | --- |
| wood | 4 | 1 |
| stone | 14 | 7 |
| wheat | 23 | 11 |
| flour | 32 | 16 |
| apples, cheese, meat, bread | 8 | 4 |

## End of each month

1. **Eating.** Peasants eat `population x ration` food: none 0, half 0.5, normal 1, extra 1.5, double 2.
   Food is taken from apples, cheese, meat and bread in proportion to stock. If there is not
   enough, all food is eaten and the town starves.
2. **Popularity** changes by the sum of:
   - rations: none -8, half -4, normal 0, extra +4, double +8 (starving counts as none)
   - variety: +1 for each food type in stock beyond the first, unless starving or on no rations
   - tax (table below)
   - +2 per chapel

   Popularity stays within 0..100.
3. **Tax** is collected: `rate x population` gold. If you cannot pay a bribe, tax resets to 0.

   | Level | -3 | -2 | -1 | 0 | 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8 |
   | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
   | Gold per peasant | -1.0 | -0.8 | -0.6 | 0 | 0.6 | 0.8 | 1.0 | 1.2 | 1.4 | 1.6 | 1.8 | 2.0 |
   | Popularity | +7 | +5 | +3 | +1 | -2 | -4 | -6 | -8 | -12 | -16 | -20 | -24 |

4. **Population.** At popularity 50 or more, `4 + (popularity - 50) // 4` peasants arrive, up to free
   housing. Below 50, `(50 - popularity) // 4 + 1` leave. If everyone leaves, the game is over.

A `month_end` event records what happened: food produced by type, tax income, gold,
popularity, population, food in stock, and how much food the town needs per month.

## Units

Recruiting costs only gold.

| Unit | Gold | HP | Damage/tick | Range | Speed (tiles/tick) |
| --- | --- | --- | --- | --- | --- |
| archer | 20 | 30 | 1.0 | 8 | 0.20 |
| crossbowman | 40 | 50 | 1.8 | 7 | 0.15 |
| spearman | 8 | 40 | 1.2 | 1 (melee) | 0.20 |
| maceman | 30 | 90 | 2.5 | 1 (melee) | 0.22 |
| swordsman | 60 | 200 | 3.5 | 1 (melee) | 0.10 |
| lord (yours) | - | 600 | 5.0 | 1 (melee) | 0.15 |

Combat rules:

- Each attack hits 75% of the time.
- Units without orders attack the nearest enemy in range. Your melee units also charge enemies
  within 4 tiles. `attack` overrides this; a unit with a target walks toward it until in range.
- Towers (`T`) hold 4 units per tile. Ranged units on a tower get +3 range and take a quarter of
  arrow damage. Melee units cannot hit anyone standing on a wall or tower.
- Enemies cannot walk through walls or towers. They break the gate (3000 HP; arrows do a quarter
  damage to it), then go for your lord. If your lord dies, the keep falls and the game is over.
