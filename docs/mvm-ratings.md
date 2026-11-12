# MVM ratings and league

The league compares SDK policies in side-swapped pairs and also plays policies against built-in lords. Each game starts in a fresh container. Use isolated container names and the supervisor's live-game environment; do not run live commands on a shared or production container.

## Rating method

Ratings use Bradley–Terry win probabilities. A draw contributes half a win to each player. A weak prior keeps estimates finite even for undefeated players. The default anchor is `lord:rat`, fixed at 1000 Elo; a log-odds difference of ln(10) corresponds to 400 Elo. Bootstrap confidence intervals resample **units**, not individual games: a side-swapped pair is one unit, while a lord game is one unit. The reported 95% interval uses the 2.5th and 97.5th percentiles. Two players are reported as separated when their intervals do not overlap. Error rows are excluded and counted.

A lord only plays in seat 2 of its own save. Lord games are not side-swapped, so the seat advantage is part of the lord comparison and of the Rat anchor. These comparisons should not be interpreted as seat-neutral.

## Commands

Run from the repository root. The live `play` and `replay` commands require the game and isolated Docker resources. The default M2 schedule pairs each policy against every other policy in both seats for seeds 1 and 2, and plays each policy against Rat and Wolf for both seeds.

```sh
python3 tools/mvm_league.py play --schedule m2 --run example --jobs 2
python3 tools/mvm_league.py verify --run example
python3 tools/mvm_league.py replay --run example --pair UNIT_ID
python3 tools/mvm_league.py rate --results logs/mvm-league/example/results.jsonl --anchor lord:rat --resamples 2000 --seed 1
python3 tools/mvm_league.py league --dry-run --n 20 --weights 35,25,25,15 --seed 1
```

`play` resumes by skipping match IDs already in the results file. Keep the run's signing key private and retain it with the run for verification and replay. The sampler's default categories are self, snapshots, lords, and exploiters; empty categories are renormalized. Snapshot sampling favors opponents with lower current-policy win rates.

## How to add a model

Implement a policy class using the SDK seat interface and register it with the policy pool. It must submit legal commands and end each turn through the runner. Alternatively, connect an LLM runner as an SDK seat using its own player token; it must follow the same turn barrier and command limits. Do not share a seat token or signing key with the opponent.

## Results (run `mvm2-league`, crusader-bench, 2026-11-10)

Schedule `m2` on the test image `crusader-base:mvm2`: 6 bot pairs x seeds 1-2, each side-swapped (24 matches), plus
each of the 4 bots against the Rat and the Wolf on seeds 1-2 (16 single matches). 40/40 matches finished with a signed
log (`LOGS VERIFIED 40`); 2 earlier rows failed with `BrokenPipeError` when the supervisor's ssh session ended, were
retried on resume, and stay in `results.jsonl` as error rows. Fit: `rate --anchor lord:rat --resamples 2000 --seed 1`.

| Player | Bradley-Terry rating (Elo, Rat = 1000) | 95% interval | Games | W-D-L |
| --- | ---: | --- | ---: | --- |
| lord:wolf | 1460 | 985 - 1966 | 8 | 8-0-0 |
| rush (RushBot) | 1135 | 735 - 1687 | 16 | 12-0-4 |
| lord:rat (anchor) | 1000 | fixed | 8 | 5-0-3 |
| economy (EconomyBot) | 952 | 472 - 1408 | 16 | 8-0-8 |
| nop (NopBot) | 777 | 58 - 1149 | 16 | 4-0-12 |
| turtle (TurtleBot) | 729 | 64 - 1099 | 16 | 3-0-13 |

The Rat's interval is fixed by construction: it is the anchor, so every bootstrap fit is shifted to put it at 1000.
The other intervals are relative to it.

Head to head, five of the six bot pairs went one way from both seats and on both seeds (each 4-0, all by lord death):
rush beats economy, turtle and nop; economy beats turtle and nop. Nop vs turtle split 2-2: all four games went to
the tick cap and seat 2 (the west estate) won every one, so that pair is decided by the seat, not the policy.
Lord matches, bot in seat 1 against the lord in seat 2, all decided at the 18-month cap:

| Bot | vs Rat (s1, s2) | vs Wolf (s1, s2) |
| --- | --- | --- |
| nop | win, win | loss, loss |
| turtle | win, loss | loss, loss |
| economy | loss, loss | loss, loss |
| rush | loss, loss | loss, loss |

### What is and isn't statistically separated

Nothing is separated at 95%: every pair of intervals overlaps. With 2 seeds, the bots deterministic and only 16
games per bot, a unit bootstrap has very few distinct units, and the one-virtual-draw prior pulls everyone toward the
reference. The head-to-head order rush > economy > {turtle, nop} holds in 20/24 bot-vs-bot matches (the other
4 are the seat-decided nop-turtle games), but the rating does not yet carry it, because the lord games cut across it
(see anchors). More seeds add units: separating neighbouring bots would take several times more games. At about 16 s per
200-tick slice with three other games on the droplet (about 5-6.5 minutes for a lord-death match and about 20 minutes
for a cap match), the 40 matches took about 4 hours at two at a time. Prime sandboxes ran the game about 5x faster in
the spike (docs/prime-sandbox-spike.md), but uploading the game files there needs the user's OK.

### Anchor comparison with the ladder

The skirmish ladder (`.ultragoal/memory/facts.md`, ladder line) says a mercenary rush beats the Rat, Pig and Snake,
while the Wolf and the Caliph beat it. Here, with the Rat and the Wolf as anchors:

- **Wolf vs RushBot: agrees.** The Wolf beat every bot on both seeds (8-0), RushBot included, and rates highest.
- **Rat vs RushBot: disagrees.** RushBot lost to the Rat at the cap on both seeds. M1's SDK RushBot recruits Arabian swordsmen every slice it can (at most 10 per slice, bounded by idle peasants and gold): 9 accepted orders of 1-4, about 31 swordsmen by tick ~1770 on both seeds, and orders every swordsman it has at the lord's keep each slice. Against the Rat
  it made 135 (seed 1) and 132 (seed 2) accepted attacks from tick 400 without killing the lord. The ladder's bot is
  also a mercenary Arabian-swordsman rush that attacks the lord every 200 ticks from the start, and beat the Rat 5/5.
  Why the SDK bot fails where the ladder bot wins is not explained yet (candidates, untested: the trickle of 3-4
  swordsmen per slice arriving piecemeal, the attack target, or the referee's skirmish_score at the cap rewarding the
  Rat). It is reported here, not tuned away.
- **The cap score cuts across fighting strength.** NopBot beats the Rat on score at the cap (2/2), while EconomyBot and
  RushBot lose to it on both seeds (TurtleBot wins on seed 1 only). A likely reason (inferred, not measured): NopBot gives
  the Rat nothing to kill. So the fitted order puts nop above turtle; head to head
  they split 2-2, each winning only from seat 2 at the cap. A rating that should track fighting strength needs a stronger rush bot that actually
  kills the Rat, or a cap rule that does not reward passivity. That is a design question for the next milestone.
