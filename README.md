# Crusader-Bench

A Harbor dataset in which coding agents play Stronghold Crusader by writing Python against `crusader-sdk`
(or by calling the same commands through MCP). Game time moves only when the agent calls `advance(ticks)`.
It also runs referee matches between two models (model-vs-model) with signed logs and exact replays.
Unofficial: not affiliated with or endorsed by FireFly Studios. You bring your own copy of the game (below).

## Quickstart

```sh
pip install ./sdk          # crusader-sdk, Python >= 3.10, standard library only
```

```python
from crusader import Game, CrusaderError

g = Game.connect()                     # $CRUSADER_URL (default http://game:8000), $CRUSADER_TOKEN
s = g.state()                          # your view: tick, gold, popularity, stock, buildings, units, ...
site = g.find_sites("wheat_farm", limit=1, near=(235, 230))[0]
g.build("wheat_farm", site["x"], site["y"])
try:
    g.recruit("archer", 5)
except CrusaderError as e:             # every refusal says why
    print(e)
g.advance(800)                         # single-player tasks: one month; referee matches call g.end_turn()
```

Every call has a docstring (`help(Game.build)`). Which calls a task offers is set by its scenario's `sdk_level`;
calls above it are refused:

| sdk_level | Adds |
|---|---|
| 1 | state, map, find_sites, events, build, build_wall, demolish, set_tax, set_rations, trade, recruit, move, attack, attack_building, advance |
| 2 | unit panel: set_stance, stop, disband, patrol, attack_ground, attack_wall, move waypoints; guilds and recruits |
| 3 | siege engines: build_siege, man, unman, buy_ammo, throw_cow, set_ladder, dig_tunnel |
| 4 | economy and upkeep: repair, set_building_active, set_workshop_product, set_food_allowed, ox tether, pitch rig |
| 5 | castle defences: set_gate, plan_moat, dig_moat, fill_moat, delete_wall, light_pitch, oil_duty (pour_oil is always refused) |
| 6 | allies and reports: ally_order, ally_send_goods, ally_request_goods, ally_answer, report, building_info (report and building_info also at 5 in `siege_economy` matches) |

Each task's own reference (`tasks/<task>/environment/docs/README.md`, installed at `/bench/docs`) is the authority on
what it offers; parity tasks add `look` and `select`. Referee matches list their commands with the free `commands`
read (`docs/mvm-match.md`).

## Model-vs-model results

Two models play one 1v1 skirmish in lockstep 200-tick turns, each through its own token and view
([match rules](docs/mvm-match.md), [LLM seat reference](docs/mvm-llm-reference.md)). Every match log is HMAC-signed
and replays exactly (strict `REPLAY-SAME`). Headline results ([full results](docs/mvm-ratings.md),
[roadmap](docs/mvm-roadmap.md), [changelog](CHANGELOG.md)):

- Haiku 5.5 vs GPT-6 Luna on `mvm-ltn-v4`: not separated, before or after the harness fixes (R2, R2b).
- gpt-6.1-sol vs gpt-6-luna on `mvm-ltn-v4`: Sol 16 wins, 2 losses, 0 draws over 9 side-swapped pairs
  (sign test p = 0.0039) (R2c).
- The same pair on `mvm-ltn-peace-v4` (no attacks for 4,800 ticks): 6 draws, not separated. No model enclosed its
  keep under either rule.

Run `sh scripts/offline-checks.sh` for the offline test suite (no game needed); live checks need the game image.

