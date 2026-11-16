# Model-vs-model match mode

`mvm-rush-v1` opts into a two-player referee on one bridge. Both players use the same REST `/api/<command>` endpoints. Configure distinct `BENCH_P1_TOKEN` and `BENCH_P2_TOKEN` in the game container and give each player only its own bearer token. If absent, the server derives them from its log key. Do not disclose tokens or the key. MCP and `/finish` are disabled in match mode.

## Scripted policy choices

The default league policies are `nop`, `turtle`, `economy`, and `rush`. The extra policies `castle` and
`castle2` are available in explicit schedules at SDK level 5; they are not part of the default league or
sampler. `castle2` attempts a closed stone perimeter and records the game-side ring diagnostic in its
seat's result. See `docs/mvm-ratings.md` for the schedule and result-check command.

## AI-held seat

A scenario may set `"mvm": {"ai_seat": 2}` to leave the save's built-in lord in control of player 2. Player 1 uses the usual SDK and calls `end_turn()` alone; the AI seat is already ready each slice. Calls authenticated with the player-2 token are refused. Both seats still start with 2000 gold. Without `ai_seat`, both seats are controlled by SDK players as before. The selected AI seat is recorded in `mvm_start`.

## Turns and orders

The game is paused while players read and submit orders. Reads are free. A game command returns a queue acknowledgement, not its eventual result. Each player calls `end_turn()`; it waits for the other player or its deadline. Both batches resolve in the same paused frame, with first player alternating from the seed. The game then advances up to 200 ticks or stops early for an alert after at least 25 ticks. Both players receive the same slice number, `ticks_run` and `early_stop`; `alert`, `events` and command `results` are private to that seat. `advance()` is unavailable in match mode.

## Paused-turn checks and determinism soak

In non-realtime matches, the bridge captures resources and terrain at the start of each pause. It tracks queued resource reservations and trade credits per seat and shared placement reservations across seats. Accepted game commands and UI writes are buffered while orders are checked, then flushed in order immediately before the game advances; unit selections are resolved during that flush. Native read-only probes run immediately against the paused game. The worker-classifier scratch write also remains immediate. Realtime and single-player behavior is unchanged. See `docs/re-findings-mvm.md` for the audit and limitations. This approach does not clone the game state, and strict replay determinism remains subject to live verification.

Run `python3 tools/mvm_soak.py --dry-run` for the offline policy check. On an authorized host with the game image available, run `BENCH_IMAGE=<image> python3 tools/mvm_soak.py --runs 3`. The default scenario is `mvm-ltn-v4`; use `--scenario mvm-ltn-v3` with the older image for the counterfactual. Each run plays a signed mirrored match and strictly replays it twice. A run passes only if both replays match and gold, peasant, horse and placement refusals each occur. `MVM-SOAK PASS 3/3` is evidence for these exercised matches, not proof of determinism for every possible order. The dry run does not exercise a game or establish a live soak pass.

The default deadline is 180 seconds, configurable in the scenario or through `BENCH_TURN_TIMEOUT`. A timed-out turn is empty: its queued orders are discarded. Three consecutive timeouts forfeit; simultaneous third timeouts yield a void match.

At most 12 game commands may be queued per player per 200-tick slice. Waypoints count as additional commands. `end_turn(max_ticks=...)` requests 1–200 ticks; the smaller of the two hints applies and the cap is `max(2, ceil(12 * ticks / 200))`. If a later hint lowers the cap below already queued orders, excess orders are refused during resolution. Over-cap orders are not carried to the next slice.

```python
from crusader import Game, CrusaderError

# Supply each player's own CRUSADER_TOKEN in its environment.
game = Game.connect()  # CRUSADER_URL, CRUSADER_TOKEN
print(game.state())
game.look(238, 197)  # example map coordinates
queued = game.set_tax(1)
turn = game.end_turn()  # the other player must also end their turn
print(queued, turn["ticks_run"], turn["early_stop"], turn["results"])
if turn["match_over"]:
    print(turn["match_over"])
```