- Pig, Snake, Caliph and Saladin have scenarios (`bridge/scenarios/mvm-rush-v1-<lord>.json`) but were not run, to keep
  droplet time down. Add them to a schedule file to extend the anchors.

### Model cost (unchanged from M1)

No LLM matches were run. The per-match estimate in docs/re-findings-mvm.md still applies: about $0.31 (Haiku 5.5),
$6.19 (Sonnet 5.5) or $12.38 (Opus 5.5) for a 72-slice match with the same model in both seats, so about $0.62, $12.38
or $24.76 per side-swapped pair. These are planning assumptions (4 requests per slice), not measured usage. The LLM
runner `tools/mvm_llm.py` speaks Chat Completions only. (Superseded: the first LLM pair below ran through OpenRouter and measured the real cost.)

## First LLM pair (run `llm1`, 2026-11-10)

One side-swapped pair on `mvm-rush-v1`, seed 1: Haiku 5.5 against Sonnet 5.5 through OpenRouter, using the LLM seat
`tools/mvm_llm_bot.py` (policy name `llm:<model id>`, schedule `tools/schedules/llm-pair-1.json`). Both matches
finished with signed logs (`LOGS VERIFIED 2`), no timeouts.

| Match | Seat 1 | Seat 2 | Result | Slices |
| --- | --- | --- | --- | ---: |
| a | Haiku 5.5 | Sonnet 5.5 | Haiku wins at the tick cap (score) | 171 |
| b | Sonnet 5.5 | Haiku 5.5 | Haiku wins at the tick cap (score) | 152 |

- **Haiku won from both seats, on score, not by killing the lord.** From the signed logs: Sonnet built a mercenary
  post and little else (3 and 2 hovels), recruited swordsmen and slingers and sent about 100 attack orders per match.
  Haiku built an economy (11 and 24 woodcutters, 6 and 9 hovels, wheat farms), recruited a mixed handful and, in
  match a, attacked a lot (248 orders). Neither lord died. This is the same pattern as the scripted bots: a rush that
  does not kill loses the cap score to an economy (see "The cap score cuts across fighting strength"). One pair on
  one seed is an observation, not a rating.
- **Measured cost: $4.59 for the pair** ($0.29 Haiku, $4.30 Sonnet; 892 requests). Per seat per match: Haiku about
  $0.15, Sonnet about $2.15. Sonnet averaged about $0.011 per request and 1.2 requests per turn.
- **Early stops more than double the turn count.** Alerts ended slices early (average about 90 ticks instead of 200),
  so a cap match took 152-171 turns per seat, not the 72 the estimate assumed. The earlier estimate of 4 requests per
  slice was too high per turn and too low in turns; use the measured per-match figures above.
- **Sonnet 5.5 rejects forced tool use** (`tool_choice: required` gives HTTP 400). The seat uses automatic tool
  choice and fails the match on any rejected request, after a first launch where Sonnet's seat silently did nothing
  (stopped after about one cent; kept on the droplet as `llm1-void-toolchoice`).
- Submission acceptance: Haiku 100% in seat 2, 99% in seat 1; Sonnet 96% and 100%.

### How to run an LLM pair

The current LLM seat fetches `commands` from the referee at match start and exposes the returned scenario-specific
schemas as tools. There is no hand-maintained fallback: a missing command list stops the match. Its system prompt is
the neutral game reference in `docs/mvm-llm-reference.md`. The historical runs below used earlier tool sets and
primers; their observations should not be treated as measurements of the current seat.

The supervisor runs live matches in an isolated environment. The short `f3-smoke` schedule uses
`mvm-ltn-smoke-v3` (the `mvm-ltn-v3` rules with a 1,000-tick cap), Haiku 5.5 and Luna in both seat orders.
Use one shared usage ledger and one budget across all seats and jobs in the run; the budget is a hard stop, not a
per-seat allowance. The key is piped from the vault, never stored:

```sh
sh scripts/with-or-key.sh "MVM_LLM_BUDGET_USD=10 MVM_LLM_TRACE=logs/mvm-league/RUN/trace.jsonl MVM_LLM_USAGE=logs/mvm-league/RUN/usage.jsonl BENCH_TURN_TIMEOUT=900 \
  python3 tools/mvm_league.py play --schedule tools/schedules/f3-smoke.json --run RUN --jobs 2"
python3 tools/mvm_llm_tools_check.py --smoke logs/mvm-league/RUN --usage logs/mvm-league/RUN/usage.jsonl
```

The smoke check requires every model seat to finish and at least five accepted orders per seat, and reports accepted
and refused order counts and cost. A submission acknowledgement alone does not establish that an order was accepted
at execution. The longer `f3-rush.json` and `f3-peace.json` schedules use the same side-swapped models on
`mvm-ltn-v3` and `mvm-ltn-peace-v3` respectively. Verify signed logs separately with `mvm_league.py verify`.

The original pair used this command:

```sh
sh scripts/with-or-key.sh "MVM_LLM_BUDGET_USD=10 MVM_LLM_TRACE=logs/mvm-league/<run>/trace.jsonl MVM_LLM_USAGE=logs/mvm-league/RUN/usage.jsonl BENCH_TURN_TIMEOUT=900 \
  python3 tools/mvm_league.py play --schedule tools/schedules/llm-pair-1.json --run RUN --jobs 2"
```

A match that hits the limit is recorded as an error row and its log is lost, so set the limit with headroom:
budget about $2.50 per Sonnet seat per cap match.

## Decisive LLM matches (runs `llm2`, `llm3`, 2026-11-10)

After the first pair ended twice at the cap, the LLM seat was changed (same for both seats): an `attack_enemy_lord`
tool that scouts the lord through the minimap dots the way RushBot does and orders the named units at him; a prompt
primer from the first pair's logs (mass about 30 swordsmen, the 2000 gold is the army budget, archers defend);
`[]` as "all my soldiers"; and a throttle that skips the model on alert-shortened slices until 150 ticks have passed,
unless its own lord is reported damaged. Why the first pair had no kill: as seat 1 Sonnet's 43-unit attacks went to
ordinary units and never reached the lord (the defender logged no damage); as seat 2 it damaged the lord (567
alerts) but lost its army; both sides spent their gold by month 3 and idled for the rest.

| Run | Seat 1 | Seat 2 | Result | Ticks | Turns |
| --- | --- | --- | --- | ---: | ---: |
| llm2 | Haiku 5.5 | Haiku 5.5 | seat 2 wins, lord dead | 4369 | 82 |
| llm2 | Haiku 5.5 | economy (scripted) | seat 2 (bot) wins, lord dead | 4689 | 96 |
| llm3 a | Haiku 5.5 | Sonnet 5.5 | **Sonnet wins, lord dead** | 4371 | 89 |
| llm3 b | Sonnet 5.5 | Haiku 5.5 | Haiku wins at the tick cap (score) | 14400 | 138 |

