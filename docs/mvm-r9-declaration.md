# R9 declaration: score and rush3 follow-ups

Draft before play. The supervisor runs all games and replays. Run at most five game containers at once. Verify every game and replay it strictly with telemetry before counting it. Use `crusader-base:r6` and `--jobs 2` for the scheduled games.

## Part 1: Skirmish score at the cap

Replay the 34 std-v1 games that reached the 24,000-tick cap with strict comparison, telemetry and the read-only skirmish-score readout for both players. The readout must not issue a game command. Add the score to the R8 cap table and compare the score-rule winner with the lord-health winner game by game. If the score cannot be read, say why and stop this part. This is analysis only: rated play does not change, and adopting a tiebreak requires a later declaration.

## Part 2: Guard sweep and family matches

rush3 has a `GUARD` parameter, with the existing policy fixed at 8. The variants `rush3_g0` and `rush3_g16` set it to 0 and 16 respectively. The offline differential check compares the parameterized guard-8 rush3 with the original rush3 over scripted peace, guard selection, threat, guard-away, loss and top-up, and unreachable-keep arrival sequences; recorded orders and looks must match. This is evidence of equivalence for those sequences, not a claim about every possible game state.

Run `r9-smoke` from `tools/schedules/r9-smoke.json` first. It puts each variant in seat 1 against hybrid (`castle_assault`) on seed 4, which is not a test seed. The smoke passes only if both conditions hold:

- For `rush3_g0`, every post-peace debug line shows `guard=0`, and its first `attack_wall` occurs in its first arrival turn with the keep unreachable or the next turn.
- For `rush3_g16`, telemetry shows at least 16 of its own swordsmen within 12 Manhattan tiles of its lord at ticks 6,000 and 8,000 while the lord lives.

The smoke is a debug run. Fixes are allowed before declared games, and each fix must be listed with its commit. Once `r9-guard` starts, the bots are frozen.

Run `r9-guard` from `tools/schedules/r9-guard.json`: each of `rush3_g0` and `rush3_g16` against hybrid on seeds 1–3 in both seat orders, 12 games. Run `r9-family` from `tools/schedules/r9-family.json`: rush3 against each of rush and rush2 on seeds 1–3 in both seat orders, 12 games. Both schedules use `mvm-ltn-std-v1`.

Report wins, draws and losses as `hybrid vs rush3_g0 X/6` and `hybrid vs rush3_g16 X/6`, with results per seat beside R8's guard-8 result (3/6, wins follow seat). State whether guard size changes the seat effect. Also report `rush3 vs rush X/6` and `rush3 vs rush2 X/6`, with wins, draws and losses, and say whether rush3's lead holds against its own family.

Combine the 118 rows in `logs/r8/ladder.jsonl` with both 12-game results into `logs/r9/ladder.jsonl`. Refit with `mvm_league.py rate --anchor castle2`, keeping `rush3_g0` and `rush3_g16` as separate policies and castle2 anchored at 1000.

## Smoke result

To be recorded by the supervisor before `r9-guard` starts, including the result and any fixes with their commits.