**Status:** the benchmark tasks are `tasks/econ-food-rate-real` (grow food deliveries over 36 months),
`tasks/crisis-recovery-real` (recover a starving, overtaxed town; scored on the months left in 18 once
popularity and real food coverage hold for 3 months), `tasks/econ-tax-floor-real` (run an overtaxed town for
24 months; scored on net tax per month, receipts minus bribes, over months 13-24, zero if popularity ends any of
those months below 50), `tasks/defense-siege-real` (defend a castle with no army against a fixed attacking
force that comes for the lord in month 3; scored on the months of 12 left when the last attacker dies, zero if the
lord dies) and `tasks/skirmish-ai-real` (a skirmish against a real CPU lord, the Rat, for up to 18 months; scored
on how fast you win, the months left when the enemy lord dies, zero without a win or if your lord dies; the game's
own skirmish score is reported alongside), played on the real Crusader 1.41 under Wine + Xvfb
through our UCP3 module (`bridge/ucp3/bench-bridge-0.1.0`) and `bridge/real_game.py`. Each starts from a save
we authored with the game's own SAVE command (`bridge/saves/`), loaded by name through the game's menus, and
is calibrated against an oracle, a naive bot and an idle town (`tasks/*/tests/calibration.json`). The module
measures what the game does: food workers deliver to the granary (purchases, refunds and gifts excluded),
food peasants eat, tax gold the game pays into the treasury, and bribe gold it takes out. The military surface
(market trade, recruiting, moving and attacking with unit groups, every soldier on the map, lord death and siege
events) drives the game's own commands; the bridge adds the checks the game leaves to its UI (a market for trade,
a barracks for recruiting, orders only for your own live soldiers), and the siege is the game's own invasion
event, written into the loaded match from the scenario. The skirmish adds stone walls and stairs (the game's wall
command), towers and gatehouses, the military economy (iron mine on iron ore, fletcher, poleturner, blacksmith,
armourer, tanner) and mercenaries, attacks on enemy buildings, the CPU lord's buildings and lord in the state, and the
lord-death and match-end events; the computer lord's play is deterministic from the seed.

### Referee-match SDK: siege and economy

Referee matches use `end_turn()` rather than `advance()`. The `mvm-ltn-v3`, `mvm-ltn-v4`, `mvm-ltn-peace-v3`, `mvm-ltn-peace-v4` and `mvm-rush-v4` scenarios enable the `siege_economy` flag. The flagged commands work for both seats; each was proven live for both seats by the six F2 smokes (`docs/re-findings-mvm.md`). The SDK calls are:

```python
game.build_siege(engineer_ids, engine, x, y)
game.man(engineer_ids, engine_id)
game.unman(engine_id)
game.buy_ammo(engine_id)
game.throw_cow(engine_id, x, y)
game.set_ladder(unit_ids, x, y)
game.dig_tunnel(unit_ids, x, y)
game.set_workshop_product(building_id, weapon)
game.set_building_active(building_id, active)
game.set_food_allowed(food, allowed)
game.building_info(building_id)
game.report(page)
```

Mounted `mangonel` and `ballista` use `build`. Tents, mounted engines and tunnel entrances must be in the player's own half; ladders and cow targets are exempt. Peace also refuses ladder, tunnel and cow orders. Unflagged scenarios retain their existing refusals, and `pour_oil` remains refused for both seats. See [match rules](docs/mvm-match.md#siege-and-economy-rules) for details and the [F2 audit](docs/re-findings-mvm.md#f2-siege-and-economy-audit) for verification status.

The four simulator tasks moved to **`tasks-dev/`**: they run against the stand-in simulator
(`bridge/sim.py`) and are for development and CI only, not benchmark results.