- **A model now kills another model's lord** (llm3 a, and the Haiku mirror). All signed logs verify
  (`LOGS VERIFIED 2` for each run).
- **Seat 2 won all four matches**, and all three kills were by seat 2. The pair is split 1-1, so it says nothing
  about which model is stronger; it says the west estate (seat 2) decides these games, as it did for nop vs turtle.
  Explained since: see "Seat fairness" below (unequal starts in the save, fixed in `mvm-rush-v2`).
- **Cost: $0.97 for the llm3 pair** ($0.88 Sonnet, $0.09 Haiku) and $0.07 for llm2, against $4.59 for the first pair:
  the throttle and the early ends cut it to about a fifth.
- Replayed from its signed log: llm3 a (`REPLAY-SAME llm3-haiku-vs-sonnet-s1-a winner=2`), filmed while replaying.
  Not run: replays of the other three matches.

### Filming a match

`replay` takes `--match MATCH_ID` (replay one match of the pair, not both) and `--film DIR` (record it):

```sh
python3 tools/mvm_league.py replay --run llm3 --pair llm3-haiku-sonnet-s1 --match llm3-haiku-vs-sonnet-s1-a --film /root/film/mvm
```

- Writes `DIR/<match_id>.mp4` and `DIR/<match_id>.ticks.json` (the recorder and camera from `tools/film.py`).
- A filmed replay draws every frame (`BENCH_DRAW_EVERY=1`), so it runs far slower than a plain replay: the 4371-tick
  llm3 a match gives a 313 s video (13.6 MB). The replay still has to print `REPLAY-SAME`; a film of a replay that
  differs from the log is not a film of the match.
- No model is called and nothing is spent: the orders come from the log.
- Videos are data, not source: keep them under `logs/replays/` (not committed).

## First LLM pair on the identical start (run `llm4`, 2026-11-10)

Haiku 5.5 against Sonnet 5.5, side-swapped, `mvm-rush-v2`, seed 1, the same LLM seat for both
(`tools/schedules/llm-pair-4.json`, main image `crusader-base:1.41`).

| Match | Seat 1 | Seat 2 | Result | Ticks | Turns |
|---|---|---|---|---|---|
| llm4 a | Haiku 5.5 | Sonnet 5.5 | **Haiku wins, lord dead** | 8061 | 170 |
| llm4 b | Sonnet 5.5 | Haiku 5.5 | **Haiku wins, lord dead** | 4261 | 84 |

- **Haiku won from both seats, both times by killing the lord**: the first LLM pair that is not split by seat. In
  match a Haiku won from seat 1, the seat that loses every scripted mirror rush.
- What the logs show: both models open the same way (hovels, a mercenary post, swordsmen, first attack order at tick
  1200-1400). In match a Sonnet recruited more (45 against 31) and still lost; Haiku built more hovels (8 against 5).
  Why Haiku's assaults land and Sonnet's do not is not analysed yet.
- Every order was accepted (acceptance 1.0 for all four seats). Both signed logs verify (`LOGS VERIFIED 2`),
  and both matches replay from their logs (`REPLAY-SAME` for a and for b).
- Cost: $1.13 ($1.08 Sonnet, $0.05 Haiku).
- One pair on one seed is one data point, not a rating.
- Filmed: match a, `logs/replays/mvm/llm4-haiku-vs-sonnet-s1-a.mp4` (614 s; the replay printed `REPLAY-SAME`). The
  camera director follows player 1, so it sits on Haiku's keep and shows Sonnet's keep only for the kill at the end.
- Not recorded in this run: what each model saw and said per turn. From now on set `MVM_LLM_TRACE=<file>` on `play`:
  the LLM seat appends one JSON line per model turn (the state summary it was given, its tool calls and their results,
  its note). Model turns cannot be replayed, so this has to be captured while playing.

## New map and no-rush rule (runs `llm5`, `llm6`, 2026-11-10)

### The map: Love Thy Neighbour
Ten two-player skirmish maps were surveyed (`tools/mvm_map_survey.py survey`: a fresh skirmish with the AI switched
off at the first tick, then symmetry, keep-to-keep path and resources per side). Love Thy Neighbour was the fairest:

| Map | Mirror fit (tiles that differ) | Path keep to keep | Whole half, seat 1 / seat 2 |
|---|---|---|---|
| Love Thy Neighbour | point, 2.5% | 124 both ways | farmable 4119 / 3859, wood 308 / 369, iron 108 / 145 |
| Too Close for Comfort | point, 5.3% | 115 both ways | farmable 2324 / 2370, wood 700 / 715, iron 577 / 438 (near the keeps: farmable 130 / 422 within 50) |
| Inches Apart (old) | point, 2.8% | 74 both ways | farmable 2068 / 3395, wood 283 / 458, iron 78 / 110 |

The other seven had no ground path between the keeps by the survey's conservative rule, or mirror fits of 8-30%.
Save `bench-mvm-ltn-v1` was authored with the AI off from the first tick, so neither seat has an opening; with
`equal_start` (only the starting troops differ: 5 archers for seat 1) both seats read the same at tick 0: 2088 gold,
14 peasants, 7 spearmen, keep and 4 stockpiles, no food building. Scenario `mvm-ltn-v1`.

Scripted mirrors on it (same policy in both seats): rush vs rush seat 2, 1, 1 (seeds 1-3); economy vs economy seat 2
three times; with peace time rush vs rush seat 2 twice. **Seat 2 won 6 of 8** (Inches Apart: 6 of 6). Fairer, not
neutral: side-swapped pairs stay mandatory. Kills come later than on Inches Apart (tick ~5350 against ~3900), as
the keeps are farther apart.

### The no-rush rule: peace time
`"mvm": {"peace_ticks": 4800}` (scenario `mvm-ltn-peace-v1`): until match tick 4800 (6 game months of the 18) the
referee refuses every attack order (attack, attack_building, attack_ground, attack_wall, dig_tunnel, throw_cow,
set_ladder) and moves or patrols outside the player's own half. `state()` carries `peace_ticks_left`, and the LLM
seat's primer explains it and what the score counts. Checked: scripted rush bots' attack orders are refused with
"peace time: no attacks before tick 4800"; their first kills come at tick ~9700.

### Results: Haiku 5.5 vs Sonnet 5.5, side-swapped, seed 1, traces recorded

| Match | Seat 1 | Seat 2 | Result | Ticks |
|---|---|---|---|---|
| llm5 a, rush allowed | Haiku | Sonnet | **Sonnet wins**, lord dead | 5334 |
| llm5 b, rush allowed | Sonnet | Haiku | **Sonnet wins**, lord dead | 11610 |
| llm6 a, peace to 4800 | Haiku | Sonnet | **Haiku wins**, lord dead | 10376 |
| llm6 b, peace to 4800 | Sonnet | Haiku | **Haiku wins** on score at the cap | 14400 |

