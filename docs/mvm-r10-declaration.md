# R10 declaration: std-v2 model pilot

Declared before play on 2026-11-20. Code SHA: **cc6b071** (image `crusader-base:r9` = 5ee7a03fa2ac, rollback tag `1.41-pre-r9` = r8 = 4328fbacb34d). Codex CLI version: **codex-cli 0.160.0** on the supervisor's Mac; no reasoning effort is requested, so Codex uses its config default (`medium`); the relay runs `--jobs 4` with `CODEX_RELAY_TIMEOUT=280`, behind a reverse ssh tunnel.

Preflight results on r9: `scripts/reproduce.sh` GUARD PASS 24/24 identical; old games replay the same on r9 (one std-v1 bot game, one cdx-std model game, one r9-guard game); `verify --run cdx-std` LOGS VERIFIED 18.

Smoke results (seed 4, all logs verified, all strictly replayed REPLAY-SAME with telemetry):

- rush3_g0 vs castle_assault on `mvm-ltn-std-v2-smoke`: castle_assault wins on lord health at tick 10,200 (lords 77.5% vs 100% of starting health). rush3_g0 had 22 attack submissions refused for peace time before tick 4,800.
- castle2 vs rush on `mvm-ltn-std-v2`: draw at tick 24,000 under the lord-health rule (both lords 100%). rush had 22 peace-time attack refusals.
- Sol (seat 1) vs Luna on `mvm-ltn-std-v2-smoke`: draw at tick 10,200 (Sol's lord 99.96%, Luna's 100%: inside the 5-point band). 0 lost turns in either seat (0/177). Both seats used reference version 1d19064f6366, which contains the neutral line, the cap sentence and the camera note. Every one of 284 Codex responses recorded cli `codex-cli 0.160.0`, requested = served model, requested reasoning null, config and served reasoning `medium`.

Smoke fixes: **cc6b071** (`tools/mvm_r10_report.py`): the smoke showed the report's refused-orders count held only execution refusals; submission refusals (for example peace time) never reach the per-match log. The column is now execution refusals so far, plus each seat's submission and execution refusal totals from results.jsonl. No game code or scenario changed after the smokes.

## Rules and reference

`mvm-ltn-std-v2` retains std-v1's 3,000 starting gold, 4,800 peace ticks and 24,000-tick cap. It adds the opt-in lord-health cap rule, sets `draw_at_cap` false, switches on wall interface v2 (`mvm.view_version: 2`), and adds the neutral task line below. Model seats use economy view 2 (the seat's `MVM_LLM_VIEW`, default 2). A lord death decides before the cap rule: one dead loses, both dead draw. At or after the cap with both alive, compare each lord's current health divided by its own starting health. A difference **strictly greater** than 5 percentage points of full health wins; equality, including exactly 5 points, is a draw. Comparisons use integer arithmetic. Older scenarios retain their existing rules.

The new reference explains: “At the tick cap, the side whose lord has more health left, as a share of its starting health, wins if the difference is more than 5 percentage points of full health; otherwise the match is a draw.” Immediately after the win and cap sentences it adds verbatim:

> You may build an economy, fortifications including walls, and armies. Choose how to win under the stated rules.

The reference also states the camera constraint: attack and attack_building targets are checked against the attacking player's camera view at the start of turn resolution, after its look calls; targets outside that view are refused. This is an interface constraint on multi-front play, not a strategy instruction. `mvm-ltn-std-v2-smoke` differs only in its 10,200-tick budget and is for smokes only.

Before play recompute the R8 cap table using the absolute lord-health band and identify changed historical results; the default relative band remains available for reproducing the original analysis.

## Preflight and schedule

Use image `crusader-base:r9`. Run `r10-smoke.json` (seed 4: rush3_g0 vs the hybrid `castle_assault` on smoke, castle2 vs rush on std-v2) and `r10-msmoke.json` (seed 4: Sol vs Luna on smoke) first. Check peace refusals and the cap tiebreak in scripted smoke. Verify and strictly replay every smoke with telemetry. List fixes before declared games above with their commits.

The declared `tools/schedules/r10-pilot.json` has exactly 12 games: Sol (`llm:codex/gpt-6.1-sol`) vs Luna (`llm:codex/gpt-6-luna`) and Sol vs Terra (`llm:codex/gpt-6.1-terra`), seeds 1, 2 and 3, each in both seat orders. `r10-pilot-a.json` and `r10-pilot-b.json` split those games into two six-game lanes. Run two league lanes with `--jobs 2` each and the relay with `--jobs 4`; set `CODEX_RELAY_TIMEOUT=280`, `MVM_LLM_HTTP_TIMEOUT=300`, `MVM_LLM_RETRIES=3`. Stop after the declared 12 regardless of results. Pause on any integrity failure or more than 5% lost turns in a seat. Verify every game log and strictly replay every game with telemetry before counting it.

Record each Codex response's `cli_version`, `requested_model`, `requested_reasoning`, `config_reasoning`, `served_model`, and `served_reasoning`; missing values are null. These are **models as Codex runs them**: the relay flattens message roles into text (`tools/codex_relay.py:36–52`) and does not forward temperature in its Codex invocation (`tools/codex_relay.py:102–107`). The seat rebuilds context each turn and carries a memory note capped at 600 characters (`tools/mvm_llm_bot.py:344–347, 375`); Codex also applies its own agent prompt (`tools/codex_relay.py:8–12`). These wrapper limits apply to every results table.

## Reporting and limits

For each game report outcome separately as lord kill, lord-health decision or draw, with tick and winning policy. For each side at ticks 4,800, 14,400 and the end, report population, economy buildings, military buildings, military units, gold, wall tiles, whether the keep is enclosed, execution refusals so far (from the per-match log), and each seat's total submission and execution refusals (from results.jsonl; submission refusals carry no tick), first accepted attack tick and first damage-taken tick. Report totals by pairing and by seat, separately for lord kills, lord-health decisions and draws. Use `tools/mvm_r10_report.py` with results, telemetry and per-match logs.

This is pilot evidence. There is no sign test with fewer than eight pairs and no anchor-calibrated rating. rush2, hybrid (`castle_assault`) and castle2 remain frozen diagnostic opponents. rush, assault and rush3 are not used for calibration because of their documented bugs.