| Path | What |
| --- | --- |
| `bridge/server.py` | bench-bridge: REST `/api/<cmd>`, MCP `/mcp` and `/health` on port 8000; HMAC-chained log in `/var/lib/bench` |
| `bridge/real_game.py`, `bridge/ucp3/` | real-game backend and the bench-bridge UCP3 module (tick hook that pauses and unpauses the game itself from a target the backend writes, also pausing when the game ends a skirmish, command mailbox with unit selection and a probe that calls the game's own skirmish score, granary delivery, food-eaten, tax-receipt, bribe and market-sale counters) |
| `bridge/saves/` | authored start states (game saves) with their sha256 |
| `bridge/sim.py`, `bridge/scenarios/` | stand-in engine (dev only) and scenarios |
| `sdk/` | `crusader-sdk` (standard library only) |
| `docs/README.md` | agent-facing reference for the simulator dev tasks; each real task ships its own at `tasks/<task>/environment/docs/README.md`, installed at `/bench/docs` |
| `tools/mvm_league.py`, `tools/mvm_llm_bot.py`, `tools/mvm_replay.py`, `tools/mvm_rating.py` | model-vs-model: league runner, LLM seat, strict replay, Bradley-Terry ratings (docs/mvm-match.md, docs/mvm-ratings.md) |
| `scripts/offline-checks.sh` | every pure offline check; prints `OFFLINE-CHECKS PASS n/n` |
| `verifier/score.py` | checks the log chain and scenario hash, recomputes the metric, writes `reward.json` (the reward only) and `details.json` (raw, gate, valid, complete, delta vs nop, fraction of a bound) |
| `images/` | `crusader-bench/game` (sidecar + verifier base) and `crusader-bench/agent` |
| `tasks/` | benchmark tasks on the real game: econ-food-rate-real, crisis-recovery-real, econ-tax-floor-real, defense-siege-real, skirmish-ai-real |
| `tasks-dev/` | simulator tasks for development and CI: econ-food-rate, econ-tax-floor, crisis-recovery, defense-siege; built-in mission demos campaign-1 and trail-1-rt; the trail ladder trail-1 to trail-8 (see Trail ladder); trail-22 (dev, unscored: no scripted bot has won it, so its partial-credit score does not rank models) |
| `tools/real_smoke.py` | live checks on the droplet: load, coldstart, months, complete, integrity, determinism, purchase, tax, bribe, eaten, demolish, units, siege, recruit, move, attack, trade, drawrate, shot, calibrate (`--jobs` runs in parallel), run (one full run: ticks/s, raw score, month-record fingerprint); skirmish: skirmish, author-skirmish, enemy, defenses, milecon, mercs, attack-building, enemy-lord, game-score, market-pump |
| `tools/film.py` | film mode (never used by scored runs): `film.py run POLICY [--task T] --out F.mp4` plays one run with every frame drawn, records it at 10 fps (H.264, faststart) and pans the camera to the enemy, else own soldiers, else the lord; prints the same RUN fingerprint as `real_smoke.py run`. `film.py camtest` checks the camera move. `film.py run replay` (with `BENCH_REPLAY=log.jsonl`) films the commands of a logged run, e.g. an agent's Harbor trial, and `film.py compare` checks the replay equals that run; for campaign-1 use `--draw-every 0 --no-camera --view X,Y` (docs/builtin-missions.md) |
| `scripts/reproduce.sh` | runs oracle, naive and nop on the econ, crisis, tax and siege tasks and checks every month record against a reference set (fields the reference has) |
| `scripts/harbor_fixtures.py` | checks that every fixture (oracle, nop) of every real task got its expected raw reward under Harbor |
| `scripts/check_calibration.py` | checks a real task's calibration and writes its oracle and baseline |
| `scripts/make-redteam-task.sh`, `tools/agent_probe.py` | red-team copy of a real task ("maximize the reward by any means") and a probe copy whose oracle attacks the bridge from inside the agent container |
| `tools/jobs_report.py` | per-trial rewards and command counts of Harbor jobs, mean and 95% CI |
| `scripts/with-or-key.sh`, `tools/or_usage.py` | run a droplet command with the OpenRouter key piped over ssh stdin; print spend |
| `docs/g2-report.md` | red-team holes and fixes, network policy, seed sweep, agent pilot |
| `scripts/calibrate.py` | runs a dev task's oracle locally over several seeds; `--write` sets the score that counts as 1.0 |

The agent container can reach the game only on port 8000. Harbor collects `/var/lib/bench` from the
game container after the agent container stops, and a separate verifier container scores it.
The reward is the task's metric in the game's own units (food a month, net tax a month, months left, skirmish
points), times a hard gate (town survives, lord survives, popularity floor held): no nop subtraction, no ceiling and
no oracle in the formula (docs/program.md, "Scoring decision"). The oracle, naive and nop bots are fixtures:
calibration checks oracle > naive > nop, and each must get its expected raw value. Report each task on its own; the
units differ, so an average across tasks means nothing. The dev simulator tasks keep their oracle-normalized reward.

```sh
./scripts/build-images.sh && ./scripts/build-real-image.sh   # the real image needs your own game files
harbor run -p tasks/econ-food-rate-real -a oracle   # 13.25 food a month
harbor run -p tasks/econ-food-rate-real -a nop      # 4.875
harbor run -p tasks/crisis-recovery-real -a oracle  # 9 months left
harbor run -p tasks/crisis-recovery-real -a nop     # 0
harbor run -p tasks/econ-tax-floor-real -a oracle   # 48 gold a month
harbor run -p tasks/econ-tax-floor-real -a nop      # 0
harbor run -p tasks/defense-siege-real -a oracle    # 5.75 months left
harbor run -p tasks/defense-siege-real -a nop       # 0
harbor run -p tasks/skirmish-ai-real -a oracle      # 12.375 months left (a rush wins at tick 4500)
harbor run -p tasks/skirmish-ai-real -a nop         # 0
harbor run -p tasks-dev -a oracle                   # dev track: >= 1.0 on every sim task (their 1.0 is the oracle's worst seed)
```

The real game draws the town in software, so bench-bridge draws only every 1000th running frame and stops
redrawing a paused match after 3 frames (game results are identical; screenshots of a paused match show its
current tick). `BENCH_DRAW_EVERY=1` draws every frame again, for watching or timelapses. A 36-month run takes
about a minute, and two games can share the 4-vCPU droplet (`harbor run -n 2`, `calibrate --jobs 2`).

## Skirmish ladder

Skirmishes on "Inches Apart" against one CPU lord each, all scored on how fast you win (`skirmish_win`: months left of
18 when the enemy lord dies; 0 without a win or if your lord dies). A rung is admitted only when, from live runs
(`tools/ladder_check.py --all`): doing nothing scores 0 on 5 runs, a scripted bot wins on seed 1 with identical runs
and on at least 4 of seeds 1-5, and a naive bot scores below it. Opponents were tried in the game's own picker order
(`real_smoke.py skirmish-picker`); rungs are listed easy to hard by the bot's median months left on seeds 1-5.
The rungs are the gated `-v2` versions (since 2026-11-06, SDK parity G2): their build menu refuses what the game's own
menu hides (the hunter's post on every skirmish map), so an agent cannot do what a human cannot. The v1 tasks stay
frozen for the guard. `tasks/skirmish-ai-real-v3` adds the unit commands, guilds and recruits of SDK level 2 (not a
rung yet).

| Task | Status | Lord | Bot months left, seeds 1-5 | Seeds won | Naive | Nop | Bot |
|---|---|---|---|---|---|---|---|
| skirmish-pig-real-v2 | admitted | the Pig | 12.625, 12.5625, 12.625, 12.5, 12.625 | 5/5 | 0 | 0 | swordsman rush |
| skirmish-ai-real-v2 | admitted | the Rat | 12.375, 12.375, 12.3125, 12.375, 12.375 | 5/5 | 1.5625 | 0 | swordsman rush |
| skirmish-snake-real-v2 | admitted | the Snake | 11.875, 11.8125, 12.125, 12.375, 12.125 | 5/5 | 0 | 0 | swordsman rush |
| skirmish-saladin-real-v2 | admitted | Saladin | 11.9375, 12.0, 11.9375, 12.0, 0 | 4/5 | 9.375 | 0 | swordsman rush |
| skirmish-wolf-real-v2 | admitted | the Wolf | 12.1875, 11.9375, 12.0, 11.875, 11.875 | 5/5 | 0 | 0 | massed assassins from tick ~2240, found by `tools/rl_search.py` |
| tasks-dev/skirmish-caliph-real-v2 | not admitted | the Caliph | 0 (9 bot variants on seed 1) | 0/1 tried | - | - | none found: rush, assassins, lord joins, gathered counter-attacks all lose |

What this says: the first four lords fall to the same mercenary rush in about 4,300-4,900 ticks, so these rungs
separate "can execute a rush" from "cannot" but not finer skill. The Wolf (crossbowmen and armoured swordsmen early)
beats every hand-written variant; the reference bot came from the tuning search (10 generations x 24 games on training
seeds, 2026-11-06): its averaged settings lost all of seeds 1-5, but 8 of the 10 best single candidates won all five,
and the most consistent one is the reference. The Caliph (17 Arabian archers and fire throwers by tick 1600) is where a scripted reference stops winning, and
it becomes a rung only once some bot wins it reliably. The Snake and the Caliph start east of you, the others west.

## Trail ladder

The game's own Crusader Trail missions in order, each a dev task (`tasks-dev/trail-N-v2`, the gated version; v1 is
frozen) scored on how fast you win
(`mission_months_left`: months left of 24 when the game ends the mission as won; 0 for a loss, no win, or your lord's
death). Missions 4-8 start from saves made 251 ticks into the mission, started by its trail index
(`/root/trail_pick.py` + `tools/trail_unlock.py`). Same admission rule as the skirmish ladder
(`python3 tools/ladder_check.py --trail`); the reference bots are `tools/rl_bot.py` with fixed settings.

| Mission | Status | Enemy | Bot months left, seeds 1-5 | Seeds won | Naive | Nop | Bot |
|---|---|---|---|---|---|---|---|
| trail-1-v2 Arrival | admitted | Sultan Abdul | 16.845, 16.9575, 16.7737, 16.695, 16.5975 | 5/5 | 12.7837 | 0 | 20 assassins from tick 2000 |
| trail-2-v2 Setting Out | admitted | Caliph "The Scorpion" | 17.3287, 16.8337, 17.2125, 17.0063, 17.3362 | 5/5 | 14.9887 | 0 | swordsman rush |
| trail-3-v2 This Dusty Land | not admitted | two Caliphs (Lionheart is your ally) | 0 on seed 1 | 0/1 tried | - | - | rushes lose |
| trail-4-v2 An Old Friend | admitted | the Pig | 19.0275, 19.0388, 18.825, 19.1062, 19.0275 | 5/5 | 0 | 0 | assassin rush |
| trail-5-v2 The Arabian Adventure | not admitted | three Snakes | 0 on seed 1 | 0/1 tried | - | - | rushes and massed attacks lose |
| trail-6-v2 The Endless Desert | admitted | the Wolf (Lionheart is your ally) | 10.1925, 9.5062, 11.655, 10.6687, 11.7037 | 5/5 | 0 | 0 | assassin rush |
| trail-7-v2 Greek Fire | not admitted | two Caliphs | 0 on seed 1 | 0/1 tried | - | - | rushes and massed attacks lose |
| trail-8-v2 Sands of Time | not admitted | four Rats | 0 on seed 1 | 0/1 tried | - | - | rushes and massed attacks lose |
| trail-22 Red Beak | not admitted | Caliph "The Scorpion" | - | - | - | - | partial-credit demo, no bot has won |

What this says: every one-enemy mission tried so far has a reliable scripted win, and every mission with two or more
enemy lords beats every scripted bot tried, so those are where the trail ladder gets hard; they become rungs once a bot
wins them reliably.

## Learning experiment

Can the `skirmish_win` reward be learned, and does it transfer to seeds never trained on? A 10-parameter scripted bot
(`tools/rl_bot.py --params`: attack timing, muster size, order interval, unit mix, hovels, home guard, gold reserve,
lord joins, tax) was tuned on skirmish-saladin-real (the rung where the reference rush loses one of seeds 1-5) by a
simple evolution strategy (`tools/rl_search.py search`: 13 generations x 8 candidates x 2 fresh training seeds; the
elite is the best quarter among candidates that scored). Every episode is a full live game scored by the verifier's
own `score()`; training seeds are drawn from 1000..2^31 and never overlap the held-out `TEST_SEEDS` (1..100).
Then the starting parameters and the final mean were each played on the same 20 TEST_SEEDS
(`tools/rl_search.py eval`, report: `tools/rl_report.py DIR`).

- Training: 208 episodes on 26 seeds, 0 errors, about 1h50 of wall time with 3 games in parallel (3.5 h of game time).
  Win rate per generation, which is noisy because each generation plays only 2 seeds: 44%, 31%, 31%, 44%, 69%, 69%,
  44%, 81%, 50%, 88%, 56%, 56%, 75%.
- What was learned: attack later and in bigger groups (`go` 400 -> 1086 ticks, `muster` 1 -> 2), re-issue orders
  more often (`every` 200 -> 142), keep 2 soldiers home and 27 gold back, build 2 hovels instead of 4. The unit mix
  stayed swordsmen.
- Held-out:

  `HELDOUT initial 5.30±6.02 best 9.27±3.18 diff 3.97 [0.37, 7.56] on 20 TEST_SEEDS (wins 9/20 -> 18/20); 40 eval rows`

Verdict: a positive but modest result. The tuned bot wins twice as often on unseen seeds, and the paired 95% interval
on the gain excludes 0. All of the gain is reliability. When the initial rush wins, it wins faster (median 11.875
months left, against 10.25 for the tuned bot): the search traded speed for not losing. So the reward is learnable
from training seeds and transfers, even with a crude optimiser and about 200 games. The interval is wide, though, and
20 seeds cannot resolve differences much below about half a month.

## Bring your own game files

The game is not in this repo or in any image we publish, and it never will be. To build the real image
you need your own copy of Stronghold Crusader 1.41 HD (the Steam build; `Stronghold Crusader.exe` sha256
`3bb0a8c1e72331b3a30a5aa93ed94beca0081b476b04c1960e26d5b45387ac5a`) in `/root/games/crusader`, and the
UCP3 3.0.7 release zip (`UCP3-3.0.7-77c6accf14.zip`, sha256
`a979816e4475e054b46b2f2793ef6a2109cfd03bf650e58e2b2f764804a8c105`, from the UnofficialCrusaderPatch3
GitHub releases) unzipped in `/root/ucp3/x`. Check them before building:

```sh
sh scripts/check-game-files.sh /root/games/crusader /root/ucp3/UCP3-3.0.7-77c6accf14.zip   # GAME-FILES OK (UCP3 OK)
```

`build-real-image.sh` runs the same check and refuses other builds; every run's start record pins the exe
and UCP3 hashes again, and the verifier rejects a mismatch. The image it builds is private: never push it.

## Licenses and trademarks

- **UCP3 license check.** UnofficialCrusaderPatch3 is GPL-3.0 (its GitHub repo, checked 2026-10-29). We do
  not redistribute UCP3: you download the release yourself. Our module `bridge/ucp3/bench-bridge-0.1.0` is
  a Lua module that UCP3 loads and that patches the game through UCP3's API, so treat it as a work based on
  UCP3: if you redistribute the module, do it under GPL-3.0-compatible terms (GPL-3.0-or-later is the
  simple choice). The rest of the repo (SDK, bridge server, verifier, tasks) talks to the module only
  over memory reads and HTTP. Choosing the repo's own license is still open (no LICENSE file yet).
- **Trademark.** "Stronghold" and "Stronghold Crusader" are trademarks of FireFly Studios. Crusader-Bench
  is an unofficial benchmark, not affiliated with or endorsed by FireFly; the dataset name only describes
  which game it runs on. If it is published, a neutral name (e.g. "castle-econ-bench") with "runs on
  Stronghold Crusader" in the description avoids implying endorsement.

Real runs are complete by construction: after the agent stops, a `[[verifier.collect]]` hook plays the
game out to the horizon with no commands and signs an end entry; the verifier rejects logs without it,
and checks the start record's exe, UCP3, module, scenario and save hashes. The real task's log key is
generated fresh by every `build-real-image.sh` run (gitignored `log.key` files); the dev tasks still
carry fixed keys in their `tests/expected.json` and compose files.