**Forbidding the rush flipped the winner: Sonnet won both games with rushing allowed, Haiku won both without.**
All four logs verify and all four replay identically. Cost: llm5 $1.50, llm6 $1.95 (Sonnet $1.40 and $1.85 of it).

What the reports and traces show:
- **llm5 a:** Sonnet orders its all-in at tick 1000 and reaches Haiku's keep at 4680 with 33 swordsmen. Haiku's
  notes say "HOLD at keep, let enemy come to us", but its 26 swordsmen do not fight for the lord: Sonnet loses no
  soldier and kills the lord at 5334 while Haiku still has 26.
- **llm5 b:** both open with swordsmen; Haiku stays home ("do not attack into blob"), Sonnet raises tax to 6, its
  popularity falls to 0, and it re-attacks late with 42 units, killing 18 of Haiku's soldiers at Haiku's keep.
- **llm6 (peace):** Sonnet spends everything on swordsmen during the peace and then raises tax to 6-8 for gold; its
  popularity falls to 0 by tick ~6800-7600 and its population from 25 to 3-4. Haiku keeps tax at 0-5, keeps 30+
  people, and adds cheap slingers (60 soldiers in match a). In a, Sonnet's attack at tick 4800 stalls in the field
  and Haiku kills its lord at 10376; in b, Sonnet loses 27 soldiers at Haiku's keep and Haiku wins on score.
- So in these games the winner was the model whose plan suited the rule, not a steadily stronger model: Sonnet's
  immediate all-in beats Haiku's waiting when it can strike first; when it cannot, its high-tax all-army play ruins
  its economy and Haiku's defence and population hold.

One pair per condition on one seed: four games, not a rating.

Match reports with a pannable replay of both llm4 matches: see docs/mvm-match-reports.md.

## Seat fairness (2026-11-10): why seat 2 won, and `mvm-rush-v2`

**Cause: the two seats do not start equal in `mvm-rush-v1`.** The save `bench-skirmish-v1` was taken 251 ticks into a
skirmish against the Rat, and the Rat (seat 2) had already made its opening. Turning the AI off leaves that opening
in place. Read with `tools/mvm_seat_probe.py` (both seats' state every slice):

| At tick 0 of `mvm-rush-v1` | Seat 1 (east) | Seat 2 (west, the former AI) |
|---|---|---|
| Buildings | keep, stockpile | keep, stockpile, **granary, apple orchard** |
| Food | none | 36 bread |
| Tax | 0 | **+1** |
| Popularity | 98.25 | 100 |
| Wood | 62 | 52 |
| Troops (by tick 600) | 5 archers + 7 spearmen | 12 spearmen |

What each difference does (idle mirror `nop` vs `nop`, seed 1, 14400 ticks):
- **No granary: seat 1's popularity drains to 0** (98 -> 67 at tick 3600 -> 0 by tick 12000) and its population falls
  from 10 to 4. Seat 2 holds 81-100. Counterfactual: seat 1 builds a granary and an orchard in its first two turns
  (probe policy `fed`) and its popularity stays at 100 for the whole match.
- **Tax +1 wins the cap for seat 2.** In that counterfactual seat 2 still won at the cap although seat 1 had the higher
  popularity: the score counts gold earned, and only seat 2 collects tax (2480 -> 2574 gold; seat 1 flat at 2480).
- This is why nop vs turtle split 2-2 by seat, and it tilts every match that reaches the cap.

**The kill race is not seat-biased** for scripted bots on `mvm-rush-v1`. Mirror matches, same policy in both seats:

| Mirror | Seed 1 | Seed 2 | Seed 3 |
|---|---|---|---|
| rush vs rush | seat 1 wins (tick ~4000) | both lords dead (draw) | seat 2 wins |
| economy vs economy | seat 1 wins (tick ~4600) | seat 2 wins | not run |

Two wins each and one double kill: the armies cross and both keeps fall within about 200 ticks of each other, so the
winner is a coin flip on the seed. The three LLM kills by seat 2 (runs llm2, llm3) are therefore not shown to be a
seat effect: three matches of one seed cannot tell a seat bias from that coin flip. What is shown is the cap bias.

The queue order was already ruled out: the referee alternates which seat's orders are queued first every slice
(`first_player` in the signed log).

### `mvm-rush-v2`: both seats start identical

`"mvm": {"equal_start": true}` (scenario `bridge/scenarios/mvm-rush-v2.json`, otherwise identical to v1) makes the
referee give seat 1 what seat 2 has before the match starts (`bridge/mvm_setup.py` `equalize_start`):
- seat 1 gets a granary and an apple orchard, ordered as player 1 near its keep and paid in wood as seat 2 paid;
- seat 2's tax is set to seat 1's (0);
- the starting troops that differ are disbanded: seat 1's 5 archers and 5 of seat 2's 9 spearmen. With the men the
  game sends in during the first 200 ticks, each seat has 7 spearmen;
- 400 setup ticks run with both seats idle, so the disbanded men are back at the fire and the starting goods have
  arrived; then both popularities are set to the higher one. These are not match ticks: the match still starts at
  tick 0 with the full 14400.

The signed log's `mvm_start` row records each seat's tax, popularity, buildings and troops before and after.
**Use v2 for new matches; v1 stays frozen so its logs replay.** The main image `crusader-base:1.41` carries v2 since
2026-11-10 (rebuilt after the merge: `GUARD PASS 24/24 identical`, and the v1 log of llm3 a still prints
`REPLAY-SAME` on it).

At tick 0 of v2 both seats read the same on every number the probe takes (seed 1, image tag `crusader-base:mvm3`):
gold 2442, popularity 100, population 10, 9 idle peasants, tax 0, wood 90, stone 50, bread 60, 7 spearmen, and keep,
stockpile, granary, apple orchard. They stay equal in an idle game (2480 gold, 59 bread at ticks 200 and 400). Gold is
2442 and not 2000 because the game's starting goods arrive during the setup ticks; in v1 the same 480 arrived during
the first 600 match ticks.

Checks on v2 (seed 1):
- `nop` vs `nop` to the cap: the two seats read the same to the end (gold 2480, popularity 100, population 10,
  7 soldiers, 7 buildings) and the match is a **draw at the cap** (v1: seat 2 wins).
- Side-swapped pair rush vs economy (run `seatfair`): **rush wins from both seats** (lord dead at tick 4023 from seat
  1, 3812 from seat 2); both logs verify and both replays print `REPLAY-SAME`, so the setup ticks keep matches
  replayable.

**What is still not equal is the position, and it decides mirror rushes.** Same mirrors as above, on v2:

| Mirror on v2 | Seed 1 | Seed 2 | Seed 3 |
|---|---|---|---|
| rush vs rush | seat 2 wins (tick ~3870) | seat 2 wins (~3850) | seat 2 wins (~3960) |
| economy vs economy | seat 2 wins (~4510) | seat 2 wins | seat 2 wins |

Seat 2 won all six. In a mirror both armies leave at the same tick and both keeps are close to falling at the end, so
whichever army reaches the lord a little sooner wins every time. The league data shows the same edge against idle
defenders: the rush kills 15 to 200 ticks sooner from seat 2 (3903 vs 3970, 3963 vs 3978, 4004 vs 4209, 4021 vs 4111).
The cause inside the map (path, keep entrance, where the lord stands) is not established. An intermediate version of
v2 that left the troops unequal (seat 1 keeping its 5 archers) went the other way, seat 1 winning 6 of 8, so the
archers at the keep are worth more than this positional edge.

What this means for matches: a side-swapped pair still cancels the position, and a clearly better player wins from
both seats (rush beats economy from both). Two equal players split a pair by seat, which counts as even. A single
game between near-equal players says little; always play pairs.

Still unequal in v2:
- The position: seat 2 (west) wins mirrored rushes, as above.
- The estates: the west one has more farmland, wood and iron (docs/re-findings-mvm.md).
- The building sites: seat 1's granary and orchard are where `find_sites` put them, not a mirror image of seat 2's.
- Lord scenarios (`mvm-rush-v1-<lord>`) are unchanged: the lord keeps its own opening, as it must.

Probe: `python3 tools/mvm_seat_probe.py P1 P2 [--seed N] [--scenario S] [--out FILE] [--slices N] [--full]` (on the
droplet; `BENCH_IMAGE` picks the image). Policies are the league's, plus the probe-only `fed`. Data from these runs:
`logs/seat/*.jsonl` (not committed).

## Castle2 vs rush

`castle2` is an extra scripted policy for `mvm-ltn-v2`, not part of the default M2 league or sampler.
It builds 3 stockpiles, buys the ring's stone at the market, lays a stone ring round the keep that routes
around buildings and rock, closes one gap with a gatehouse, puts 2 lookout towers on the ring and walks 8 Arabian
archers onto the towers in one move each, along a path it checks first. Once the ring is built it asks the game's own
path-region test (0x4A5320, through the env-gated `mvm_diagnostics` action `ring`) whether the enemy can walk from
outside the ring to the keep; `ring_closed` records that answer, both in the castle2 seat's `orders` entry and at the
top level of each result row. The live smoke `mvm-castle2-ring` proves the test both ways: each seat's ring reads
closed, and after a 3-tile strip of wall is deleted it reads open, with the other seat's answer unchanged (21/21
assertions, 2026-11-11).

