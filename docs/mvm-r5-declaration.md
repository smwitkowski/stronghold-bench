# R5 standard ladder declaration

All games use `mvm-ltn-std-v1` on image `crusader-base:r6`. Model games use the Codex relay only, with R4's retry settings: `MVM_LLM_RETRIES=3`, `MVM_LLM_HTTP_TIMEOUT=300`, and `CODEX_RELAY_TIMEOUT=280`. Use `--jobs 2` for each Codex run and at most five games total on the droplet. If more than 5% of a seat's turns are lost in a game, stop that run, fix the cause, journal it, and replay the affected game.

## Runs and stop rules

All pairs are side-swapped games on the same seed.

1. `std-anchors`: `std-anchors.json` has rush, castle2 and assault in a round robin, seeds 1–3 (18 games). `cdx-std-bots`: `cdx-std-bots-s1.json` and `cdx-std-bots-s2.json` have Sol and Luna each against all three bots, seeds 1 and 2 (up to 24 games). For each model-bot pairing, skip seed 2 if both seed-1 games were won by the same policy with reason lord killed; otherwise play it.
2. `cdx-std`: add `codex-std-more.json`, Sol against Luna on seeds 6–9 (8 games), to the existing seeds 1–5. Apply the two-sided sign test declared in [mvm-std-declaration.md](mvm-std-declaration.md) to all nine pairs, with the pair as the unit. No sign test is declared at fewer than eight pairs.
3. `cdx-std-view1`: `cdx-std-view1.json` has Sol against Luna, seeds 1–3 (6 games), with `MVM_LLM_VIEW=1`.
4. For the Sol–Luna games in `cdx-std`, report the three measurements below.
5. `cdx-terra`: `cdx-terra-first.json` and `cdx-terra-s3.json` have Terra against Sol and Luna, seeds 1–3 (up to 12 games). For each pairing separately, stop after two pairs if all four games are draws; otherwise play seed 3. `cdx-terra-bots`: `cdx-terra-bots.json` has Terra against castle2 and rush, seeds 1–2 (8 games).

## Measurements

The part 3 endpoint is Luna's unspent gold at tick 4,800, from `tools/mvm_behaviour.py --at 4800`, over the six view-1 games. Compare its median with 1,043, the midpoint of 2,028 (std-v1 view 2) and 57.5 (peace-v4). A median at least 1,043 is described as “the format explains it”; a median below 1,043 as “the view changed play”. This is a description of six games, not a test. Report wins, but they are not the endpoint.

For each Sol–Luna game report the winner and reason, and these three numbers where available, with medians and counts over games where each exists:

- The tick when Sol's soldiers arrived at Luna's keep: `arrived_at_enemy_keep` in `tools/mvm_report.py` facts for Sol's seat.
- Luna's lord's distance in cells from Luna's keep centre, and the facts' home, field or enemy-keep zone, at death, using the last telemetry frame containing the lord.
- Luna's population at Sol's arrival, using the last telemetry or behaviour sample at or before that tick; identify the source.

The ladder uses Bradley–Terry via `mvm_league.py rate --anchor castle2` over every std-v1 view-2 game from `std-anchors`, `cdx-std-bots`, `cdx-std`, `cdx-terra`, and `cdx-terra-bots`. Exclude view-1 games. The enclosed-versus-open sentence comes from castle2's games against rush and assault in `std-anchors`.

The ladder's `cdx-std` games are all 18 (R4's seeds 1-5 and this run's seeds 6-9). Every finished game is verified
(`mvm_league.py verify`) and replayed strictly with telemetry before it is counted in any measure. Committed on
2026-11-16 before the first R5 game.
