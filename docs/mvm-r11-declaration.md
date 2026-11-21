# R11 declaration: Terra–Sol test (DRAFT)

Draft for supervisor finalization before play. Code SHA: **<CODE-SHA>**. R10 pilot audit outcome: **<AUDIT-OUTCOME>**. The supervisor must finalize these fields before the declared games.

## Rules and reference

Use `mvm-ltn-std-v2` and image `crusader-base:r9`. The scenario has 3,000 starting gold, 4,800 peace ticks and a 24,000-tick cap. Lord death decides before the cap rule. At the cap, the side with the greater fraction of its starting lord health wins only if the difference is strictly greater than 5 percentage points; otherwise the game is a draw. Wall interface v2 and model economy view 2 apply. The reference includes the neutral task line and the camera constraint described in the R10 declaration.

## Preflight and schedule

Audit the 12 R10 pilot games before play and record the outcome above. The supervisor verifies game logs with the signing key and strictly replays every R11 game with telemetry; every game must report `REPLAY-SAME` before it is counted.

The declared `tools/schedules/r11-ts.json` has exactly 16 games: Sol (`llm:codex/gpt-6.1-sol`) versus Terra (`llm:codex/gpt-6.1-terra`), seeds 4 through 11, each in both seat orders. `r11-ts-a.json` contains seeds 4–7 and `r11-ts-b.json` contains seeds 8–11. Stop after exactly eight complete seed pairs regardless of the results. Pause on any integrity failure or if more than 5% of turns are lost in a seat. Re-run a lost game on the same seed and seats and disclose the re-run.

Use `codex-cli 0.160.0`, reasoning `medium` from config, and relay `--jobs 4` with `CODEX_RELAY_TIMEOUT=280`. Set `MVM_LLM_HTTP_TIMEOUT=300` and `MVM_LLM_RETRIES=3`. Record each call's `cli_version`, `requested_model`, `requested_reasoning`, `config_reasoning`, `served_model`, and `served_reasoning`; missing values are null. The relay flattens message roles into one prompt, does not forward temperature, and Codex adds its own agent prompt. At most `--jobs` calls run at once, each call times out after `CODEX_RELAY_TIMEOUT` seconds, and request bodies are capped at 2 MB. The seat rebuilds context each turn and carries a memory note of at most 600 characters.

## Reporting and limits

The primary endpoint is Terra's score in each side-swapped seed pair: one point for a win, half a point for a draw, and zero for a loss, summed over the two games. A pair score above 1 favours Terra, below 1 favours Sol, and exactly 1 is a tie. Drop tied pairs and apply an exact two-sided sign test to the remaining pairs at alpha 0.05. Report the number of non-tied pairs, positive and negative pairs, p-value, and whether Terra or Sol is separated or the models are not separated.

Separately report lord kills, lord-health decisions, draws, wins by winner's seat and by model, and the R10 checkpoint side measures at ticks 4,800, 14,400 and game end. These are models as run through the wrapper described above; this test is not an anchor-calibrated rating.
