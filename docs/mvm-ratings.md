# MVM ratings and league

The league compares SDK policies in side-swapped pairs and also plays policies against built-in lords. Each game starts in a fresh container. Use isolated container names and the supervisor's live-game environment; do not run live commands on a shared or production container.

R2 uses `mvm-ltn-v4`: if both lords survive to the tick cap, the match is a draw. Older scenarios retain their score-based cap rule.

**Models as Codex runs them.** Every `llm:codex/...` result in this document was played through the Codex relay: each call carries Codex's own agent prompt, message roles are flattened into text, temperature is not forwarded, and reasoning is Codex's configured default. Read every model table as "the model as Codex runs it", not as the model's API behaviour. R10 records the Codex CLI version and the requested and served model and reasoning per call (see R10, A3).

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

### R2 analysis

Generate the pre-declared schedules with `python3 tools/mvm_r2_analysis.py schedules`; use `schedules --check` to verify the committed files. After the matches, run `python3 tools/mvm_r2_analysis.py report --h2h H2H.jsonl --anchors ANCHORS.jsonl --json r2-report.json` to print the analysis and save its numbers as JSON.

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
the neutral game reference in `docs/mvm-llm-reference.md`, with the cap rule selected for the match scenario.
The reference version and SHA-256 identify the exact text sent for that scenario. The seat gets the scenario name
from the bridge health endpoint and reads the corresponding local scenario file; this assumes the bridge uses the same
frozen scenario contents. State summaries retain zero-valued stock goods. View version `2` adds an `economy` object with `gold_change_since_last_turn`, `food_months_left`, `population`, `housing`, and `idle_peasants`; match model settings record `view_version`. Older rows without it used view 1. `state` and `events` tool results have a 40,000-character serialized limit; other tool results have a
6,000-character limit. Oversized results use a marked JSON preview with guidance. Trace metadata records original and
sent sizes so smoke reports can measure them; older truncated traces cannot reveal original sizes. Replies allow up to
16,000 tokens (raised from 4,000 in R2b, when a Luna reply was cut) to reduce cut tool calls. The historical runs below used earlier tool sets and primers; their observations
should not be treated as measurements of the current seat.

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
- `--allow-refusal-wording` accepts a replay that differs from the log only in the text of refused commands' errors
  (same command, args, player, queue order, and refused in both; fingerprints and winner still strict). It prints
  `REPLAY-SAME-EXCEPT-WORDING <match> winner=N refusals=K` and one `WORDING` line per difference. It exists because
  paused-turn checks that read live game state can change a refusal's explanation, but not whether the command is
  refused (see the F3 known difference below). Without the flag the comparison is strict.
- `--film-seat 2` makes the camera follow seat 2 (its marching soldiers and its lord) when no fight or fresh order
  calls it away; the default is seat 1. A seat-2 film is named `<match_id>.seat2.mp4`.
- Every film also gets a 4x sped-up copy, `<name>.x4.mp4`: an 18-month match (14,400 ticks) films to about 18
  minutes, about 4.5 at 4x.
- **Film every match as it is played:** `play --film DIR [--film-seat N]` replays each finished match with the camera
  on, in the same worker, so it never runs more games at once than `--jobs`. The replay also proves the match
  `REPLAY-SAME`. The result row gets `film` (the path) or `film_error`; a failed film never changes the match result.
  It costs droplet time (the filmed replay draws every frame) but no model spend.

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

## Why R2 drew (analysis of the 46 R2 games, 2026-11-14)

Two read-only analyses of R2's signed logs, model traces and telemetry (scripts in `tools/r2why/`, data copy in
`logs/r2data/`, not committed). The draws are mostly the harness misinforming the models, plus real model mistakes.

Harness problems:
1. **Ranged soldiers ordered to `attack` an out-of-range target do not walk toward it.** After an attack order they
   moved 3+ tiles in 200 ticks in 1-3% of ~34,500 unit-orders; after a `move` order the same units covered a median 12
   tiles. The order still returns `ok` and the reference does not say so. 63% of Luna's attack orders on a lord were
   ranged units more than 28 tiles away. Whether the game or the bridge's attack command causes it is not established.
2. **A food buy with no granary returns `ok`, but the game delivers and charges nothing.** Haiku made 2,303 food buys
   across its 28 seats; food appeared only in the 7 seats with a granary. Each turn it saw no food and bought again.
3. **The reference misstates the cap rule.** `docs/mvm-llm-reference.md` says skirmish scores decide at the cap (100
   points per building); `mvm-ltn-v4` counts a draw. Luna built gardens "for building-score value" in the two
   head-to-head games where it never attacked (73 and 40 gardens).
