# R8 declaration: rush3 and tiebreak analysis

Draft before play. The supervisor runs all games, builds and replays. Run at most five game containers at once. Verify every game and replay it strictly with telemetry before counting it.

## Part A: rush3

Use `crusader-base:r6` and run `r8-smoke` with `tools/schedules/r8-smoke.json` before `r8-rush3` with `tools/schedules/r8-rush3.json`. The smoke is rush3 in seat 1 against hybrid (`castle_assault`) and castle2 on seed 4, which is not a test seed. The 18-game schedule is hybrid, castle2 and assault each against rush3 on seeds 1–3, side-swapped, on `mvm-ltn-std-v1`. Run the rated schedule with `--jobs 2`.

Before peace ends, rush3 uses rush2's rush. After peace, it selects the eight swordsmen nearest its own lord as a persistent guard, breaking ties by ID. It replaces losses only with swordsmen within 15 Manhattan tiles of the lord. Guards do not march: they attack the nearest visible enemy within 20 Manhattan tiles of the lord, return to the lord if their median is more than six Manhattan tiles away, or hold position.

When a threat is visible near its own lord, rush3 prioritizes the guard attack, leaves the camera on its own lord, and skips a new marching attack on the enemy lord that turn while still allowing marching moves and wall attacks.

All other swordsmen form the marching army and use rush2's staging, wall selection, wall-wait and lord-attack rules. If the keep is unreachable and the army is within four Manhattan tiles of staging or within rush2's NEAR distance of the enemy lord, it attacks a visible eligible wall immediately, without the stall wait. If the keep is reachable, it attacks the enemy lord as rush2 does.

The smoke passes only if both conditions hold: the debug log shows rush3's first `attack_wall` in the same turn as, or the turn after, its first `arrived` turn with the keep unreachable, in at least one of the two smoke games; and in both games, at ticks 6,000 and 8,000, at least eight rush3 swordsmen are within 12 tiles of the living lord. The smoke is a debug run: defects it shows may be fixed before rated play starts, with each fix recorded with its commit. Once `r8-rush3` starts, rush3 is frozen.

Report hybrid vs rush3 X/6, castle2 vs rush3 X/6, and rush3 vs assault X/6, each with wins, draws and losses. Refit the std-v1 ladder with `mvm_league.py rate --anchor castle2` using the 100 rows in `logs/r7/ladder.jsonl` plus all 18 scheduled rows; castle2 remains anchored at 1000. Report hybrid wall tiles at tick 4,800 and at the end for every hybrid game using `mvm_behaviour.py --at 4800`, and whether the count drops in at least one game (Y/N).

## Part B: Tiebreak analysis at the cap

Tiebreak analysis at the cap: analysis only from existing telemetry; nothing in rated play changes; adopting a rule is a later declaration.

Smoke result, recorded before `r8-rush3`: `r8-smoke` at `4978218` passed with no fixes. In both games rush3 ordered its
first `attack_wall` in its `arrived` turn (tick 9,000 against the hybrid, 8,976 against castle2), and 11 and 8 rush3
swordsmen were within 12 telemetry tiles of its lord at ticks 6,000 and 8,000 in both games. Both games were verified
and replayed `REPLAY-SAME`; rush3 won both (seed 4 is not a test seed and does not count). The 18 games run at the
commit that adds this paragraph.
