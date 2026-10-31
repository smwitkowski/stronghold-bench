# Built-in missions demo (2026-10-30)

> **Contaminated (found 2026-10-30, fixed in b9fe07d):** every agent trial before that fix could read the project notes (docs/program.md and the other docs, including the reference strategies and calibration numbers) in `/bench/docs`. The agent results below are kept as a record but do not measure the agents; rerun them before quoting them.

A demo, not a scored benchmark task: an AI agent (Harbor terminus-2 with OpenRouter DeepSeek V4 Flash) plays two of the
game's own preloaded missions on the real Stronghold Crusader 1.41, and each run is filmed. Goal `builtin-missions` in
docs/program.md.

## How the missions start

Both missions are started through the game's own menus by `bridge/real_game.py` `start_mission`, which checks every step
against game state (`python3 tools/real_smoke.py mission trail-1|campaign-1`):

- **trail-1**: main menu "Crusader" (menu 55) -> the upper map tile, the Crusader Trail (menu 57; 0x01FE9CAC = 0; the
  lower tile is the Warchest trail, whose first mission is "51. First Step") -> right hand (menu 56, the mission card
  "1. Arrival": Lord Crusader 4000 gold vs Sultan Abdul 2000 gold) -> right hand. In the match: game mode 3
  (0x01FE7D78), date January 1100, AI slot 2 = 7 (Sultan Abdul), map "A New Land". Win condition: the enemy lord dies.
- **campaign-1**: main menu "Historical Campaigns" (menu 42) -> "The Call to Arms" (menu 38) -> row 1 "Nicaea, Arrival
  in The Holy Land" -> right hand -> the briefing book (menus 52, 50, 51) -> the objectives screen (menu 28) -> right
  hand. In the match: game mode 0, date April 1094. Win condition: 450 gold in the treasury ("Acquire Gold: 450").

Each task loads a save made at tick 252 of such a fresh mission match (`bridge/saves/bench-trail1-v1.sav`,
`bench-campaign1-v1.sav`), through the same load-by-name path as the five real tasks.

## Win and loss conditions

| Mission | Win condition | Loss condition | Source |
|---|---|---|---|
| trail-1 | The enemy lord (Sultan Abdul) is dead: the game's winner check (0x486600, runs in game mode 3) sets gameOver (0x0117D500) and the winner flag for player 1 (short at 0x0117EF42). | Your lord dies: gameOver with player 1 not among the winners. | Mission card on screen; winner check in the exe; both outcomes seen live (`real_smoke.py mission-end`). |
| campaign-1 | "Acquire Gold: 450" (objectives screen): hold 450 gold in the treasury. The goal is scenario event 0 (type 3) in MapPropertiesState (0x01653858 + 0x5B0), short 450 at +0x2C. When it is met the game ends the mission and goes to mission 2's briefing page (menu 50); ticks stop. | None on the objectives screen; you have no lord record (player 1 lord id 0). Unfinished at the 24-month horizon = not won. | Objectives screen text; memory scan; won live with 600 gold held (ended at ~tick 542). |

The bridge (scenario flag `mission`) reports the game's verdict as a `match_end` event (`result` won/lost, the gameOver
flag, the menu the game went to, the winner flags and the skirmish-formula score inputs); `enemy_lord_died` and
`lord_died` as in the skirmish. The verifier metric `mission_outcome` gives reward 1 for a win, else 0; details.json
has `outcome` (won / lost / unfinished), `end_month`, `end_tick` and `game_score` (ComputeSkMasterScore's formula
over the logged inputs; the trail shows a score, the campaign does not rank one).

## Agent runs

One trial per mission: Harbor `terminus-2` with OpenRouter `openrouter/deepseek/deepseek-v4-flash-0731` (the floating
alias `~deepseek/deepseek-v4-flash-latest` resolved to this same dated build on 2026-10-30, as in G2), 3600 s agent
timeout, agent container allowlisted to the game only. Jobs on the droplet: /root/jobs/bm-ds-trail-1, bm-ds-campaign-1.
Cost from Harbor's `cost_usd`; the OpenRouter key's lifetime usage went from 66.4663 to 67.1193 USD (0.65 USD for the
whole goal, both trials and one model probe).

| Mission | Outcome | Ended | Game score | Commands (refused) | Agent time | Cost | Film |
|---|---|---|---|---|---|---|---|
| trail-1 | unfinished (Sultan Abdul alive at the horizon; your lord alive) | month 24 | 273 (306 kill points) | 134 (11) | 10.5 min | $0.18 | logs/film/trail-1-deepseek.mp4 (160 s) |
| campaign-1 | unfinished (never held 450 gold; peak 190, 101 at the end) | month 24 | n/a (gold earned 279, 155 of it market sales) | 224 (51) | 29 min | $0.47 | logs/film/campaign-1-deepseek.mp4 (77 s) |

What the agent tried:

- **trail-1**: it read the state, saw Sultan Abdul's lord, and ordered its 6 starting archers to attack him at tick 0.
  It then built a mercenary post and 3 hovels (7 hovel placements refused for blocked tiles), hired about 34 Arabian
  swordsmen and 16 horse archers over the first 10 months, and sent the whole army at the enemy lord again and again
  (29 attack orders, the last at tick 19100, near the end of month 24). It never built food, walls or an economy; the
  army killed 306 points of enemy troops but never the lord.
- **campaign-1**: it built stockpiles, a market and a granary, tried to sell every good (most are not tradeable in this
  mission; it sold 20 apples), sent the knight's band at units 1 and 2, tried to build a keep (not a buildable
  building), set tax to +8 at month 6 (popularity, 98 until month 10, fell to 18 by month 13 and the town shrank), then
  tax 0 and a -3 bribe, placed and re-placed quarries and hovels (many refused for blocked tiles), demolished two of
  its buildings, bought and resold apples and stone, and set tax +8 again at the end. Its gold never came near the 450
  the game asks for.

Films (replays): `tools/film.py run replay` re-issues every command the Harbor run's signed log accepted, in order,
against the same task and seed, and records the screen. `tools/film.py compare` checks the replay against the Harbor
log (same month records without the log-chain fields, same match end): REPLAY-SAME PASS 2/2
(logs/film/missions-compare.log). The trail film draws every frame and the camera follows the action. In the campaign
(game mode 0) both every-frame drawing and moving the view change the game (popularity from month 5), so its film keeps
the bridge's draw rate (the screen updates at each 50-tick pause), shows one view centred on Nicaea (tile 186,150, set
before the first tick), and is slowed 2.5x afterwards. logs/film/missions-sheet.png has 8 frames of each film.
