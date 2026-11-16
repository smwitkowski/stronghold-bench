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

To confirm the page is complete and catches edits, rebuild it and compare bytes, then run the tamper check. It must
print three `WHY-CHECK FAIL` lines and `TAMPER-CAUGHT 3/3`:

```sh
cp logs/why/mvm-why.html logs/why/mvm-why.first.html
python3 tools/mvm_why.py build --out logs/why/mvm-why.html && cmp logs/why/mvm-why.first.html logs/why/mvm-why.html
python3 tools/mvm_why.py check --page logs/why/mvm-why.html --tamper-number --tamper-digit --tamper-chart
python3 tools/mvm_why_check.py
```

The page browser check covers light and dark mode at 1280 px and 390 px. It prints `SCROLLWIDTH-390`,
`MIN-CHART-TEXT-390`, `CONTRAST-MIN`, `CONSOLE-ERRORS`, `REQUESTS-EXTERNAL`, `HOVER-EXACT` and `SHOW-ALL`.
Replace `MATCH_ID` and the tick with a match and moment to inspect. Screenshots go to `logs/why-local/shots/`.
Reports and the generated page live under `logs/` and are not committed.

## R3b presentation rules (the plain page)

Declared 2026-11-15, before the R3b build code, after advisor consult (a) (Fable 5.2) on the outline. These rules fix
how the page presents the reasons above; they do not change any claim, measure, falsifier or moment. The page is
still generated by `tools/mvm_why.py` and every number and chart value on it is recomputed by `check`.

Sections, in this order: Summary; How an agent plays a turn; Two games as stories; What each model does; The reasons;
Limits. The Summary says what was run (two models through Codex, two rules, game counts, seeds, how a game is won and
when it is a draw), the headline result, one paragraph per question, and that the reasons are what differed between
the models, not proven causes.

Words. Short sentences (page prose: mean at most 20 words, none over 40; quotes, tables, the shown turn and chart data
excluded). These terms are defined where first used: tick, seat, pair, lord, peace rule, mercenary, enclosed keep;
"accepted" and "refused" order are defined too. R3's phrasings are not used: "falsified", "declared matching test",
"Not fully assessed".

Verdict words. Each reason shows one of three words and one sentence naming the test behind it.
- "Does not hold": the declared falsifier fires.
- "Partly holds": the falsifier does not fire, and either a computed "Against" line is shown (as in R3) or the
  reason's weakness test below fires.
- "Holds": otherwise.
Weakness tests (fire when true): 1.1 Sol had the larger army peak in fewer than 15 of the 18 games; 1.2 fewer than
half of Sol's lost soldiers were lost at the enemy keep; 1.3 fewer than 75% of Luna's lord deaths were beyond the
30-unit radius; 1.4 none beyond its Against line; 2.1 none beyond its Against lines; 2.2 either model lost fewer than
67% of its lost soldiers in the field; 2.3 at least one peace arrival left fewer ticks than v4's median from arrival
to kill; 2.4 none. The R3 context line on draws keeps its computed test and is worded "Holds" or "Does not hold".
(Note: the advisor had seen R3's numbers when proposing these thresholds; 1.2 then reads "Partly holds", which matches
consult (b) of R3.)