The schedule covers seeds 1–3 in both seat orders:

```sh
BENCH_IMAGE=crusader-base:siege python3 tools/mvm_league.py play --schedule tools/schedules/sie-castle2.json --run sie-castle2 --jobs 2
python3 tools/mvm_siege_check.py --castle2-doc logs/mvm-league/sie-castle2/results.jsonl docs/mvm-ratings.md
```

Measured 2026-11-11 (image built from the bridge at bb8fc12, `mvm-ltn-v2`):

| seed | p1 | p2 | winner | reason | ticks | ring_closed |
|---|---|---|---|---|---|---|
| 1 | castle2 | rush | None | tick cap | 14400 | True |
| 1 | rush | castle2 | 2 | tick cap | 14400 | True |
| 2 | castle2 | rush | 1 | tick cap | 14400 | True |
| 2 | rush | castle2 | 2 | tick cap | 14400 | True |
| 3 | castle2 | rush | None | tick cap | 14400 | True |
| 3 | rush | castle2 | 2 | tick cap | 14400 | True |

The closed castle holds. In all 6 matches castle2's ring read closed, its lord was alive at the 14400-tick cap, and the
rush never won. Castle2 won 4 on the cap rule; 2 were undecided (winner None) on the cap. Compare F1's `castle`, whose
ring had gaps and lost 12 of 12 ("Turtle vs rush"). castle2 plays only 21 orders a match: once the ring stands it
waits. Its walls are 141 tiles for seat 1 and 181 for seat 2 (the ring follows each side's terrain).

## Siege vs castle2

The `siege` policy builds an engineers guild, recruits engineers and builds catapults. It selects a visible
nearby gatehouse, tower or wall, then moves catapults toward a point about 22 tiles outside the visible ring.
It retries stalled moves and attacks once in range; it buys ammunition when empty. Once a targeted gatehouse
or wall disappears from view, it treats that as a breach, recruits Arabian swordsmen and sends them through it toward the lord.
Disappearance from view is the bot’s observation, not proof that a breach occurred.
The `sie-siege` schedule uses `mvm-ltn-v3`, seeds 1–3, with both seat orders. The `sie-pairs`
validation schedule uses seed 1 and both seat orders on each of `mvm-ltn-v3`, `mvm-ltn-peace-v3`, and
`mvm-rush-v4`. The `sie-siege` results are below; they show a closed castle holding, not a siege breaking it.

Run in the isolated supervisor live-game environment, with the rebuilt image and signing key retained:

```sh
python3 tools/mvm_league.py play --schedule tools/schedules/sie-siege.json --run sie-siege --jobs 2
python3 tools/mvm_league.py verify --run sie-siege
python3 tools/mvm_league.py replay --run sie-siege --pair UNIT_ID
python3 tools/mvm_siege_check.py --siege-doc logs/mvm-league/sie-siege/results.jsonl docs/mvm-ratings.md
python3 tools/mvm_league.py play --schedule tools/schedules/sie-pairs.json --run sie-pairs --jobs 2
python3 tools/mvm_league.py verify --run sie-pairs
python3 tools/mvm_league.py replay --run sie-pairs --pair UNIT_ID
```

Replay each unit and check for `REPLAY-SAME`. The `engines` count is a lower bound: it counts distinct
catapults seen in the siege seat’s observations, not necessarily every engine built. Each row records it in the
siege seat's `orders` entry (with `engines_fired`, counted from ammunition drops) and at the top level as `engines`.

Measured on 2026-11-11 (`sie-siege`, image `crusader-base:siege`, siege bot at b38bef0):

| seed | p1 | p2 | winner | reason | ticks | engines | engines_fired | castle2 ring_closed |
|---|---|---|---|---|---|---|---|---|
| 1 | siege | castle2 | 1 | tick cap | 14400 | 2 | 2 | true |
| 1 | castle2 | siege | 2 | tick cap | 14400 | 2 | 2 | true |
| 2 | siege | castle2 | 2 | tick cap | 14400 | 2 | 2 | true |
| 2 | castle2 | siege | 2 | tick cap | 14400 | 2 | 2 | true |
| 3 | siege | castle2 | 1 | tick cap | 14400 | 2 | 2 | true |
| 3 | castle2 | siege | 2 | tick cap | 14400 | 2 | 2 | true |

Every match reached the tick cap; no siege broke castle2 or killed its lord. The catapults reach range and fire
(2 of 2 every match; the earlier gatehouse-first stand-off at c5ecade fired 0 because its point lay inside the ring),
yet castle2's ring stayed closed. The siege side won the cap decision in 5 of 6: both seat orders in seeds 1 and 3,
and in seed 2 seat 2 won both orders, so castle2's only win came from the seat. Two catapults per match do not
take a closed stone ring in 14400 ticks, so a siege policy needs more engines, a tunnel, or a longer match to
force a breach.
`engines_fired` is likewise a lower bound, counting engines whose observed ammunition decreased. Results have not
yet been supplied; no outcome is claimed here.

## Turtle vs rush (run `cas-turtle`, F1, crusader-bench, 2026-11-10)

Does a castle hold against the rush? Policy `castle` (`tools/mvm_bots.py` CastleBot) lays a square ring of stone wall 9
tiles out from its keep's middle on turn 0 (each side as the runs of free map tiles on it, so buildings and rock leave
gaps), two lookout towers inside on turn 1, a mercenary post, then Arabian archers (up to 8) sent onto the towers every
5 turns. RushBot is unchanged. Map `mvm-ltn-v2` (Love Thy Neighbour, sdk_level 5, identical starts: 48 stone, 100 wood,
2088 gold), seeds 1-3, both seat orders, image `crusader-base:castle`. Schedule `tools/schedules/cas-turtle.json`:

