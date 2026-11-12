# Full-game head-to-head program

Goal: the model-vs-model head-to-head becomes a proper Stronghold Crusader benchmark, not a rush mini-game. Both
seats can do in a referee match everything a human player can do in a 1v1 skirmish (castles, siege, economy
controls), the LLM seat is offered all of it with a neutral game reference instead of strategy advice, and a fresh
Haiku 5.5 vs GPT-6 Luna run shows what models do with the whole game.

Why (user, 2026-11-10): across 12 LLM matches no model built a wall or a tower. The cause is the harness, not the
models: 25 of the SDK's 59 commands are player-1 only and the referee refuses them for both seats; the scenarios run
at `sdk_level` 2; the LLM seat (`tools/mvm_llm_bot.py`) offers 11 hand-picked tools and a primer that steers toward
the lord rush. Memory: `.ultragoal/memory/project-model-vs-model.md`, `project-match-understanding.md`.

The program is three headless goals, run one at a time in the main checkout. A manager goal launches each one, reads
its archive and rewrites the next brief from what it found.

## Program map
| # | Goal slug | Deliverable | Depth | Why it is its own goal |
|---|---|---|---|---|
| F1 | mvm-castle-two-seat | Castle defences for seat 2 in referee mode (walls, wall stairs, delete_wall, towers, gatehouses and their gates, drawbridge, moats, pitch, oil, killing pits, braziers, dogs, stances), new scenario versions at the level both seats support, and a scripted walls-and-towers turtle vs the rush bot | deep 60 | The risky unknown: player-1-only commands go through the human's on-screen interface or player-1 memory. Its findings (how hard each command is for seat 2) rewrite F2. |
| F2 | mvm-siege-economy-two-seat | Siege engines (build, man, unman, ammo, cow, ladders), tunnels, economy controls (workshop product, building on/off, food toggles), building_info and report for seat 2; scenarios raised again | deep 60 | Same regime as F1 but a different game subsystem; F1's per-command findings size it. |
| F3 | mvm-llm-full-seat | LLM seat with the full referee tool surface generated from the SDK, a neutral game reference instead of the strategy primer, then Haiku 5.5 vs GPT-6 Luna pairs (rush allowed and peace time) with traces, telemetry and reports | deep 60 | A different verification regime (LLM harness and model spend), and it needs F1-F2's final command list. |

All goals are sequential: F1 and F2 share `bridge/real_game.py`, `bridge/server.py`, bench-bridge and the droplet; F3
needs their command list.

## Shared context (every goal)
- **Start state:** the head-to-head work so far is on branch `mvm-new-map` (Love Thy Neighbour save
  `bench-mvm-ltn-v1`, scenarios `mvm-ltn-v1` and `mvm-ltn-peace-v1`, peace rule `mvm.peace_ticks`, map survey tool,
  telemetry and match reports). The manager merges it into main before F1 (the user armed this program on top of it).
- **Docs to read first:** `docs/mvm-match.md` (referee), `docs/mvm-ratings.md` (league, seat fairness, LLM results),
  `docs/mvm-match-reports.md` (telemetry and reports), `docs/re-findings-mvm.md` (player-2 commands: tagged sender,
  first-queued wins, never trust a tribe id), `docs/re-findings-defences.md`, `docs/re-findings-siege.md`,
  `docs/re-findings-economy.md`, `docs/re-findings-units.md`, and the memory index with facts, patterns and failures.
- **What "works for seat 2" means:** in a referee match, the command issued by player 2's token changes player 2's
  game state exactly as the same command does for player 1 (cost taken from player 2's stock, owner 2, the game's own
  refusals apply to player 2), and player 1's state is unchanged. Each command gets a live check in the real game on
  the droplet with a counterfactual (the same command for player 1, and a refused case), in `tools/mvm_smoke.py` or a
  new `tools/mvm_*_smoke.py`, printing `<NAME> PASS|FAIL`. A command the human performs through the on-screen
  interface needs a player-2 path through the game's command queue (tagged sender), never a UI click on player 1's
  screen.
- **Scenario versions:** never change a frozen scenario; raise the level in new versions (e.g. `mvm-ltn-v2`,
  `mvm-ltn-peace-v2`) so every old signed log still replays.
