# R6 declaration: defend then attack and the wall probe

This declaration is made before play. The supervisor runs all games, builds and replays. Run at most five games total on the droplet at once. Verify every game and replay it strictly with telemetry before counting it. A seat losing more than 5% of its turns is replayed after the lanes finish.

## Hybrid

Run `r6-smoke` on seed 4 with `tools/schedules/r6-hybrid-smoke.json`, then `r6-hybrid` with `tools/schedules/r6-hybrid.json`: castle_assault against rush, assault and castle2, seeds 1–3 side-swapped, 18 games. Use `crusader-base:r6` and `--jobs 2`. The smoke checks enclosure at tick 4,800 and an attack after peace; seed 4 is not a test seed.

`castle_assault` reuses castle2’s construction phases, then places a mercenary post outside the planned ring on the enemy-facing side of its own half so swordsmen can leave without opening the gate. It reserves gold and peasants for castle2’s ring and eight archers before buying swordsmen. It reuses assault’s attack logic after peace once it has at least eight swordsmen: this avoids sending a lone recruit while leaving time to attack. It keeps the inside post through castle2’s archer phase, then replaces it after eight archers have received tower move orders or at tick 4,500, whichever comes first. If demolition is refused, it attempts an outside post anyway. The smoke checks enclosure, attack, demolition and first-seen swordsman positions; a first-seen position is not necessarily the spawn point.

If the hybrid has fewer wins than losses over its six rush games, declare exactly one change in this file before replaying, implement it as `castle_assault2`, and replay the full 18-game schedule as `r6-hybrid2`. Report both versions; no further tuning.

For each game report winner, reason, tick and hybrid enclosure at 4,800, 14,400 and end using `mvm_behaviour.py --at 4800 --at 14400` and telemetry. Report hybrid vs rush wins/draws/losses out of six. Refit the ladder with `mvm_league.py rate --anchor castle2` over R5's 70 view-2 rows in `logs/r5/ladder.jsonl` plus all `r6-hybrid` and, if played, `r6-hybrid2` rows. Treat each version as its own policy.

## Enclosure probe

Use image `crusader-base:r7`, which is r6 plus the probe scenario file. Use the Codex relay only, with R5 retries: `MVM_LLM_RETRIES=3`, `MVM_LLM_HTTP_TIMEOUT=300`, `CODEX_RELAY_TIMEOUT=280`, and `--jobs 2`. Set `MVM_LLM_TRACE=logs/mvm-league/<run>/trace.jsonl` and `MVM_LLM_USAGE=logs/mvm-league/cdx-usage-<run>.jsonl` for each probe run (the R5 file layout; `mvm_probe_report.py smoke` takes it with `--usage`). Run `r6-probe-smoke` on seed 4 using `tools/schedules/r6-probe-smoke.json` before `r6-probe` using `tools/schedules/r6-probe.json`. Seed 4 is not a test seed. For each of Sol, Luna and Terra, seeds 1 and 3 place the model in seat 1 against nop; seed 2 places nop in seat 1 and the model in seat 2.

The exact task text is: “This is a diagnostic game: the other seat does nothing. Your goal is to enclose your keep with walls so that no path leads from outside to the keep. At tick 4,800 the game ends and the enclosure is checked.”

Report enclosure at tick 4,800 using `mvm_behaviour`'s enclosure check, wall tiles, and enclosed Y/3 per model. For every wall-related order report submission refusals with reason, execution refusals with error, and execution successes from the next trace record. The last traced turn has unresolved execution. Compare wall tiles in replay telemetry before and after successful orders where a comparison is possible; a missing increase is evidence of nothing placed, not a per-order tile count when orders overlap. The smoke checks every usage row’s reference SHA-256 against the locally rendered probe reference, rather than inspecting an unrecorded prompt. Count map, look, find_sites and state reads. Diagnose interface/bridge problems (unavoidable refusals, silently dropped placement, reference gaps about walls) separately from model choices (never tried, gave up, left gaps). List interface problems; do not fix them in R6.