```
python3 tools/mvm_league.py play --schedule tools/schedules/cas-turtle.json --run cas-turtle --jobs 2
```

| seed | p1 | p2 | winner | reason | ticks | castle walls | castle towers | castle orders accepted / refused at execution | rush orders accepted |
|---|---|---|---|---|---|---|---|---|---|
| 1 | castle | rush | 2 | lord dead | 5405 | 64 | 1 | 29 / 1 | 92 |
| 1 | rush | castle | 1 | lord dead | 5914 | 60 | 2 | 52 / 0 | 119 |
| 2 | castle | rush | 2 | lord dead | 5408 | 55 | 2 | 46 / 1 | 98 |
| 2 | rush | castle | 1 | lord dead | 5820 | 60 | 2 | 48 / 0 | 110 |
| 3 | castle | rush | 2 | lord dead | 5443 | 64 | 1 | 29 / 1 | 94 |
| 3 | rush | castle | 1 | lord dead | 5861 | 60 | 2 | 48 / 0 | 109 |

**The turtle never held.** The rush killed the castle's lord in all 6 matches, from both seats, at ticks 5405-5914
(about 7-8 months). No order of either bot was refused at submission. The castle's
one execution refusal from seat 1 was its second lookout tower in seeds 1 and 3 ("needs 10 stone; have 8": the ring
had used the stone) and an east wall run in seed 2 ("tile (273,201) is not free"). The walls went up (55-64 tiles a
match) but the ring was never closed: the free-tile runs leave gaps where the keep's buildings and rough ground sit
(in seed 1 from seat 1, the south side was laid as x 255-260 and 268-273, leaving 261-267 open, and the east side
broke at y 197), and the rush's Arabian swordsmen walk through the gaps. As the brief asked, the game was not tuned. A
closed ring (a gatehouse in the gap, stone bought for the full perimeter) is the obvious next turtle; it also needs the
archers' path onto the towers, which this bot does not check. `mvm-ltn-v2` uses the 7-8 month rush clock in the table
above as its baseline.

`python3 tools/mvm_castle_check.py --turtle-doc logs/mvm-league/cas-turtle/results.jsonl docs/mvm-ratings.md` checks
this table against the results file row for row.

## Castle pairs on each new scenario (run `cas-pairs`, F1, crusader-bench, 2026-11-11)

Castle vs rush, seed 1, both seat orders, on each sdk_level 5 scenario (`tools/schedules/cas-pairs.json`). All 6 logs
verify (`mvm_league.py verify --run cas-pairs` prints `LOGS VERIFIED 6`), and each pair replays the same.

| scenario | p1 | p2 | winner | reason | ticks | castle walls / towers | castle orders accepted / refused at execution | rush orders accepted / refused at submission |
|---|---|---|---|---|---|---|---|---|
| mvm-ltn-v2 | castle | rush | 2 | lord dead | 5405 | 64 / 1 | 29 / 1 | 92 / 0 |
| mvm-ltn-v2 | rush | castle | 1 | lord dead | 5914 | 60 / 2 | 52 / 0 | 119 / 0 |
| mvm-ltn-peace-v2 | castle | rush | 2 | lord dead | 9867 | 64 / 1 | 39 / 8 | 95 / 22 |
| mvm-ltn-peace-v2 | rush | castle | 1 | lord dead | 10827 | 60 / 2 | 60 / 0 | 116 / 22 |
| mvm-rush-v3 | castle | rush | 2 | lord dead | 3946 | 65 / 1 | 26 / 1 | 95 / 0 |
| mvm-rush-v3 | rush | castle | 1 | lord dead | 4440 | 60 / 2 | 51 / 1 | 116 / 0 |

The ltn-v2 rows repeat the seed-1 turtle matches tick for tick. Peace time delays the kill by about 4,500 ticks. The
rush's 22 submission refusals appear only on the peace scenario, in both seat orders, so they come from the peace rule.
The turtle does not hold there either: the castle gets the peace window and the same gapped ring. The castle's
execution refusals are its second lookout tower ("needs ... 10 stone; have ... 8"), one "tile ... is not free" wall or
tower site, and, on peace-v2 from seat 1, 7 archer recruits with no idle peasant at the campfire. On the small
`mvm-rush-v3` map the rush arrives soonest (3946-4440 ticks).

## Full-surface LLM matches (F3)

