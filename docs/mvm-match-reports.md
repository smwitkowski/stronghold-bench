# Match reports and the replay viewer (2026-11-10)

Goal (user, 2026-11-10): after many model-vs-model runs we must be able to say what happened and why. A result row
says who won; this is the tooling that explains it, built so it scales to dozens of matches.

## What a match leaves behind, and when it can be collected

| Evidence | Where | Collected |
|---|---|---|
| Every order, its result, alerts, slice ends | signed log `logs/mvm-league/<run>/logs/<match>.jsonl` | while playing |
| What each model saw, said and noted per turn | `MVM_LLM_TRACE=<file>` on `play` (LLM seat) | **only while playing**: a replay never calls the model |
| Model cost per request | `MVM_LLM_USAGE=<file>` | while playing |
| Every unit's position and health, buildings, both economies | telemetry, `replay --telemetry DIR` | any time afterwards, free |
| The game's own picture | film, `replay --film DIR` | any time afterwards, free |

The current LLM trace records tool calls and their results, including referee refusal text for orders. Reads and
queued orders are different from the signed log's eventual command results: use those results to count accepted and
refused orders at execution. The trace also contains the model's observations and notes, so treat it as match data.

Because a match replays identically from its signed log, everything except the model's own words can be collected
after the fact, at no model cost. Play runs only need the log and the trace.

## Telemetry

```sh
python3 tools/mvm_league.py replay --run llm4 --pair llm4-haiku-sonnet-s1 --match llm4-haiku-vs-sonnet-s1-a --telemetry logs/telemetry
```

Writes `logs/telemetry/<match_id>.telemetry.json.gz` (45-70 KB for these matches) and still prints `REPLAY-SAME`.
`tools/mvm_telemetry.py` reads the game's memory from the droplet host, as the film recorder does; it changes
nothing in the game. Contents: the map as a grid of terrain classes, every live unit every 20 ticks
(`[id, type, owner, u, v, hp]`), buildings with the exact cells they stand on whenever they change, and both seats'
gold, popularity, population, housing, tax and stock at every slice end. Positions are in the game's screen grid
(tile at pixel 16u, 8v), so a viewer has the game's layout without knowing the tile geometry. Run on the droplet
(root); a replay without drawing takes 2-4 minutes per match.

## The report page

```sh
python3 tools/mvm_report.py match --telemetry T.telemetry.json.gz --log LOG.jsonl [--trace TRACE.jsonl] [--film NAME.mp4] --out R.html
python3 tools/mvm_report.py facts --telemetry T.telemetry.json.gz --log LOG.jsonl     # the computed facts as JSON
```

Runs anywhere (no game). One self-contained HTML page (1-1.5 MB) per match, template `tools/mvm_report_page.html`:
- the verdict and a table of computed facts per seat: soldiers recruited, largest army, first attack order, when its
  soldiers reached the enemy keep, soldiers lost and **where** (at home, in the field, at the enemy keep), lord
  health, buildings ordered, orders refused;
- a **replay viewer** drawn from the telemetry: drag to pan, wheel or pinch to zoom, scrub or play the timeline at
  50-1000 ticks/s, hover a unit to identify it, jump to either keep; every soldier, both lords with health bars,
  buildings, and a cross where each soldier was lost;
- key moments (click one to jump the viewer there), curves of soldiers, lord health, gold and population per seat
  with a cursor tied to the viewer's clock, and every order with its result. With a trace, each model's notes.
- `facts` is the machine-readable form for summaries across many matches.

The viewer is a tactical map, not the game's graphics: it shows where everything was, exactly, but not sprites,
fire or animations. For those use the film.

A soldier counts as lost when its unit id is gone before the last frame; "at home" and "at the enemy keep" mean
within 30 grid units of that keep. Disbanded soldiers would count as lost (no LLM match has disbanded any).

## First use: run llm4 (Haiku 5.5 vs Sonnet 5.5 on `mvm-rush-v2`)

- **Match a (Haiku seat 1, wins at tick 8061).** Both armies peak at 38. Sonnet reaches Haiku's keep at tick 3660
  and keeps sending soldiers at it: it recruits 45 in all and loses 41, 19 of them at Haiku's keep, and never takes
  Haiku's lord below 99%. Haiku loses 20, reaches Sonnet's keep at tick 6500 with 17 left against 4 defenders, and
  kills the lord.
- **Match b (Haiku seat 2, wins at tick 4261).** Sonnet orders its attack first (tick 1200, Haiku 1400). The armies
  meet in the open field; Sonnet loses 22 soldiers there and Haiku 4. Haiku reaches the keep at tick 3540 with 34
  soldiers and kills the lord; Sonnet's soldiers never reach Haiku's keep.
- Not established: why Sonnet loses the field fight in b at equal numbers. That needs the viewer around ticks
  2400-3200, or a film of that stretch, and the models' traces (not recorded for this run).

## R2 reports (runs r2-h2h and r2-anchors, 2026-11-14)

One report per R2 game (46) in `logs/reports/r2/<match_id>.html` on crusader-bench-pml, built with
`tools/mvm_report.py match` from the replay telemetry in `logs/telemetry/r2/`, the signed log and the run's trace.
Three games have films in `logs/films/r2/` (named in docs/mvm-ratings.md, "R2"). The result itself is in
docs/mvm-ratings.md; the cross-match why page is R3.

The cross-match why page and its rebuild instructions are documented in [mvm-why.md](mvm-why.md).

## Not built yet
- The game's own graphics with a free camera. Options: film any stretch from any camera position on demand (replays
  are free), stitched full-map pictures at chosen ticks as the viewer's background, or a live replay session a
  person pans in the real game.
- The film camera director follows player 1 only.