- **Repo conventions:** game commands only through the mailbox and the game's queue; in-frame writes, never host
  writes mid-frame; old task versions stay byte-identical (`scripts/reproduce.sh` prints `GUARD PASS`); referee
  matches replay (`tools/mvm_league.py replay` prints `REPLAY-SAME`).
- **Prime workers implement (user decision 2026-11-11, F2 and F3):** load the `prime-agent:prime-worker` skill first
  and run the implementation through prime-agent workers (gpt-6.1, high thinking), one named worker per goal
  (`mvm-siege-economy`, `mvm-llm-full-seat`) in its own worktree (`git worktree add ../stronghold-bench.prime-<name>
  -b prime/<name>`), never the main checkout. Workers write code and read disassembly (`ssh crusader-bench` read-only);
  they never run live games, `scripts/on-droplet.sh`, containers or `sc`, `peek8`, `g5walls`, and never get a secret
  (the OpenRouter key stays with Claude). Pass a real `gate_cmd` to `prime-worker wait` wherever an offline check
  exists. The Claude worker briefs them, reviews every diff, merges it into the goal's branch itself, runs every live
  check, the guard and LLM runs, and treats every number and SHA a worker reports as a claim to re-check. Stop the
  worker when the goal ends.
- **Droplet:** count every game container, including other sessions' `sc`, `peek8`, `g5walls`, against the 5-game
  limit (so at most 2 of ours). Container names of your own (`CRUSADER_CONTAINER`), never the default.
- **LLM spend:** only F3 spends, at most $10 in all (both models cost $0.10/$0.50 per M tokens, so expect well under), under the user's $25 total cap (about $10.23 spent before this
  program). Every run sets `MVM_LLM_BUDGET_USD`.
- **Docs:** be generous: every command made two-seat gets its findings, agent docs and memory in the same change.
- **Hard constraints:** never commit game files, the exe, UCP3, images or secrets; never touch /root/saves/user; never
  `git reset main`; `.ultragoal/` and `logs/` stay out of commits; no git remote; no droplet resize or paid service
  without asking; secrets only through `/Users/switkowski/bin/op-agent`; commit messages end with
  "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>".
- **Out of scope:** ally commands (a 1v1 has no allies), multi-player (3+) matches, Prime fan-out, rating runs.

## F1 brief: mvm-castle-two-seat
Deliver:
1. **Audit.** For every castle-defence command (`build_wall` incl. stairs and crenels, `delete_wall`, castle
   buildings placed with `build` incl. towers, gatehouses both orientations and drawbridge, `set_gate`,
   `plan_moat`/`dig_moat`/`fill_moat`, `light_pitch`, `oil_duty`/`pour_oil`, killing pits, braziers, dog cages,
   `set_stance`, `stop`, `patrol`, `disband`) record in `docs/re-findings-mvm.md` how it reaches the game today
   (raw tagged command, UI click, host write) and what player 2 needs. Table, one row per command.
2. **An early live slice:** `build_wall` and a lookout tower for player 2 in a referee match, live, with
   counterfactuals, before the rest.
3. **Make the rest work for seat 2**, each with a live smoke and counterfactual, castle basics first (walls, towers,
   gatehouses, stances), then gates, moats, pitch, oil, pits, braziers, dogs.
4. **Referee:** accept them for both seats; the own-half rule covers walls and moats; the order cap counts them as
   today; the per-player view shows enemy walls and towers inside the camera only.
5. **Scenarios** `mvm-ltn-v2`, `mvm-ltn-peace-v2` and `mvm-rush-v3` at the highest SDK level both seats now
   support (castle defences on), with `equal_start` and the peace rule as in v1.
6. **Defences matter, measured:** a scripted walls-and-towers turtle (stone walls around the keep, archers on
   towers) against the rush bot, side-swapped, 3 seeds, on `mvm-ltn-v2`; report who wins and when. If the turtle
   never holds, say so with the evidence; do not tune the game.
7. **Checks:** a side-swapped scripted pair on each new scenario verifies and replays `REPLAY-SAME`;
   `tools/mvm_league_check.py` and the offline checks pass; `GUARD PASS`.