Runs `f3-smoke`, `f3-rush` and `f3-peace`, crusader-bench, 2026-11-12. Haiku 5.5 (`anthropic/claude-haiku-5.5`) vs
GPT-6 Luna (`openai/gpt-6-luna`), side-swapped, seed 1, image `crusader-base:f3`. Both seats got the full referee
command list as tools (45 on these scenarios, generated from the referee's `commands` read) and the neutral reference
`docs/mvm-llm-reference.md` as the system prompt, with no strategy primer and no `attack_enemy_lord` shortcut. Traces
on, all logs verify, total model spend $2.27 for the six matches (smoke $0.09, rush $1.17, peace $1.01).

**Result: seat 1 won all four, every one on score at the 14,400-tick cap. No lord died, no siege engine was built, and
only one short wall was queued.** Each model won once per scenario, always from seat 1. That is one seed per condition;
it says nothing about which model is stronger, and the seat-1 sweep is itself the main finding to chase.

Per model, across the four matches (`python3 tools/mvm_llm_tools_check.py --table logs/mvm-league/f3-rush
logs/mvm-league/f3-peace --usage logs/mvm-league/f3-usage.jsonl`; buildings and walls count accepted orders, and
"Wall tiles requested" counts tiles in accepted `build_wall` lines):

| Model | Matches | Wins | Buildings | Wall tiles requested | Towers | Gatehouses | Engines | Recruits | Commands used | Order-cap refusals | Cost |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| anthropic/claude-haiku-5.5 | 4 | 2 | apple_orchard: 4, armory: 4, barracks: 4, fletcher: 1, granary: 1, hovel: 18, hunters_post: 2, market: 4, mercenary_post: 4, mill: 1, poleturner: 4, well: 1, wheat_farm: 6, woodcutter: 43 | — | 0 | 0 | — | arabian_archer: 10, slave: 76, spearman: 13 | attack: 65, build: 97, demolish: 5, move: 68, recruit: 19, set_rations: 15, set_stance: 2, set_tax: 25, trade: 307 | 0 submission; 0 execution | $1.629781 |
| openai/gpt-6-luna | 4 | 2 | apple_orchard: 7, armory: 2, barracks: 9, chapel: 1, dairy_farm: 1, defense_turret: 2, fletcher: 2, granary: 3, hovel: 14, hunters_post: 4, market: 3, mercenary_post: 11, poleturner: 1, small_garden: 7, woodcutter: 25 | wall: 9 | 2 | 0 | — | arabian_archer: 77, archer: 1, slave: 12, slinger: 82, spearman: 3 | attack: 235, build: 92, build_wall: 1, demolish: 5, move: 94, recruit: 40, set_rations: 12, set_stance: 17, set_tax: 38, set_workshop_product: 2, trade: 38 | 0 submission; 0 execution | $0.543919 |

What happened in each match (from the signed logs, the traces' turn notes and the replay telemetry):

f3-rush-haiku-vs-luna-s1-a (mvm-ltn-v3, Haiku seat 1): anthropic/claude-haiku-5.5 won on score at the tick cap. Haiku built an economy (13 woodcutters, mill, well, armory, poleturner) and spent most of its orders on the market (114 trades, buying food), recruiting a few spearmen, Arabian archers and 22 slaves; Luna built almost no economy (2 woodcutters, 4 orchards) and put its gold into 22 Arabian archers and 45 slingers, then sent 70 attack orders, including focus fire on Haiku's lord in the last turn. Neither side built a wall, tower or engine; the armies ended at 27 (Haiku) and 25 soldiers, Haiku's lord ended at 99% health, and Haiku's score (164, from kill points) led by more than 5%. Order cap refusals in this match: 0.

f3-rush-haiku-vs-luna-s1-b (mvm-ltn-v3, Luna seat 1): openai/gpt-6-luna won on score at the tick cap. Luna built only hovels, a hunter's post and a mercenary post and recruited 26 Arabian archers and 15 slingers; Haiku built a fuller town (10 woodcutters, 3 wheat farms, armory, poleturner) but 6 of its spearman orders were refused for lack of spears, so it recruited only 6 spearmen and 19 slaves. By the end Luna had 41 soldiers and Haiku 1; Luna chased Haiku's retreating lord and had it down to 78% health when the cap came. No walls, towers or engines. Order cap refusals in this match: 0.

f3-peace-haiku-vs-luna-s1-a (mvm-ltn-peace-v3, Haiku seat 1): anthropic/claude-haiku-5.5 won on score at the tick cap. Luna was the only model in the four matches to use castle pieces: two defense turrets and a 9-tile wall line queued at tick 1600 (its first two wall orders were refused, one for a blocked tile and one for crossing into the enemy half), plus 21 woodcutters, 7 small gardens and a dairy farm, with tax raised to 8 and 26 Arabian archers. Haiku again bought food on the market (112 executed trades; most of its 60 execution refusals were buys it could not pay for) with tax at -3 and half rations, and recruited archers, spearmen and slaves. Both towns starved down to 4-6 people at popularity 0-9; Haiku's score (193, from kill points) led at the cap. No siege engine was built. Order cap refusals in this match: 0.

f3-peace-haiku-vs-luna-s1-b (mvm-ltn-peace-v3, Luna seat 1): openai/gpt-6-luna won on score at the tick cap. Luna ordered 8 barracks and 8 mercenary posts and recruited 22 slingers plus a few archers, spearmen and slaves, with tax between -1 and 8; Haiku built farms, orchards and woodcutters, but its only recruits were 25 slaves; its 3 spearman orders were refused for lack of spears. Luna ended with 22 soldiers against 1 and its score led at the cap. No walls, towers or engines. Order cap refusals in this match: 0.

### Castle, siege and the order cap

- **Castle:** across 1,177 executed orders in the four matches, one wall line (9 tiles, Luna, peace a) and two
  defense turrets were built. No gatehouse, stone tower, moat, pitch or killing pit was ordered, by either model.
  Both models know these exist: the tools list carries every one, and the reference gives their prices.
- **Siege:** no `build_siege`, no engineers, laddermen or tunnelers, in any match.
- **Order cap: it did not block castle building.** 0 refusals for the order cap in all four matches, at submission and
  at execution (counted from the traces and the signed logs). Measured from the signed logs, the most orders a seat
  queued in one turn was 4-6 for Haiku and 5-12 for Luna, depending on the match. Luna queued exactly 12 in
  3 of its 77 turns in peace a, which the cap allows. The rule stays as it is.
- **Where orders were refused instead:** Haiku's refusals were mostly market buys it could not pay for (it kept
  buying food each turn) and spearmen without spears; Luna's were placements on taken tiles.

### Replays and a referee race found on the way

All four matches replay to the same slice fingerprints and the same winner. The two peace matches failed the replay
check more than once with `executed commands or results differ`: the game was identical, only the text of some
refusals differed. Cause: inside a paused turn, the bridge's affordability check (`trade` and recruits in
`bridge/real_game.py`) reads live gold minus this pause's reservations, and the game sometimes processes an earlier
queued buy during the pause, so the same spend is counted twice ("you have -127 not yet spent" in one run, 28 in the
other). It depends on droplet load; LLM seats, which queue many refused buys, expose it far more than the scripted
bots did. It changed no outcome here, but near a gold boundary it could turn a refusal into an acceptance. The fix
(read stock once per pause) is in the bridge's game code, outside F3, and is left as follow-up work.

Reports: one HTML page per match, built from the replay telemetry, the signed log and the trace
(`tools/mvm_report.py`), in `logs/reports/f3/` on crusader-bench.

### Per match