Run the example separately for both seats; a single sequential client would wait for the other seat's timeout. Errors are raised as `CrusaderError`. REST clients send JSON in a POST and `Authorization: Bearer <token>`; the response wraps the result in `result` or reports `error`.

### Discovering commands

`commands` is a free referee read available to either authenticated seat. It returns the commands accepted for
that scenario, including referee reads and `end_turn`, with each command's description and JSON-schema parameters.
The list is generated from the registered command signatures and scenario rules; `player` is never a parameter.
Use the returned names and schemas rather than maintaining a separate tool list. A listed order can still be refused
when its arguments, peace rules, resources, placement, or the per-turn cap do not permit it. A queue acknowledgement
is not an execution result; inspect the turn results after both seats end the turn. A build can come back refused after time moves with "the game did not place it".

The player-aware command set includes `build`, `demolish`, `repair`, `set_tax`, `set_rations`, `trade`, `recruit`, `move`, `attack`, `attack_building`, `set_stance`, `stop`, `disband`, `patrol`, `attack_ground`, and `attack_wall`, plus the castle commands below at sdk_level 5. Commands without a safe player-aware implementation are refused for both seats. `python3 tools/mvm_castle_check.py` prints which commands each level accepts.

## Castle rules (sdk_level 5: `mvm-ltn-v2`, `mvm-ltn-peace-v2`, `mvm-rush-v3`)

At sdk_level 5 both seats have the castle defences: `build_wall` (kinds `wall`, `stairs`, `crenel`, `low_wall`),
`delete_wall`, towers, gatehouses (both orientations), the drawbridge, braziers, killing pits, pitch ditches, dog cages
and the oil smelter through `build`, `set_gate`, `plan_moat`, `dig_moat`, `fill_moat`, `light_pitch` and `oil_duty`. The
referee accepts exactly the same commands for both seats; nothing on its command path depends on which seat asks
(`tools/mvm_castle_check.py`). Each game command is sent as that player's own (tagged) command, so the game charges,
owns and refuses it as it would for a player at the keyboard. Live evidence per command: `docs/re-findings-mvm.md`
"F1 castle audit".

- **Own half.** Wall lines (`build_wall`), moat plans (`plan_moat`) and moat digging (`dig_moat`) must lie entirely in
  your own half, like building footprints; a brazier's tile too. The refusal reads "`<command>` must stay entirely in
  your own half". `fill_moat` is the exception by design: it fills the enemy's dug moat, wherever that is (and it is an
  attack for the peace rule: refused for both seats until `peace_ticks`).