End with findings, agent docs (be generous), memory, the work committed. If a command cannot be made to work for
seat 2 after 3 documented approaches, record it as refused for both seats with the reason and move on.

## F2 brief: mvm-siege-economy-two-seat
Rewritten by the manager from F1's archive (`.ultragoal/goals/archive/mvm-castle-two-seat.md`, PASS on the third
verifier) and `docs/re-findings-mvm.md` "F1 castle audit". Start from those, `tools/mvm_castle_smoke.py` (the smoke
pattern to copy) and `docs/re-findings-siege.md`, `docs/re-findings-economy.md`.

What F1 found that shapes this goal:
- **Every castle command worked for seat 2 by the player tag alone** (mailbox word 7). No UI click or host write into
  player 1's data was needed; the work was replacing player-1 assumptions in the bridge's own checks (owner bytes,
  stock, quarter-stone carry, team, the gate note in the player's record). Expect the same for siege and economy
  commands, and look for those assumptions first.
- **The verifier fails a smoke that does not assert every part of its claim** (F1's walls smoke built walls but did
  not measure whose stone was charged). For each command assert: owner = the seat, the cost from that seat's stock,
  the other seat's stock and units unchanged, and one refused case, on a turn where only one seat acts.
- **The castle bot lost 12 of 12 to the rush**, because its ring had gaps where buildings and rough ground broke it.
  Whether a real castle holds is still unknown, and it decides whether defences matter in this benchmark at all.
- Market buys need free stockpile room (build 3 stockpiles first). Stone 14 gold, iron 45, pitch 20 per unit.
- `crusader-base:1.41` was re-tagged from F1's image; F1's guard passed on it (`cas-guard-v3`).
- `pour_oil` stays refused for both seats, dog release works for neither (known gaps); mounted engines are this goal's.
- A resumed headless session must be given shell permission (`claude -p --resume <id> --allowedTools Bash Edit
  Write Read Grep Glob Agent`), or it cannot run checks.

Deliver:
1. **A castle that closes:** extend the `castle` bot (or a new `castle2`) to a closed ring: stone bought at the market
   for the whole perimeter (stockpiles first), a gatehouse in the gap, archers walked onto the towers by a path that
   is checked. Side-swapped against the rush bot on `mvm-ltn-v2`, seeds 1-3; report who wins and when. This comes
   first: it tells F3 whether defences are worth anything.
2. **Siege engines for seat 2**, each live with per-seat asserts as above: `build_siege` (catapult, trebuchet, fire
   ballista, battering ram, siege tower, portable shield, mangonel and ballista on towers), `man`, `unman`,
   `buy_ammo`, `throw_cow`, `set_ladder`; `dig_tunnel`.
3. **Economy controls and reports for seat 2:** `set_workshop_product`, `set_building_active`, `set_food_allowed`,
   `building_info`, `report` (reads only the seat's own buildings and numbers).
4. **Referee and scenarios:** accept them for both seats; own-half for siege tents and tunnel entrances; new scenario
   versions at the highest level both seats now support (e.g. `mvm-ltn-v3`, `mvm-ltn-peace-v3`, `mvm-rush-v4`); old
   ones byte-identical.
5. **A siege bot** that breaks a closed castle (rams or catapults on the gatehouse, then the lord), against the closed
   castle bot, side-swapped, seeds 1-3.
6. **Checks:** side-swapped scripted pairs on each new scenario verify and replay `REPLAY-SAME`; offline checks;
   `GUARD PASS` with the main image rebuilt from this goal's bridge; docs and memory.
Prime workers implement (Shared context): one worker named `mvm-siege-economy`. If a command cannot work for seat 2
after 3 documented approaches, record it as refused for both seats with the reason and move on.

## F3 brief: mvm-llm-full-seat
Rewritten by the manager from F1's and F2's archives (`.ultragoal/goals/archive/mvm-castle-two-seat.md` and
`mvm-siege-economy-two-seat.md`, both PASS). Start from those, `docs/re-findings-mvm.md` ("F1 castle audit", "F2 siege
and economy audit"), `docs/mvm-match.md` (the referee's command rules per scenario), `docs/mvm-ratings.md` (castle and
siege tables, the earlier LLM runs), `docs/mvm-match-reports.md` (telemetry, reports, traces) and
`tools/mvm_llm_bot.py`.

What F1 and F2 established:
- **Both seats now have the whole 1v1 game** on the newest scenarios `mvm-ltn-v3` (rush allowed),
  `mvm-ltn-peace-v3` (no attacks before tick 4800) and `mvm-rush-v4` (Inches Apart): castle defences (walls, stairs,
  towers, gatehouses, drawbridge, gates, moats, pitch, oil duty, killing pits, braziers, dog cages), siege engines and
  crews, ammo, ladders, tunnels, workshop products, building on/off, food toggles, building info and reports. Known gaps
  for both seats: pouring oil, releasing caged dogs. Use these scenarios (the `mvm.siege_economy` flag gates F2's
  commands; older scenarios are frozen).
- **Defences matter now:** a closed stone ring with a gatehouse and towers held against the rush bot in 6 of 6 games
  and against two firing catapults in 6 of 6; F1's ring with gaps lost 12 of 12. When both castles hold, the game goes
  to the 14,400-tick cap and the skirmish score decides (siege side won 5 of 6 on score). So the score rule decides
  many full-game matches: report what decided each LLM match.
- Practical facts a model needs (put them in the neutral reference, not as advice): the order cap (12 orders per
  200-tick turn, a wall line or moat drag is one order), market buys need free stockpile room, building costs, wall
  stone per tile, what each unit and engine does, peace time, own-half building, the win and score rules.
- Process lessons: resumed headless sessions need `--allowedTools Bash Edit Write Read Grep Glob Agent Skill`; a prime
  worker whose login expired must be restarted (`PA_KEEP_WORKTREE=1 prime-worker stop`, then `start`); prime-worker
  commits are exempt from the Claude Co-Authored-By rule (user decision 2026-11-12), Claude's own commits keep it; a
  rubric check must be able to see the field it reads (F2 lost turns to one that could never pass).

Deliver:
1. **Full tool surface:** the LLM seat's tools generated from the referee's own command list and the SDK docstrings
   for the scenario being played (every command both seats support there, with its real argument schema), nothing
   hand-picked; reads (`state`, `look`, `events`, `find_sites`, `building_info`, `report`, `ascii_map`) included. An
   offline check proves the tool list equals the referee's accepted commands for each of the three scenarios.
2. **Neutral game reference** replacing the strategy primer: rules, costs, what each building, unit, engine and
   defence does, the facts above; no advice on what to do, no `attack_enemy_lord` shortcut, no "30 swordsmen". The
   model must still be able to find and attack the enemy lord with the general tools (`look`, `attack`).
3. **Both models through the full surface:** a smoke where Haiku 5.5 (`anthropic/claude-haiku-5.5`) and GPT-6 Luna
   (`openai/gpt-6-luna`) each play a short match (`mvm-short-cap` or a few slices) on OpenRouter with tool calls
   accepted (GPT tool calling through Chat Completions with `tool_choice: auto`), cost recorded.
4. **Haiku 5.5 vs GPT-6 Luna**, side-swapped, seed 1, on `mvm-ltn-v3` and on `mvm-ltn-peace-v3`, traces on
   (`MVM_LLM_TRACE`), signed logs verified, every match replayed `REPLAY-SAME` with telemetry, a published report per
   match (`tools/mvm_report.py`).
5. **What the models did and why who won:** a write-up per match from the reports and traces: what each model built
   (walls, towers, engines, economy), whether it used castle or siege at all, and what decided the result (lord kill or
   score). A table of buildings and commands used per model across the four matches.
6. If the order cap visibly blocks castle building (orders refused for the cap), measure and report it; do not change
   the rule without the manager.
LLM spend at most $10 for this goal (`MVM_LLM_BUDGET_USD` on every run; the OpenRouter key only through
`scripts/with-or-key.sh`, never to the worker). Prime workers implement (Shared context): one worker named
`mvm-llm-full-seat`; live runs, LLM runs and reports stay with Claude.