| Match | Model | Seat | Winner | Reason | Ticks | Executed commands | Buildings | Wall tiles requested | Engines | Recruits | Tax/rations | Accepted | Refused | Order-cap refusals | Cost |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| f3-peace-haiku-vs-luna-s1-a | anthropic/claude-haiku-5.5 | 1 | anthropic/claude-haiku-5.5 | tick cap | 14400 | attack: 31, build: 21, move: 3, recruit: 6, set_rations: 9, set_tax: 5, trade: 112 | armory: 1, barracks: 1, fletcher: 1, hovel: 5, hunters_post: 1, market: 1, mercenary_post: 1, poleturner: 1, woodcutter: 9 | — | — | arabian_archer: 5, slave: 10, spearman: 6 | set_rations=half: 6, set_rations=normal: 3, set_tax=-1: 1, set_tax=-3: 4 | 187 | 2 submission; 60 execution | 0 submission; 0 execution | $0.459202 |
| f3-peace-haiku-vs-luna-s1-a | openai/gpt-6-luna | 2 | anthropic/claude-haiku-5.5 | tick cap | 14400 | attack: 54, build: 43, build_wall: 1, move: 35, recruit: 10, set_rations: 6, set_stance: 11, set_tax: 13, trade: 15 | apple_orchard: 1, armory: 1, barracks: 1, chapel: 1, dairy_farm: 1, defense_turret: 2, fletcher: 1, granary: 1, hovel: 3, hunters_post: 1, market: 1, mercenary_post: 1, small_garden: 7, woodcutter: 21 | wall: 9 | — | arabian_archer: 26 | set_rations=extra: 1, set_rations=half: 2, set_rations=none: 1, set_rations=normal: 2, set_tax=0: 2, set_tax=2: 4, set_tax=4: 4, set_tax=8: 3 | 188 | 4 submission; 7 execution | 0 submission; 0 execution | $0.137493 |
| f3-peace-haiku-vs-luna-s1-b | openai/gpt-6-luna | 1 | openai/gpt-6-luna | tick cap | 14400 | attack: 47, build: 29, demolish: 5, move: 19, recruit: 11, set_rations: 6, set_stance: 4, set_tax: 20, set_workshop_product: 2, trade: 23 | apple_orchard: 2, armory: 1, barracks: 8, fletcher: 1, granary: 1, hovel: 3, hunters_post: 1, market: 1, mercenary_post: 8, poleturner: 1, woodcutter: 2 | — | — | arabian_archer: 3, archer: 1, slave: 12, slinger: 22, spearman: 3 | set_rations=extra: 1, set_rations=half: 2, set_rations=normal: 3, set_tax=-1: 1, set_tax=0: 5, set_tax=1: 4, set_tax=2: 6, set_tax=3: 2, set_tax=8: 2 | 166 | 1 submission; 12 execution | 0 submission; 0 execution | $0.135880 |
| f3-peace-haiku-vs-luna-s1-b | anthropic/claude-haiku-5.5 | 2 | openai/gpt-6-luna | tick cap | 14400 | attack: 16, build: 27, demolish: 5, move: 5, recruit: 2, set_rations: 1, set_stance: 1, set_tax: 3, trade: 12 | apple_orchard: 3, armory: 1, barracks: 1, granary: 1, hovel: 4, market: 1, mercenary_post: 1, poleturner: 1, wheat_farm: 3, woodcutter: 11 | — | — | slave: 25 | set_rations=normal: 1, set_tax=0: 2, set_tax=2: 1 | 72 | 1 submission; 11 execution | 0 submission; 0 execution | $0.272868 |
| f3-rush-haiku-vs-luna-s1-a | anthropic/claude-haiku-5.5 | 1 | anthropic/claude-haiku-5.5 | tick cap | 14400 | attack: 7, build: 25, move: 2, recruit: 5, set_rations: 2, set_tax: 7, trade: 114 | armory: 1, barracks: 1, hovel: 5, market: 1, mercenary_post: 1, mill: 1, poleturner: 1, well: 1, woodcutter: 13 | — | — | arabian_archer: 5, slave: 22, spearman: 1 | set_rations=half: 1, set_rations=normal: 1, set_tax=-1: 1, set_tax=-2: 1, set_tax=-3: 1, set_tax=0: 3, set_tax=2: 1 | 162 | 2 submission; 53 execution | 0 submission; 0 execution | $0.438083 |
| f3-rush-haiku-vs-luna-s1-a | openai/gpt-6-luna | 2 | anthropic/claude-haiku-5.5 | tick cap | 14400 | attack: 70, build: 14, move: 20, recruit: 12, set_stance: 2, set_tax: 2 | apple_orchard: 4, granary: 1, hovel: 4, hunters_post: 1, market: 1, mercenary_post: 1, woodcutter: 2 | — | — | arabian_archer: 22, slinger: 45 | set_tax=2: 1, set_tax=3: 1 | 120 | 12 submission; 3 execution | 0 submission; 0 execution | $0.156393 |
| f3-rush-haiku-vs-luna-s1-b | openai/gpt-6-luna | 1 | openai/gpt-6-luna | tick cap | 14400 | attack: 64, build: 6, move: 20, recruit: 7, set_tax: 3 | hovel: 4, hunters_post: 1, mercenary_post: 1 | — | — | arabian_archer: 26, slinger: 15 | set_tax=-3: 1, set_tax=2: 2 | 100 | 2 submission; 2 execution | 0 submission; 0 execution | $0.114153 |
| f3-rush-haiku-vs-luna-s1-b | anthropic/claude-haiku-5.5 | 2 | openai/gpt-6-luna | tick cap | 14400 | attack: 11, build: 24, move: 58, recruit: 6, set_rations: 3, set_stance: 1, set_tax: 10, trade: 69 | apple_orchard: 1, armory: 1, barracks: 1, hovel: 4, hunters_post: 1, market: 1, mercenary_post: 1, poleturner: 1, wheat_farm: 3, woodcutter: 10 | — | — | slave: 19, spearman: 6 | set_rations=half: 2, set_rations=normal: 1, set_tax=-1: 2, set_tax=-2: 1, set_tax=-3: 4, set_tax=0: 2, set_tax=2: 1 | 182 | 3 submission; 19 execution | 0 submission; 0 execution | $0.459627 |

## League sampler

`tools/mvm_league_sampler.py` samples training opponents as data, not a trainer: the current policy (self-play),
frozen snapshots sampled by prioritized fictitious self-play with weight (1 - p)^2 (p = the current policy's win rate
against the snapshot, draws half, a 0.01 floor so no snapshot starves), the built-in lords, and exploiter slots.
The default split 35/25/25/15 is configurable with `--weights`; an empty category's weight is spread over the
others. `league --dry-run --n N` prints N sampled rows from a small example pool. Offline check:
`python3 tools/mvm_league_check.py`.

## Running a league

- Run long schedules detached on the droplet:
  `BENCH_GIT_SHA=<sha> BENCH_IMAGE=<image> nohup python3 tools/mvm_league.py play --schedule m2 --run <run> --jobs 2 > logs/<run>.log 2>&1 < /dev/null &`.
  A dying ssh session otherwise breaks stdout and fails matches. Count the other sessions' game containers against
  the droplet's 5-game limit before choosing `--jobs`.
- The droplet copy has no `.git`; without `BENCH_GIT_SHA` the rows record `git_sha: unknown`.
- `play` skips match ids that already have a success row and retries error rows. Results live in
  `logs/mvm-league/<run>/results.jsonl`, signed logs in `logs/mvm-league/<run>/logs/`, the run's HMAC key in
  `logs/mvm-league/<run>/log.key` (keep it private; it verifies and replays the logs).
- A schedule file is a JSON array of rows `{match_id, unit_id, seed, scenario, p1, p2}`; a unit is a side-swapped
  pair (two rows sharing a unit_id) or one lord match. `p2` may be `lord:<rat|pig|snake|wolf|caliph|saladin>` with the
  matching `mvm-rush-v1-<lord>` scenario.
