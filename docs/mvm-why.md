# R3 why page: declared reasons (run R2c)

Declared 2026-11-15, before the page or its generator exist, after advisor consult (a) (Fable 5.2) over the per-seat
measures of all 24 R2c games. The page (`tools/mvm_why.py`) states these reasons and nothing it was not declared to
state; every number on it is recomputed from the run data, and a reason the data stops supporting after a rebuild must
show as failing, not be reworded. Data: run `cdx-h2h` (`mvm-ltn-v4`, 18 games, seeds 1-9 side-swapped) and run
`cdx-peace` (`mvm-ltn-peace-v4`, 6 games, seeds 1-3 side-swapped), GPT-6.1 Sol against GPT-6 Luna through Codex
(docs/mvm-ratings.md "R2c").

Shared definitions. "Sol"/"Luna" are the seats played by each model, whatever the seat number. Medians are over the
seat-games of one model in one run. Per-match facts come from `tools/mvm_report.py facts()`: army (soldiers alive),
army peak and its tick, first accepted attack order, arrival (first sample with >= 5 own soldiers within 30 grid units
of the enemy keep), soldiers lost "at home", "in the field" or "at the enemy keep" (where last seen, 30-unit radius).
Behaviour measures (population, building categories, wall tiles, enclosure, gold at tick 4,800 and at the end) come
from `tools/mvm_behaviour.py` (docs/mvm-behaviour-measure.md). Recruit gold is the gold of accepted `recruit` orders
in the signed log; net trade gold is the sum of accepted `trade` results (negative = goods bought). Lord hp is read
from telemetry frames in which the lord is present (a frame missing a lord that appears again later carries its
previous hp; two telemetry files hold one near-empty frame each). "Lord distance" is from the centre of its own keep,
in the report's grid units (2 per tile across, 1 down).

## Question 1: why does Sol beat Luna on v4?

### Reason 1.1: Sol spends its gold on an army at once; Luna keeps its gold
Measure: recruit gold per seat-game (median, range); unspent gold at tick 4,800 (median; count of Luna games with at
least 1,200 and of Sol games with at most 150); army peak, Sol larger than Luna in how many of 18 games (medians).
Falsified if Luna's recruit gold or army peak matched Sol's in most games.
Moment: each game's Sol army-peak tick.

### Reason 1.2: the war is fought at Luna's keep
Measure: games in which each model's soldiers arrive at the enemy keep (count of 18, median arrival tick); soldiers
lost at home, in the field and at the enemy keep, summed per model over the 18 games.
Falsified if Luna's soldiers reached Sol's keep in a comparable share of games or Sol lost soldiers at home.
Moment: Sol's arrival tick in each game.

### Reason 1.3: Luna's lord is hit at its keep, runs, and is caught in the open
Measure: games in which each lord loses hp (count of 18) and Luna's median first-loss tick; Luna lord distance at first
hp loss (count within 30 units); Luna lord distance at its last sample in the games it died (count beyond 30 units);
accepted move orders that include the lord (median per model).
Falsified if Luna's lord mostly died within 30 units of its keep (then the reason is "the keep was undefended", which
the page must say instead). Lord moves follow the first hit; the page says they are a response, not the first cause.
Moment: Luna's lord first hp loss tick, and the game's end tick.

### Reason 1.4: Sol buys fast mercenaries; Luna buys slaves and trains archers
Measure: share of each model's recruited units that are assassins or horse archers (mercenary post, no weapons
needed) and that are slaves, archers or Arabian archers; end tick range of Sol wins with no horse archer recruited
against Sol wins with horse archers.
Falsified if the two models' recruit mixes overlapped by more than half.
Moment: the end tick of the earliest-ending and the latest-ending Sol win.