4. **Hidden or cut information:** zero stocks are dropped from the state summary; the `state` tool result is cut at
   6,000 characters (76% of Luna's calls) and `events` too; many Luna replies are empty or carry broken tool-call JSON
   (inferred cause: the 900 max_tokens limit); `building_info` reports "No access to keep" on working mercenary posts
   and barracks, which made Luna stop recruiting in one game.

Model mistakes: Luna builds mostly ranged armies (734 ranged to 253 melee) and reads the stall as walls or pathing;
every near-kill and its one win (copying the rush bot's 22 swordsmen and 29 slaves against `rush`) were melee; archers
in range would need ~36,000 ticks to kill a lord. Haiku never plans an attack (its notes are about defence) and its
army lacks weapons (202 recruit refusals for missing spears).

## Anchor ladder on `mvm-ltn-v4` (run `ladder`, crusader-bench-pml, 2026-11-13)

The three scripted anchors against each other before R2 spends on models, to check they give a consistent order (not
a rock-paper-scissors loop that would make an anchored rating meaningless). Schedule
`tools/schedules/anchor-ladder-v4.json`: `rush`, `castle2` and `assault` round-robin in side-swapped pairs, seeds 1-20
(120 games), plus each bot against itself on each seed (60 mirror games). Scenario `mvm-ltn-v4` (a game with no lord
killed by the tick cap is a draw). No LLM spend.

| pairing | result (120 games) |
|---|---|
| assault vs castle2 | assault kills the lord in 40 of 40 (ticks 9,761-11,331) |
| rush vs castle2 | 40 of 40 draws at the tick cap: the castle holds, and no score decides |
| assault vs rush | 20-20, every game a lord kill; seat 1 won 30 of the 40 |

| mirror (60 games) | result |
|---|---|
| rush vs rush | seat 1 won 15, seat 2 won 5 |
| assault vs assault | seat 1 won 15, seat 2 won 5 (the same games as rush: against an open base the assault bot plays exactly like the rush bot) |
| castle2 vs castle2 | 20 draws |

Bradley-Terry (`mvm_league.py rate`, the 120 non-mirror games, draws as half, anchored on castle2 = 1000, 2,000
resamples): **assault 1260 (95% 1193-1330), rush 1130 (1083-1201), castle2 1000**; assault and rush each separate from
castle2, not from each other. **No loop:** assault breaks the castle, the castle holds the rush, and assault and rush
are even. The anchors are a consistent yardstick for R2.

**The seat effect is large on this scenario and favours seat 1:** in mirrors of the two attacking bots seat 1 won 30 of
40 (75%), the opposite of `mvm-ltn-v1`'s scripted mirrors (seat 2 won 6 of 8). It decides every rush-vs-assault game.
Side-swapped pairs, with the pair as the unit (as R2 declares), are required.

All 180 signed logs verify (`LOGS VERIFIED 180`) and every game replays strictly (`REPLAY-SAME` 180 of 180, 120 units).

**A referee bug the ladder found and fixed (image `crusader-base:r3`).** 4 games (castle2 in seat 1 against assault)
stopped with "game halted before a referee-decided outcome". Cause, from diagnostics added to that error: a
single-player bench rule ends the run as "town abandoned" when player 1's population has been 0 for 3 months; it was
live in referee matches, for seat 1 only, and halted matches the game itself was still playing. The rule is now off in
referee matches; halt errors carry the game's and the lords' state. On r3 those 4 games end normally (assault kills
the lord at ticks 10,578-10,609); the guard passes 24/24 and the soak 3/3 on r3. The 176 other games were played on r2
(the bug cannot change a game that did not hit it). R2 must use r3: on r2 a model whose seat-1 town emptied would have
ended its match in an error.

## R2: Haiku 5.5 vs GPT-6 Luna (runs `r2-anchors`, `r2-h2h`, crusader-bench-pml, 2026-11-14)

**Result: the models are not separated at this sample size.** The head-to-head stopped under the amended stop rule
after its first 5 pairs: all 10 games were draws at the tick cap, so no pair scored and the sign test has nothing to
test. Against the scripted anchors neither model is separated from the other either; both rate at about castle2's
level and well below rush and assault, which beat them.

**Setup.** Scenario `mvm-ltn-v4` (Love Thy Neighbour, full 1v1 command set; a game with no lord killed by the 14,400-tick
cap is a draw). Haiku 5.5 (`anthropic/claude-haiku-5.5`, served by Claude Platform on AWS) and GPT-6 Luna
(`openai/gpt-6-luna`, served by OpenAI), both at temperature 0, game reference version `9e75f01f8241` (recorded in every
row's `model_settings`). Image `crusader-base:r3`, git `394da23`, `--jobs 4`, traces on. Schedules
`tools/schedules/r2-anchors.json`, `r2-h2h.json` (and `r2-h2h-first5.json`, its seeds 1-5, for the stop rule);
analysis `tools/mvm_r2_analysis.py`, declared before play.

**Amended before any head-to-head game** (the user, 2026-11-13, dated in the goal journal): play on r3, the 36 anchor
games first, and stop the head-to-head if its first 5 pairs are all draws. It fired: `FIRST5 rows 10 draws 10`. Seeds
6-20 were not played; the analysis below counts them as missing.

**Head-to-head (the primary test).**

| Seed | Haiku in seat 1 | Luna in seat 1 | Pair score (Luna wins minus Haiku wins) |
|---:|---|---|---:|
| 1 | draw, tick cap 14,400 | draw, tick cap 14,400 | 0 |
| 2 | draw, tick cap 14,400 | draw, tick cap 14,400 | 0 |
| 3 | draw, tick cap 14,400 | draw, tick cap 14,400 | 0 |
| 4 | draw, tick cap 14,400 | draw, tick cap 14,400 | 0 |
| 5 | draw, tick cap 14,400 | draw, tick cap 14,400 | 0 |

Complete pairs 5; non-zero pairs 0. Exact two-sided sign test: not applicable (no non-zero pair). Mean pair score 0.0,
95% pair bootstrap interval [0.0, 0.0] (10,000 resamples, seed 1). **The models are not separated at this sample size.**

**Each model against the anchors** (seeds 1-3, side-swapped, 6 games per cell; W/D/L from the model's side):

| Model | rush | castle2 | assault |
|---|---|---|---|
| Haiku 5.5 | 0/1/5 | 0/6/0 | 0/4/2 |
| GPT-6 Luna | 1/1/4 | 0/6/0 | 0/1/5 |

**Bradley-Terry over every R2 game** (46 games, draws as half a win, anchored on castle2 = 1000, 10,000 resamples):

| Player | Rating | 95% interval | Games | W/D/L |
|---|---:|---|---:|---|
| rush | 1251 | 1038-1563 | 12 | 9/2/1 |
| assault | 1210 | 1083-1376 | 12 | 7/5/0 |
| castle2 | 1000 | (anchor) | 12 | 0/12/0 |
| Haiku 5.5 | 998 | 956-1037 | 28 | 0/21/7 |
| GPT-6 Luna | 988 | 938-1030 | 28 | 1/18/9 |

Non-overlapping intervals: rush and assault each separate from castle2, Haiku and Luna; Haiku and Luna do not separate
from each other or from castle2.

**Outcomes.** 46 games: 29 draws (draw rate 63%), all 29 at the tick cap; 17 games ended with one lord dead, none with
both. Lord kills (opponent lord dead): Haiku 0, Luna 1 (seat 2 against rush, seed 2, tick 10,703). Own lord lost: Haiku
7, Luna 9. **Seat effect:** over all games seat 1 won 6 and seat 2 won 11 (29 draws; exact two-sided decisive-game
p = 0.33); in the head-to-head 0 and 0 (10 draws). One anchor game (`r2-luna-vs-assault-s3-assault-p1`) first ended in
an error row ("provider response has no usage.cost; refusing to spend unmetered", the bot's spend guard) and was
replayed by the same play command, which retries error rows; the analysis excludes the error row.

**What the games show** (from the tables; the why page is R3): neither model kills a lord against another model or
against the castle within the cap. Both lose their lord to the scripted attackers in most games; Haiku held assault to
the cap 4 times in 6 (castle2 never holds assault on the ladder), Luna once. Luna's single win is a rush bot's lord
killed from seat 2.

**Checks.** Signed logs: `LOGS VERIFIED 10` (r2-h2h) and `LOGS VERIFIED 36` (r2-anchors). Every finished game
replays strictly with telemetry: `REPLAY-SAME` 46 of 46 (`logs/r2/replays.log` on crusader-bench-pml; the retried
unit was replayed from a copy of the run without the superseded error row, since `replay` refuses a unit that contains
one). Per-match reports: `logs/reports/r2/*.html` (46). Films: `logs/films/r2/r2-luna-vs-rush-s2-rush-p1.mp4` (Luna's
only win, seat-2 camera), `r2-haiku-vs-assault-s2-haiku-p1.mp4` (Haiku holds assault to the cap) and
`r2-h2h-s1-haiku-p1.mp4` (a head-to-head draw). **Spend:** $14.51 on the R2 ledger
(`logs/mvm-league/r2-usage.jsonl`), within the $33 goal budget; about $0.21 per anchor game and $0.70 per
head-to-head game. An earlier launch (2026-11-13) lost all 76 games to the OpenRouter key's monthly limit before any
turn; its rows are kept aside as `r2-{h2h,anchors}-keylimit-20261113` and are not part of R2.

Reproduce the analysis:

```sh
python3 tools/mvm_r2_analysis.py report --h2h logs/mvm-league/r2-h2h/results.jsonl --anchors logs/mvm-league/r2-anchors/results.jsonl
```

## R2b: R2 re-run after the harness fixes (runs `r2b-anchors`, `r2b-h2h`, crusader-bench-pml, 2026-11-14)

**Result: still not separated.** With the "Why R2 drew" harness problems fixed, the head-to-head is no longer all
draws (the first 5 pairs held one decisive game, so the stop rule did not fire), but the $19 budget stopped play after
9 complete pairs, and with one non-zero pair the sign test has nothing to say. Against the anchors both models now
win games they could not win in R2 (Haiku beat assault twice, Luna killed castle2's lord twice) and both rate a little
above castle2, still below rush.

**What changed in the harness (image `crusader-base:r4`, git `2e42ff2`).**
1. **Ranged attack orders.** Finding (exe and live, `docs/re-findings-units.md` "Ranged attack orders (R2b)"): the
   game's own UI sends the unit attack (36/4) only when the reference unit is within its type's distance (archers and
   crossbowmen 54 tiles); farther away a click sends a move (17). The bridge sent 36/4 at every distance, which leaves
   far ranged units standing (live `ranged-r3-2`: 36/4 closed 0.00 tiles in 200 ticks, the UI's move 16.50). The rule
   was first applied everywhere, which changed frozen skirmish results (guard 16/24), so it was reverted and re-applied
   for mvm games only; frozen tasks keep 36/4 at every distance (guard 24/24). Inside 54 tiles the game itself leaves
   ranged units standing out of shooting range; the reference and the `attack` tool now say to move them into range
   first. The live UI unit click was not confirmed (no clear target tile in 6 rounds).
2. **Trades.** A food buy with no granary is refused at submission; every accepted buy or sell is checked after the
   turn runs and reported refused if the game did not deliver and charge it (live `mvm-trade-truth`:
   `accepted_trade_mismatch=0`).
3. **The reference states the scenario's real cap rule** (generated from the scenario: a draw at the cap on
   `mvm-ltn-v4`), version `fa57ed79d68e`, recorded per match.
4. **State and tool results.** Zero stocks are shown; `state` and `events` arrive whole up to 40,000 characters
   (other tools keep the 6,000 cut, with guidance when cut); replies may use 16,000 tokens (a 4,000 limit cut one
   Luna smoke reply); `building_info` no longer reports "No access to keep" on working barracks and mercenary posts.
5. Guard 24/24 and soak 3/3 on r4.

**Ranged orders on fresh scripted games** (run `r2b-ranged`: the `ranged_rush` policy vs `rush`, 6 games, rush wins
6/6 by lord kill; `R2DATA=logs/r2b-ranged python3 tools/r2why/ranged_vs_melee.py`). Ranged attack orders still close
nothing: of 492 archer-group orders, 36 had every reference archer beyond 54 tiles and became moves; the rest sent
36/4 from within 54 tiles but outside shooting range, which the game leaves standing.

| attack order, scripted bot | median closing (tiles, 200 ticks) | moved >= 3 tiles | n |
|---|---:|---:|---:|
| melee, 0-10 tiles | 1.0 | 0.68 | 2457 |
| melee, 10-20 | 6.0 | 0.95 | 1745 |
| melee, 20-30 | 6.0 | 0.98 | 1393 |
| melee, 30-50 | 6.0 | 1.0 | 1681 |
| melee, 50+ | 6.0 | 1.0 | 4858 |
| ranged, 30-50 | 0.0 | 0.0 | 4542 |
| ranged, 50+ | 0.0 | 0.08 | 8253 |

**Setup.** As R2 (scenario `mvm-ltn-v4`, the same models at temperature 0, `--jobs 4`, traces on), on image
`crusader-base:r4`, schedules `tools/schedules/r2b-anchors.json`, `r2b-h2h.json`, `r2b-h2h-first5.json` (R2's with
`r2b-` ids), the same declared analysis and amendments (anchors first; stop the head-to-head if its first 5 pairs are
all draws). `FIRST5 rows 10 draws 9`: the stop rule did not fire and the full head-to-head started.

**The budget stopped play.** The goal's LLM budget ($19) ran out during seeds 10-13 of the head-to-head: those games
and seeds 14-20 ended as error rows (21 "LLM budget used up", 1 "provider response has no usage.cost", the bot's spend
guard; seed 10), 22 in all. Seeds 1-9 are complete; seeds 10-20 count as missing, as declared.

**Head-to-head (the primary test).**

| Seed | Haiku in seat 1 | Luna in seat 1 | Pair score (Luna wins minus Haiku wins) |
|---:|---|---|---:|
| 1 | draw, tick cap 14,400 | draw, tick cap 14,400 | 0 |
| 2 | draw, tick cap 14,400 | draw, tick cap 14,400 | 0 |
| 3 | draw, tick cap 14,400 | Luna kills Haiku's lord, tick 3,136 | 1 |
| 4 | draw, tick cap 14,400 | draw, tick cap 14,400 | 0 |
| 5 | draw, tick cap 14,400 | draw, tick cap 14,400 | 0 |
| 6 | draw, tick cap 14,400 | draw, tick cap 14,400 | 0 |
| 7 | draw, tick cap 14,400 | draw, tick cap 14,400 | 0 |
| 8 | draw, tick cap 14,400 | draw, tick cap 14,400 | 0 |
| 9 | draw, tick cap 14,400 | draw, tick cap 14,400 | 0 |
| 10-20 | missing (budget) | missing (budget) | not applicable |

Complete pairs 9; non-zero pairs 1 (Luna-positive 1, Haiku-positive 0). Exact two-sided sign test p = 1.0. Mean pair
score 0.11, 95% pair bootstrap interval [0.0, 0.33] (10,000 resamples, seed 1). **The models are not separated at
this sample size.**

**Each model against the anchors** (seeds 1-3, side-swapped, 6 games per cell; W/D/L from the model's side):

| Model | rush | castle2 | assault |
|---|---|---|---|
| Haiku 5.5 | 0/4/2 | 0/6/0 | 2/1/3 |
| GPT-6 Luna | 0/1/5 | 2/4/0 | 0/4/2 |

**Bradley-Terry over every R2b game** (54 games, draws as half a win, anchored on castle2 = 1000, 10,000 resamples):

| Player | Rating | 95% interval | Games | W/D/L |
|---|---:|---|---:|---|
| rush | 1263 | 1095-1522 | 12 | 7/5/0 |
| assault | 1136 | 917-1394 | 12 | 5/5/2 |
| Haiku 5.5 | 1050 | 986-1139 | 36 | 2/28/6 |
| GPT-6 Luna | 1050 | 967-1126 | 36 | 3/26/7 |
| castle2 | 1000 | (anchor) | 12 | 0/10/2 |

Non-overlapping intervals: rush and castle2 only. Unlike R2, assault no longer separates from castle2 (Haiku beat it
twice), and rush no longer separates from the models.

**Outcomes.** 54 games: 37 draws (draw rate 69%), all 37 at the tick cap; 17 games ended with one lord dead, none with
both. Lord kills (opponent lord dead): Haiku 2 (both against assault, seed 2, ticks 9,637 and 10,355), Luna 3 (castle2
seeds 1 and 3, ticks 8,243 and 11,443, both from seat 2; Haiku in the head-to-head, seed 3). Own lord lost: Haiku 6,
Luna 7. **Seat effect:** over all games seat 1 won 8 and seat 2 won 9 (37 draws; exact two-sided decisive-game
p = 1.0); in the head-to-head 1 and 0 (17 draws). One anchor game (`r2b-luna-vs-castle2-s2`) first ended in an error
row (the same "no usage.cost" spend guard as R2) and was replayed by the same play command; the analysis excludes the
error row (23 error rows excluded in all).

**Which R2 causes are gone** (the `tools/r2why/` scripts on R2's data, `logs/r2data`, 46 games, and on R2b's,
`logs/r2bdata`, 54 games; counts are totals over each run):

| Measure (script) | R2 | R2b |
|---|---|---|
| Luna ranged attack orders, 30-50 tiles: moved >= 3 tiles (`ranged_vs_melee`) | 0.03 (n 7,419) | 0.33 (n 3,621) |
| Luna ranged attack orders, 50+ tiles: moved >= 3 tiles | 0.03 (n 13,700) | 0.31 (n 6,657) |
| Haiku ranged attack orders, 50+ tiles: moved >= 3 tiles | 0.0 (n 1) | 0.2 (n 8,262) |
| Haiku food buys; seats with a granary / with any food (`haiku_foodbuys`) | 2,303 in 28 seats; 7 / 7 | 26 in 36 seats; 36 / 36 |
| Luna food buys; seats with a granary / with any food | 120 in 28 seats; 22 / 22 | 50 in 36 seats; 35 / 35 |
| Luna replies with no tool call (`haiku_harness`) | 736 in 2,182 turns | 2 in 3,002 turns |
| Luna tool results cut | 1,960 | 993 |
| Haiku tool results cut | 926 | 496 |
| Luna tool errors from broken call JSON (top errors) | 65 + 28 + 11 + 9 | 1 |
| Luna turns that hit 8 requests / ended without `end_turn` | 172 / 113 | 148 / 100 |

Ranged units ordered to attack from far now move about a third of the time (the mvm move rule), where in R2 they
almost never did; median closing is still 0-2 tiles, because most attack orders still come from inside 54 tiles. The
food-buy loop is gone: Haiku builds a granary in every seat and buys food 26 times instead of 2,303. The
empty and broken replies are gone (the 16,000-token limit). Cut tool results halve; the remaining cuts are tools other
than `state` and `events`. Luna still runs out of requests in about 5% of turns.

**Checks.** Signed logs: `LOGS VERIFIED 36` (r2b-anchors) and `LOGS VERIFIED 18` (r2b-h2h). Every finished game
replays strictly with telemetry: `REPLAY-SAME` 54 of 54, 0 different (`logs/r2b/replays.log` on crusader-bench-pml;
replayed from copies of the runs without error rows, `logs/r2b/clean/`, since `replay` refuses a unit that contains
one). Per-match reports: `logs/reports/r2b/*.html` (54). Data copy for the scripts: `logs/r2bdata/`. **Spend:**
$19.0052 on the R2b ledger (`logs/mvm-league/r2b-usage.jsonl`): smokes $1.14, anchors $6.86 (about $0.19 per game),
head-to-head $11.01 (about $0.55 per game). **$0.0052 over the goal's $19:** the spend guard checks before each call,
and the four parallel games' last calls each passed it before the ledger crossed $19. Within the user's $50 total
($29.7 spent before R2b).

Reproduce the analysis:

```sh
python3 tools/mvm_r2_analysis.py report --h2h logs/mvm-league/r2b-h2h/results.jsonl --anchors logs/mvm-league/r2b-anchors/results.jsonl
```

## R2c: does a peace rule make them build first? (runs `cdx-h2h`, `cdx-peace`, crusader-bench-pml, 2026-11-15)

**Result.** On `mvm-ltn-v4` GPT-6.1 Sol beats GPT-6 Luna clearly: 16 wins, 2 draws, 0 losses over 9 side-swapped
pairs, sign test p = 0.0039. On the new peace scenario `mvm-ltn-peace-v4` (no attack orders before tick 4,800, no
lord kill by the cap is a draw) all 6 games of the first 3 pairs were draws at the cap, so the stop rule ended the run:
not separated. The peace rule changed what both models build: much more economy, a larger army, and no accepted attack
order before tick 4,800 (one was tried and refused). It did not produce defence: no keep was enclosed in any game under either rule. So "economy, then
attack" appeared; "economy and defence, then attack" did not.

Both runs used Codex through the relay ($0 OpenRouter), `--jobs 2`, retries on (MVM_LLM_RETRIES=3,
MVM_LLM_HTTP_TIMEOUT=300, CODEX_RELAY_TIMEOUT=280). `cdx-h2h` ran on image `crusader-base:r4` (reference version
`fa57ed79d68e`), `cdx-peace` on `crusader-base:r5` (r4 plus the new scenario, guard 24/24). Every game verified
(`LOGS VERIFIED 18` and `6`) and replayed strictly with telemetry (`REPLAY-SAME` 18 and 6, no `REPLAY-DIFF`).
`cdx-h2h-aborted1` stays set aside.

**Why.** The why page (R3, [mvm-why.md](mvm-why.md)) explains both results with declared, recomputed reasons and
links each to the match reports; see the roadmap's R3 status for the short answer.

**Lost turns.** None in either run: 0 `LOST TURN` lines in all 36 + 12 seat rows (`mvm_h2h_analysis.py lost`), so no
game is excluded.

### Who won, per rule

| | `mvm-ltn-v4` (`cdx-h2h`, seeds 1-9) | `mvm-ltn-peace-v4` (`cdx-peace`, seeds 1-3) |
|---|---|---|
| Games | 18 | 6 (stop rule: first 3 pairs all draws) |
| Sol W/D/L | 16/2/0 | 0/6/0 |
| Pairs Sol-positive / Luna-positive / zero | 9 / 0 / 0 | 0 / 0 / 3 |
| Sign test (two-sided) | p = 0.0039 | not applicable (no non-zero pair) |
| Mean pair score, 95% pair bootstrap | 1.78 [1.44, 2.00] | 0.0 [0.0, 0.0] |
| Bradley-Terry (Luna = 1000) | Sol 1446 [1301, 1670] | Sol 1000 (all draws) |
| Seat 1 / seat 2 wins | 8 / 8 (p = 1.0) | 0 / 0 |
| Lord kills | Sol 16, Luna 0 | 0 |
| Game length | lord dead at ticks 3,463-12,201; 2 draws at 14,400 | all 14,400 (tick cap) |

### What each side built (behaviour measure, `docs/mvm-behaviour-measure.md`)

Median (range) per seat over all games of the run. "Tick 4,800" is the last sample at or before 4,800 (a v4 game that
ended earlier reports its final state there too). Wall tiles count the seat's own wall tiles; every keep comes with 25,
so 25 means no wall was built. Defence = towers, gatehouses, drawbridges, killing pits, pitch ditches, water pots and dog
cages (the declared category map in `tools/mvm_behaviour.py`).

| | Sol, v4 | Luna, v4 | Sol, peace | Luna, peace |
|---|---|---|---|---|
| Population, tick 4,800 | 28 (19-32) | 7.5 (0-29) | 43.5 (27-58) | 31.5 (15-38) |
| Population, end | 28 (11-32) | 10 (2-29) | 48.5 (27-58) | 29 (6-36) |
| Economy buildings, 4,800 | 14 (11-18) | 10 (7-13) | 37.5 (33-41) | 16.5 (12-23) |
| Military buildings, 4,800 | 1 (1-1) | 4 (1-6) | 6.5 (5-8) | 5 (4-6) |
| Defence buildings, 4,800 / end | 0 / 0 | 1 / 1 | 1 / 1 | 1 / 1.5 |
| Wall tiles, 4,800 | 25 (25-25) | 25 (25-56) | 53 (29-81) | 25 (25-25) |
| Wall tiles, end | 25 (25-25) | 25 (25-56) | 53 (29-66) | 25 (25-25) |
| Keep enclosed (4,800 and end) | 0 of 18 | 0 of 18 | 0 of 6 | 0 of 6 |
| Unspent gold, 4,800 | 78.5 (2-113) | 1400 (3-1965) | 17 (8-168) | 57.5 (4-1956) |
| Unspent gold, end | 97.5 (8-541) | 1326.5 (2-1972) | 93 (0-217) | 246 (1-1932) |
| First accepted attack order (tick) | 200-2,622 | 600-2,400 | 5,920-9,647 | 4,948-6,154 |
| First hp loss inflicted on the opponent | 1,127-2,680 | 1,300-2,800 | 5,140-7,220 | 2,220-7,543 |

How the rule changed play:
- **v4 is a rush race that Sol wins on economy.** Both attack by tick 2,622. Sol builds a larger town
  (population 28 against 7.5, gold spent down to about 80) and keeps a single barracks; Luna keeps about 1,400 gold
  unspent and a small population. Sol builds no walls; Luna adds walls in 3 of 18 games (42-56 tiles with the
  keep's 25), never a closed ring.
- **Peace moves the attacks past 4,800 and grows both towns.** Only one attack order was tried before 4,800 (Luna,
  `cdx-peace-s1-luna-p1` turn 25, refused with 617 ticks of peace left; counted from the trace, because LLM seats
  do not print refusals to the league log), and every first accepted attack is at tick 4,948 or later (Luna about
  150-1,350 ticks after peace ends, Sol later, at 5,920-9,647). Sol's economy buildings rise from 14 to 37.5, its
  military from 1 to 6.5; Luna's population from 7.5 to 31.5 and its gold is now spent.
- **Defence barely moved.** One defence building per seat (median), and only Sol added walls (4 to 56 tiles beyond the
  keep's 25), never a closed ring: 0 of 12 keeps enclosed at 4,800 or at the end. Luna built no wall in any game.
- **Hp loss before 4,800 in 2 of 6 peace games, without an attack order.** In `cdx-peace-s1-luna-p1` Sol's soldiers in
  mid-map lost hp from tick 4,060 with Luna's archers the nearest enemy units: units already in range fight on their
  own, which the peace rule (it refuses orders) does not stop. In `cdx-peace-s2-sol-p1` two non-soldier units of
  type 32 of Sol's dropped to 0 hp at tick 2,220 and 4,140 with no enemy unit within 40 cells; the telemetry does not
  show combat there. The hp measure counts any sampled hp decrease (declared), so both appear in the table.
- **The cap decides peace games.** With a draw at the cap and 9,600 ticks after peace, neither model killed a lord in 6
  games, although both attacked after 4,800 and damaged each other's units in every game.

### Commands

```
# scripted check of the scenario (rush vs castle2): PEACE-CHECK PASS x2, ENCLOSURE-CHECK PASS
python3 tools/mvm_peace_check.py --run pc-peace --telemetry logs/peace/telemetry/pc-peace-v2 \
  --play-log pc-peace-s1-rush-p1=logs/peace/play-pc-peace-s1-rush-p1.log --play-log pc-peace-s1-castle2-p1=logs/peace/play-pc-peace-s1-castle2-p1.log
python3 tools/mvm_behaviour.py --run pc-peace --telemetry logs/peace/telemetry/pc-peace-v2 --expect-enclosed castle2 --expect-open rush
# per run R in cdx-h2h (image r4), cdx-peace (image r5); league logs logs/cdx/R.log
python3 tools/mvm_league.py verify --run R
BENCH_IMAGE=crusader-base:rN python3 tools/mvm_league.py replay --run R --pair R-sS --telemetry logs/peace/telemetry/R
python3 tools/mvm_h2h_analysis.py report --results logs/mvm-league/R/results.jsonl --league-log logs/cdx/R.log \
  --a llm:codex/gpt-6.1-sol --b llm:codex/gpt-6-luna
python3 tools/mvm_behaviour.py --run R --telemetry logs/peace/telemetry/R
```

Telemetry recorded before commit `5b469f2` placed odd screen rows two cells off, which breaks straight walls into
diagonal gaps; it cannot measure enclosure and must be re-recorded (all R2c telemetry was recorded after the fix).

## R4: the standard format and economy facts (run `cdx-std`, crusader-bench-pml, 2026-11-16)

**Result.** On `mvm-ltn-std-v1` (the peace-v4 rules with a 24,000-tick cap and 3,000 starting gold) GPT-6.1 Sol beats
GPT-6 Luna in every pair: 8 wins, 2 draws, 0 losses over 5 side-swapped pairs, all 5 pairs Sol-positive, Bradley-Terry
Sol 1342 [1224, 1581]. The declared sign test gives p = 0.0625, which is the smallest p five pairs can give, so by the
declared test the pair is **not separated** at this sample size, although no pair went Luna's way. The Bradley-Terry
interval is optimistic here: with all 5 pairs the same sign, no pair-bootstrap resample can favour Luna. 6 of Sol's 8
lord kills came after tick 14,400, where R2c's peace games stopped as draws, and 2 came before it (peace-v4: 0 of 6).
Why the late kills happened (attrition of Luna's town, whose population falls from 34 to 9, or a siege) is not
measured here. No keep was enclosed in any game, at any sample.

**The confound.** This run changed the format (cap, gold) and the turn view (economy facts, view version 2) together,
as declared in [mvm-std-declaration.md](mvm-std-declaration.md) before the first game. A difference from R2c cannot be
split between the two. The wins after 14,400 need the longer cap to be counted at all, but that does not make the cap
their cause; whether the economy facts changed what either model built is not separable here. As in every Codex run,
each model played inside Codex's own agent prompt (about 25,000 tokens a call; see "Testing the LLM seat with Codex"),
so these are results for the models as Codex runs them.

The run used Codex through the relay ($0 OpenRouter; 6,884 model calls, all provider `codex-subscription`), image
`crusader-base:r6` (= `1.41`, r5 plus `start_gold`, guard 24/24), `--jobs 2`, retries on (MVM_LLM_RETRIES=3,
MVM_LLM_HTTP_TIMEOUT=300, CODEX_RELAY_TIMEOUT=280). Reference version `400c3ec96ac8`, view version `"2"` on every row.
The stop rule after 3 pairs did not fire (6 games, 2 draws). Every game verified (`LOGS VERIFIED 10`) and replayed
strictly with telemetry (`REPLAY-SAME` 10, no `REPLAY-DIFF`). One R2c pair (`cdx-peace-s1`) also replays strictly on
r6, so the default gold path is unchanged.

**Lost turns.** None: 0 lost turns in all 20 seat rows (`mvm_h2h_analysis.py lost`), so no game is excluded.

**Economy facts reached the models.** All 3,378 LLM turn records in the trace carry the five economy fields
(`mvm_std_check.py view`: `VIEW-LIVE PASS`). Months of food left was a positive number in 2,480 turns, 0 in 439
(empty granary; every game starts with no food) and null in 459 (no rations or no population). Starting gold reads
3,088 at turn 0 (R2c: 2,088; the same +88 appears before the first turn in both).

### Who won, per rule

| | `mvm-ltn-v4` (`cdx-h2h`) | `mvm-ltn-peace-v4` (`cdx-peace`) | `mvm-ltn-std-v1` (`cdx-std`) |
|---|---|---|---|
| Cap, starting gold, view | 14,400, 2,000, view 1 | 14,400, 2,000, view 1 | 24,000, 3,000, view 2 |
| Games | 18 | 6 (stop rule) | 10 |
| Sol W/D/L | 16/2/0 | 0/6/0 | 8/2/0 |
| Pairs Sol-positive / Luna-positive / zero | 9 / 0 / 0 | 0 / 0 / 3 | 5 / 0 / 0 |
| Sign test (two-sided) | p = 0.0039 | not applicable | p = 0.0625 (floor for 5 pairs) |
| Mean pair score, 95% pair bootstrap | 1.78 [1.44, 2.00] | 0.0 [0.0, 0.0] | 1.6 [1.2, 2.0] |
| Bradley-Terry (Luna = 1000) | Sol 1446 [1301, 1670] | Sol 1000 | Sol 1342 [1224, 1581] |
| Seat 1 / seat 2 wins | 8 / 8 (p = 1.0) | 0 / 0 | 5 / 3 (p = 0.73) |
| Lord kills | Sol 16, Luna 0 | 0 | Sol 8, Luna 0 |
| Game length | lord dead 3,463-12,201; 2 draws at 14,400 | all 14,400 (cap) | lord dead 7,162-23,999 (6 of 8 after 14,400); 2 draws at 24,000 |

### What each side built (behaviour measure, `docs/mvm-behaviour-measure.md`)

Median (range) per seat over the 10 games; v4 and peace-v4 columns are R2c's (above). Samples are the latest at or
before the tick; a game that ended earlier reports its final state. Wall tiles include the keep's 25.

| | Sol, peace-v4 | Luna, peace-v4 | Sol, std-v1 | Luna, std-v1 |
|---|---|---|---|---|
| Population, 4,800 | 43.5 (27-58) | 31.5 (15-38) | 42.5 (30-60) | 34 (15-39) |
| Population, 14,400 | 48.5 (27-58) (end) | 29 (6-36) (end) | 47.5 (35-59) | 15.5 (4-35) |
| Population, end | | | 42 (4-51) | 9 (3-35) |
| Economy buildings, 4,800 | 37.5 (33-41) | 16.5 (12-23) | 32.5 (24-49) | 17.5 (13-23) |
| Military buildings, 4,800 | 6.5 (5-8) | 5 (4-6) | 7 (1-9) | 4 (0-5) |
| Defence buildings, 4,800 / end | 1 / 1 | 1 / 1.5 | 1 / 1 | 1 / 2 |
| Wall tiles, 4,800 and end | 53 (29-81) | 25 (25-25) | 53 (25-108) | 25 (25-41) |
| Keep enclosed (all samples) | 0 of 6 | 0 of 6 | 0 of 10 | 0 of 10 |
| Unspent gold, 4,800 | 17 (8-168) | 57.5 (4-1956) | 93 (2-294) | 2028 (1010-3132) |
| Unspent gold, 14,400 | 93 (0-217) (end) | 246 (1-1932) (end) | 57.5 (19-222) | 1281 (157-3270) |
| First accepted attack order (tick) | 5,920-9,647 | 4,948-6,154 | 4,800-8,984 | 4,819-6,992 |
| First hp loss observed on the opponent | 5,140-7,220 | 2,220-7,543 | 3,580-6,460 | 2,440-6,780 |

What changed against peace-v4:
- **Sol's town looks the same; the extra time is spent fighting.** Sol's population, economy and military at 4,800
  are within peace-v4's ranges, and it keeps about 50-100 gold unspent. Its walls are the same median (53 tiles, up to
  108 in `cdx-std-s1-luna-p1`), never a closed ring. With 9,600 more ticks after 14,400, Sol killed Luna's lord in 6 games
  that were still going at tick 14,400.
- **Luna now keeps its gold.** With 3,000 starting gold Luna sits on a median 2,028 at tick 4,800 (peace-v4: 57.5)
  and still 1,281 at 14,400, while its population falls from 34 to 9 by the end. So it spent about 1,060 by 4,800,
  against about 2,030 on peace-v4: less, with more to spend. That is a change in play larger than the extra 1,000
  gold, and this run cannot say whether the view, the scenario text or the seeds caused it (the economy facts were in
  every one of its turns). Luna added walls in 2 of 10 games (36 and 41 tiles). The Sol column compares 10 games with
  peace-v4's 6, so "the same" is a description, not evidence that the view had no effect.
- **Building stops early.** The last change to either side's buildings comes at tick 2,200-12,864 (median 5,400); in `cdx-std-s1-sol-p1` nothing was built or destroyed after tick 3,039 in a game that lasted to
  21,761. In 4 of 10 games no building changed after 4,800, and the median building counts are the same at 4,800,
  14,400 and the end.
- **Peace held for orders, not for units.** No attack order was accepted before tick 4,800 (earliest 4,800 for Sol,
  4,819 for Luna). Hp loss on Luna's side is observed before 4,800 in 5 of 10 games, on Sol's side in 2. The hp
  measure counts any sampled decrease, whatever its cause (declared); in R2c both combat between units already in
  range and non-combat drops appeared, and this run does not separate them.

**Why page.** Not added: `tools/mvm_why.py` is built around R2c's two runs, and the worker estimated a third run at
1-2 days of generator and check changes. Recorded as a follow-up in the roadmap's next steps.

### Commands

```
# scripted check of the scenario on r6 (rush vs castle2): PEACE-CHECK PASS x2, both seats 3,000 gold, draw at 24,000
python3 tools/mvm_peace_check.py --run pc-std --telemetry logs/std/telemetry/pc-std \
  --play-log pc-std-s1-rush-p1=logs/std/play-pc-std-s1-rush-p1.log --play-log pc-std-s1-castle2-p1=logs/std/play-pc-std-s1-castle2-p1.log
# the run (schedules codex-std-first3, then codex-std-rest unless the stop rule fired); league log logs/std/cdx-std.log
MVM_LLM_TRACE=logs/mvm-league/cdx-std/trace.jsonl BENCH_IMAGE=crusader-base:r6 \
  python3 tools/mvm_league.py play --schedule tools/schedules/codex-std-first3.json --run cdx-std --jobs 2
python3 tools/mvm_league.py verify --run cdx-std
BENCH_IMAGE=crusader-base:r6 python3 tools/mvm_league.py replay --run cdx-std --pair cdx-std-sS --telemetry logs/std/telemetry/cdx-std
python3 tools/mvm_std_check.py view --run cdx-std
python3 tools/mvm_h2h_analysis.py report --results logs/mvm-league/cdx-std/results.jsonl --league-log logs/std/cdx-std.log \
  --a llm:codex/gpt-6.1-sol --b llm:codex/gpt-6-luna
python3 tools/mvm_behaviour.py --run cdx-std --telemetry logs/std/telemetry/cdx-std --at 4800 --at 14400
# R2c's behaviour rows are unchanged by the new --at option: R2C-BEHAVIOUR-SAME 12
python3 tools/mvm_std_check.py r2c-same --run cdx-peace --telemetry logs/peace/telemetry/cdx-peace --saved logs/peace/behaviour-cdx-peace.jsonl
```

## R5: the std-v1 ladder, nine pairs, the view control and Terra (runs `std-anchors`, `cdx-std-bots`, `cdx-std`, `cdx-std-view1`, `cdx-terra`, `cdx-terra-bots`, crusader-bench-pml, 2026-11-16 to 2026-11-18)

All runs follow [mvm-r5-declaration.md](mvm-r5-declaration.md), committed before the first R5 game. Every game is on
`mvm-ltn-std-v1`, image `crusader-base:r6`; model games went through the Codex relay (20,233 model calls, all provider
`codex-subscription`, cost 0, so $0 OpenRouter). Every game was verified (`mvm_league.py verify`) and replayed strictly
with telemetry (`REPLAY-SAME` for every R5 game, no `REPLAY-DIFF`).

**Standing rule (from R5): no sign test is declared at fewer than 8 pairs.** Smaller head-to-heads report wins and
pair signs only.

### The ladder (Bradley-Terry, castle2 = 1000)

Over 70 std-v1 view-2 games: `std-anchors` 18, `cdx-std-bots` 16, `cdx-std` 18, `cdx-terra` 10, `cdx-terra-bots` 8.
View-1 games are excluded, as declared.

| Policy | Rating | 95% interval | Games | W-D-L |
|---|---:|---|---:|---|
| rush | 1259.1 | [1095.5, 1543.4] | 22 | 14-7-1 |
| gpt-6.1-sol | 1115.5 | [888.7, 1336.8] | 30 | 17-9-4 |
| gpt-6.1-terra | 1066.3 | [875.1, 1238.9] | 18 | 6-8-4 |
| assault | 1038.9 | [860.3, 1245.0] | 16 | 4-6-6 |
| castle2 | 1000.0 | anchor | 22 | 0-18-4 |
| gpt-6-luna | 808.9 | [518.2, 986.3] | 32 | 1-8-23 |

Separated (intervals): rush above castle2, rush above Luna, castle2 above Luna. The last one is the model's
inference from Luna's losses to everyone else, with castle2 pinned at zero uncertainty: head-to-head, Luna went 1-3-0
against castle2. Nothing else is separated; Sol, Terra and assault overlap each other and castle2, so the table is not
an order among them. On v4 the scripted order was assault 1260, rush 1130, castle2 1000;
on std-v1 rush leads and assault sits near castle2.

**Does the enclosed bot beat the open ones under peace? No: the one enclosed bot, castle2, won none of its 22 games;
it drew all 12 against rush and assault (6 each, seeds 1-3, at the 24,000 cap) and lost 4 to models.** Rush beat assault in
all 6 of their games. castle2's 4 losses all came against models: Sol killed its lord twice, Luna and Terra once each.
No enclosed-and-passive policy wins here; whether enclosing and then attacking wins is not measured (no such policy
has been played).

Models against the bots (`cdx-std-bots`, `cdx-terra-bots`; seed 2 skipped where the declared rule fired):

| | rush | castle2 | assault |
|---|---|---|---|
| Sol | 1W 1D 2L | 2W (seed 2 skipped) | 0W 0D 2L (seed 2 skipped) |
| Luna | 0W 0D 2L (seed 2 skipped) | 1W 3D | 0W 0D 2L (seed 2 skipped) |
| Terra | 0W 0D 4L | 1W 3D | not played |

Every scripted win over a model is a lord kill. Rush beat Luna 2/2 (one seed), Terra 4/4, and went 2-1-1 against
Sol; assault beat both models it played (2/2 each, one seed), although rush beat assault 6/6.

### Sol vs Luna at nine pairs (`cdx-std`)

Seeds 6-9 (8 games) were added to R4's seeds 1-5. Over 9 side-swapped pairs: Sol 14 wins, 4 draws, 0 losses; 8 pairs
Sol-positive, 0 Luna-positive, 1 zero (seed 9, both games drawn at the cap). The declared two-sided sign test gives
**p = 0.0078, so Sol is separated from Luna on std-v1** by the declared test. Mean pair score 1.56, 95% pair bootstrap
[1.11, 2.00]; Bradley-Terry (Luna = 1000) Sol 1340 [1210, 1670]. As in R4 the interval is optimistic: with 8
same-sign pairs and one zero, no pair resample can favour Luna. Lord kills: Sol 14, Luna 0. Seat 1 won 8, seat 2 won
6 (p = 0.79). 0 lost turns in all 36 seat rows.

### The view control (`cdx-std-view1`)

Sol vs Luna, seeds 1-3, with `MVM_LLM_VIEW=1` (no economy facts in the turn view; the setting is recorded as
`view_version` in each row's `model_settings`). Checks: all 2,131 LLM turn records carry no economy object and every
row says view `"1"` (`mvm_std_check.py view --expect-view 1`: `VIEW-LIVE PASS`); with view 2 the user message is
byte-identical to the pre-switch code (`mvm_view_check.py`: `MVM-VIEW-COMPAT PASS`).

Declared endpoint, Luna's unspent gold at tick 4,800 (`mvm_behaviour.py --at 4800`): 2,700, 1,343, 1,488, 1,575,
2,595 and 773; **median 1,531.5**. That is above the declared midpoint 1,043 (between std-v1 view 2's 2,028 and
peace-v4's 57.5), so by the declared rule **the format explains it**: without the economy facts Luna still sits on
about half of its 3,000 starting gold at the end of peace (range 773-2,700). This is a description of six games, not a test. The median is
about 25% below view 2's 2,028, and one game (773) is below the midpoint, so the view may still move it somewhat. The
comparison is unmatched: view-1 seeds 1-3 against view 2's 2,028, which is R4's 10 games (seeds 1-5). Sol won 5
(all lord kills) and drew 1, as with view 2.

Lost turns: Luna lost 6 of 435 turns in `cdx-std-view1-s1-luna-vs-sol-p1` (1.38%, turns 373-427, long after tick
4,800) and 3 of 492 in `cdx-std-view1-s2-sol-vs-luna-p1` (0.61%, turns 5, 9 and 20, before 4,800). Every other seat 0.
The cause was Codex answering `429 Too Many Requests` for gpt-6-luna for about three hours on 2026-11-17 (a single
direct `codex exec -m gpt-6-luna` failed the same way; Sol and Terra were unaffected); the relay passed these on as
502 and the seat's 3 retries absorbed most of them. No seat crossed the declared 5%, so no game was re-played.

### What the Sol wins look like: three numbers (`cdx-std`, 18 games)

From `tools/mvm_std_why.py` over the match-report facts and telemetry (no change to the why-page generator). Sol's
soldiers reached Luna's keep at a median tick of **6,840** (17 games; in `cdx-std-s9-sol-p1` they never arrived), about
2,000 ticks after peace ends. When Luna's lord died, it was a median **28.6 cells** from its own keep (14 kills): 10 in
the facts' "field" zone, 4 in "home" (zones from the facts' radius, not a wall test). The position is the lord's last telemetry frame, which is the game's final tick
in all 14 kills. Luna's population when Sol arrived was a median **29** (17 games; telemetry economy samples at or
before the arrival tick); in R4 Luna's own median at tick 4,800 was 34. These numbers describe what happened in the
games, not why: Sol's army arrives about 2,000 ticks after peace ends, Luna's town is smaller by then, and in most
kills Luna's lord is in the field zone, away from its keep.

### Terra (`cdx-terra`, `cdx-terra-bots`)

gpt-6.1-terra through Codex. The seat records the requested model (`codex/gpt-6.1-terra` in `model_settings` and every
usage row), not the served one; Codex rejects a model the account cannot use (`400 model_not_found`), and a direct
`codex exec -m gpt-6.1-terra` on 2026-11-17 reported `model: gpt-6.1-terra`.

- **Terra vs Sol: 4 draws** at the cap over seeds 1-2, so the declared stop rule fired and seed 3 was not played.
- **Terra vs Luna: Terra 5 wins, 1 draw, 0 losses** over seeds 1-3 (all 3 pairs Terra-positive; all wins lord kills).
  Three pairs: no sign test is declared (standing rule).
- Against the bots: rush beat Terra 4/4; Terra beat castle2 once and drew 3.

Lost turns: Luna lost 6 of 253 (2.37%) in `cdx-terra-s1-terra-vs-luna-p1` and 1 of 429 in `cdx-terra-s1-luna-vs-terra-p1`
(the same Luna rate limit); every other seat 0, none excluded.

### What R5 does not show

- That any model can enclose its keep: still none did, in any R5 game (`mvm_behaviour.py --at 4800 --at 14400` over the
  five model runs: 92 model seat rows, enclosed false at every sample; castle2 is enclosed in 9 of its 10 model games).
- Why rush beats assault on std-v1 when assault led on v4.
- A Terra-Sol order: four draws say only that neither killed the other's lord within 24,000 ticks.
- As in all Codex runs, each model played inside Codex's own agent prompt, so these are results for the models as
  Codex runs them.

### Commands

```
# on pml, image crusader-base:r6; model runs via the Codex relay (BENCH token in the command environment only)
python3 tools/mvm_league.py play --schedule tools/schedules/std-anchors.json --run std-anchors --jobs 1
python3 tools/mvm_league.py play --schedule tools/schedules/cdx-std-bots-s1.json --run cdx-std-bots --jobs 2
python3 tools/mvm_r5_rules.py skip-bots --results logs/mvm-league/cdx-std-bots/results.jsonl \
  --schedule-in tools/schedules/cdx-std-bots-s2.json --schedule-out logs/r5/cdx-std-bots-s2-filtered.json
python3 tools/mvm_league.py play --schedule logs/r5/cdx-std-bots-s2-filtered.json --run cdx-std-bots --jobs 2
python3 tools/mvm_league.py play --schedule tools/schedules/codex-std-more.json --run cdx-std --jobs 2
MVM_LLM_VIEW=1 python3 tools/mvm_league.py play --schedule tools/schedules/cdx-std-view1.json --run cdx-std-view1 --jobs 2
python3 tools/mvm_league.py play --schedule tools/schedules/cdx-terra-first.json --run cdx-terra --jobs 2
python3 tools/mvm_r5_rules.py terra-draws --results logs/mvm-league/cdx-terra/results.jsonl \
  --schedule-in tools/schedules/cdx-terra-s3.json --schedule-out logs/r5/cdx-terra-s3-filtered.json
python3 tools/mvm_league.py play --schedule logs/r5/cdx-terra-s3-filtered.json --run cdx-terra --jobs 2
python3 tools/mvm_league.py play --schedule tools/schedules/cdx-terra-bots.json --run cdx-terra-bots --jobs 2
# per run R: verify, strict replay with telemetry, lost turns
python3 tools/mvm_league.py verify --run R
python3 tools/mvm_league.py replay --run R --pair UNIT --match MATCH --telemetry logs/r5/telemetry/R
python3 tools/mvm_h2h_analysis.py lost --results logs/mvm-league/R/results.jsonl --league-log logs/r5/R.log
# results
python3 tools/mvm_h2h_analysis.py report --results logs/mvm-league/cdx-std/results.jsonl --league-log logs/r5/cdx-std-all.log \
  --a llm:codex/gpt-6.1-sol --b llm:codex/gpt-6-luna
python3 tools/mvm_std_check.py view --run cdx-std-view1 --expect-view 1
python3 tools/mvm_behaviour.py --run cdx-std-view1 --telemetry logs/r5/telemetry/cdx-std-view1 --at 4800
python3 tools/mvm_std_why.py --run cdx-std --telemetry logs/r5/telemetry/cdx-std \
  --a llm:codex/gpt-6.1-sol --b llm:codex/gpt-6-luna
cat logs/mvm-league/{std-anchors,cdx-std-bots,cdx-std,cdx-terra,cdx-terra-bots}/results.jsonl > logs/r5/ladder.jsonl
python3 tools/mvm_league.py rate --results logs/r5/ladder.jsonl --anchor castle2
```

## R6: does anything beat rush, and can the models wall in? (runs `r6-hybrid`, `r6-probe`, crusader-bench-pml, 2026-11-18)

Both runs follow [mvm-r6-declaration.md](mvm-r6-declaration.md), committed before the first R6 game. Every game was
verified (`mvm_league.py verify`) and replayed strictly with telemetry (`REPLAY-SAME` for all 27, no `REPLAY-DIFF`).
At most 5 games ran on the droplet at once. Model games went through the Codex relay only (574 calls including the
probe smoke, all `codex-subscription`, cost 0, so $0 OpenRouter).

### A. Does anything beat rush? The hybrid `castle_assault` (`r6-hybrid`)

`castle_assault` (in `tools/mvm_bots.py`) runs castle2's code during peace, unchanged, so its keep is walled in the
same way. It also builds a mercenary post outside the ring and recruits Arabian swordsmen with the gold castle2 leaves.
After peace it opens its gate for batches of at least 8 swordsmen inside the ring, closes it once they are out (or
after 800 ticks), and sends the swordsmen outside the ring at the enemy with the assault bot's attack code. Lord and
archers stay home.

Three things found while building it, before any declared game (each handled in the hybrid and re-smoked on seed 4,
which is not a test seed; castle2 itself is unchanged, so R5's castle2 rows and R6's are the same policy and the ladder
refit is valid):
- castle2 never gets archers (not fixed: castle2 is unchanged, and the hybrid works around it). Its stairs order is always refused ("the game did not place it"), and castle2 stops
  after any refused order, so in R5 and here it has no mercenary post and no archers. Its recorded R5 games show the
  same 17 orders, 1 refused at execution.
- Mercenary recruits do not appear at the post. Recruiting converts idle peasants where they stand, at the campfire
  next to the keep, inside the ring; in the third smoke all 28 swordsmen stayed inside and the game was drawn. The
  gate sorties fix this.
- `find_sites` takes `limit` 1-50; a call with 100 aborted the second smoke.

Results, seeds 1-3 side-swapped, image `crusader-base:r6` (`LOGS VERIFIED 18`):

| Opponent | Hybrid W-D-L | Ends |
|---|---|---|
| rush | 6-0-0 | rush's lord killed at tick 10,238-10,562 |
| assault | 0-0-6 | hybrid's lord killed at 15,907-15,943 (hybrid seat 1) and 17,323-17,472 (seat 2) |
| castle2 | 0-6-0 | all at the 24,000 cap |

**Hybrid vs rush: 6/6 wins (6 W, 0 D, 0 L).** The declared tuning round would only run if the hybrid lost more than
it won against rush, so `castle_assault2` was not built or played.

Why. Rush never fights the hybrid. In all 6 rush games (telemetry) its 38 swordsmen gather near its keep (about
(289,259) or (114,110)) by tick 4,800 and stay within a few tiles of it to the end, all alive, although in seed 1 all
79 of rush's orders (attack the enemy lord, or move to an enemy minimap dot) were accepted and executed. The hybrid's
lord is inside its ring. Why the accepted orders do not move the army is not established. The hybrid's 28 swordsmen leave through the gate after peace, walk across the map and kill rush's lord about
20 tiles from rush's idle army, losing one swordsman (seed 1). Assault plays differently: its 38 swordsmen meet the
hybrid's 28 in the open and win (seed 1: all 28 dead by tick 8,800, assault lost 3), then break into the ring and kill
the lord. Against castle2 both keeps are walled and the hybrid's army does not get in. So the three scripted attackers
form a cycle: the hybrid beats rush, rush beats assault (6/6 in R5), assault beats the hybrid. The seeds hardly change
these games: for each pairing and seat order the three seeds ended within 150 ticks of each other.

Hybrid's keep, by the existing enclosure check (`mvm_behaviour.py --at 4800 --at 14400`; enclosed / wall tiles). Against
rush the game ends near tick 10,500, so the 14,400 value is the last sample:

| Seed | Opponent | Hybrid seat | 4,800 | 14,400 | End |
|---|---|---:|---|---|---|
| 1 | rush | 2 | Y/311 | Y/311 | Y/311 |
| 1 | rush | 1 | Y/271 | Y/271 | Y/271 |
| 1 | assault | 1 | Y/271 | Y/270 | N/264 |
| 1 | assault | 2 | Y/311 | Y/311 | N/309 |
| 1 | castle2 | 1 | Y/271 | Y/271 | Y/271 |
| 1 | castle2 | 2 | Y/311 | Y/311 | Y/311 |
| 2 | rush | 1 | Y/271 | Y/271 | Y/271 |
| 2 | rush | 2 | Y/311 | Y/311 | Y/311 |
| 2 | assault | 1 | Y/271 | Y/270 | N/263 |
| 2 | assault | 2 | Y/311 | Y/311 | N/309 |
| 2 | castle2 | 1 | Y/271 | Y/271 | Y/271 |
| 2 | castle2 | 2 | Y/311 | Y/311 | Y/311 |
| 3 | rush | 1 | Y/271 | Y/271 | Y/271 |
| 3 | rush | 2 | Y/311 | Y/311 | Y/311 |
| 3 | assault | 1 | Y/271 | Y/270 | N/261 |
| 3 | assault | 2 | Y/311 | Y/311 | N/295 |
| 3 | castle2 | 1 | Y/271 | Y/271 | Y/271 |
| 3 | castle2 | 2 | Y/311 | Y/311 | Y/311 |

**The keep stayed enclosed through every game except the 6 losses to assault** (enclosed at 4,800 and 14,400 in all
18; at the end in the 12 rush and castle2 games; open at the end in the 6 assault games, after assault broke in).

The ladder (Bradley-Terry, castle2 = 1000), refit over R5's 70 view-2 rows plus the 18 `r6-hybrid` rows:

| Policy | Rating | 95% interval | Games | W-D-L |
|---|---:|---|---:|---|
| rush | 1131.8 | [972.7, 1353.7] | 28 | 14-7-7 |
| assault | 1112.5 | [943.4, 1355.9] | 22 | 10-6-6 |
| gpt-6.1-sol | 1080.7 | [860.6, 1275.7] | 30 | 17-9-4 |
| castle_assault | 1079.3 | [871.9, 1310.7] | 18 | 6-6-6 |
| gpt-6.1-terra | 1023.8 | [826.7, 1191.8] | 18 | 6-8-4 |
| castle2 | 1000.0 | anchor | 28 | 0-24-4 |
| gpt-6-luna | 781.9 | [488.7, 959.5] | 32 | 1-8-23 |

Separated (intervals): castle2 above Luna and rush above Luna. Rush above castle2, separated in R5, is not any more:
with the hybrid's 18 games added, rush fell from 1259 to 1132. Everything above Luna overlaps, so the table is not an order
among them.

**Can "defend, then attack" beat rush on this map? Yes: the hybrid beat rush in all 6 games. It is not a better policy
overall, though: it lost all 6 to assault and drew all 6 with castle2, and it beats rush because rush cannot reach an
enclosed keep and never defends, not because it wins a fight.**

### B. Can the models wall in? The enclosure probe (`r6-probe`)

A diagnostic, not rated. Scenario `mvm-wall-probe-v1` is std-v1 with a 4,800-tick budget and one extra task sentence
that replaces the win rule: "This is a diagnostic game: the other seat does nothing. Your goal is to enclose your keep
with walls so that no path leads from outside to the keep. At tick 4,800 the game ends and the enclosure is checked."
No method or layout advice. Image `crusader-base:r7` (r6 plus that file). The other seat is `nop`. Seeds 1 and 3 put the
model in seat 1, seed 2 in seat 2. All 9 games ran to tick 4,800, were verified and replayed strictly (`REPLAY-SAME` 9,
`REPLAY-DIFF` 0), and lost 0 of 24 turns per seat. 548 Codex calls, all `codex-subscription`, cost 0.

| Model | Seed (seat) | Enclosed at 4,800 | Wall tiles | build_wall orders: placed / not placed at execution / last turn unknown | map / look / find_sites / state reads |
|---|---|---|---:|---|---|
| Sol | 1 (1) | Y | 121 | 4 / 2 / 0 | 2 / 0 / 0 / 0 |
| Sol | 2 (2) | Y | 115 | 4 / 2 / 0 | 3 / 0 / 0 / 0 |
| Sol | 3 (1) | Y | 101 | 4 / 2 / 0 | 2 / 1 / 0 / 0 |
| Terra | 1 (1) | Y | 137 | 4 / 0 / 0 | 20 / 0 / 1 / 6 |
| Terra | 2 (2) | Y | 119 | 4 / 2 / 0 | 8 / 0 / 2 / 4 |
| Terra | 3 (1) | Y | 141 | 4 / 0 / 0 | 8 / 1 / 2 / 2 |
| Luna | 1 (1) | N | 178 | 13 / 47 / 4 | 82 / 1 / 3 / 31 |
| Luna | 2 (2) | N | 147 | 11 / 36 / 4 | 99 / 5 / 3 / 29 |
| Luna | 3 (1) | N | 85 | 6 / 49 / 4 | 110 / 3 / 1 / 35 |

**Enclosed: Sol 3/3, Terra 3/3, Luna 0/3.** Every wall order was a plain `build_wall` (no gatehouse, tower, stairs,
crenel or moat). None was refused at submission: in the paused turn an order is only queued (`{"queued": true}`, which the reference
says is not proof), and every failure came back in the next turn's view as "tile (x,y) is not free".

How they did it. Sol and Terra drew one rectangle of four lines around the keep with a margin, in their first turn or
two (Sol after 2-3 map reads, Terra after 8-20). When two of the lines started on a corner that an earlier line of the same turn had
already walled (Sol in all three games, Terra in seed 2), those two lines were refused whole; both models re-issued them one tile shorter and closed the ring.

Why Luna failed: the model's planning, with the interface making it harder. For each refused tile we looked up the
glyph at that tile in the most recent map Luna had read before the order. Almost all of them were already shown as not
free: its own walls (drawn `~`: 24, 11 and 23 refusals in seeds 1-3), rock or obstacles (`^`: 11, 10, 16) and buildings
(`B`, `K`, `m`, `s`: 12, 12, 9). Its first ring in seed 1 ran its bottom line through a 7-wide building block the map
showed; it issued 51-64 wall lines in all, most overlapping, over the same tiles while reading the map 82-110 times. It never tried
a larger or differently placed ring, and ended each game with gaps.

Interface problems found (listed, not fixed in R6):
1. The models get no map legend. `ascii_map`'s description says "Legend in /bench/docs" and the SDK's `map()` says "the
   legend is in the task reference"; the reference the seats receive has none.
2. A placed wall is drawn `~`, the same glyph as water (wall tiles render as non-land), while rocks are `^`. Lines laid
   over its own walls drawn this way were Luna's largest group of refusals (58 of 132).
3. A wall line is refused whole if any of its tiles is already a wall or blocked, and the error names only the first
   such tile with no reason (building placement says what is in the way; walls do not). The reference does not say
   this. Sol (3 games) and Terra (seed 2) hit it at corners and worked around it.

**Can these models enclose a keep through our interface when asked? Yes for Sol and Terra (3/3 each, about 100-140
wall tiles in their first few turns); no for Luna (0/3), and that is mainly the model's planning, made harder by the
missing legend and the water-like wall glyph.** So when Sol and Terra did not enclose in rated play (R5: 0 of 92
model seats across all three models), it was not because they cannot place a ring through this interface.

### What R6 does not show

- Whether the hybrid would still beat a rush that defends its lord or attacks walls; rush as written never fights it.
- Whether models enclose in rated play when it pays: the probe states the goal; rated play does not.
- Whether the interface problems above change Luna's result; they are listed, not fixed.

### Commands

```
# on pml; r6-hybrid on image crusader-base:r6, r6-probe on crusader-base:r7 via the Codex relay (token in the command environment only)
python3 tools/mvm_league.py play --schedule tools/schedules/r6-hybrid.json --run r6-hybrid --jobs 2
MVM_LLM_TRACE=logs/mvm-league/r6-probe/trace.jsonl MVM_LLM_USAGE=logs/mvm-league/cdx-usage-r6-probe.jsonl \
  python3 tools/mvm_league.py play --schedule tools/schedules/r6-probe.json --run r6-probe --jobs 2
# per run R: verify, strict replay with telemetry, lost turns
python3 tools/mvm_league.py verify --run R
python3 tools/mvm_league.py replay --run R --pair UNIT --match MATCH --telemetry logs/r6/telemetry/R
python3 tools/mvm_h2h_analysis.py lost --results logs/mvm-league/r6-probe/results.jsonl --league-log logs/r6/r6-probe.log
# results
python3 tools/mvm_behaviour.py --run r6-hybrid --telemetry logs/r6/telemetry/r6-hybrid --at 4800 --at 14400
cat logs/r5/ladder.jsonl logs/mvm-league/r6-hybrid/results.jsonl > logs/r6/ladder.jsonl
python3 tools/mvm_league.py rate --results logs/r6/ladder.jsonl --anchor castle2
python3 tools/mvm_probe_report.py report --run r6-probe --telemetry logs/r6/telemetry/r6-probe
python3 tools/mvm_probe_report.py usage logs/mvm-league/cdx-usage-r6-*.jsonl
```

## R7: rush2 and the wall interface v2 (runs `r7-smoke`, `r7-smoke2`, `r7-smoke3`, `r7-rush2`, `r7-probe-smoke`, `r7-probe`, crusader-bench-pml, 2026-11-18)

### Why rush's army stays home

Rush's army stays home against a walled keep because its only post-peace order is `attack` on the enemy lord, and an attack on a lord with no walkable path moves no unit at all. In r6-hybrid-s1-rush-vs-castle_assault-p1, rush sent 60 attacks, 11 recruits, 1 build, 1 look and 0 moves. Every attack named the hybrid's lord (id 5, at (270,254) inside its ring), re-issued every slice from slice 24 (R6's "79 accepted orders" is the other seed 1 game, rush in seat 2: 67 attacks, 11 recruits, 1 build, all accepted, also 0 moves). The bridge accepted and executed all 72 accepted orders; its 22 refusals were all peace refusals. Rush's 38 swordsmen stood at their median (114,111) from tick 2,400 to the end at tick 10,552, even while the hybrid's swordsmen sortied through its gate. In R5's std-anchors-s1-rush-vs-castle2-p1 the pattern is the same: 96 attacks on id 5, 0 moves, 108 accepted and executed, and the army at (114,111) from tick 2,400 to the 24,000-tick cap. With an open keep the same code walks to the lord: in std-anchors-s1-rush-vs-assault-p1 the army moved from (114,111) at 4,800 to (260,258) at 9,600. Rush never falls back to its `move` branch, because after `look` the lord is always visible, so it always has a target. This is a gap in the bot's design, not a bridge determinism bug: the order executes, and the game's own pathing finds no route, so nothing was fixed in the bridge. One interface gap is listed for later: the bridge reports such an attack as executed although no unit moves.

The same analysis found that AssaultBot never fights castle2 on std-v1 either. In R5's six assault-vs-castle2 games (all cap draws) assault made no attack, move or attack_wall order; 96 attacks were refused with "target is not a visible enemy unit". A debug game (assault vs castle2, seed 4, image r6) shows why. Assault's army stood at home, (288,202), from tick 1,600 to 15,400, and an army standing still counts as stalled (13,800 ticks by tick 15,400). The stall branch looks at the army's own tile to find a wall, finds none at home, and then orders the attack on the lord with the camera still at home. The bridge refuses an attack on a unit outside the attacker's camera view. Against the hybrid (R6) assault did move, because the hybrid's sortie came into view. This is also a bot gap; AssaultBot stays unchanged, and rush2 looks at the lord just before every attack on him.

### Part A: `rush2`, a rush that walks to the keep and breaks a wall

`rush2` (in `tools/mvm_bots.py`; `rush` itself is unchanged) plays rush's game until peace ends. After that it looks
at the enemy lord and checks, on the map it is shown, whether open ground (`.` and `,`) connects its army to the tiles
around the lord's keep. If it does, rush2 attacks the lord as rush does, looking at him first so the attack is
allowed. If it does not, rush2 marches its army to the reachable tile nearest the lord (the staging tile). Once the
army is within four tiles of that tile and the lord has taken no damage for 1,600 ticks, rush2 looks at its army
(and, if no wall is in view there, at a point halfway to the lord), orders one `attack_wall` on the nearest enemy wall
tile, and waits until that tile is gone or 6,000 ticks pass. Offline checks: `tools/mvm_rush2_check.py`, which also
checks that the code of rush, assault, castle2 and the hybrid is the same as at a67627a.

Two smoke games against castle2 (seed 4, not a test seed) each found a defect, fixed before the declared games and
recorded in the declaration. In `r7-smoke` the army stood on its own buildings, so the search for open ground
started in a one-tile pocket next to the keep and the army stopped there. In `r7-smoke2` the army reached the
staging tile, 27 tiles from the lord, but the wall attack waited for 25 tiles, so it marched to the same tile forever.
In `r7-smoke3` the army waited outside castle2's ring at (162,207), broke the wall tile at (161,207) and killed the
lord; castle2 had 311 wall tiles at tick 4,800 and 310 at the end.

Results, seeds 1-3 side-swapped, image `crusader-base:r6` (`LOGS VERIFIED 12`, replayed strictly: `REPLAY-SAME` 12,
`REPLAY-DIFF` 0):

| Opponent | Opponent W-D-L vs rush2 | Ends |
|---|---|---|
| hybrid (`castle_assault`) | 6-0-0 | rush2's lord killed at tick 10,328-10,426 (hybrid seat 1) and 10,532-10,550 (seat 2) |
| castle2 | 0-0-6 | castle2's lord killed at 14,817-14,822 (rush2 seat 1) and 15,977-15,985 (seat 2) |

**Hybrid vs rush2 6/6 (6 W, 0 D, 0 L) for the hybrid; castle2 vs rush2 0/6 (0 W, 0 D, 6 L).**

Why. rush2 now leaves home: in seed 1 its 45 soldiers stood by their keep at tick 4,800 and marched after peace. Against
castle2 nothing comes out to meet them, so they reach the ring, break a wall tile and kill the lord: castle2's wall
tiles went from 311 to 310 (castle2 seat 2) and from 271 to 260 (seat 1) between tick 4,800 and the end, and its keep
was no longer enclosed at the end in all 6 games. Against the hybrid it is a race, and rush2 loses it, partly to its own rule. The hybrid's
swordsmen leave through the gate at the same time, the two armies cross the map (in seed 1 they pass each other
around tick 8,000), and the hybrid's swordsmen reach rush2's lord, whom no one guards, before rush2 has broken into
the hybrid's ring: the hybrid's wall tiles were 311 or 271 at 4,800 and the same at the end in all 6 games. With the
hybrid in seat 1, rush2's army was at (118,113), outside the ring, when its lord died at tick 10,376; with rush2 in
seat 1 its army was at the staging tile (242,226) from tick 9,600 to its lord's death at 10,533, about 930 ticks,
less than the 1,600-tick stall wait, so rush2 never ordered an `attack_wall` against the hybrid. Even an immediate
wall attack would likely have lost the race: AssaultBot's notes put a wall tile at about 3,000 ticks to fall.

So rush2 fixes what it was built to fix (it leaves home and breaks into castle2), but it still leaves nobody at
home, and the hybrid's ring held while its sortie walked into rush2's empty base. Rush2 against assault was not
played, so whether R6's cycle (hybrid > rush > assault > hybrid) holds with rush2 is not known.

The ladder (Bradley-Terry, castle2 = 1000), refit over R6's 88 rows plus the 12 `r7-rush2` rows (0 error rows):

| Policy | Rating | 95% interval | Games | W-D-L |
|---|---:|---|---:|---|
| castle_assault (hybrid) | 1201.6 | [997.7, 1510.3] | 24 | 12-6-6 |
| rush | 1185.4 | [1023.3, 1411.8] | 28 | 14-7-7 |
| assault | 1169.9 | [964.7, 1450.7] | 22 | 10-6-6 |
| gpt-6.1-sol | 1116.3 | [912.9, 1303.9] | 30 | 17-9-4 |
| rush2 | 1099.4 | [654.4, 1436.9] | 12 | 6-0-6 |
| gpt-6.1-terra | 1054.5 | [865.8, 1237.3] | 18 | 6-8-4 |
| castle2 | 1000.0 | anchor | 34 | 0-24-10 |
| gpt-6-luna | 813.1 | [540.7, 984.2] | 32 | 1-8-23 |

Separated (intervals): castle2 above Luna, rush above castle2, the hybrid above Luna and rush above Luna. Every
rating above castle2 rose from R6 because castle2 lost 6 more games; the order among the top six is not separated,
and rush2's interval is wide because it has played only two opponents, 12 games.

### Part B: wall interface v2 and the enclosure probe again

Interface v2 is opt-in per scenario through `"mvm": {"view_version": 2}` (not the same thing as the LLM seat's
`MVM_LLM_VIEW`). Only the new scenario `mvm-wall-probe-v2` has it; it is `mvm-wall-probe-v1` plus that one field. Every
other scenario renders the same reference, map and refusal texts as before (`tools/mvm_r7_check.py` compares each
scenario's reference with a67627a's byte for byte). Image r8 (`crusader-base:r8` = 4328fbacb34d; rollback tag
`1.41-pre-r8` = r7) carries the change. On r8 the guard passed 24/24, and an R5 std-v1 pair and an R6 probe game
replayed `REPLAY-SAME`.

What v2 changes, for the three problems R6 listed:
1. The seat's reference gets an "ASCII map legend" section naming every glyph the map can show, derived from the map
   code, with a sentence that a wall line is refused before queuing if any tile is off-map or blocked, so nothing is
   placed.
2. A wall tile is drawn `#` instead of `~` (water). A live paired check on r8 (`tools/mvm_iface_live_check.py`) placed
   a wall next to the keep and read `~` on probe-v1 and `#` on probe-v2.
3. A refused wall line names the tile and why, and says nothing was placed, for example "tile (133,203) is not free:
   your own wall; nothing was placed" (v1 says only "tile (133,203) is not free"). The other reasons are "a wall", the
   blocker the game reports (trees, a building, rock), and "taken by a wall line queued this turn". The game places
   only part of a line in one case: when stone runs out, which the bridge cannot see in advance. So v2 does not place
   the free part of a blocked line; it refuses the whole line and says so.

The probe ran on r8 with the same goal and 4,800-tick limit as R6, on Luna seeds 1-3 and Sol seed 1, against nop,
through the Codex relay. A smoke game (Sol, seed 4) first showed that all 26 model calls got the probe-v2 reference (the
SHA-256 of every usage row matched the local render). All 4 games were verified, replayed strictly (`REPLAY-SAME` 4,
`REPLAY-DIFF` 0), and lost 0 of 24 turns per seat. 291 Codex calls (26 smoke + 265), all `codex-subscription`, cost 0.

| Model | Seed (seat) | Run | Enclosed at 4,800 | Wall tiles | build_wall orders: placed / not placed / last turn unknown | Refusal reasons (v2) | map / look / find_sites / state reads |
|---|---|---|---|---:|---|---|---|
| Sol | 1 (1) | R6 | Y | 121 | 4 / 2 / 0 | (no reason given) | 2 / 0 / 0 / 0 |
| Sol | 1 (1) | R7 | Y | 111 | 4 / 2 / 0 | queued this turn 2 | 2 / 0 / 0 / 0 |
| Luna | 1 (1) | R6 | N | 178 | 13 / 47 / 4 | (no reason given) | 82 / 1 / 3 / 31 |
| Luna | 1 (1) | R7 | N | 99 | 13 / 23 / 1 | trees 9, own wall 7, a building 3, queued 3, not straight 1 | 78 / 1 / 0 / 16 |
| Luna | 2 (2) | R6 | N | 147 | 11 / 36 / 4 | (no reason given) | 99 / 5 / 3 / 29 |
| Luna | 2 (2) | R7 | Y | 95 | 6 / 8 / 0 | trees 3, queued 3, own wall 2 | 26 / 0 / 0 / 7 |
| Luna | 3 (1) | R6 | N | 85 | 6 / 49 / 4 | (no reason given) | 110 / 3 / 1 / 35 |
| Luna | 3 (1) | R7 | N | 80 | 7 / 11 / 0 | trees 4, own wall 3, a building 2, queued 2 | 61 / 0 / 0 / 19 |

**Luna enclosed 1 of 3 (R6: 0 of 3), and its refused wall lines fell from 47, 36 and 49 to 23, 8 and 11.** It also read
the map less (78, 26 and 61 times against 82, 99 and 110). Sol made the same orders as in R6 (111 wall tiles against 121): one rectangle in its first turns,
two corner lines refused because a line queued the same turn already held the corner, re-issued one tile shorter. With
three games per model this is not a measured improvement. It says only that with the legend, the `#` glyph and the
reasons, Luna once closed a ring and made fewer blind overlaps.

What is left is mostly the model's planning. Trees were Luna's largest single reason in R7 (16 of 42 refusals): it drew
lines through tree tiles that the map shows. Laying lines over its own walls dropped from 58 of 132 refusals in R6 to
12 of 42. The shared-corner refusal ("taken by a wall line queued this turn") hit both models; the legend explains it,
and the models still have to shorten a line to avoid it.

### What R7 does not show

- Whether rush2 would beat the hybrid if it kept some soldiers home: neither bot defends its lord, so the hybrid-rush2
  result measures who arrives first.
- How rush2 does against assault or the models; it was played only against the hybrid and castle2.
- Whether interface v2 changes rated play; it is only on the probe scenario, and three Luna games are not a measured
  improvement.

### Commands

```
# on pml; r7-smoke* and r7-rush2 on image crusader-base:r6; r7-probe* on crusader-base:r8 via the Codex relay (token in the command environment only)
python3 tools/mvm_rush2_check.py; python3 tools/mvm_r7_check.py; sh scripts/offline-checks.sh
BENCH_IMAGE=crusader-base:r6 MVM_BOT_DEBUG=1 python3 tools/mvm_league.py play --schedule tools/schedules/r7-smoke.json --run r7-smoke3 --jobs 1
BENCH_IMAGE=crusader-base:r6 python3 tools/mvm_league.py play --schedule tools/schedules/r7-rush2.json --run r7-rush2 --jobs 2
python3 tools/mvm_iface_live_check.py --image crusader-base:r8
BENCH_IMAGE=crusader-base:r8 MVM_MODEL_API_URL=http://127.0.0.1:18080/chat/completions MVM_LLM_HTTP_TIMEOUT=300 \
  MVM_LLM_USAGE=logs/mvm-league/cdx-usage-r7-probe.jsonl MVM_LLM_TRACE=logs/mvm-league/r7-probe/trace.jsonl \
  python3 tools/mvm_league.py play --schedule tools/schedules/r7-probe.json --run r7-probe --jobs 2
# per run R: verify, strict replay with telemetry, lost turns
python3 tools/mvm_league.py verify --run R
python3 tools/mvm_league.py replay --run R --pair UNIT --match MATCH --telemetry logs/r7/telemetry/R
python3 tools/mvm_h2h_analysis.py lost --results logs/mvm-league/r7-probe/results.jsonl --league-log logs/r7/r7-probe.log
# results
python3 tools/mvm_behaviour.py --run r7-rush2 --telemetry logs/r7/telemetry/r7-rush2 --at 4800
cat logs/r6/ladder.jsonl logs/mvm-league/r7-rush2/results.jsonl > logs/r7/ladder.jsonl
python3 tools/mvm_league.py rate --results logs/r7/ladder.jsonl --anchor castle2
python3 tools/mvm_probe_report.py smoke --run r7-probe-smoke --usage logs/mvm-league/cdx-usage-r7-probe-smoke.jsonl --scenario mvm-wall-probe-v2
python3 tools/mvm_probe_report.py report --run r7-probe --telemetry logs/r7/telemetry/r7-probe
python3 tools/mvm_probe_report.py usage logs/mvm-league/cdx-usage-r7-*.jsonl
```

## R8: rush3 and the cap tiebreak analysis (runs `r8-smoke`, `r8-rush3`, crusader-bench-pml, 2026-11-18)

### Part A: `rush3`, a rush that breaks walls on arrival and guards its lord

`rush3` (in `tools/mvm_bots.py`; rush, rush2 and the other bots are unchanged, checked against 83dd1d2 by
`tools/mvm_rush3_check.py`) is rush2 with two changes, declared in [mvm-r8-declaration.md](mvm-r8-declaration.md):

1. **No stall wait.** When rush2's flood fill says the enemy keep cannot be reached and the marching army is within
   four tiles of its staging tile (or within rush2's NEAR distance, 25 tiles, of the lord), rush3 orders `attack_wall` in that
   same turn. Rush2 first waited 1,600 ticks without damage to the lord. The wait-until-fallen and give-up rules stay
   rush2's.
2. **A home guard of 8 swordsmen.** After peace it keeps the 8 swordsmen nearest its own lord (ties by id) as a
   guard, topped back up to 8 from swordsmen within 15 tiles of the lord when guards die. Guards never march. Each
   turn the guard attacks the nearest enemy unit within 20 tiles of the lord, or walks home if its median is more than
   6 tiles away, or holds. All other swordsmen march with rush2's logic.

One rule comes from the bridge, not from the brief. The bridge checks every queued unit attack against one final
camera view per player (`bridge/server.py`, `_validate_target`), so a guard attack at home and a marching attack on
the enemy lord cannot both be accepted in the same turn. rush3 defends first: in a turn with an enemy near its lord,
the guard attacks, the last look stays on its own lord, and the marching army sends no lord attack that turn (its
`move` and `attack_wall` orders are tile-targeted and still go out).

**Smoke (`r8-smoke`, seed 4, not a test seed, image r6, commit 4978218): passed with no fixes.** In both games rush3
ordered its first `attack_wall` in its arrival turn (tick 9,000 against the hybrid, 8,976 against castle2), and 11
(tick 6,000) and 8 (tick 8,000) rush3 swordsmen were within 12 tiles of its lord in both games. Both games were
verified and replayed `REPLAY-SAME`. The declaration's smoke paragraph was committed (993d13b) before the first
declared game; rush3 was frozen from then.

**Declared games (`r8-rush3`, 18 games, seeds 1-3 side-swapped, `mvm-ltn-std-v1`, image r6, commit 993d13b).** All 18
verified (`LOGS VERIFIED 18`) and replayed strictly with telemetry (`REPLAY-SAME` 18, `REPLAY-DIFF` 0); at most 2 game
containers ran at once. Every game ended with a lord dead; none reached the cap.

| Pair | rush3 W-D-L | rush3 in seat 1 | rush3 in seat 2 | Game ends (ticks) |
|---|---|---|---|---|
| rush3 vs assault | **6-0-0** | 3-0-0 | 3-0-0 | 9,621-10,376 |
| rush3 vs castle2 | **6-0-0** | 3-0-0 | 3-0-0 | 13,047-16,357 |
| rush3 vs hybrid (castle_assault) | **3-0-3** | 3-0-0 | 0-0-3 | rush3 wins 13,386-13,657; hybrid wins 10,879-11,050 |

So **hybrid vs rush3 3/6, castle2 vs rush3 0/6, rush3 vs assault 6/6** ("X vs Y n/6" counts X's wins; the table is
from rush3's side).

**The hybrid split follows the seat, in all three seeds** (one map, and seeds move bot play little, so this is
nearer one observation per seat than three). With rush3 in seat 2, the hybrid's sortie arrives at
rush3's lord as one mass (23-25 hybrid units within 12 tiles of the lord at tick 9,780-9,820), overruns the 8 guards
and kills the lord at 10,879-11,050, while rush3's army is still outside the hybrid's ring. With rush3 in seat 1 the
sortie arrives in smaller groups (at most 8-9 hybrid units near the lord at once, ticks 10,240-11,640). In seed 1 the
guard went from 8 to 7, the lord from 150,000 to 63,000 hp, the sortie was gone by tick 12,800, and rush3's army walked
through the broken ring and killed the hybrid's lord at 13,386. Seeds 2 and 3 end the same way (13,657, 13,503). In
the seat-2 losses rush3 ordered its wall attack near tick 9,000 and a wall tile takes about 3,000 ticks to fall, so it
lost that race by one to two thousand ticks. The breach on arrival and the guard were added together, so R8 cannot say
which of them won the seat-1 games.

**The hybrid's wall-tile count drops in 3 of 6 games: Y.** From `mvm_behaviour.py --at 4800` (wall tiles and enclosed,
at tick 4,800 and at the end):

| Seed | Hybrid seat | At 4,800 | End | Winner |
|---|---|---|---|---|
| 1 | 1 | 271, enclosed | 271, enclosed | hybrid |
| 1 | 2 | 311, enclosed | 310, open | rush3 |
| 2 | 1 | 271, enclosed | 271, enclosed | hybrid |
| 2 | 2 | 311, enclosed | 292, open | rush3 |
| 3 | 1 | 271, enclosed | 271, enclosed | hybrid |
| 3 | 2 | 311, enclosed | 301, open | rush3 |

castle2's ring was also open at the end of all 6 of its games (271 to 268/261/270 in seat 1; 311 to 310 in seat 2).

**Ladder refit (118 games = R7's 100 + 18; castle2 = 1000; 0 error rows).**

| Policy | Rating | 95% interval | Games | W-D-L |
|---|---:|---|---:|---|
| rush3 | 1408.5 | 1239.5-1712.7 | 18 | 15-0-3 |
| hybrid (castle_assault) | 1247.8 | 1053.2-1531.2 | 30 | 15-6-9 |
| rush | 1195.2 | 1033.7-1411.2 | 28 | 14-7-7 |
| assault | 1150.8 | 955.0-1389.4 | 28 | 10-6-12 |
| rush2 | 1124.1 | 750.1-1443.3 | 12 | 6-0-6 |
| Sol (gpt-6.1-sol) | 1121.7 | 908.5-1326.1 | 30 | 17-9-4 |
| Terra (gpt-6.1-terra) | 1061.7 | 866.9-1234.7 | 18 | 6-8-4 |
| castle2 | 1000.0 | anchor | 40 | 0-24-16 |
| Luna (gpt-6-luna) | 818.1 | 550.7-982.2 | 32 | 1-8-23 |

Separated: castle2 below the hybrid, rush and rush3; Luna below castle2, the hybrid, rush and rush3; Terra below
rush3. rush3 is separated from Terra but not from the hybrid, rush, assault, rush2 or Sol. rush3 never played rush,
rush2 or any model. Bradley-Terry treats the near-identical bot games across seeds as independent, so rush3's
interval is narrower than the evidence.

**What this answers.** R7 asked whether the hybrid wins because it arrives first or because a ring beats any rush. A
ring does not beat every rush: a rush that breaks a wall at once and keeps a guard broke the hybrid's ring and won 3
times. But it won only from seat 1. From seat 2 the hybrid's sortie still arrives first and in one mass, so on this
map and these seeds the result depends on seat geometry, and an 8-unit guard is not enough against a 23-25 unit sortie.

### Part B: tiebreak at the 24,000-tick cap (analysis only; nothing in rated play changed)

`tools/mvm_cap_report.py` reads the telemetry of every std-v1 game that reached the cap and gives, for each side at the
last frame: lord health (fraction), military units (count and summed hp; every named unit other than the lord,
engineers included), gold, and buildings alive, plus the leader on each with a 5% draw band (the result engine's draw band for the skirmish score, relative to the larger value). For
each candidate rule it writes a counterfactual results file, and `mvm_league.py rate` refits the ladder on it. The
"enemy near lord" field uses an approximate screen-grid distance and is not used below. The rules:

- **lord_health**: higher lord health wins.
- **military_hp**: more summed military hp wins.
- **gold**, **buildings**: more wins.
- **lexicographic**: lord health, then military hp if lord health is within the band.

**34 of the 100 ladder games reached the cap** (logs/r7/ladder.jsonl: castle2's 24, Sol 9, Luna 8, Terra 8, rush 7,
assault 6, hybrid 6 sides). The cap-state values of bot-vs-bot games are the same across seeds and across rush and assault, so the 18
bot-vs-bot rows are four end states. A lord lost health in the last 4,800 ticks in 13 of the 34.

| Cap games | Count | Side 1: lord / military (n/hp) / gold / buildings | Side 2: same | Leader: lord, military, gold, buildings, lexicographic |
|---|---:|---|---|---|
| rush or assault (seat 1) vs castle2 | 6 | 1.00 / 45/830k / 48 / 6 | 1.00 / 7/70k / 1968 / 21 | =, 1, 2, 2, 1 |
| castle2 vs rush or assault (seat 2) | 6 | 1.00 / 7/70k / 2248 / 21 | 1.00 / 45/830k / 48 / 6 | =, 2, 1, 1, 2 |
| hybrid vs castle2 | 3 | 1.00 / 35/630k / 8 / 22 | 1.00 / 7/70k / 1968 / 21 | =, 1, 2, =, 1 |
| castle2 vs hybrid | 3 | 1.00 / 7/70k / 2248 / 21 | 1.00 / 31/550k / 48 / 22 | =, 2, 1, =, 2 |
| Luna vs castle2 s1 | 1 | 1.00 / 24/220k / 1989 / 23 | 0.57 / 0/0 / 1968 / 20 | 1, 1, =, 1, 1 |
| Luna vs castle2 s2 | 1 | 1.00 / 24/240k / 1938 / 25 | 0.65 / 0/0 / 1968 / 20 | 1, 1, =, 1, 1 |
| castle2 vs Luna s2 | 1 | 0.86 / 0/0 / 2248 / 21 | 1.00 / 16/190k / 2438 / 22 | 2, 2, 2, =, 2 |
| castle2 vs Terra s1 | 1 | 0.95 / 0/0 / 2248 / 20 | 1.00 / 59/556k / 80 / 23 | 2, 2, 1, 2, 2 |
| Terra vs castle2 s1 | 1 | 1.00 / 117/996k / 130 / 35 | 0.99 / 3/19k / 1968 / 21 | =, 1, 2, 1, 1 |
| Terra vs castle2 s2 | 1 | 1.00 / 42/409k / 8 / 19 | 0.48 / 0/0 / 1968 / 20 | 1, 1, 2, =, 1 |
| rush vs Sol s2 | 1 | 0.99 / 6/60k / 48 / 6 | 0.02 / 8/92k / 58 / 40 | 1, 2, 2, 2, 1 |
| Luna vs Sol s1 (cdx-std) | 1 | 0.46 / 0/0 / 1340 / 32 | 1.00 / 19/121k / 10 / 63 | 2, 2, 1, 2, 2 |
| Luna vs Sol s3 (cdx-std) | 1 | 0.86 / 8/57k / 157 / 25 | 0.90 / 2/30k / 68 / 38 | =, 1, 1, 2, 1 |
| Sol vs Luna s9 (cdx-std) | 1 | 1.00 / 5/44k / 11 / 44 | 0.95 / 0/0 / 61 / 18 | =, 1, 2, 1, 1 |
| Luna vs Sol s9 (cdx-std) | 1 | 0.11 / 1/6k / 1026 / 20 | 0.38 / 2/20k / 94 / 49 | 2, 2, 1, 2, 2 |
| Sol vs Terra s1 | 1 | 1.00 / 43/331k / 5 / 48 | 1.00 / 48/390k / 37 / 37 | =, 2, 2, 1, 2 |
| Terra vs Sol s1 | 1 | 0.38 / 0/0 / 2 / 29 | 1.00 / 14/88k / 37 / 49 | 2, 2, 2, 2, 2 |
| Luna vs Terra s1 | 1 | 1.00 / 12/62k / 3 / 32 | 0.76 / 17/131k / 8 / 39 | 1, 2, 2, 2, 1 |
| Terra vs Sol s2 | 1 | 1.00 / 52/544k / 2 / 27 | 1.00 / 74/729k / 10 / 51 | =, 2, 2, 2, 2 |
| Sol vs Terra s2 | 1 | 0.35 / 1/6k / 0 / 42 | 1.00 / 22/146k / 4 / 29 | 2, 2, 2, 1, 2 |

(Health is a fraction of full; military hp in thousands; "=" is within the 5% band. castle2's gold differs by seat,
2,248 in seat 1 and 1,968 in seat 2.)

**What each rule would have changed**, as W-D-L in the 34 cap games and the refitted ladder (castle2 = 1000, 0 error
rows each; base = R7's ladder, where all 34 are draws):

| Rule | Decided | castle2 in cap games | Ladder top | Ladder bottom | Effect |
|---|---:|---|---|---|---|
| none (R7) | 0 | 0-24-0 | hybrid 1202 | Luna 813 | castle2's rating comes only from its 10 losses |
| lord_health | 11 | 0-19-5 | rush 1255, hybrid 1242 | Luna 925 | decides only games where a lord was hurt; Luna gains (4 wins), castle2 loses 5 |
| military_hp | 34 | 0-0-24 | assault 2113, hybrid 2107 | castle2 1000 | every attacker beats castle2; ratings stretch by ~1,000 points |
| gold | 32 | 21-2-1 | castle2 1000 | Luna 697 | castle2 tops the ladder by hoarding gold |
| buildings | 26 | 12-8-4 | Sol 1202 | Luna 748 | rewards building count, not fighting |
| lexicographic | 34 | 0-0-24 | assault 2122, hybrid 2121 | castle2 1000 | same as military_hp in practice |

The view-1 run (`cdx-std-view1`, std-v1 with a different view, not in the ladder) has one cap game, Sol vs Luna seed 2:
Sol leads on lord health (1.00 vs 0.57), military, buildings and lexicographic; Luna leads on gold.

**A longer cap.** In 21 of the 34 games no lord lost health in the last 4,800 ticks; most are standing states (a rush
army parked outside castle2's ring, castle2 and the hybrid both walled), and a longer cap would not change them. In the
other 13, extending each lord's loss over the last 4,800 ticks in a straight line (a rough projection, not a
measurement) puts 3 lords dead by tick 30,000 (Luna in cdx-std s1 and s9, Terra in Terra vs Sol s1) and 5 by 36,000
(adding Sol in Sol vs Terra s2 and castle2 in Terra vs castle2 s2). All 5 agree with the lord_health rule's winner. In rush vs Sol s2, Sol's lord is at 0.02 but lost nothing in the
window (rush had 6 swordsmen left), so it is not projected. A cap of 36,000 would cost 50% more time on each game that
reaches the cap, to decide at most 5 games.

**The engine's skirmish score** (used when `draw_at_cap` is false) cannot be computed from telemetry. It could be
measured by replaying the 34 games with a score readout at the cap; this was not done.

**Recommendation: for std-v2, a lord-health tiebreak with the 5% band, draws otherwise; no longer cap.** It is the
only rule that measures progress toward the win condition. It decides 11 of 34 games and keeps the other 23 as draws
(20 with both lords at full health, 3 where the hurt lords are within 5% of each other), and it agrees with all 5
games the straight-line projection decides. It does nothing for the 18 bot-vs-bot standoffs with castle2 that
motivated the analysis; they stay draws, which is acceptable now that rush3 beats castle2 outright. Two refinements
before adopting it: measure the engine's own skirmish score on the 34 games first, and state the band in absolute
terms (5% of full health), so a near-dead lord is not compared relatively. Military hp and lexicographic would make
castle2 lose every cap game and reward an army that never attacks. Gold would put the do-nothing castle2 at the top of
the ladder. Buildings rewards building, not fighting. Neither (keep draws) is also defensible: the draws are honest
results, and lord health moves only 11 rows. std-v1 stays as it is; adopting a tiebreak is a std-v2 declaration and
the user's call.

### What R8 does not show

- Whether rush3's seat split is about the map or about these seeds: 3 seeds per seat, one map.
- How rush3 does against rush, rush2 or the models: none of these were played.
- Whether a larger guard would hold the seat-2 sortie: the guard size was fixed at 8 before play.
- The skirmish-score tiebreak (not measurable from telemetry), and anything about the longer cap beyond a straight-line
  projection.

### Commands

```
# offline (local or pml)
python3 tools/mvm_rush3_check.py; python3 tools/mvm_cap_report_check.py; sh scripts/offline-checks.sh
# on pml, image crusader-base:r6
BENCH_IMAGE=crusader-base:r6 MVM_BOT_DEBUG=1 python3 tools/mvm_league.py play --schedule tools/schedules/r8-smoke.json --run r8-smoke --jobs 2
BENCH_IMAGE=crusader-base:r6 python3 tools/mvm_league.py play --schedule tools/schedules/r8-rush3.json --run r8-rush3 --jobs 2
# per run R: verify, strict replay with telemetry
python3 tools/mvm_league.py verify --run R
python3 tools/mvm_league.py replay --run R --pair UNIT --match MATCH --telemetry logs/r8/telemetry/R
# Part A results
python3 tools/mvm_behaviour.py --run r8-rush3 --telemetry logs/r8/telemetry/r8-rush3 --at 4800
cat logs/r7/ladder.jsonl logs/mvm-league/r8-rush3/results.jsonl > logs/r8/ladder.jsonl
python3 tools/mvm_league.py rate --results logs/r8/ladder.jsonl --anchor castle2
# Part B
python3 tools/mvm_cap_report.py --results logs/r7/ladder.jsonl --telemetry logs/r5/telemetry --telemetry logs/r6/telemetry --out-dir logs/r8/cap-ladder
python3 tools/mvm_cap_report.py --results logs/mvm-league/cdx-std-view1/results.jsonl --telemetry logs/r5/telemetry --out-dir logs/r8/cap-view1
python3 tools/mvm_league.py rate --results logs/r8/cap-ladder/tiebreak-RULE.jsonl --anchor castle2
```

## R9: the game's own score at the cap, rush3's guard sweep, rush3 vs its family (runs `r9-smoke`, `r9-guard`, `r9-family`, crusader-bench-pml, 2026-11-18)

Declared in [mvm-r9-declaration.md](mvm-r9-declaration.md) (84da06e), committed before the first declared game. No
model games, $0, std-v1 and rated play unchanged. All declared games ran on image r6 at commit 84da06e, at most 4 game
containers at once.

### Part 1: the game's skirmish score at the 24,000-tick cap

**Where the score lives.** `real_game.skirmish_score(pid, player)` reads the game's own per-player score inputs
from memory (no writes): gold earned, market sales, building points, kill points, enemy lords killed, and months
played. The game's formula is

    score = (gold earned excluding market sales / 10 + 100 x building points + kill points)
            x (1 + lord kills / 4) x 200 / (200 + months)

`score` is that value; `game_score` is the same with market sales left in gold earned. `mvm_league.py replay --score`
replays a logged game strictly (no model calls), and after the `REPLAY-SAME` compare prints one `SCORE` line with both
sides' inputs and scores at the final tick. `tools/mvm_score_report.py` turns those lines into the score-rule winner,
using the result engine's own rule (`mvm_result_engine.decide`, `draw_at_cap` false: the larger score wins unless the
two are within 5% of the larger; 0-0 is a draw), sets it beside R8's lord-health winner, and writes a counterfactual
results file for `rate`. No bridge code changed.

**Slice first.** castle2 vs rush, seed 1, replayed twice: `REPLAY-SAME` both times, identical `SCORE` lines, months 31
(24,851 game ticks including the save's start offset, at 800 ticks per month), every input 0.

**All 34 cap games replayed with the score: `REPLAY-SAME` 34, `REPLAY-DIFF` 0, 34 `SCORE` lines.** Every game ended
at tick 24,851, month 31.

**All 18 bot-vs-bot cap games score 0-0.** That covers the 12 rush and assault standoffs with castle2 and the 6
hybrid-vs-castle2 games. In these 18 games the bots have taxed, killed and destroyed nothing by the cap, so every
score input is 0 on both sides. Under the score rule all 18 are draws, the same as under lord health. The score rule sides with castle2
in 0 of the 18 standoffs.

**The 16 model cap games** (the score column for R8's cap table; "=" is within the 5% band):

| Cap game | Score 1 / 2 | Score winner | Lord-health winner | game_score 1 / 2 (market sales in) | game_score winner |
|---|---|---|---|---|---|
| Luna vs castle2 s1 | 334 / 45 | 1 | 1 | 334 / 45 | 1 |
| Luna vs castle2 s2 | 333 / 24 | 1 | 1 | 333 / 24 | 1 |
| castle2 vs Luna s2 | 32 / 78 | 2 | 2 | 32 / 78 | 2 |
| castle2 vs Terra s1 | 0 / 492 | 2 | 2 | 0 / 562 | 2 |
| Terra vs castle2 s1 | 71 / 0 | **1** | = | 134 / 0 | 1 |
| Terra vs castle2 s2 | 310 / 24 | 1 | 1 | 376 / 24 | 1 |
| rush vs Sol s2 | 235 / 718 | **2** | 1 | 235 / 776 | 2 |
| Luna vs Sol s1 (cdx-std) | 305 / 265 | **1** | 2 | 305 / 469 | 2 |
| Luna vs Sol s3 (cdx-std) | 286 / 283 | = | = | 286 / 441 | 2 |
| Sol vs Luna s9 (cdx-std) | 388 / 350 | **1** | = | 473 / 350 | 1 |
| Luna vs Sol s9 (cdx-std) | 250 / 288 | 2 | 2 | 250 / 344 | 2 |
| Sol vs Terra s1 | 188 / 48 | **1** | = | 255 / 83 | 1 |
| Terra vs Sol s1 | 301 / 365 | 2 | 2 | 316 / 420 | 2 |
| Luna vs Terra s1 | 339 / 301 | 1 | 1 | 342 / 389 | 2 |
| Terra vs Sol s2 | 23 / 52 | **2** | = | 38 / 119 | 2 |
| Sol vs Terra s2 | 361 / 299 | **1** | 2 | 391 / 324 | 1 |

(Bold: the score rule differs from lord health.)

**Score against lord health, game by game.**
- **The score decides 15 of the 34 games:** every model game except Luna vs Sol s3, where the scores are 286 and 283.
  Lord health decides 11.
- **It agrees with lord health in 8 of the 11 games lord health decides.** The 3 disagreements:
  - rush vs Sol s2: rush took Sol's lord to 0.02 of full health, but Sol killed more (kill points 764 against 272), so the score
    gives Sol the win.
  - Luna vs Sol s1 (cdx-std): Luna's lord is at 0.46 and Sol's at 1.00, but Luna scores more (kill points 290 against
    208; Sol's gold mostly came from market sales, which `score` leaves out).
  - Sol vs Terra s2: Sol's lord is at 0.35, but Sol scores 361 against 299.
- **It decides 4 games that lord health leaves drawn:** Sol vs Luna s9 (Sol), Sol vs Terra s1 (Sol), Terra vs Sol s2
  (Sol), Terra vs castle2 s1 (Terra).
- **Counting market sales changes 3 winners:** game_score gives Sol both Luna vs Sol s1 and s3, and gives Terra
  Luna vs Terra s1. game_score also agrees with lord health in 8 of 11, a different 8.

What the score measures: it is mostly kills and income. Lord damage counts only through the units killed on the
way, which is how rush vs Sol s2 goes to the side whose lord is nearly dead. It never moves a game where nobody
fights or taxes, which is every bot-vs-bot standoff.

**Score-rule W-D-L in the 34 cap games:** Sol 7-1-1, Luna 5-1-2, Terra 3-0-5, rush 0-6-1, castle2 0-18-6, assault
0-6-0, hybrid 0-6-0.

**Ladder under the score rule** (R7's 100 games with the 34 cap games re-decided, as R8's Part B did for each rule;
castle2 = 1000; 0 error rows):

| Policy | Rating | 95% interval | Games | W-D-L |
|---|---:|---|---:|---|
| Sol | 1325.9 | 1066.8-1622.7 | 30 | 24-1-5 |
| rush | 1247.9 | 1053.9-1542.6 | 28 | 14-6-8 |
| hybrid | 1244.9 | 1021.9-1583.7 | 24 | 12-6-6 |
| assault | 1233.7 | 1004.1-1587.3 | 22 | 10-6-6 |
| rush2 | 1125.8 | 695.3-1452.0 | 12 | 6-0-6 |
| Terra | 1122.1 | 808.6-1369.6 | 18 | 9-0-9 |
| castle2 | 1000.0 | anchor | 34 | 0-18-16 |
| Luna | 984.4 | 620.8-1212.3 | 32 | 6-1-25 |

Separated: castle2 below assault, the hybrid, Sol and rush. Sol moves to the top: it wins 7 of its 9 cap games on
score, against 3 under lord health.

**What this means for std-v2's tiebreak.** The score and lord health agree on most games that either one decides,
and both leave the bot standoffs as draws. They differ on what they reward. Lord health rewards damage to the win
condition. The score rewards kills and taxed income, so a side can win on score while its own lord is nearly dead
(rush vs Sol s2, Sol vs Terra s2). R8 recommended lord health; R9 does not change that recommendation. It adds that
the game's own score is readable, deterministic under replay, (identical `SCORE` lines on the one game replayed twice, `REPLAY-SAME` on all 34), and decides 4 more games, but by a
measure unrelated to the win condition. Each side's score inputs per game are in the `SCORE` lines of
logs/r9/score-replays.log (not committed); the kill points quoted above come from there. Choosing the rule is part of the std-v2 declaration and is the user's call.

### Part 2: rush3's guard sweep (guard 0 and guard 16 against the hybrid)

`rush3_g0` and `rush3_g16` are rush3 with `GUARD = 0` and `GUARD = 16` (one class attribute; rush3 itself keeps 8 and
is byte-for-byte R8's behaviour, checked by `tools/mvm_r9_check.py` against 993d13b). The smoke (`r9-smoke`, seed 4) passed with no
fixes:
- g0 showed guard=0 in all 81 post-peace debug lines (turns 24-103), and attacked a wall in its arrival turn (tick 8,951).
- g16 had 20 and 16 swordsmen within 12 tiles of its lord at ticks 6,000 and 8,000.

The 12 declared games (`r9-guard`, seeds 1-3 side-swapped) were all verified (`LOGS VERIFIED 12`) and strictly
replayed with telemetry (`REPLAY-SAME` 12). Every game ended with a lord dead.

| Guard | rush3 in seat 1 | rush3 in seat 2 | hybrid vs it | Game ends (ticks) |
|---|---|---|---|---|
| 0 (`r9-guard`) | 0-0-3 | 0-0-3 | **6/6** | lost 10,532-10,550 (seat 1), 10,328-10,426 (seat 2) |
| 8 (R8 `r8-rush3`) | 3-0-0 | 0-0-3 | 3/6 | won 13,386-13,657 (seat 1), lost 10,879-11,050 (seat 2) |
| 16 (`r9-guard`) | 3-0-0 | 3-0-0 | **0/6** | won 13,452-13,539 (seat 1), 13,340-16,567 (seat 2) |

**The guard size decides the seat effect.** With no guard, rush3 loses from both seats. With 8 the result follows the
seat. With 16 it wins from both seats. From telemetry (units within 12 tiles of rush3's lord, peak hybrid count during the sortie):

| | Hybrid units near rush3's lord at the sortie's peak, rush3 in seat 2 / seat 1 | rush3 swordsmen near its lord then | rush3 lord's lowest hp (of 150,000) |
|---|---|---|---|
| guard 0 | 25, 26, 26 / 12, 12, 11 | 0 | 0 in all 6 |
| guard 8 (R8) | 24, 25, 23 / 9, 8, 9 | 6-8 | 0 (seat 2); 63,000-111,100 (seat 1) |
| guard 16 | 22, 23, 22 / 9, 8, 10 | 10, 12, 16 (seat 2) / 16 (seat 1) | 147,600-149,900 (seat 2); 149,900-150,000 (seat 1) |

The seat-2 sortie is the same size whatever the guard (22-26 units). Sixteen guards hold it, and the lord barely
loses health; eight do not. A bigger guard means a smaller march: at tick 9,000 rush3 had 27-29 swordsmen from seat 2
and 38 from seat 1, so g16 marched 11-13 from seat 2 and 22 from seat 1. That smaller army still broke the hybrid's ring in all
6 games. `mvm_behaviour.py --at 4800` gives the hybrid's wall tiles going from 311 to 295/294/293 (hybrid in seat 2) and from 271
to 270/270/242 (seat 1), with the ring open at the end in every g16 game. Against g0 the ring stayed enclosed and
unchanged in all 6. So R8's open question, whether the guard or the breach won seat 1, has a partial answer:
the guard is necessary. With no guard the breach never matters because the lord dies first, and rush2 (no breach, no
guard) also lost in R7. Whether the breach on arrival also matters is untested (rush2 with a guard would test it).

### Part 3: rush3 vs rush and rush2

The 12 declared games (`r9-family`, seeds 1-3 side-swapped) were all verified (`LOGS VERIFIED 12`) and strictly replayed
with telemetry (`REPLAY-SAME` 12). Every game ended with rush3's lord dead.

| Pair | rush3 W-D-L | rush3 in seat 1 (rush3's lord dies at tick) | rush3 in seat 2 (same) |
|---|---|---|---|
| rush3 vs rush | **0-0-6** | 0-0-3 (9,832-9,877) | 0-0-3 (10,366-10,368) |
| rush3 vs rush2 | **0-0-6** | 0-0-3 (9,832-9,877) | 0-0-3 (10,366-10,368) |

So **rush3 vs rush 0/6, rush3 vs rush2 0/6.** The rush and rush2 games end on identical ticks. rush2 differs from rush only
when the enemy keep is walled off, and rush3 builds no walls.

**Why rush3 loses: its home defence turns its own march around.** In seed 1 both armies leave at the same time and
march past each other on mirror-image paths, and rush's whole army (29-32 units) reaches rush3's lord. rush3's army
never comes within 12 tiles of rush's lord. One undeclared diagnostic re-play of seed 1 (rush3 in seat 1, `MVM_BOT_DEBUG=1`,
run `r9-diag`, `LOGS VERIFIED 1`, not replayed, not in the ladder) ended exactly as the declared game did (lord dead at tick 9,837), and its decision
log shows the mechanism:

1. Until tick 8,913 rush3's 30 marching swordsmen head for rush's lord (army x from 206 to 165, the lord at 138).
2. At tick 8,938 rush's army comes within 20 tiles of rush3's lord. The guard attacks it, rush3's `order` drops the
   marching army's lord `attack` for that turn (R8's one-camera rule), and the turn ends with the camera on rush3's
   own lord.
3. On the next turn the enemy lord is not in view, so rush2's march logic falls back to a "search move" toward an
   enemy minimap dot, picked round-robin by turn number. Most enemy dots are now rush's army's cells at rush3's base,
   so the 30-man army turns home (x 164 to 188).
4. From tick 9,263 it finds rush's lord again and logs "attack lord" on 21 of the next 23 turns ("search move" on
   2). Every one of those attacks is dropped
   while home defence lasts, so the army keeps walking home. It never reaches rush's lord. The 8 guards (3 left by
   tick 9,763) cannot stop about 30 attackers, and rush3's lord dies at 9,837.

This was seen in one game; the other 11 end with the same winner and the same few ticks per seat. castle2 never
attacks, so in R8 it could not trigger this. R9 did not check why assault's attack did not turn rush3's march around
in R8 (rush3 won all 6). Against rush, whose whole army arrives while rush3's is still marching, the dropped attacks
last until rush3's lord dies. The camera left at home is the part that matters: without it the turn would start
with rush's lord in view, no search move would fire, and the dropped attack would leave the earlier attack order
standing.

A further doubt, not checked here: rush and assault share RushBot's march code against an open keep, yet rush3 beat
assault 6/6 in R8 and loses to rush 6/6 at similar ticks. R7 found that assault's army can stay home, because its
stall branch attacks the lord with the camera on its own tile and the attack is refused. If assault's army left late or
not at all in R8, then R8's "rush3 vs assault 6/6" says less than it reads. R8's telemetry can answer this without
new games.

**Does rush3's lead hold against its own family? No.** rush3 loses all 12 games to rush and rush2, from both seats,
and the home-defence flaw above is enough to explain the losses. Whether rush3 would win the mirrored race without
it is untested.

### Ladder refit (142 games = R8's 118 + `r9-guard` 12 + `r9-family` 12; castle2 = 1000; 0 error rows)

| Policy | Rating | 95% interval | Games | W-D-L |
|---|---:|---|---:|---|
| rush3_g16 | 1666.1 | 1109.6-1951.8 | 6 | 6-0-0 |
| rush2 | 1257.7 | 1033.4-1685.7 | 18 | 12-0-6 |
| rush | 1255.6 | 1094.9-1493.6 | 34 | 20-7-7 |
| hybrid (castle_assault) | 1232.2 | 1044.5-1503.8 | 42 | 21-6-15 |
| rush3 | 1173.1 | 995.5-1383.1 | 30 | 15-0-15 |
| Sol (gpt-6.1-sol) | 1138.5 | 938.7-1339.6 | 30 | 17-9-4 |
| assault | 1117.3 | 929.8-1348.5 | 28 | 10-6-12 |
| Terra (gpt-6.1-terra) | 1081.9 | 910.5-1259.2 | 18 | 6-8-4 |
| castle2 | 1000.0 | anchor | 40 | 0-24-16 |
| Luna (gpt-6-luna) | 831.2 | 557.2-994.8 | 32 | 1-8-23 |
| rush3_g0 | 768.9 | 552.2-1158.4 | 6 | 0-0-6 |

Separated: castle2 below the hybrid, rush, rush2 and rush3_g16; Luna below castle2, the hybrid, rush, rush2, rush3
and rush3_g16. rush3 falls from 1408.5 (R8) to 1173.1 and is now separated only from Luna, by 0.7 points (rush3's lower bound 995.5,
Luna's upper 994.8). rush3_g16 tops the table
on 6 games against one opponent. Its interval is 842 points wide, and it never played rush or rush2, against which
it has the same march logic that loses to them. Bradley-Terry treats repeated bot games across seeds as independent,
so every bot's interval is narrower than the evidence.

### What R9 does not show

- **The score in bot-vs-bot games.** The bots never tax, kill or raze at the cap, so R9 says nothing about how the score
  weighs those inputs in a bot game. Every bot standoff is 0-0.
- **Whether rush3_g16 beats rush or rush2.** It was not played against them. It keeps the march logic that loses to them, so
  nothing here suggests it would.
- **The family mechanism in every game.** The diagnostic re-play covers one game, seed 1 with rush3 in seat 1. The other 11
  are inferred from identical outcomes and telemetry.
- **Anything about other maps, the models against rush3, or std-v2.**

### Commands

```
# offline (local or pml)
python3 tools/mvm_r9_check.py; python3 tools/mvm_rush3_check.py; sh scripts/offline-checks.sh
# on pml, image crusader-base:r6
# Part 1: one strict replay with the score readout per cap game (logs/r9/capgames.tsv lists the 34)
python3 tools/mvm_league.py replay --run RUN --pair UNIT --match MATCH --score
python3 tools/mvm_score_report.py --replays logs/r9/score-replays.log --cap-dir logs/r8/cap-ladder --results logs/r7/ladder.jsonl --out-dir logs/r9/score
python3 tools/mvm_league.py rate --results logs/r9/score/tiebreak-score.jsonl --anchor castle2
# Parts 2 and 3
BENCH_IMAGE=crusader-base:r6 MVM_BOT_DEBUG=1 python3 tools/mvm_league.py play --schedule tools/schedules/r9-smoke.json --run r9-smoke --jobs 2
BENCH_IMAGE=crusader-base:r6 python3 tools/mvm_league.py play --schedule tools/schedules/r9-guard.json --run r9-guard --jobs 2
BENCH_IMAGE=crusader-base:r6 python3 tools/mvm_league.py play --schedule tools/schedules/r9-family.json --run r9-family --jobs 2
python3 tools/mvm_league.py verify --run R
python3 tools/mvm_league.py replay --run R --pair UNIT --match MATCH --telemetry logs/r9/telemetry/R
python3 tools/mvm_behaviour.py --run r9-guard --telemetry logs/r9/telemetry/r9-guard --at 4800
cat logs/r8/ladder.jsonl logs/mvm-league/r9-guard/results.jsonl logs/mvm-league/r9-family/results.jsonl > logs/r9/ladder.jsonl
python3 tools/mvm_league.py rate --results logs/r9/ladder.jsonl --anchor castle2
```

## R10: std-v2 with the lord-health tiebreak, and a Codex pilot (runs `r10-smoke`, `r10-msmoke`, `r10-pilot`, crusader-bench-pml, 2026-11-20)

R10 follows the Astra review (docs/reviews/2026-11-19-astra-next-steps.md) and the roadmap's R10 brief. It adds an
opt-in lord-health tiebreak at the cap, freezes a new scenario `mvm-ltn-std-v2`, and plays a declared 12-game Codex
pilot. Declaration: docs/mvm-r10-declaration.md (committed ff7d9ec before the first game; code cc6b071; image
`crusader-base:r9` = 5ee7a03fa2ac, rollback tag `1.41-pre-r9` = r8). One exception to "declared before play": commit
3521b98, made after the pilot had started, changed one line of the declaration ("hybrid" to "the hybrid
`castle_assault`"), a wording clarification that changed no check, game or measure.

### A. Integrity preflight

**A1: the tiebreak** (`bridge/mvm_result_engine.py`, `decide(..., cap_rule="lord_health", health, full_health)`). Only a
scenario with `mvm.cap_rule: "lord_health"` uses it; every older scenario keeps its rule (the offline check
`tools/mvm_r10_check.py` compares `decide`, `from_game` and the server's `_match_result` with 44119c8 on the old rule
fixtures, including which game reads they make). A lord death decides first (one dead loses, both dead draw). At the
cap with both lords alive, each lord's health is divided by its own starting health (read from the live units when the
referee starts). A difference of more than 5 percentage points of full health wins; 5 points exactly is a draw. The
comparison is integer: draw when `20*|h1*f2 - h2*f1| <= f1*f2` (150,000 vs 142,500 is a draw, 150,000 vs 142,499 a win).
On r9 the guard passes (`scripts/reproduce.sh` GUARD PASS 24/24 identical), the R5 Codex logs verify with the new
tools (`verify --run cdx-std` LOGS VERIFIED 18), and one std-v1 bot game, one cdx-std model game and one r9-guard game
replay REPLAY-SAME on r9.

**A2: R8's cap table with the absolute band.** R8 compared lord health with a 5% band relative to the larger value
and recommended stating it in absolute terms. `tools/mvm_cap_report.py --band-mode absolute` does that (relative stays
the default and reproduces R8's file byte for byte). On the same 34 cap games of the R7 ladder:

| Band | Games decided by lord health | Games whose result differs from R8 |
|---|---:|---:|
| relative (R8) | 11 | - |
| absolute (std-v2) | 11 | 0 |

No past result changes. The two bands can only differ when the healthier lord is itself hurt; the closest such game,
Luna vs Sol s3 in `cdx-std` (0.86 vs 0.90), is a draw under both. The refitted ladder is R8's lord_health ladder:

| Policy | Rating | 95% interval | Games | W-D-L |
|---|---:|---|---:|---|
| rush | 1254.7 | 1054.7-1552.2 | 28 | 15-6-7 |
| castle_assault (hybrid) | 1241.5 | 1018.2-1582.6 | 24 | 12-6-6 |
| assault | 1219.8 | 994.8-1552.3 | 22 | 10-6-6 |
| Sol (`llm:codex/gpt-6.1-sol`) | 1216.8 | 939.9-1484.7 | 30 | 20-4-6 |
| Terra (`llm:codex/gpt-6.1-terra`) | 1147.0 | 879.1-1408.8 | 18 | 9-3-6 |
| rush2 | 1122.7 | 695.7-1446.7 | 12 | 6-0-6 |
| castle2 | 1000 (anchor) | - | 34 | 0-19-15 |
| Luna (`llm:codex/gpt-6-luna`) | 925.0 | 523.6-1152.4 | 32 | 5-2-25 |

(0 error rows. Counterfactual: these are std-v1 games re-scored, not games played under std-v2. Model rows are models
as Codex runs them; see A3.)

**A3: what a "Codex model" is.** The relay now returns, and the seat's usage rows record, for every call:
`cli_version`, `requested_model`, `requested_reasoning`, `config_reasoning`, `served_model`, `served_reasoning`
(missing values null; served values come from the header Codex prints). In R10 every call recorded codex-cli 0.160.0,
the requested model served, no reasoning requested and `medium` from the Mac's Codex config and served. The relay's
limits: it flattens the message roles into one prompt, does not pass temperature, adds Codex's own agent prompt
(about 25,000 tokens a call), runs at most `--jobs` calls at once (4 in R10) with `CODEX_RELAY_TIMEOUT` 280 s, and caps
a request body at 2 MB. The seat rebuilds its context every turn and carries a memory note of at most 600 characters.
**Every `llm:codex/...` result in these docs is "the model as Codex runs it", not the model's API behaviour.**

**A4: attack targets are checked against the camera.** At the start of turn resolution, after both players' look
calls and before either side's orders are dispatched, the referee captures each player's camera view
(`bridge/server.py`, `MatchReferee._resolve`: "Capture target visibility before either player's orders are dispatched"). An
`attack` or `attack_building` order whose named target is not a visible enemy unit or building in that view is refused.
A seat that wants to attack on two fronts must therefore name targets it can see from its one camera. std-v2's
reference states this (std-v1's reference is frozen and does not); it is an interface constraint, not strategy advice.

### B. The frozen scenario `mvm-ltn-std-v2`

std-v1 (3,000 gold, 4,800 peace ticks, 24,000-tick cap) plus: `draw_at_cap` false and `cap_rule` `lord_health`; wall
interface v2 (`view_version` 2); and the task line "You may build an economy, fortifications including walls, and
armies. Choose how to win under the stated rules." The reference adds the cap sentence and the camera note. Model
seats use economy view 2. `mvm-ltn-std-v2-smoke` is the same with a 10,200-tick cap, for smokes only. Both have
frozen hash checks in `scripts/offline-checks.sh`.

Smokes (seed 4, all logs verified and replayed REPLAY-SAME with telemetry):

| Run | Game | Result | Lords at the end | Peace-time refusals |
|---|---|---|---|---|
| r10-smoke | rush3_g0 vs castle_assault (smoke cap) | castle_assault wins on lord health, tick 10,200 | 77.5% vs 100% | rush3_g0: 22 |
| r10-smoke | castle2 vs rush (std-v2) | draw, tick 24,000 | 100% vs 100% | rush: 22 |
| r10-msmoke | Sol vs Luna (smoke cap) | draw, tick 10,200 | 99.96% vs 100% | - |

The model smoke lost 0 of 177 turns per seat; both seats used reference version 1d19064f6366. The smoke found one
report bug (the refusal column counted only execution refusals), fixed in cc6b071 before the declaration.

### C. The declared pilot (`r10-pilot`, 12 games, models as Codex runs them)

Sol (`llm:codex/gpt-6.1-sol`) vs Luna (`llm:codex/gpt-6-luna`) and Sol vs Terra (`llm:codex/gpt-6.1-terra`), seeds 1-3,
each in both seat orders, on `mvm-ltn-std-v2`, image r9, code cc6b071. Two lanes of `--jobs 2` (2026-11-20 15:10Z to
2026-11-21 00:03Z). All 12 logs verify (`LOGS VERIFIED 12`), all 12 replay strictly with telemetry (12 REPLAY-SAME,
0 REPLAY-DIFF), 0 lost turns in all 24 seats (2 relay errors, both recovered on retry), 7,869 Codex calls, every one
recording codex-cli 0.160.0, served model = requested model, reasoning `medium` (config default; nothing requested).
Both seats used reference version 138ccee83610. At most 4 game containers ran at once. $0 OpenRouter.

**Every game** (Codex-run results; "a" has Sol in seat 1, "b" has Sol in seat 2; lord health is the share of
starting health at the last frame):

| Game | Seat 1 | Seat 2 | Outcome | Tick | Winner | Lords at the end (seat 1 / seat 2) |
|---|---|---|---|---:|---|---|
| s1 Sol-Luna a | Sol | Luna | lord kill | 11,453 | Sol | 100% / dead |
| s1 Sol-Luna b | Luna | Sol | lord-health decision | 24,000 | Sol | 76.1% / 100% |
| s2 Sol-Luna a | Sol | Luna | lord-health decision | 24,000 | Sol | 100% / 29.8% |
| s2 Sol-Luna b | Luna | Sol | lord-health decision | 24,000 | Luna | 99.0% / 91.2% |
| s3 Sol-Luna a | Sol | Luna | lord-health decision | 24,000 | Luna | 59.5% / 100% |
| s3 Sol-Luna b | Luna | Sol | lord kill | 7,367 | Sol | dead / 100% |
| s1 Sol-Terra a | Sol | Terra | lord kill | 10,817 | Terra | dead / 100% |
| s1 Sol-Terra b | Terra | Sol | lord-health decision | 24,000 | Sol | 77.1% / 96.1% |
| s2 Sol-Terra a | Sol | Terra | lord kill | 11,327 | Terra | dead / 100% |
| s2 Sol-Terra b | Terra | Sol | lord kill | 10,456 | Terra | 100% / dead |
| s3 Sol-Terra a | Sol | Terra | lord kill | 13,853 | Terra | dead / 100% |
| s3 Sol-Terra b | Terra | Sol | lord-health decision | 24,000 | Sol | 44.9% / 100% |

**Totals** (Codex-run results):

| Pairing | Games | Lord kills | Lord-health decisions | Draws | Wins |
|---|---:|---|---|---:|---|
| Sol vs Luna | 6 | 2 (Sol 2) | 4 (Sol 2, Luna 2) | 0 | Sol 4, Luna 2 |
| Sol vs Terra | 6 | 4 (Terra 4) | 2 (Sol 2) | 0 | Terra 4, Sol 2 |
| By winner's seat | 12 | seat 1: 2, seat 2: 4 | seat 1: 2, seat 2: 4 | 0 | seat 1: 4, seat 2: 8 |

(`mvm_r10_report.py`'s own seat totals count every game once for each seat, 6 kills / 6 decisions / 0 draws for both;
the winner's-seat row above is counted from its game rows.) By seed pair: Sol-Luna s1 Sol 2-0, s2 1-1, s3 1-1;
Sol-Terra s1 1-1, s2 Terra 2-0, s3 1-1.

What the pilot shows, and does not:

- **The tiebreak mattered.** Under std-v1's rule the 6 lord-health decisions would have been draws. 5 of the 6 were
  wide (15 or more points); one was close (s2 Sol-Luna b, Luna 99.0% vs Sol 91.2%, 7.8 points, Luna wins).
- **Terra beat Sol 4-2, all four by killing Sol's lord** between ticks 10,456 and 13,853. Sol's two wins over Terra
  came only on lord health at the cap. In R5 (std-v1) Terra drew Sol.
- **Sol beat Luna 4-2.** Luna's two wins are lord-health decisions; in one (s3 a) Sol's lord ended at 59.5%.
- **No keep was enclosed** at any checkpoint in any game, by any model, even with the neutral line that names walls.
- **Pilot evidence only**: 3 side-swapped pairs (6 games) per pairing, below the 8-pair rule for a sign test; no significance claim and no
  anchor-calibrated rating. These are models as Codex runs them (A3), not API results.

**Each side at 4,800, 14,400 and the end** (Codex-run results). Cell = population / economy buildings / military
buildings / military units / gold / wall tiles / keep enclosed / execution refusals so far; "-" where the game ended
before 14,400. Refusal totals are submission / execution from results.jsonl (submission refusals carry no tick).

| Game | Seat | Model | 4,800 | 14,400 | End | Refused (sub/exec) | First accepted attack | First damage taken |
|---|---:|---|---|---|---|---|---:|---:|
| s1 Sol-Terra a | 1 | Sol | 40/27/7/39/152/37/no/13 | - | 7/26/7/0/13/46/no/39 | 0/39 | - | 1,320 |
| s1 Sol-Terra a | 2 | Terra | 33/19/2/48/41/25/no/3 | - | 31/19/2/45/47/25/no/3 | 2/3 | 7,007 | 5,500 |
| s1 Sol-Luna a | 1 | Sol | 47/28/8/47/2/25/no/0 | - | 47/28/8/49/89/25/no/0 | 0/0 | 5,543 | 5,860 |
| s1 Sol-Luna a | 2 | Luna | 33/16/4/8/2684/25/no/3 | - | 6/16/4/0/2822/25/no/8 | 0/8 | 5,174 | 5,680 |
| s1 Sol-Terra b | 1 | Terra | 36/22/6/52/138/27/no/3 | 36/22/6/6/30/27/no/6 | 13/22/6/0/1/27/no/12 | 0/12 | 5,463 | 5,100 |
| s1 Sol-Terra b | 2 | Sol | 57/52/8/17/359/103/no/12 | 54/52/9/13/9/110/no/61 | 49/52/9/7/74/110/no/63 | 0/63 | 5,463 | 3,420 |
| s1 Sol-Luna b | 1 | Luna | 21/14/5/57/2107/25/no/9 | 5/14/5/7/77/25/no/9 | 4/14/5/0/217/25/no/9 | 1/9 | 4,854 | 2,600 |
| s1 Sol-Luna b | 2 | Sol | 45/35/9/36/7/81/no/7 | 36/37/9/25/2/81/no/15 | 44/37/9/23/108/81/no/24 | 0/24 | 5,495 | 5,020 |
| s2 Sol-Terra a | 1 | Sol | 50/29/8/38/217/35/no/5 | - | 18/32/8/0/7/42/no/22 | 0/22 | 8,342 | 4,980 |
| s2 Sol-Terra a | 2 | Terra | 31/17/1/47/31/25/no/4 | - | 31/17/1/46/33/25/no/4 | 0/4 | 7,333 | 6,680 |
| s2 Sol-Terra b | 1 | Terra | 32/18/2/43/3/25/no/1 | - | 32/18/2/42/128/25/no/1 | 0/1 | 5,983 | 2,880 |
| s2 Sol-Terra b | 2 | Sol | 47/35/8/12/15/36/no/12 | - | 9/33/7/2/6/33/no/25 | 0/25 | 5,733 | 1,600 |
| s2 Sol-Luna a | 1 | Sol | 47/38/7/43/29/82/no/6 | 47/38/7/30/14/82/no/22 | 28/38/7/18/48/82/no/26 | 0/26 | 5,140 | 4,580 |
| s2 Sol-Luna a | 2 | Luna | 42/29/5/37/1026/33/no/10 | 17/26/5/0/332/33/no/13 | 4/26/5/0/407/33/no/14 | 0/14 | 5,312 | 5,312 |
| s2 Sol-Luna b | 1 | Luna | 30/15/4/52/708/25/no/5 | 28/15/4/15/203/25/no/5 | 4/15/4/26/238/25/no/13 | 2/13 | 5,222 | 4,680 |
| s2 Sol-Luna b | 2 | Sol | 50/31/8/39/38/37/no/6 | 47/30/7/9/24/37/no/21 | 38/31/7/0/34/37/no/26 | 0/26 | 5,051 | 4,660 |
| s3 Sol-Luna b | 1 | Luna | 33/19/2/7/3045/43/no/5 | - | 17/19/2/0/3087/43/no/5 | 0/5 | 5,000 | 2,540 |
| s3 Sol-Luna b | 2 | Sol | 49/40/4/48/136/75/no/4 | - | 49/40/4/48/132/75/no/4 | 2/4 | 4,800 | 5,900 |
| s3 Sol-Terra a | 1 | Sol | 53/34/7/18/35/35/no/6 | - | 14/33/7/0/32/39/no/33 | 0/33 | 6,321 | 1,825 |
| s3 Sol-Terra a | 2 | Terra | 30/17/5/43/25/25/no/1 | - | 31/18/5/40/18/25/no/1 | 0/1 | 5,846 | 2,400 |
| s3 Sol-Terra b | 1 | Terra | 35/20/6/58/62/25/no/4 | 33/22/6/9/0/25/no/5 | 13/22/6/15/4/25/no/11 | 0/11 | 5,582 | 5,160 |
| s3 Sol-Terra b | 2 | Sol | 52/51/7/34/143/112/no/8 | 52/51/7/43/87/112/no/13 | 52/51/7/32/2/112/no/16 | 0/16 | 11,092 | 1,980 |
| s3 Sol-Luna a | 1 | Sol | 53/41/11/12/67/80/no/9 | 28/41/9/0/45/100/no/17 | 14/42/9/0/20/100/no/20 | 0/20 | 5,726 | 4,680 |
| s3 Sol-Luna a | 2 | Luna | 19/19/6/45/267/25/no/16 | 26/19/6/30/625/25/no/16 | 30/19/6/30/844/25/no/16 | 1/16 | 5,219 | 5,900 |

"First damage taken" is the first tick at which any of the side's units or buildings lost hp
(`tools/mvm_behaviour.py`, `first_damage`), so it can precede the end of peace (for example animals or fire); it is not
the first enemy attack. "First accepted attack" is the first `attack` or `attack_building` order that passed every
check, including the camera check (A4). Sol never had an attack accepted in s1 Sol-Terra a.

### What R10 does not show

- Whether Terra is stronger than Sol, or Sol than Luna: 3 pairs (6 games) per pairing is pilot evidence (no sign test below 8
  pairs, no anchor rating).
- How these models play outside Codex: every call carried Codex's agent prompt, flattened roles, no temperature and
  Codex's default reasoning (`medium`).
- Why no model enclosed its keep: R6 showed Sol and Terra can enclose when asked; std-v2's neutral line names walls but
  does not ask for them. Reading the traces for that is not part of R10.
- Whether std-v2's tiebreak changes how models play (no std-v1 control was run with the same models in R10).

### Commands

```
# offline
python3 tools/mvm_r10_check.py; sh scripts/offline-checks.sh
# A2 (pml)
python3 tools/mvm_cap_report.py --results logs/r7/ladder.jsonl --telemetry logs/r5/telemetry --telemetry logs/r6/telemetry --out-dir logs/r10/cap-absolute --band-mode absolute
python3 tools/mvm_league.py rate --results logs/r10/cap-absolute/tiebreak-lord_health.jsonl --anchor castle2
# image and guard (pml)
docker tag crusader-base:r8 crusader-base:1.41-pre-r9; sh scripts/build-real-image.sh; docker tag crusader-base:1.41 crusader-base:r9
sh scripts/reproduce.sh r9-guard
# smokes and pilot (pml; model seats through the Codex relay, see "Testing the LLM seat with Codex")
BENCH_IMAGE=crusader-base:r9 python3 tools/mvm_league.py play --schedule tools/schedules/r10-smoke.json --run r10-smoke --jobs 2
BENCH_IMAGE=crusader-base:r9 python3 tools/mvm_league.py play --schedule tools/schedules/r10-msmoke.json --run r10-msmoke --jobs 1
BENCH_IMAGE=crusader-base:r9 python3 tools/mvm_league.py play --schedule tools/schedules/r10-pilot-a.json --run r10-pilot --jobs 2   # lane a
BENCH_IMAGE=crusader-base:r9 python3 tools/mvm_league.py play --schedule tools/schedules/r10-pilot-b.json --run r10-pilot --jobs 2   # lane b
python3 tools/mvm_league.py verify --run R
python3 tools/mvm_league.py replay --run R --pair UNIT --match MATCH --telemetry logs/r10/telemetry/R
python3 tools/mvm_h2h_analysis.py lost --results logs/mvm-league/R/results.jsonl --league-log logs/r10/R.log
python3 tools/mvm_r10_report.py --run R --telemetry logs/r10/telemetry/R
```

## R11: Terra vs Sol on std-v2, declared test (runs `r11-ts`, audit of `r10-pilot`, crusader-bench-pml, 2026-11-21)

R11 is step 1 of "Next steps after R10" (roadmap, "R11 brief: mvm-terra-sol"): audit R10's pilot from its logs and
traces, then a declared 16-game Terra-Sol test on the frozen `mvm-ltn-std-v2`. Declaration:
[mvm-r11-declaration.md](mvm-r11-declaration.md), committed 262c428 (2026-11-21 13:57:58Z) before the first game
(the run directory was created 13:59:44Z) and not edited since. Code aad4cb9 (R10's cc6b071 plus the audit and report
tools; `tools/mvm_r11_check.py` asserts no game-path file differs), image `crusader-base:r9` (5ee7a03fa2ac). **Every
result below is the model as Codex runs it** (codex-cli 0.160.0, reasoning `medium` from the Codex config, served
model = requested model on every call; see the caveat at the top and R10 A3), not API behaviour. $0 OpenRouter.

### A. Audit of R10's pilot (before the declaration)

`tools/mvm_r11_audit.py --run r10-pilot` reads R10's results, seat traces, signed logs and replay telemetry. Per game
it gives the winner and winner's seat, kill or lord-health decision, each side's `build_wall` orders sent, accepted
and refused (with reasons), and `attack`/`attack_building` orders refused by the camera check (R10 A4). It also
recomputes every result with the result engine (`decide(..., cap_rule="lord_health")`) from the replay's last frame.

- **Integrity:** `verify --run r10-pilot` LOGS VERIFIED 12; `INTEGRITY OK 12/12` (every recomputed result matches
  results.jsonl); every refusal reason is one the server is known to give. The only other errors were 3 of the seat's
  own JSON argument-parse errors (the model's tool arguments did not parse), classified as such. No integrity defect,
  so play went ahead.
- **Seat skew (winner in seat 2 in 8 of 12):** no seat-tied mechanical cause is visible. Seat 1 always starts east
  (keep 261,195) and seat 2 west (keep 134,204). Seat medians: first accepted attack 5,543 vs 5,614, camera-check
  refusals 0 vs 0 (3 in all, all Luna's), wall orders 2.5 vs 2, model turns 175 vs 129, and both seats get the same
  number of turn slices in every game. 8 of 12 is consistent with chance (two-sided binomial p 0.39). The fixed start
  positions are the only seat-tied factor, and the side swap balances them by design.

### B. The declared test (`r11-ts`, 16 games)

Sol (`llm:codex/gpt-6.1-sol`) vs Terra (`llm:codex/gpt-6.1-terra`), seeds 4-11, each seed in both seat orders ("a" has
Sol in seat 1, "b" has Terra in seat 1). Two lanes of `--jobs 2` (2026-11-21 13:59:44Z to 2026-11-22 00:18:57Z), at
most 4 game containers at once. All 16 logs verify (`LOGS VERIFIED 16`), all 16 replay strictly with telemetry
(16 REPLAY-SAME, 0 REPLAY-DIFF), 0 lost turns in all 32 seats (one relay HTTP 502, recovered on the first retry),
0 error rows, no re-run. 10,735 Codex calls (Sol 6,519, Terra 4,216), every one recording codex-cli 0.160.0, the
requested model served and reasoning `medium`. Both seats used reference version 138ccee83610. The audit tool's
integrity check on these games: `INTEGRITY OK 16/16`, no unknown refusal reason.

**Primary endpoint** (declared): Terra's pair score per seed, exact two-sided sign test on the non-tied pairs.

| Seed | 4 | 5 | 6 | 7 | 8 | 9 | 10 | 11 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Terra pair score (0-2) | 0 | 0 | 2 | 1.5 | 2 | 0.5 | 2 | 2 |

Non-tied pairs 8: Terra 5, Sol 3. Two-sided p = 0.727. **Not separated** at 0.05 (Codex-run result). The pair scores
were recounted by hand from results.jsonl and match `tools/mvm_r11_report.py`.

**Every game** (lord health is the share of starting health at the last frame; the pair score is on the seed's "a" row):

| Game | Seat 1 | Seat 2 | Outcome | Tick | Winner | Lords at the end (seat 1 / seat 2) | Terra pair score |
|---|---|---|---|---:|---|---|---:|
| s4 a | Sol | Terra | lord-health decision | 24,000 | Sol | 100.0% / 67.5% | 0 |
| s4 b | Terra | Sol | lord-health decision | 24,000 | Sol | 83.9% / 95.1% |  |
| s5 a | Sol | Terra | lord-health decision | 24,000 | Sol | 100.0% / 30.2% | 0 |
| s5 b | Terra | Sol | lord-health decision | 24,000 | Sol | 90.3% / 99.8% |  |
| s6 a | Sol | Terra | lord kill | 8,716 | Terra | dead / 100.0% | 2 |
| s6 b | Terra | Sol | lord-health decision | 24,000 | Terra | 99.5% / 72.5% |  |
| s7 a | Sol | Terra | lord kill | 17,172 | Terra | dead / 100.0% | 1.5 |
| s7 b | Terra | Sol | draw | 24,000 | draw | 100.0% / 100.0% |  |
| s8 a | Sol | Terra | lord kill | 13,264 | Terra | dead / 100.0% | 2 |
| s8 b | Terra | Sol | lord kill | 20,548 | Terra | 99.9% / dead |  |
| s9 a | Sol | Terra | draw | 24,000 | draw | 96.1% / 100.0% | 0.5 |
| s9 b | Terra | Sol | lord kill | 10,690 | Sol | dead / 100.0% |  |
| s10 a | Sol | Terra | lord kill | 14,915 | Terra | dead / 100.0% | 2 |
| s10 b | Terra | Sol | lord-health decision | 24,000 | Terra | 100.0% / 50.8% |  |
| s11 a | Sol | Terra | lord-health decision | 24,000 | Terra | 59.4% / 83.4% | 2 |
| s11 b | Terra | Sol | lord kill | 11,782 | Terra | 100.0% / dead |  |

**Reported separately (no test):**

| Measure | Count |
|---|---|
| Lord kills | 7: Terra 6 (s6 a, s7 a, s8 a, s8 b, s10 a, s11 b), Sol 1 (s9 b) |
| Lord-health decisions | 7: Sol 4 (s4 a, s4 b, s5 a, s5 b), Terra 3 (s6 b, s10 b, s11 a) |
| Draws | 2: s7 b (both lords at 100%), s9 a (Sol 96.1% vs Terra 100%, within the 5-point band) |
| Wins by model | Terra 9, Sol 5 (draws 2) |
| Wins by winner's seat | seat 1: 6, seat 2: 8 |
| Terra by seat | seat 2 ("a"): 5 wins, 2 losses, 1 draw; seat 1 ("b"): 4 wins, 3 losses, 1 draw |

What the test shows, and does not:

- **Not separated.** Terra won more games (9 to 5) and more pairs (5 to 3), the same direction as R10's pilot
  (Terra 4-2). With 8 non-tied pairs, separation needed all 8 in one direction (7 of 8 gives p 0.070); 5 of 8 is
  far from that.
- **How each side won differed.** 6 of Terra's 9 wins were lord kills; 4 of Sol's 5 were lord-health decisions at the
  cap. Sol swept seeds 4 and 5 (all four games on lord health); Terra swept seeds 6, 8, 10 and 11.
- **Seat:** the winner sat in seat 2 in 8 of 14 decided games (R10: 8 of 12); Terra won 5 of 8 games in seat 2 and 4
  of 8 in seat 1.
- **No keep was enclosed** at any checkpoint in any game.

**Orders and refusals** (audit tool, from the seat traces; "refused" includes orders accepted at submission that the
game did not place):

| Model | Games with wall orders | Wall orders sent / accepted / refused | Attack orders sent / accepted / refused | Camera-check refusals | Model turns |
|---|---:|---|---|---:|---:|
| Sol | 15 of 16 | 274 / 69 / 205 | 750 / 749 / 1 | 1 | 2,706 |
| Terra | 4 of 16 | 14 / 4 / 10 | 507 / 505 / 2 | 2 | 2,013 |

Sol's commonest wall refusals were stairs not next to one of its walls (99), a unit on the tile (45), the game not
placing the order (34), its own wall already on the tile (14) and too little stone (6); Terra's were the stairs rule
(6), the game not placing it (3) and a unit on the tile (1). The audit's seat medians (wall orders 6.5 in seat 1 vs 0
in seat 2) come from a model-by-seat pattern: Sol sent wall orders in both seats (8 of 8 games in seat 1, 7 of 8 in
seat 2), while Terra sent them only from seat 1 (4 of 8) and never from seat 2. With one map and fixed start
positions, R11 cannot say whether that is Terra's response to the west start or chance.
All 3 camera-check refusals were "target is not a visible enemy unit" (s4 b
Terra, s5 b Sol, s8 b Terra). The `refused` counts in results.jsonl (the seat's count of orders the server refused at
submission, all order kinds) do not line up one for one with the trace's camera refusals: s5 b's camera refusal is not
in Sol's count, and s6 b Sol (1) and s11 a Terra (3) have results refusals that are not camera refusals. R11 did not
trace that difference further. The checkpoint table's "first accepted attack" (`tools/mvm_r10_report.py`)
counts every attack kind in `tools/mvm_behaviour.py` `ATTACKS` (including `attack_wall`, `attack_ground` and
`dig_tunnel`), while the audit counts only `attack` and `attack_building`; so s7 b Terra has a first accepted attack
at 5,652 there and no `attack` order here.

Per game:

| Game | Seat | Model | Wall orders sent/accepted/refused | Attack orders sent/accepted/refused | Camera-check refusals | Model turns / slices |
|---|---:|---|---|---|---:|---|
| s4 a | 1 | Sol | 13/5/8 | 80/80/0 | 0 | 128/372 |
| s4 a | 2 | Terra | 0/0/0 | 29/29/0 | 0 | 165/372 |
| s4 b | 1 | Terra | 2/0/2 | 68/67/1 | 1 | 154/515 |
| s4 b | 2 | Sol | 14/7/7 | 68/68/0 | 0 | 150/515 |
| s5 a | 1 | Sol | 5/1/4 | 44/44/0 | 0 | 129/468 |
| s5 a | 2 | Terra | 0/0/0 | 8/8/0 | 0 | 233/468 |
| s5 b | 1 | Terra | 3/2/1 | 39/39/0 | 0 | 147/409 |
| s5 b | 2 | Sol | 12/5/7 | 51/50/1 | 1 | 129/409 |
| s6 a | 1 | Sol | 31/7/24 | 22/22/0 | 0 | 137/184 |
| s6 a | 2 | Terra | 0/0/0 | 14/14/0 | 0 | 49/184 |
| s6 b | 1 | Terra | 0/0/0 | 26/26/0 | 0 | 137/509 |
| s6 b | 2 | Sol | 4/3/1 | 145/145/0 | 0 | 198/509 |
| s7 a | 1 | Sol | 48/10/38 | 4/4/0 | 0 | 211/288 |
| s7 a | 2 | Terra | 0/0/0 | 19/19/0 | 0 | 95/288 |
| s7 b | 1 | Terra | 1/0/1 | 0/0/0 | 0 | 124/224 |
| s7 b | 2 | Sol | 25/6/19 | 0/0/0 | 0 | 124/224 |
| s8 a | 1 | Sol | 28/3/25 | 25/25/0 | 0 | 150/336 |
| s8 a | 2 | Terra | 0/0/0 | 27/27/0 | 0 | 78/336 |
| s8 b | 1 | Terra | 0/0/0 | 72/71/1 | 1 | 117/495 |
| s8 b | 2 | Sol | 10/3/7 | 33/33/0 | 0 | 295/495 |
| s9 a | 1 | Sol | 25/3/22 | 72/72/0 | 0 | 132/362 |
| s9 a | 2 | Terra | 0/0/0 | 16/16/0 | 0 | 125/362 |
| s9 b | 1 | Terra | 8/2/6 | 15/15/0 | 0 | 162/240 |
| s9 b | 2 | Sol | 0/0/0 | 20/20/0 | 0 | 62/240 |
| s10 a | 1 | Sol | 17/5/12 | 17/17/0 | 0 | 240/404 |
| s10 a | 2 | Terra | 0/0/0 | 58/58/0 | 0 | 89/404 |
| s10 b | 1 | Terra | 0/0/0 | 46/46/0 | 0 | 133/479 |
| s10 b | 2 | Sol | 19/6/13 | 157/157/0 | 0 | 235/479 |
| s11 a | 1 | Sol | 15/5/10 | 11/11/0 | 0 | 187/340 |
| s11 a | 2 | Terra | 0/0/0 | 33/33/0 | 0 | 135/340 |
| s11 b | 1 | Terra | 0/0/0 | 37/37/0 | 0 | 70/316 |
| s11 b | 2 | Sol | 8/0/8 | 1/1/0 | 0 | 199/316 |

**Each side at 4,800, 14,400 and the end** (as R10: population / economy buildings / military buildings / military
units / gold / wall tiles / keep enclosed / execution refusals so far; "-" where the game ended before 14,400).
At 4,800 Terra had 44 to 103 military units in every game and a population of 9 to 39; Sol had 11 to 42 units and a
population of 30 to 56.

| Game | Seat | Model | 4,800 | 14,400 | End | Refused (sub/exec) | First accepted attack | First damage taken |
|---|---:|---|---|---|---|---|---:|---:|
| s4 a | 1 | Sol | 53/42/6/18/169/98/no/12 | 53/45/6/15/32/98/no/17 | 53/45/6/21/183/98/no/18 | 0/18 | 5,312 | 2,680 |
| s4 a | 2 | Terra | 31/17/2/51/1/25/no/2 | 29/18/2/7/9/25/no/9 | 17/18/2/1/11/25/no/28 | 0/28 | 5,618 | 5,360 |
| s4 b | 1 | Terra | 32/16/6/47/88/25/no/3 | 30/17/6/7/32/25/no/7 | 13/17/6/0/4/25/no/8 | 1/8 | 6,909 | 3,840 |
| s4 b | 2 | Sol | 48/31/6/37/41/67/no/8 | 48/36/6/28/33/72/no/13 | 52/36/6/7/3/72/no/13 | 0/13 | 6,909 | 2,060 |
| s5 a | 1 | Sol | 49/28/7/42/86/25/no/3 | 48/31/7/57/12/26/no/9 | 51/31/7/52/16/26/no/9 | 0/9 | 9,801 | 4,800 |
| s5 a | 2 | Terra | 38/22/7/61/88/25/no/1 | 7/22/7/17/36/25/no/5 | 20/22/7/5/19/25/no/7 | 0/7 | 5,735 | 4,920 |
| s5 b | 1 | Terra | 17/22/4/64/30/34/no/3 | 32/22/4/20/4/34/no/3 | 34/22/4/1/25/34/no/8 | 0/8 | 5,548 | 4,140 |
| s5 b | 2 | Sol | 56/58/9/19/127/185/no/7 | 50/85/9/25/2/289/no/21 | 41/85/9/5/2/289/no/23 | 0/23 | 5,733 | 3,480 |
| s6 a | 1 | Sol | 45/29/7/40/34/69/no/15 | - | 10/32/8/0/6/71/no/28 | 0/28 | 6,038 | 1,480 |
| s6 a | 2 | Terra | 31/16/1/47/18/25/no/1 | - | 32/17/1/47/28/25/no/1 | 0/1 | 5,738 | 1,580 |
| s6 b | 1 | Terra | 31/17/1/45/62/25/no/2 | 31/17/1/11/20/25/no/2 | 6/19/1/7/9/25/no/7 | 0/7 | 6,133 | 3,060 |
| s6 b | 2 | Sol | 54/33/9/16/48/34/no/3 | 34/33/9/24/8/34/no/5 | 54/33/9/32/33/34/no/8 | 1/8 | 6,748 | 1,420 |
| s7 a | 1 | Sol | 44/31/6/26/14/36/no/11 | 11/37/6/0/88/47/no/35 | 14/37/6/0/3/82/no/46 | 0/46 | 12,369 | 3,140 |
| s7 a | 2 | Terra | 32/19/2/49/58/25/no/1 | 31/19/2/50/31/25/no/3 | 32/19/2/50/31/25/no/3 | 0/3 | 12,219 | 6,260 |
| s7 b | 1 | Terra | 33/17/5/56/3/25/no/2 | 33/18/5/55/23/25/no/8 | 23/21/5/35/12/25/no/14 | 0/14 | 5,652 | 3,100 |
| s7 b | 2 | Sol | 54/48/6/32/3/116/no/5 | 56/55/6/61/98/121/no/23 | 56/55/6/53/17/121/no/25 | 0/25 | - | 2,480 |
| s8 a | 1 | Sol | 50/28/8/29/92/10/no/10 | - | 27/30/8/1/54/10/no/39 | 0/39 | 5,558 | 5,400 |
| s8 a | 2 | Terra | 15/16/2/103/1102/25/no/1 | - | 30/16/2/140/35/25/no/2 | 0/2 | 5,406 | 4,100 |
| s8 b | 1 | Terra | 32/17/6/61/108/25/no/3 | 32/17/6/0/260/25/no/4 | 29/17/6/41/351/25/no/5 | 1/5 | 6,922 | 3,580 |
| s8 b | 2 | Sol | 51/37/7/18/8/59/no/6 | 53/44/7/2/13/59/no/9 | 49/44/7/31/64/59/no/10 | 0/10 | 7,072 | 2,020 |
| s9 a | 1 | Sol | 46/27/8/23/120/30/no/21 | 24/32/8/24/26/35/no/27 | 30/26/8/12/13/35/no/29 | 0/29 | 5,706 | 3,560 |
| s9 a | 2 | Terra | 29/15/2/44/22/25/no/3 | 30/16/2/30/28/25/no/10 | 25/16/2/2/2/25/no/21 | 0/21 | 5,706 | 3,620 |
| s9 b | 1 | Terra | 39/21/6/48/112/33/no/6 | - | 18/21/6/3/3/33/no/9 | 0/9 | 6,754 | 4,060 |
| s9 b | 2 | Sol | 30/25/1/42/2/25/no/4 | - | 42/25/1/39/66/25/no/4 | 0/4 | 6,979 | 2,540 |
| s10 a | 1 | Sol | 54/37/9/25/29/60/no/10 | 21/46/9/1/10/60/no/21 | 20/46/9/1/10/60/no/21 | 0/21 | 7,298 | 1,720 |
| s10 a | 2 | Terra | 19/21/7/87/4/25/no/3 | 32/21/7/84/102/25/no/3 | 31/21/7/84/134/25/no/3 | 0/3 | 5,673 | 4,900 |
| s10 b | 1 | Terra | 34/19/4/46/15/25/no/2 | 32/19/4/22/105/25/no/3 | 8/21/4/7/24/25/no/12 | 0/12 | 5,691 | 5,360 |
| s10 b | 2 | Sol | 50/33/8/18/41/63/no/5 | 43/33/9/21/7/69/no/14 | 50/33/9/29/131/69/no/15 | 0/15 | 9,152 | 2,320 |
| s11 a | 1 | Sol | 42/28/9/40/8/35/no/7 | 49/32/8/38/42/60/no/12 | 29/35/8/9/24/60/no/19 | 0/19 | 18,036 | 4,980 |
| s11 a | 2 | Terra | 28/14/2/47/39/25/no/5 | 32/18/2/37/42/25/no/21 | 30/21/2/37/8/25/no/24 | 3/24 | 5,723 | 5,420 |
| s11 b | 1 | Terra | 9/14/3/93/85/25/no/1 | - | 28/14/3/86/44/25/no/2 | 0/2 | 6,031 | 3,320 |
| s11 b | 2 | Sol | 56/46/8/11/73/50/no/4 | - | 58/46/8/17/41/50/no/15 | 0/15 | 5,731 | 2,480 |

### Deviations and disclosures

- The declaration file has two commits, both before play: the worker's draft (2db370f) and the final text (262c428).
  Nothing was changed after 262c428, and no `tools/`, `bridge/` or `scripts/` commit follows it.
- The first launch of the run script did nothing: the backgrounded shell could not read the seat's environment from
  stdin, so no game, container or run directory was created. It was relaunched at 13:59:44Z with the same script and
  schedules.
- A process slip, not a result change: the worker branch `prime/mvm-terra-sol` (at aad4cb9, already merged into
  `mvm-terra-sol`) was pushed to origin without being asked for, then deleted from origin.

### What R11 does not show

- That Terra and Sol differ: the declared test did not separate them. Pooling R10's pilot was declared out.
- How these models play outside Codex (Codex's agent prompt, flattened roles, no temperature, `medium` reasoning).
- Why Sol's walls mostly failed or why Terra rarely built walls: the audit counts orders and server reasons, not
  intent.
- Whether the results hold on another map (only `mvm-ltn-std-v2`'s one map was played).

### Commands

```
# offline
python3 tools/mvm_r11_check.py; sh scripts/offline-checks.sh
# A (pml)
python3 tools/mvm_league.py verify --run r10-pilot
python3 tools/mvm_r11_audit.py --run r10-pilot --telemetry logs/r10/telemetry/r10-pilot --out logs/r11/audit-r10-pilot.jsonl
# B (pml; model seats through the Codex relay, see "Testing the LLM seat with Codex")
BENCH_IMAGE=crusader-base:r9 python3 tools/mvm_league.py play --schedule tools/schedules/r11-ts-a.json --run r11-ts --jobs 2   # lane a
BENCH_IMAGE=crusader-base:r9 python3 tools/mvm_league.py play --schedule tools/schedules/r11-ts-b.json --run r11-ts --jobs 2   # lane b
python3 tools/mvm_league.py verify --run r11-ts
python3 tools/mvm_league.py replay --run r11-ts --pair UNIT --match MATCH --telemetry logs/r11/telemetry/r11-ts
python3 tools/mvm_h2h_analysis.py lost --results logs/mvm-league/r11-ts/results.jsonl --league-log logs/r11/r11-ts.log
python3 tools/mvm_r11_report.py --run r11-ts --telemetry logs/r11/telemetry/r11-ts --schedule tools/schedules/r11-ts.json
python3 tools/mvm_r11_audit.py --run r11-ts --telemetry logs/r11/telemetry/r11-ts --out logs/r11/audit-r11-ts.jsonl
```

## Testing the LLM seat with Codex (2026-11-13)

When the OpenRouter key is at its monthly limit, the LLM seat can be tested through the user's ChatGPT subscription
with the Codex CLI: `tools/codex_relay.py` serves a Chat Completions endpoint on the Mac, each request becomes one
`codex exec --output-schema` run (empty folder, read-only sandbox) that returns the tool calls, and a reverse SSH
tunnel lets the droplet's league runner reach it:

```sh
CODEX_RELAY_TOKEN=<random> python3 tools/codex_relay.py --port 18080 --jobs 2   # Mac
ssh -N -R 18080:127.0.0.1:18080 crusader-bench-pml                      # Mac, keep running
MVM_MODEL_API_URL=http://127.0.0.1:18080/chat/completions OPENROUTER_API_KEY=<same token> MVM_LLM_BUDGET_USD=1 \
  MVM_LLM_USAGE=... python3 tools/mvm_league.py play --schedule tools/schedules/codex-test.json --run codex1  # droplet
```

The relay answers 401 without that bearer token (a random one is printed at start when CODEX_RELAY_TOKEN is unset), so
other processes on the Mac or the droplet cannot use the subscription or ask Codex to read files.
Policy `llm:codex/<model>` (e.g. `llm:codex/gpt-6.1-sol`, the subscription's default); `llm:codex` uses Codex's default.
Usage rows record cost 0, provider `codex-subscription` and Codex's own token count. This is for testing, not rated
runs: Codex wraps every call in its own agent prompt (about 25,000 tokens a call) and its own reasoning, a call takes
about 8-20 s, and heavy use counts against the subscription's limits. Only the Mac has the Codex login; no credential
goes to the droplet.

Failed model requests (2026-11-15). A failed request used to end the seat's turn at once with no orders, so a slow
relay quietly cost a seat turns: in the first Codex head-to-head (run `cdx-h2h`, stopped and set aside) 67 of 857
relay calls hit the relay's 85 s Codex timeout (HTTP 504) and a network outage on the Mac added more, 113 lost
turns in all. The seat now retries 5xx, 429 and network errors `MVM_LLM_RETRIES` times (default 3, waiting 10, 20,
30 s; the game stays paused, so waiting costs nothing in play) and logs `LOST TURN` with the match id only when all
attempts fail. Timeouts are settable: `MVM_LLM_HTTP_TIMEOUT` on the seat (default 90 s) and `CODEX_RELAY_TIMEOUT`
on the relay (default 85 s; keep it below the seat's). Codex runs use 300 and 280. Count `LOST TURN` lines per
match before trusting a result.

Recorded per call (2026-11-20, R10). The relay adds a `codex` block to every response and the seat copies it into its
usage row: `cli_version` (from `codex --version`), `requested_model`, `requested_reasoning` (the relay requests none, so
null), `config_reasoning` (`model_reasoning_effort` read from `~/.codex/config.toml`; nothing else is read from that
file), and `served_model` / `served_reasoning` (parsed from the header Codex prints for the run); missing values are
null. The relay's known limits: message roles are flattened into one prompt, temperature is not forwarded, Codex adds
its own agent prompt, at most `--jobs` calls run at once, each call times out after `CODEX_RELAY_TIMEOUT` seconds, and
a request body is capped at 2 MB. The seat rebuilds its context every turn and keeps a memory note of at most 600
characters.

Results (run `codex2`, `mvm-ltn-v4`, seed 1, Codex `gpt-6.1-sol` against the scripted closed castle `castle2`):

| match | Codex seat | result | tick |
|---|---|---|---|
| codex-vs-castle2-s1-a | 1 | Codex kills the castle's lord | 13,717 |
| codex-vs-castle2-s1-b | 2 | Codex kills the castle's lord | 12,793 |

Both logs verify (`LOGS VERIFIED 2`) and both replay strictly (`REPLAY-SAME`) with telemetry. The first model to break
the closed castle: it built an economy, bought 21 horse archers, filled the moat with spearmen and assassins, attacked
the gatehouse, then wore the lord down. 368 Codex calls, $0 on OpenRouter. One seed against a scripted defender, so a
test, not a rating. The first test (run `codex1`, Codex in seat 1 against `rush`) lost: its archers could not hurt the
rush bot's lord behind the keep, and its own lord was caught while fleeing at tick 11,508.

## Assault vs the closed castle (run `assault3`, crusader-bench-pml, 2026-11-12)

The rush bot's soldiers reach a walled keep and stop: `RushBot` only ever orders an attack on the lord, and with the
keep enclosed there is no path. Policy `assault` (`tools/mvm_bots.py` `AssaultBot`; `RushBot` itself is unchanged, so
recorded league results stay valid) does what a player does: when its army is stuck (standing still, or near the lord
without hurting him, for 1,600 game ticks) it orders one attack on the enemy wall tile nearest the army, leaves the
soldiers hacking until that tile falls (up to 6,000 ticks), and goes back to the lord; once within 10 tiles of him it
only attacks him.

| seed | p1 | p2 | winner | reason | tick |
|---|---|---|---|---|---|
| 1 | assault | castle2 | 1 (assault) | lord dead | 10184 |
| 1 | castle2 | assault | 2 (assault) | lord dead | 10753 |
| 2 | assault | castle2 | 1 (assault) | lord dead | 10443 |
| 2 | castle2 | assault | 2 (assault) | lord dead | 9804 |
| 3 | assault | castle2 | 1 (assault) | lord dead | 10053 |
| 3 | castle2 | assault | 2 (assault) | lord dead | 10551 |

**The assault breaks the closed castle and kills its lord in 6 of 6 games, from both seats, at ticks 9,804-10,753**
(about 12-13 months; the plain rush never killed it). Scenario `mvm-ltn-v3`, schedule
`tools/schedules/assault-castle2.json`. All 6 logs verify (`LOGS VERIFIED 6`) and every match was replayed with the
film on (`play --film`), each printing `REPLAY-SAME`. Films: `/root/film/mvm/assault-castle2-s*-{a,b}.mp4` on the
droplet (copies of seed 1 in `logs/replays/mvm/`).

Why earlier versions failed (all live, `tools/mvm_wall_probe.py`):
- **Stone walls do fall to infantry.** 26 Arabian swordsmen ordered once at a castle2 ring tile knocked down all 13
  wall tiles near it, the target about 3,000 ticks after the order; the same army with no order left them standing.
- **Not every "wall" tile is a wall you can break.** The game sets the wall bit (0x100) on the keep compound too: the
  4 starting stockpiles read 0x502 (building + wall) and the keep's own walls 0x102 (the 0x2 bit, which the game's own
  wall code skips). Towers and gatehouses are buildings. `state()["enemy"]["walls"]` lists all of these as walls, so the
  first versions ordered attacks on stockpiles and a tower edge, which never fall. The bot now skips tiles inside enemy
  keep, stockpile, tower and gatehouse footprints. (The view itself still lists them; see the open item below.)
- **One order, then wait.** Re-issuing the wall attack every turn, or switching tiles as the army shifts, resets it.
- **Count in ticks.** Turns shrink to 25 ticks in a fight, so waits counted in turns gave up after ~1,000 ticks and,
  inside the walls, turned the army back to the walls after 75 ticks instead of letting it climb to the lord.
- The probe needs `BENCH_MVM_DIAGNOSTICS=1` in the game container (castle2 asks the referee where a gatehouse fits);
  without it castle2 builds no ring. League play sets it for castle2 matches.

Open: `state()["enemy"]["walls"]` should leave out keep, stockpile and tower tiles (bridge `mvm_view.py`), so LLM seats
are not shown unbreakable "walls" either; that changes the bridge and needs a guard run.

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
GPT-6 Luna (`openai/gpt-6-luna`), side-swapped, seed 1, image `crusader-base:f3` (07053a5e, the bridge with the
per-turn snapshot of stock, idle peasants and horses and the same-turn trade credits described below). Both seats got the full referee command list as
tools (45 on these scenarios, generated from the referee's `commands` read) and the neutral reference
`docs/mvm-llm-reference.md` as the system prompt, with no strategy primer and no `attack_enemy_lord` shortcut. Traces
on, all logs verify. Model spend for the four matches below: $2.14 (rush $1.10, peace $1.03, `f3-usage.jsonl`); the
smoke and the discarded recordings (see "The referee race") cost $2.75 more (`f3-usage-race.jsonl`), $4.89 in all.

**Result: Luna won all four, from both seats, every one on the game's score at the 14,400-tick cap. No lord died.
Luna built castle pieces in all four matches (a 28-tile wall line, a gatehouse, 6 defense turrets) and, in rush a, a
catapult that shelled Haiku's keep for most of the match. Haiku built none.** Seat 1 won two of four. That is one seed
per condition; it is a description of these four games, not a rating.

Per model, across the four matches (`MVM_LLM_USAGE=logs/mvm-league/f3-usage.jsonl python3 tools/mvm_llm_tools_check.py
--table logs/mvm-league/f3-rush logs/mvm-league/f3-peace`; buildings and walls count accepted orders, "Wall tiles
requested" counts tiles in accepted `build_wall` lines, and "Recruits" counts units, not orders):

| Model | Matches | Wins | Buildings | Wall tiles requested | Towers | Gatehouses | Engines | Recruits | Commands used | Order-cap refusals | Cost |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| anthropic/claude-haiku-5.5 | 4 | 0 | apple_orchard: 2, armory: 4, bakery: 1, barracks: 4, fletcher: 3, hovel: 21, hunters_post: 3, market: 4, mercenary_post: 2, mill: 2, poleturner: 4, well: 1, wheat_farm: 9, woodcutter: 44 | — | 0 | 0 | — | archer: 2, slave: 43, spearman: 20 | attack: 44, build: 104, move: 72, recruit: 14, set_rations: 16, set_stance: 6, set_tax: 30, trade: 365 | 0 submission; 0 execution | $1.605113 |
| openai/gpt-6-luna | 4 | 4 | apple_orchard: 14, armory: 4, barracks: 4, cathedral: 1, chapel: 3, church: 1, dairy_farm: 1, dancing_bear: 1, defense_turret: 6, engineers_guild: 2, fletcher: 5, gatehouse: 1, granary: 4, hovel: 16, hunters_post: 4, large_garden: 12, market: 4, maypole: 17, mercenary_post: 1, small_garden: 41, statue: 5, woodcutter: 14 | wall: 28 | 6 | 1 | catapult: 1 | archer: 80, assassin: 7, engineer: 2 | attack: 166, attack_building: 17, attack_ground: 1, build: 161, build_siege: 1, build_wall: 2, buy_ammo: 1, move: 76, recruit: 18, set_food_allowed: 2, set_rations: 11, set_stance: 39, set_tax: 77, set_workshop_product: 3, trade: 30 | 0 submission; 0 execution | $0.531229 |

What happened in each match (from the signed logs, the traces' last observed state and the replay telemetry):

f3-rush-haiku-vs-luna-s1-a (mvm-ltn-v3, Haiku seat 1): openai/gpt-6-luna won on score at the tick cap. Luna played a
siege game: a cathedral at tick 0, an engineer's guild at 600, two engineers and a catapult at 1000 (accepted, 150
gold), ammunition bought once, and 16 `attack_building` orders on Haiku's keep from tick 4225 to 8153, plus a gatehouse,
a defense turret, five statues, three maypoles and a dancing bear, setting tax to 8 eleven times. It recruited almost no
army (one archer). Haiku built a town (11 woodcutters, 3 wheat farms, armory, poleturner) and spent most of its orders
on the market: 122 executed trades, and 42 execution refusals, nearly all food buys it could not pay for (cheese, meat,
apples) and 6 spearmen without spears. It recruited one archer and one spearman. At the end both lords were alive;
Haiku had 27 people and 7 spearmen, Luna 34 people, 7 spearmen, an archer, the engineers and the
catapult. Order cap refusals in this match: 0.

f3-rush-haiku-vs-luna-s1-b (mvm-ltn-v3, Luna seat 1): openai/gpt-6-luna won on score at the tick cap. Luna recruited
20 archers, sent 54 attack orders, built two defense turrets and 11 large gardens, and ended at popularity 100 with
16 archers left. Haiku again bought food every turn (130 executed trades, 48 execution refusals: buys it could not pay
for and 7 spearmen without spears), recruited 24 slaves and 16 spearmen, and ended with 2 spearmen, 3 slaves and
9 people. Order cap refusals in this match: 0.

f3-peace-haiku-vs-luna-s1-a (mvm-ltn-peace-v3, Haiku seat 1): openai/gpt-6-luna won on score at the tick cap.
Luna built two defense turrets (ticks 800 and 1000) and an engineer's guild, 14 maypoles and 8 small gardens, recruited
20 archers and 7 assassins, and ended with 33 people at popularity 51, 20 archers and 3 assassins. Haiku built farms,
woodcutters and a barracks, bought on the market again (89 executed trades), recruited 19 slaves and an archer, and
had 40 orders refused at execution: 11 spearmen without spears, wheat farms and orchards on unfarmable tiles, and food
buys it could not pay for. It ended with only its lord and 4 people. Order cap refusals in this match: 0.

f3-peace-haiku-vs-luna-s1-b (mvm-ltn-peace-v3, Luna seat 1): openai/gpt-6-luna won on score at the tick cap. Luna
built a defense turret at tick 1200 and a 28-tile wall line with stairs at x=247 at tick 1800, recruited 39 archers
and ended with 38 archers and 7 spearmen. Haiku built farms, a mill and a bakery but recruited only 3 spearmen; 33 of
its orders were refused at execution, mostly wheat and meat buys it could not pay for and 5 spearmen without spears.
It ended with one spearman and 4 people. Order cap refusals in this match: 0.

### Castle, siege and the order cap

- **Castle:** Luna built castle pieces in all four matches: 6 defense turrets (one to two per match), a 28-tile
  wall line with stairs (peace b) and a gatehouse (rush a). Haiku built no castle piece in any match. No moat, pitch, killing pit
  or stone tower was ordered, and no perimeter tower. Both models had every one of these in the tools list and the reference.
- **Siege:** one catapult (Luna, rush a), crewed by two engineers from its own engineer's guild, resupplied once with
  `buy_ammo` and aimed at Haiku's keep 16 times. No other engine, laddermen or tunnelers.
- **Order cap: it did not block castle building.** 0 refusals for the order cap in all four matches, at submission and
  at execution (counted from the traces and the signed logs). Measured from the signed logs, the most orders a seat
  queued in one turn was 6 for Haiku and 12 for Luna (once in each rush match); the cap allows 12. The rule stays as it is.
- **Where orders were refused instead:** Haiku's refusals were mostly market food buys it could not pay for and
  spearmen without spears, as in the first recordings; Luna's were placements on taken or off-map tiles.

### The referee race, and why these matches were re-run

The first recordings of these four matches (now `f3-rush-race` and `f3-peace-race` on crusader-bench, with their spend
in `f3-usage-race.jsonl`) did not all replay the same. Cause: inside a paused turn, the bridge's affordability check
(`trade` and recruits in `bridge/real_game.py`) read live gold minus this pause's reservations, and the game sometimes
processed an earlier queued buy during the pause, so the same spend was counted twice ("you have -127 not yet spent" in
one run, 28 in the other). Builds reserved nothing at all. How often this happened depended on droplet load; LLM seats,
which queue many buys, exposed it far more than the scripted bots did.

An earlier version of this section said the race "changed no outcome". That was wrong in the sense that matters: the
racy check shaped what the models saw. In rush a of the first recording, Haiku's stone buy on turn 4 was refused against
a racy gold figure of 1248, and every later turn followed from that reply. A recording made on the racy bridge cannot be
replayed on any deterministic one, so it cannot be checked, and its result is not comparable.

The fix, in `bridge/real_game.py`: every paused-turn check reads one snapshot per player of stock, idle peasants and
knight horses, taken when the pause starts, minus what this turn's earlier orders reserved; every order that spends stock now reserves it; and a market
trade earlier in the same turn is credited to later orders in queue order, as the game does (buy 10 stone, then build
with it, is accepted). Realtime runs keep live reads. Checked offline by `tools/real_game_stock_check.py` and live by
`tools/real_smoke.py mvm-buy-build` (`MVM-BUY-BUILD PASS 3/3`); the frozen-task guard still passes 24/24, and the
older LLM logs `llm4`, `llm5`, `llm6` and F2's `sie-pairs` replay the same on the new image.

All four matches were then played again from scratch on a bridge that snapshotted stock only. A fresh-context
verifier's replay of peace a then failed the same way: a slave recruit refused with "you have -11 idle peasants not
yet used" in the recording and -10 in the replay, because the recruit checks still read idle peasants live (one passing
replay had hidden it). Idle peasants and horses were added to the snapshot; on that bridge rush a, rush b and peace b
replay the same, and so do `llm4`-`llm6` (including `llm6` a, which has two idle-peasant refusals), so only peace a
was played a third time.

The results moved each time. First recordings: seat 1 won all four and nobody built a siege engine. Second: Luna won
three, Haiku won peace a. Final (above): Luna won all four. With one seed per condition, that swing is itself the main
caution about reading anything into a single LLM match.

**Known difference: refusal wording.** Rush b and peace b replay exactly the same. Rush a and peace a replay the
same game, with the same commands, the same refusals, the same slice fingerprints and the same winner, but one
refusal's explanation can change between replays. In each, a turn-3 `build armory` is refused in every run.
The recording says "the game refuses the spot without giving a reason", and some replays say "tile (x,y) is not
free: a building". Inside a paused turn, the placement check still reads the live tile map, so whether the
previous building already shows there depends on timing (rush a: player 2 at (130,195); peace a: player 1 at
(257,195)). The game state is unaffected, but in a live match that text reaches the model, so it is a real, small
source of nondeterminism. Check: `tools/mvm_league.py replay --allow-refusal-wording` passes a match only when
the replay matches the recording except for refusal text, printing `REPLAY-SAME-EXCEPT-WORDING` and each
differing refusal. Without the flag, the replay check stays strict.

**R1 (image `crusader-base:r1`, also tagged 1.41, 2026-11-13).** Every paused-turn check now reads one snapshot taken
when the pause starts, plus an overlay of this turn's queued orders, and the game-side writes of accepted orders are
buffered and written in queue order just before time moves (docs/re-findings-mvm.md). The determinism soak
(`tools/mvm_soak.py`, docs/mvm-match.md) passes 3/3 on `crusader-base:r1`: 3 spam-bot matches on `mvm-ltn-v4`, each
replayed twice strictly while other games run, 6 `REPLAY-SAME`. The same soak on the previous image
(`crusader-base:1.41-pre-r1`, `mvm-ltn-v3`) fails 0/3 with 6 `REPLAY-DIFF`. New recordings therefore replay strictly;
the wording difference above belongs to recordings made before R1.

Old recordings on `crusader-base:r1` (`mvm_league.py replay --image crusader-base:r1`): F2's `sie-pairs` and
`cas-pairs` and `assault3` replay strictly (`REPLAY-SAME`). `llm4` does not, for a known reason. Match a replays
exactly the same (170 slices, 103 commands). Match b reaches the same game (all 84 slice fingerprints and the
result, seat 2 kills seat 1's lord, are the same) but two slice-0 orders get a different reply: seat 1 queues a
`mercenary_post` at (235,184) and then hovels at (235,190) and (239,190). The recording refused both hovels ("tile is
not free: a building") because the old bridge read the live map after the game had already placed the post; on r1
the check sees the pause-start map plus the queued post's 4x4 table footprint, accepts both, and the game drops them
when time moves. The game is unchanged, but the reply the model saw is not, so `llm4` b is not strictly replayable on
r1. The updated referee keeps the footprint-only overlay and reports a build the game drops as refused in that turn, rather than hiding it. This changes the reply wording and does not make the old recording strictly replayable; the underlying game outcome is unchanged. No speculative clearance rule is used.

One regression was found and fixed on the way: the first r1 build also buffered the equal-start setup orders
(seat 1's granary and orchard, the disbands), so they reached the game only after the first turn and every
equal_start scenario started differently. `equalize_start` now writes them before the setup ticks
(`tools/mvm_equal_start_check.py`); the soak could not catch it because the shift was itself deterministic, while the
old-log replays did.

Reports: one HTML page per match, built from the replay telemetry, the signed log and the trace
(`tools/mvm_report.py`), in `logs/reports/f3/` on crusader-bench (the first recordings' reports are in
`logs/reports/f3-race/`; the replaced peace a run is kept in `logs/mvm-league/f3-peace-pre-f3d/`).

### Per match

| Match | Model | Seat | Winner | Reason | Ticks | Executed commands | Buildings | Wall tiles requested | Engines | Recruits | Tax/rations | Accepted | Refused | Order-cap refusals | Cost |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| f3-peace-haiku-vs-luna-s1-a | anthropic/claude-haiku-5.5 | 1 | openai/gpt-6-luna | tick cap | 14400 | attack: 24, build: 23, move: 28, recruit: 3, set_rations: 5, set_stance: 1, set_tax: 12, trade: 89 | apple_orchard: 1, armory: 1, barracks: 1, fletcher: 1, hovel: 4, market: 1, mercenary_post: 1, poleturner: 1, wheat_farm: 3, woodcutter: 9 | — | — | archer: 1, slave: 19 | set_rations=half: 3, set_rations=normal: 2, set_tax=-1: 2, set_tax=-2: 1, set_tax=-3: 6, set_tax=0: 3 | 185 | 4 submission; 40 execution | 0 submission; 0 execution | $0.444333 |
| f3-peace-haiku-vs-luna-s1-a | openai/gpt-6-luna | 2 | openai/gpt-6-luna | tick cap | 14400 | attack: 61, build: 44, move: 27, recruit: 5, set_stance: 7, set_tax: 14, set_workshop_product: 1, trade: 8 | apple_orchard: 3, armory: 1, barracks: 1, chapel: 1, dairy_farm: 1, defense_turret: 2, engineers_guild: 1, fletcher: 1, granary: 1, hovel: 4, hunters_post: 1, market: 1, maypole: 14, mercenary_post: 1, small_garden: 8, woodcutter: 3 | — | — | archer: 20, assassin: 7 | set_tax=0: 1, set_tax=1: 1, set_tax=2: 4, set_tax=4: 5, set_tax=6: 1, set_tax=8: 2 | 167 | 9 submission; 6 execution | 0 submission; 0 execution | $0.118041 |
| f3-peace-haiku-vs-luna-s1-b | openai/gpt-6-luna | 1 | openai/gpt-6-luna | tick cap | 14400 | attack: 44, build: 31, build_wall: 2, move: 10, recruit: 8, set_food_allowed: 1, set_rations: 5, set_stance: 12, set_tax: 20, set_workshop_product: 1, trade: 5 | apple_orchard: 6, armory: 1, barracks: 1, chapel: 1, defense_turret: 1, fletcher: 1, granary: 1, hovel: 5, market: 1, small_garden: 8, woodcutter: 5 | wall: 28 | — | archer: 39 | set_rations=extra: 2, set_rations=half: 1, set_rations=normal: 2, set_tax=0: 4, set_tax=1: 4, set_tax=2: 3, set_tax=3: 2, set_tax=4: 1, set_tax=5: 1, set_tax=6: 1, set_tax=8: 4 | 139 | 2 submission; 9 execution | 0 submission; 0 execution | $0.128688 |
| f3-peace-haiku-vs-luna-s1-b | anthropic/claude-haiku-5.5 | 2 | openai/gpt-6-luna | tick cap | 14400 | attack: 1, build: 31, move: 16, recruit: 2, set_rations: 5, set_stance: 3, set_tax: 6, trade: 24 | armory: 1, bakery: 1, barracks: 1, fletcher: 1, hovel: 5, hunters_post: 1, market: 1, mill: 1, poleturner: 1, wheat_farm: 3, woodcutter: 15 | — | — | spearman: 3 | set_rations=half: 3, set_rations=normal: 2, set_tax=-3: 4, set_tax=0: 1, set_tax=2: 1 | 88 | 3 submission; 33 execution | 0 submission; 0 execution | $0.341180 |
| f3-rush-haiku-vs-luna-s1-a | anthropic/claude-haiku-5.5 | 1 | openai/gpt-6-luna | tick cap | 14400 | build: 27, recruit: 2, set_rations: 1, set_tax: 5, trade: 122 | apple_orchard: 1, armory: 1, barracks: 1, fletcher: 1, hovel: 6, hunters_post: 1, market: 1, poleturner: 1, wheat_farm: 3, woodcutter: 11 | — | — | archer: 1, spearman: 1 | set_rations=half: 1, set_tax=-2: 1, set_tax=-3: 2, set_tax=0: 2 | 157 | 0 submission; 42 execution | 0 submission; 0 execution | $0.338462 |
| f3-rush-haiku-vs-luna-s1-a | openai/gpt-6-luna | 2 | openai/gpt-6-luna | tick cap | 14400 | attack: 7, attack_building: 17, build: 53, build_siege: 1, buy_ammo: 1, move: 9, recruit: 2, set_food_allowed: 1, set_rations: 5, set_stance: 9, set_tax: 35, trade: 8 | apple_orchard: 2, armory: 1, barracks: 1, cathedral: 1, church: 1, dancing_bear: 1, defense_turret: 1, engineers_guild: 1, fletcher: 1, gatehouse: 1, granary: 1, hovel: 4, hunters_post: 3, large_garden: 1, market: 1, maypole: 3, small_garden: 21, statue: 5, woodcutter: 3 | — | catapult: 1 | archer: 1, engineer: 2 | set_rations=extra: 1, set_rations=half: 1, set_rations=none: 1, set_rations=normal: 2, set_tax=0: 7, set_tax=1: 4, set_tax=2: 7, set_tax=3: 2, set_tax=4: 4, set_tax=8: 11 | 148 | 4 submission; 4 execution | 0 submission; 0 execution | $0.141262 |
| f3-rush-haiku-vs-luna-s1-b | openai/gpt-6-luna | 1 | openai/gpt-6-luna | tick cap | 14400 | attack: 54, attack_ground: 1, build: 33, move: 30, recruit: 3, set_rations: 1, set_stance: 11, set_tax: 8, set_workshop_product: 1, trade: 9 | apple_orchard: 3, armory: 1, barracks: 1, chapel: 1, defense_turret: 2, fletcher: 2, granary: 1, hovel: 3, large_garden: 11, market: 1, small_garden: 4, woodcutter: 3 | — | — | archer: 20 | set_rations=extra: 1, set_tax=0: 2, set_tax=2: 2, set_tax=4: 1, set_tax=5: 2, set_tax=8: 1 | 151 | 2 submission; 8 execution | 0 submission; 0 execution | $0.143238 |
| f3-rush-haiku-vs-luna-s1-b | anthropic/claude-haiku-5.5 | 2 | openai/gpt-6-luna | tick cap | 14400 | attack: 19, build: 23, move: 28, recruit: 7, set_rations: 5, set_stance: 2, set_tax: 7, trade: 130 | armory: 1, barracks: 1, hovel: 6, hunters_post: 1, market: 1, mercenary_post: 1, mill: 1, poleturner: 1, well: 1, woodcutter: 9 | — | — | slave: 24, spearman: 16 | set_rations=half: 3, set_rations=normal: 2, set_tax=-1: 1, set_tax=-2: 1, set_tax=-3: 3, set_tax=0: 2 | 221 | 1 submission; 48 execution | 0 submission; 0 execution | $0.481137 |

## League sampler

`tools/mvm_league_sampler.py` samples training opponents as data, not a trainer: the current policy (self-play),
frozen snapshots sampled by prioritized fictitious self-play with weight (1 - p)^2 (p = the current policy's win rate
against the snapshot, draws half, a 0.01 floor so no snapshot starves), the built-in lords, and exploiter slots.
The default split 35/25/25/15 is configurable with `--weights`; an empty category's weight is spread over the
others. `league --dry-run --n N` prints N sampled rows from a small example pool. Offline check:
`python3 tools/mvm_league_check.py`.

## Running a league

- At SDK level 5, the enemy wall view excludes keep-compound and building-footprint tiles, which are not breakable walls. Older scenarios below level 5 do not expose this wall view.
- Each LLM seat in a result row has `model_settings` with `model`, `temperature` (explicitly 0), `providers`, `reference_sha256`, and `reference_version` (the first 12 characters of that hash). The request usage ledger records the serving `provider` for each response. Scripted seats have no model settings.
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