Numbers. A value is shown as stored, with a trailing ".0" dropped and a thousands separator on every number of 1,000
or more (ticks included); percentages are whole numbers (round half up) and shown with their fraction ("131 of 267,
49%"). The exact stored value is in the element's title and in the tables. The check compares exact values and the
display rule.

Evidence links. Per reason, the games are ranked by the reason's metric (ties by match id); the top three are shown
as "Strongest examples" and the bottom one as "Weakest fit"; all others are in a collapsed "Show all" list. Metrics:
1.1 Sol recruit gold minus Luna recruit gold; 1.2 Sol soldiers lost at Luna's keep; 1.3 Luna lord distance at its
last sample, games where it died; 2.1 goods bought (negative net trade gold of both seats, summed); 2.2 field losses
of both seats; 2.3 ticks left after the earliest arrival in the game, games with an arrival; 2.4 Luna's gold at the
end. Reason 1.4 shows its two Against games (earliest and latest Sol win) and the Sol win with the lowest mercenary
share as its three, with no weakest fit. Each link keeps the declared moment of R3 and is labelled with it.

The turn loop. The diagram says: the game pauses; each model gets a summary of the state; it calls read tools and
queues orders (at most 12 per turn); both end their turn; the game runs up to 200 ticks, or less when an alert cuts
the turn short (at least 25). The page shows the median and range of ticks between a model's turns per rule, from the
traces, and a table of tools called, with counts per model and rule. One real turn is shown in full: in the typical
v4 game, Sol's turn whose orders include its first accepted attack order. Shown verbatim from the trace: the state
fields it saw (tick, gold, population, popularity, own unit count, enemy units in view), every tool call with its
arguments, every result (results over 600 characters collapsed but present in full), and its note.

What each model does (per model and rule).
- Over time: gold, army (soldiers alive) and population. Every game is a faint line that ends at its end tick (no
  carry-forward); value at each 200-tick grid tick is the game's last sample at or before it; the bold median and the
  min-max band are drawn only where at least half of the rule's games are still running; a strip under the axis shows
  how many games are still running; both rules share the axis 0 to 14,400; the caption says that late in v4 only the
  longer games remain.
- Timing: first accepted order for an economy, military and defence building (mvm_behaviour categories), first
  recruit, first attack: median dot and min-max bar, with the number of games that had the event.
- Order mix: accepted orders by command per game (mean), with the refused share.
- Where soldiers died: four maps (rule x "Sol in seat 1" / "Sol in seat 2") in real map coordinates with the terrain,
  both keeps labelled by model with their 30-unit circles, one mark per lost soldier at its last position, owner by
  shape (circle Sol, triangle Luna) and colour; captions give the count of marks.

Charts per reason. 1.1 paired dot plot per game (recruit gold; Sol circle, Luna triangle) and a panel of gold at tick
4,800 with lines at 150 and 1,200. 1.2 one 100% stacked bar per model (home, field, enemy keep) with counts. 1.3
scatter per game: Luna lord distance at first hit against at its last sample; filled = died; lines at 30. 1.4 stacked
bar per model over every unit type, and a strip of Sol win end ticks by "horse archers recruited: yes/no". 2.1 dot
plot of four rows (model x rule) in three panels: recruit gold, net trade gold, recruits per game. 2.2 as 1.2 for
peace, and a strip of the lowest lord health at the end per seat-game. 2.3 one row per peace seat-game over 0 to
14,400: line at 4,800, first attack, arrival, the ticks left after arrival, and the v4 median arrival-to-kill for
scale. 2.4 one row per peace seat-game: wall tiles above the keep's 25 at the end, shape by model, and the ordered-ring
result per row, next to the accepted wall orders.

Chart practice. One y-axis per panel; a legend when two or more series; series told apart by shape or line style and
a direct label, never colour alone; colours readable in light and dark mode; every chart has a table of the same values.

Stories. The two typical games of R3's rule come before the aggregate charts: a timeline of key moments with the
models' own notes quoted (R3's quote rule) and a link into the match report at each moment.

## Phone charts (narrow variants)

Every chart figure holds two SVGs from the same spec: the desktop one (`data-variant="wide"`, id = chart id, unchanged)
and a phone one (`data-variant="narrow"`, id = chart id + `-narrow`, about 360 units wide so 16-unit text reads at about
15 px on a 375 px screen). The page CSS shows the narrow one below 700 px and the wide one above. Narrow layouts:
over-time charts keep the plot with three axis ticks (0, 7,200, 14,400); timing and order-mix rows put the label and
number on a line above the bar; the v4 paired dot plots keep a short "Game N" column; stacked bars (1.2, 1.4) list
their segment labels under the bar on vertical leaders; the 1.3 scatter puts the y title above the plot; peace 2.1
stacks its three panels; 2.2 puts counts above each bar and the health strip below; 2.3 gives the v4 median its own
label line; loss maps keep map coordinates (404 units wide) with 18-unit keep labels above the circles. Nothing is
dropped: every mark of the wide chart is in the narrow one, and the data table is shared.

`check` lints both SVGs (`chart_lint`) and compares the whole figure, both variants, to a fresh render from recomputed
data, so a changed narrow label fails as `chart:<id>`; `tools/mvm_why_check.py` asserts that a changed narrow number,
a dropped narrow chart and a narrow label outside its viewBox are each rejected. The browser check now requires
`MIN-CHART-TEXT-390` of at least 14.

## Publishing as an artifact

`tools/mvm_why_artifact.py` re-wraps the generated page for a claude.ai Artifact: no document skeleton, a theme-aware
phone-first stylesheet, a sticky section menu, narrow chart variants at full width below 700 px, wide charts
and tables in their own sideways scrollers, and the 24 match
reports copied as supporting pages. The page itself is unchanged, so `mvm_why.py --check` still applies to it.

```
python3 tools/mvm_why_artifact.py --page logs/why/mvm-why.html --reports logs/why/reports --out logs/why-artifact
python3 tools/mvm_why_artifact.py --self-test   # MVM-WHY-ARTIFACT PASS
```
