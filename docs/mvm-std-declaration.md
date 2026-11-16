# Standard format measurement declaration

For `mvm-ltn-std-v1`, measure the R2c behaviour fields at ticks 4,800 and 14,400 (the R2c cap, for a like-for-like comparison) and at the end: population, buildings by category, wall tiles, keep enclosed, and unspent gold. Also measure the first accepted attack order and first HP loss inflicted on the opponent. A game ending before a sample tick reports its final state at that tick. Use the definitions in `docs/mvm-behaviour-measure.md`. Report pair scores, the sign test, and Bradley-Terry ratings.

Stop after the first three pairs if all six games are draws. Stop and fix the cause if more than 5% of a seat's turns are lost in a game.

The turn view estimates food months as granary food divided by food consumed per month at the current population and rations. Consumption per month is `ticks_per_month * population * 3 * rations_factor / 15000`. The assumed factors for rations levels 0 through 4 are 0, 0.5, 1, 1.5, and 2; the bridge identifies the levels but does not establish this factor table. The value is null for zero population or no rations and otherwise rounded to one decimal.

This run changes the format and the view together, so a difference from R2c cannot be split between them. If the result is interesting, a follow-up isolates the view change.