Context lines, not reasons: Sol won 8 of 8 decisive games from each seat (seat is not the explanation); the first
accepted attack order does not separate the models (count of games where Luna's is earlier); the two draws are the v4
games with Luna's largest population at tick 4,800.

## Question 2: why did the peace rule give draws and no enclosed keep?

### Reason 2.1: the peace-time gold went into goods and buildings, not an army
Measure: per model, v4 against peace: recruit gold (median), net trade gold (median; games with goods bought), economy
buildings at tick 4,800 (median), unspent gold at 4,800 (seats at or below 200).
Falsified if recruit gold or trade balance were unchanged from v4.
Moment: tick 4,800 in each peace game.

### Reason 2.2: the armies were ranged trained units that died in the field and never reached a kill
Measure: share of each model's peace recruits that are slingers or archers (against v4's assassin and horse-archer
share for Sol); share of each model's losses in the field; games with arrival at the enemy keep (count of 6 per model);
games with lord hp loss and the lowest lord health at the end (no lord at 0).
Falsified if a model's peace army was mostly mercenary melee or most of its losses came at the enemy keep.
Moment: each seat's arrival tick where it exists, otherwise its army-peak tick.

### Reason 2.3: attacks came late, but time was not the binding limit
Measure: first accepted attack tick per model (range); arrival ticks (range); for the peace game with the earliest
arrival at an enemy keep, ticks left after that arrival, against the v4 median of ticks from Sol's arrival to the kill.
Falsified if every peace arrival left fewer ticks than v4's median arrival-to-kill.
Moment: that earliest arrival.

### Reason 2.4: no keep was enclosed because no ring was ordered
Measure: keeps enclosed (of 12, at 4,800 and at the end); own wall tiles at the end beyond the keep's 25 (per model,
range; games with none); accepted wall and gatehouse build orders per model; defence buildings (median); unspent gold
of the seat with the most gold and no wall.
Falsified if a model ordered a closed ring that the measure missed (then the page reports a measure error).
Moment: the end tick of each peace game (the walls as they stood).

## Typical games ("how a game goes")
- v4: among Sol's wins, sorted by end tick, the upper median (index n/2 of the sorted list, 0-based).
- Peace: the game minimising |Sol first accepted attack - Sol's median| + |Luna's first accepted attack - Luna's
  median|; ties broken by match id.
- Timeline fields: economy (population and gold), army (soldiers per seat), first accepted attack per seat, first hp
  loss of each lord, lord hp, end. Quotes: the note of the last turn at or before each key moment (first attack per
  seat, arrival, first lord hp loss, end), quoted verbatim, at most the first 200 characters cut at a word boundary,
  attributed with model, turn and tick; at least three per game.

## Limits the page must state
Game counts (18 and 6) and seeds (1-9, 1-3); the peace stop rule (first 3 pairs all draws); Codex wraps every call
in its own agent prompt (about 25,000 tokens) and its own reasoning, so this compares two models inside Codex, not the
bare models; the peace rule refuses orders only, so units already in range still fight; lost turns (0 in both runs);
not measured: damage sources (who hit whom), pathfinding beyond the enclosure proxy, the 30-unit radius proxy for
"home" and "enemy keep", the models' reasoning beyond their turn notes; two telemetry files hold one near-empty frame
each. The finding is what each model chose to do on one map under one harness, not what either model can do.

## Rebuild

Copy the two run directories from the run host into `logs/mvm-league/`, their telemetry directories into
`logs/peace/telemetry/`, and the league logs into `logs/cdx/`. Run from the repository root:

```sh
python3 tools/mvm_why.py reports --out-dir logs/why/reports
python3 tools/mvm_why.py build --out logs/why/mvm-why.html
python3 tools/mvm_why.py check --page logs/why/mvm-why.html
```

For browser checks, install Playwright's Chromium browser and run, for example:

```sh
uv run --no-project --with playwright python tools/mvm_why_browser_check.py page logs/why/mvm-why.html
uv run --no-project --with playwright python tools/mvm_why_browser_check.py report logs/why/reports/MATCH_ID.html --tick 4800
```

Replace `MATCH_ID` and the tick with a match and moment to inspect. Screenshots go to `logs/why-local/shots/`.
Reports and the generated page live under `logs/` and are not committed.
