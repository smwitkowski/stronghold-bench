# Model-vs-model match mode

`mvm-rush-v1` opts into a two-player referee on one bridge. Both players use the same REST `/api/<command>` endpoints. Configure distinct `BENCH_P1_TOKEN` and `BENCH_P2_TOKEN` in the game container and give each player only its own bearer token. If absent, the server derives them from its log key. Do not disclose tokens or the key. MCP and `/finish` are disabled in match mode.

## AI-held seat

A scenario may set `"mvm": {"ai_seat": 2}` to leave the save's built-in lord in control of player 2. Player 1 uses the usual SDK and calls `end_turn()` alone; the AI seat is already ready each slice. Calls authenticated with the player-2 token are refused. Both seats still start with 2000 gold. Without `ai_seat`, both seats are controlled by SDK players as before. The selected AI seat is recorded in `mvm_start`.

## Turns and orders

The game is paused while players read and submit orders. Reads are free. A game command returns a queue acknowledgement, not its eventual result. Each player calls `end_turn()`; it waits for the other player or its deadline. Both batches resolve in the same paused frame, with first player alternating from the seed. The game then advances up to 200 ticks or stops early for an alert after at least 25 ticks. Both players receive the same slice number, `ticks_run` and `early_stop`; `alert`, `events` and command `results` are private to that seat. `advance()` is unavailable in match mode.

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

The player-aware command set includes `build`, `demolish`, `set_tax`, `set_rations`, `trade`, `recruit`, `move`, `attack`, `attack_building`, `set_stance`, `stop`, `disband`, `patrol`, `attack_ground`, and `attack_wall`. Commands without a safe player-aware implementation are refused for both seats; in particular, repair is currently unsupported.

## View and alerts

Each player has an independent virtual camera controlled by `look(x, y)`. Own economy and units remain visible. Enemy unit detail is limited to the camera footprint, with anonymous owner dots elsewhere; enemy buildings outside the view are anonymous map blocks. Enemy economy, score, camera, think time and command count are not exposed. Untagged legacy events are suppressed.

Alerts are sampled state transitions, not confirmed game announcement text. The territory proxy requires an existing enemy soldier to move into the player's keep-bisector half within 20 tiles of an own building; it is not the game's actual territory boundary. Other proxies are own soldier HP loss, own building damage or disappearance, lord damage, food stock transitioning to zero, and a newly appearing own siege engine. Soldier disappearance alone does not trigger an alert. The proxies can have noncombat causes. Alerts are private to the affected player, although early stopping is public. The f-series live check observed an attack causing a shared stop after 149 ticks with the damaged player's alert; other proxy coverage remains incomplete.

## Rush rules and results

The scenario starts each side at 2,000 gold, with no peace period. Construction must fit in the owner's half, defined by the perpendicular bisector of the two keep centres. The tick cap is 14,400 (18 months). The referee checks both lords: a surviving side wins when the enemy lord dies. At the cap it compares skirmish scores excluding market sales; scores within 5% are a draw. Match results appear in `match_over`.

The supervisor reported that the g-series result smoke passed 4/4 checks, including both lord deaths and the market-sales counterfactual. The rules smoke passed 21/21. In the side-swapped pair, RushBot won by lord death from both seats, both bots had 100% submission acceptance, and both replays matched. See `re-findings-mvm.md` for the live results and limitations.
