# Round 1 trace analysis: SDK and environment changes

Source: all 148 round 1 trials (`/root/sweep/r1`): the bridge's call logs (`calls.jsonl`, 26,700 calls), the signed
logs (`log.jsonl`) and the Codex rollouts. Four readers went through 32 digested trajectories (the best and worst
trial of each model on each task); counts below are over all trials unless a trial is named.

Marks: **measured** = counted from the logs this session; **code** = read in the bridge; **seen** = what agents
reported in their traces, not checked in the game.

## 1. The game silently drops barracks, mercenary posts and granaries the bridge accepted (measured, code)

| building | queued (bridge said ok) | dropped by the game (`build_refused`) | trials where every one was dropped |
|---|---|---|---|
| barracks | 159 | 142 (89%) | 18 |
| mercenary_post | 214 | 163 (76%) | 17 |
| granary | 222 | 118 (53%) | 18 |

The bridge checks footprint, terrain and a 2-tile margin for barracks and mercenary posts
(`bridge/real_game.py:126`: "the exact rule is not known"), and `find_sites` offers the same spots. The game then drops
the order without a reason, so `build_refused` carries none (`real_game.py:1366`). Skirmish agents without a barracks
or post fight with the starting army only; several of the lowest skirmish scores (ziCEqBm 111, UxAseCY 13, KgrnM5j 0)
never got one. Food agents lost whole turns on granaries; they concluded that new granaries must adjoin the existing
one (seen, ufEoFZE, 2QGptDe, sK4hDQ6, jZYmek5).

**Change:** find the game's rule for these three types (probe placements in a save, as for the other mappers) and put
it in `site_error`, so `find_sites` never offers and `build` never accepts a spot the game drops. Until then: say in
the docs that these three can be dropped, and give `build_refused` the known likely reasons.

This is the one change that affects scores directly: it is a bridge bug, not missing advice.

## 2. Placement ignores builds still queued (code, measured)

`find_sites` and `build` read only the map, not `self._pending`, so two builds queued before time moves can overlap,
and the second is dropped or refused (`real_game.py:471`, `:886`). Agents work around it by advancing one tick after
each build: 1,654 `advance(1)` calls, 1,518 of them straight after a `build`.

**Change:** mask the footprints of pending builds (and walls) in `find_sites` and in `build`'s check, and say so in the
error ("tile (x,y) is taken by a queued granary").

## 3. `advance()` should return what happened (measured, code)

`events(since=N)` filters on the signed log's sequence number (`bridge/server.py:175`), which the docs don't say.
Agents passed ticks (`since=800`, `since=3000`, `since=10000`), got `[]`, and concluded builds were silently ignored
(4 of 8 skirmish digests). Most fall back to `events(since=0)`: 1,367 of 2,226 event reads return the whole history.

**Change:** `advance()` returns the events it crossed (month_end, build_refused, lord deaths) and the next `since`
value; document that `since` is a sequence number. This also removes most `advance(1)` probes.

## 4. Docs: game rules agents had to discover (seen; facts in `.ultragoal/memory/facts.md` where noted)

- A full granary stops deliveries, so `food_produced` stalls when stock is high (5 of 8 food digests; agents report a
  cap of about 250 per granary, not checked). Extra granaries or richer rations were what separated 34–38 from 17–20.
- Buildings packed around the keep, granary or stockpile block the workers' path and stop deliveries (3 of 8 food
  digests; known in facts.md, not in the agent docs).
- Apples arrive in harvest bursts, so months of 0 production are normal (c3Ue5sW gave up believing food was broken;
  it scored 0.0).
- Food needs a granary to count (ebiYDWt built an orchard without one).
- Skirmish: who can hurt what. Archers barely damage buildings, melee cannot reach a lord on the keep, assassins can.
  Enemy stockpiles cannot be destroyed (wZHWNkQ spent about 1,000 ticks on one). `match_end` comes 100–250 ticks
  after a lord dies.
- `state()` fields used but not documented: `idle_peasants` (it is in the code), dead units staying in `units` with
  hp 0, your lord being in the `owner == 1` list (KgrnM5j sent the lord to attack and scored 0).

## 5. API data worth adding (seen)

- Per building: worker present and a reason it is idle (no path, no input, no worker).
- `find_sites`: a distance per site and a `max_dist`; spread results instead of one-tile shifts of the same spot.
- Enemy buildings: `max_hp` (the bridge reads it and drops it) and whether it can be destroyed. The enemy keep reads
  `hp: 0` all game (three digests), which looks like a bridge bug.
- A windowed `map(x0, y0, x1, y1)`: the full map is 160 KB a call, and agents pulled it 209 times.
- "not free" errors should name the blocker (building, unit, terrain, margin, queued build).

## 6. Harness and measurement (measured)

- Codex calls the MCP tools from inside its JavaScript `exec` tool, so `tools/compare.py` reports `mcp_calls 0` for
  everyone. gpt-6-luna drove 12 of 18 games through MCP; its "skipped the docs" label is partly this (MCP agents never
  `ls /bench/docs`). Fix: count `mcp__crusader` in exec inputs, and have the bridge log the transport per call.
- Game calls are a median 15% of agent wall time; the model is the bottleneck, not the game.
- No skirmish agent quit early: 44 games ran 18 months, 28 ended when a lord died.
- 4 setup timeouts came from lanes starting in the same second; stagger lane starts.

## 7. Correction: skirmish razing

Round 1's write-up said the top skirmish games razed their own buildings. They did not. The 5,990 game sent no
`demolish` at all; its 48 building points came from destroying the Rat's buildings (0 → 48 over months 3–9) before it
killed his lord. Only 19 demolish commands were sent in all 72 skirmish games. The open question from the reviews is
still real but different: the Rat rebuilds, so delaying the lord kill to keep razing pays until the 200/(200+months)
decay catches up. Whether that is good play or a loophole is the decision.

## Order of work

1 and 2 first: they are bridge bugs that cost agents their army or their granary, and they change scores. Then 3 and
the doc items in 4, which change what agents know rather than what the game does. 5 and 6 when convenient. Any of
these changes the environment, so later rounds are not directly comparable with round 1: rerun the reference bots
(nop, naive, oracle) after the change and tag the round with the bridge hash.
