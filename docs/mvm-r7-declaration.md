# R7 declaration: rush2 and the wall probe

Draft before play. The supervisor runs all games, builds and replays. Run at most five games total on the droplet at once. Verify every game and replay it strictly with telemetry before counting it. A seat losing more than 5% of its turns is replayed after the lanes finish.

## Part A: rush2

The rush2 policy, smoke, and 12-game schedule are to be declared here before those games are played. The planned comparison is hybrid and castle2 against rush2, seeds 1–3, side-swapped, on `mvm-ltn-std-v1`. Report each policy's result out of six and refit the std-v1 ladder with rush2, anchored at castle2 = 1000.

## Part B: enclosure probe

Use `crusader-base:r8` with `mvm-wall-probe-v2`, which is identical to `mvm-wall-probe-v1` except for the added `mvm.view_version: 2` field. The v2 interface adds a map legend, renders walls as `#` instead of water, and reports the blocked tile and reason for wall-line refusals, including whether anything was placed. The diagnostic objective and 4,800-tick limit remain the same as R6. Frozen v1 scenarios and their references remain unchanged.

Use the Codex relay only, with R5 retries: `MVM_LLM_RETRIES=3`, `MVM_LLM_HTTP_TIMEOUT=300`, `CODEX_RELAY_TIMEOUT=280`, and `--jobs 2`. Set `MVM_LLM_TRACE=logs/mvm-league/<run>/trace.jsonl` and `MVM_LLM_USAGE=logs/mvm-league/cdx-usage-<run>.jsonl` for each run. Use a fresh relay token in the command environment only, caffeinate, and back off on HTTP 429.

Run `r7-probe-smoke` using `tools/schedules/r7-probe-smoke.json` before `r7-probe` using `tools/schedules/r7-probe.json`. The smoke uses Sol, seed 4, seat 1; seed 4 is not a test seed. The probe uses Luna on seeds 1–3 in seats 1, 2 and 1 respectively, and Sol on seed 1 in seat 1; the opponent is nop. Smoke-check the rendered reference and usage hashes with `mvm_probe_report.py smoke --scenario mvm-wall-probe-v2 --usage <ledger>`.

For each game report enclosure at tick 4,800, wall tiles, wall-related orders and their placed, not placed, or unknown status, refusal reasons and counts, and map, look, find_sites and state reads. Use telemetry and next-turn execution summaries; final-turn execution is unknown, and aggregate wall changes are not per-order proof when orders overlap. Compare Luna's enclosed Y/3 and refusal counts beside R6, and Sol's row beside R6. Separate interface failures from model choices.