- **Order cap.** Unchanged: each castle command is one order, however long its line or drag.
- **Refused for both seats on these unflagged scenarios:** `pour_oil` (the game's pour click is not reproduced; `oil_duty` works), mounted tower
  engines (`mangonel`, `ballista` via `build`), siege commands (`build_siege`, `man`, `unman`, `buy_ammo`,
  `throw_cow`, `set_ladder`, `dig_tunnel`) and the economy panels (`set_building_active`, `set_workshop_product`,
  `set_food_allowed`). These remain refused on the scenarios listed in this section; see the flagged scenario rules below.
- **The game's own limits apply to both seats:** you can only delete, gate or light what is yours; stairs start beside
  your own wall; a brazier goes on your own wall or tower top; killing pits hurt soldiers that stop on them, not ones
  that walk across; dogs in a cage were never seen to come out (docs/re-findings-mvm.md).

## Siege and economy rules

The new `mvm-ltn-v3`, `mvm-ltn-peace-v3` and `mvm-rush-v4` scenarios set `mvm.siege_economy: true`. With `siege_economy` enabled, the referee offers both seats:

- `build_siege`, `man`, `unman`, `buy_ammo`, `throw_cow`, `set_ladder` and `dig_tunnel`.
- Mounted `mangonel` and `ballista` through `build`.
- `set_workshop_product`, `set_building_active`, `set_food_allowed`, `building_info` and `report`.

Each of these was proven live for both seats (the six F2 smokes in `docs/re-findings-mvm.md`). A queue acknowledgement is still not proof that the game executed an order: read `state()` next turn. The game's own ownership, resources and placement requirements still apply, notably: a tunnel entrance must be within about 64 tiles of an enemy wall, and a cow or stone only flies to a target in the engine's range.

- **Own half.** The entire siege tent footprint and each tunnel entrance must stay in the player's own half. A mounted engine requires the player's own tower in that half. Ladder and cow targets are exempt because they target the enemy.
- **Peace.** Until `peace_ticks`, `set_ladder`, `dig_tunnel` and `throw_cow` are refused for both seats, like `fill_moat`.
- **Order cap.** Each game command counts as one order; reads are free.
- **Unflagged scenarios.** Older scenarios without `siege_economy`, including `mvm-ltn-v2`, `mvm-ltn-peace-v2` and `mvm-rush-v3`, retain their prior refusals for both seats. SDK level 5 alone does not enable these commands or mounted engines. `pour_oil` remains refused for both seats even on flagged scenarios.

Static and live evidence are in the F2 audit in `docs/re-findings-mvm.md`.

## Offline checks and isolated containers

Run `sh scripts/offline-checks.sh` from the repository root for the pure offline suite; live Docker checks are excluded. MVM smoke tools share `tools/mvm_container.py` for isolated container naming and startup. It rejects protected names including `sc`, `peek8`, and `g5walls`. Set distinct `BENCH_SIDE` and `CRUSADER_CONTAINER` names for the live wall smoke, then run `python3 tools/real_smoke.py mvm-walls-view` with the test image in `BENCH_IMAGE`. The `python3 tools/real_smoke.py mvm-queued-footprint` smoke checks that queued builds the game drops are reported in the same turn, including a counterfactual placement case.

## View and alerts

Each player has an independent virtual camera controlled by `look(x, y)`. Own economy and units remain visible. Enemy unit detail is limited to the camera footprint, with anonymous owner dots elsewhere; enemy buildings outside the view are anonymous map blocks. At sdk_level 5, `state()["enemy"]["walls"]` lists breakable enemy wall and stair tiles inside the camera as `[x, y, owner, "wall"|"stairs"]`. Keep-compound tiles and building footprints, including stockpiles, towers and gatehouses, are excluded; visible towers and gatehouses appear in `enemy.buildings`. `ascii_map` draws every wall, both seats' alike, as an ownerless `^`. Enemy economy, score, camera, think time and command count are not exposed. Untagged legacy events are suppressed.

Alerts are sampled state transitions, not confirmed game announcement text. The territory proxy requires an existing enemy soldier to move into the player's keep-bisector half within 20 tiles of an own building; it is not the game's actual territory boundary. Other proxies are own soldier HP loss, own building damage or disappearance, lord damage, food stock transitioning to zero, and a newly appearing own siege engine. Soldier disappearance alone does not trigger an alert. The proxies can have noncombat causes. Alerts are private to the affected player, although early stopping is public. The f-series live check observed an attack causing a shared stop after 149 ticks with the damaged player's alert; other proxy coverage remains incomplete.

## Standard scenario

`mvm-ltn-std-v1` uses the peace-v4 rules with 4,800 ticks of peace, a 24,000-tick (30-month) cap, a draw at the cap, and 3,000 starting gold per seat. Scenarios without `mvm.start_gold` retain the 2,000-gold start.

## Rush rules and results

The scenario starts each side at 2,000 gold, with no peace period. Construction must fit in the owner's half, defined by the perpendicular bisector of the two keep centres. The tick cap is 14,400 (18 months). The referee checks both lords: a surviving side wins when the enemy lord dies. At the cap it compares skirmish scores excluding market sales; scores within 5% are a draw. Match results appear in `match_over`.

The supervisor reported that the g-series result smoke passed 4/4 checks, including both lord deaths and the market-sales counterfactual. The rules smoke passed 21/21. In the side-swapped pair, RushBot won by lord death from both seats, both bots had 100% submission acceptance, and both replays matched. See `re-findings-mvm.md` for the live results and limitations.
