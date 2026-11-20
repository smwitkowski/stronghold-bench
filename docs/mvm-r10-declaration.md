# R10 declaration: std-v2 model pilot

Draft before play. Code SHA: **[pending]**. Codex CLI version: **[pending]**. Smoke results: **[pending]**. Smoke fixes and their commits: **[pending]**. The supervisor runs preflight, smokes, games and replays; record smoke results and any fixes.

## Rules and reference

`mvm-ltn-std-v2` retains std-v1's 3,000 starting gold, 4,800 peace ticks, 24,000-tick cap and wall interface. It adds the opt-in lord-health cap rule, sets `draw_at_cap` false, and adds economy view version 2 and the neutral task line below. A lord death decides before the cap rule: one dead loses, both dead draw. At or after the cap with both alive, compare each lord's current health divided by its own starting health. A difference **strictly greater** than 5 percentage points of full health wins; equality, including exactly 5 points, is a draw. Comparisons use integer arithmetic. Older scenarios retain their existing rules.

The new reference explains: “At the tick cap, the side whose lord has more health left, as a share of its starting health, wins if the difference is more than 5 percentage points of full health; otherwise the match is a draw.” Immediately after the win and cap sentences it adds verbatim:

> You may build an economy, fortifications including walls, and armies. Choose how to win under the stated rules.

The reference also states the camera constraint: attack and attack_building targets are checked against the attacking player's camera view at the start of turn resolution, after its look calls; targets outside that view are refused. This is an interface constraint on multi-front play, not a strategy instruction. `mvm-ltn-std-v2-smoke` differs only in its 10,200-tick budget and is for smokes only.

Before play recompute the R8 cap table using the absolute lord-health band and identify changed historical results; the default relative band remains available for reproducing the original analysis.

## Preflight and schedule

Use image `crusader-base:r9`. Run `r10-smoke.json` (seed 4: rush3_g0 vs hybrid on smoke, castle2 vs rush on std-v2) and `r10-msmoke.json` (seed 4: Sol vs Luna on smoke) first. Check peace refusals and the cap tiebreak in scripted smoke. Verify and strictly replay every smoke with telemetry. List fixes before declared games above with their commits.

The declared `tools/schedules/r10-pilot.json` has exactly 12 games: Sol (`llm:codex/gpt-6.1-sol`) vs Luna (`llm:codex/gpt-6-luna`) and Sol vs Terra (`llm:codex/gpt-6.1-terra`), seeds 1, 2 and 3, each in both seat orders. `r10-pilot-a.json` and `r10-pilot-b.json` split those games into two six-game lanes. Run two league lanes with `--jobs 2` each and the relay with `--jobs 4`; set `CODEX_RELAY_TIMEOUT=280`, `MVM_LLM_HTTP_TIMEOUT=300`, `MVM_LLM_RETRIES=3`. Stop after the declared 12 regardless of results. Pause on any integrity failure or more than 5% lost turns in a seat. Verify every game log and strictly replay every game with telemetry before counting it.

Record each Codex response's `cli_version`, `requested_model`, `requested_reasoning`, `config_reasoning`, `served_model`, and `served_reasoning`; missing values are null. These are **models as Codex runs them**: the relay flattens message roles into text (`tools/codex_relay.py:36–52`) and does not forward temperature in its Codex invocation (`tools/codex_relay.py:102–107`). The seat rebuilds context each turn and carries a memory note capped at 600 characters (`tools/mvm_llm_bot.py:344–347, 375`); Codex also applies its own agent prompt (`tools/codex_relay.py:8–12`). These wrapper limits apply to every results table.

## Reporting and limits

For each game report outcome separately as lord kill, lord-health decision or draw, with tick and winning policy. For each side at ticks 4,800, 14,400 and the end, report population, economy buildings, military buildings, military units, gold, wall tiles, whether the keep is enclosed, execution refusals so far (from the per-match log), and each seat's total submission and execution refusals (from results.jsonl; submission refusals carry no tick), first accepted attack tick and first damage-taken tick. Report totals by pairing and by seat, separately for lord kills, lord-health decisions and draws. Use `tools/mvm_r10_report.py` with results, telemetry and per-match logs.

This is pilot evidence. There is no sign test with fewer than eight pairs and no anchor-calibrated rating. rush2, hybrid (`castle_assault`) and castle2 remain frozen diagnostic opponents. rush, assault and rush3 are not used for calibration because of their documented bugs.
