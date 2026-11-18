# R7 declaration: rush2 and the wall probe

Draft before play. The supervisor runs all games, builds and replays. Run at most five games total on the droplet at once. Verify every game and replay it strictly with telemetry before counting it. A seat losing more than 5% of its turns is replayed after the lanes finish.

## Part A: rush2

Use `crusader-base:r6` and run `r7-smoke` with `tools/schedules/r7-smoke.json` before `r7-rush2` with `tools/schedules/r7-rush2.json`. The smoke is rush2 vs castle2 on seed 4, which is not a test seed. The 12-game schedule is hybrid (`castle_assault`) and castle2 vs rush2 on seeds 1–3, side-swapped, on `mvm-ltn-std-v1`.

Declare rush2's decisions before play:

Before peace ends, behave like rush. After peace, while far from the enemy keep, move the army toward it.

(a) Flood-fill reachable terrain to select a staging tile near the enemy ring and move the army there.
(b) When stalled at a wall and the enemy lord is not losing health, attack the nearest visible non-compound enemy wall once, then wait until that tile falls or the give-up timeout expires.
(c) Look at the enemy lord's tile right before every attack order on him, so the bridge never refuses it for visibility.
(d) When the route is open, attack the enemy lord.

The smoke passes if the army's median distance from the enemy ring at the end is within 15 tiles and the enemy wall tile count at the end is lower than at tick 4,800. The smoke (seed 4) is a debug run: defects it shows may be fixed before the 12 games start, and each fix is recorded with its commit. Once `r7-rush2` starts, rush2 is not changed.

Smoke fixes, recorded before `r7-rush2`: `2e523ee` seeds the flood fill from every open tile within five tiles of the army when the army stands on a building (the first smoke staged in a one-tile pocket by its own keep); `1f6e873` counts the army as arrived within four tiles of the staging tile and then attacks a wall even when the lord is more than 25 tiles away (the second smoke re-staged forever 27 tiles from the lord). The third smoke, `r7-smoke3` at `01da0e0`, broke a castle2 wall tile and killed the lord. The 12 games run at the commit that adds this paragraph.

Report hybrid vs rush2 X/6 and castle2 vs rush2 X/6, each with wins, draws and losses. Refit the std-v1 ladder with `mvm_league.py rate --anchor castle2` using the 88 rows in `logs/r6/ladder.jsonl` plus all 12 scheduled rows; castle2 remains anchored at 1000.

## Part B: enclosure probe

Use `crusader-base:r8` with `mvm-wall-probe-v2`, which is identical to `mvm-wall-probe-v1` except for the added `mvm.view_version: 2` field. The v2 interface adds a map legend, renders walls as `#` instead of water, and reports the blocked tile and reason for wall-line refusals, including whether anything was placed. The diagnostic objective and 4,800-tick limit remain the same as R6. Frozen v1 scenarios and their references remain unchanged.

Use the Codex relay only, with R5 retries: `MVM_LLM_RETRIES=3`, `MVM_LLM_HTTP_TIMEOUT=300`, `CODEX_RELAY_TIMEOUT=280`, and `--jobs 2`. Set `MVM_LLM_TRACE=logs/mvm-league/<run>/trace.jsonl` and `MVM_LLM_USAGE=logs/mvm-league/cdx-usage-<run>.jsonl` for each run. Use a fresh relay token in the command environment only, caffeinate, and back off on HTTP 429.

Run `r7-probe-smoke` using `tools/schedules/r7-probe-smoke.json` before `r7-probe` using `tools/schedules/r7-probe.json`. The smoke uses Sol, seed 4, seat 1; seed 4 is not a test seed. The probe uses Luna on seeds 1–3 in seats 1, 2 and 1 respectively, and Sol on seed 1 in seat 1; the opponent is nop. Smoke-check the rendered reference and usage hashes with `mvm_probe_report.py smoke --scenario mvm-wall-probe-v2 --usage <ledger>`.

For each game report enclosure at tick 4,800, wall tiles, wall-related orders and their placed, not placed, or unknown status, refusal reasons and counts, and map, look, find_sites and state reads. Use telemetry and next-turn execution summaries; final-turn execution is unknown, and aggregate wall changes are not per-order proof when orders overlap. Compare Luna's enclosed Y/3 and refusal counts beside R6, and Sol's row beside R6. Separate interface failures from model choices.
