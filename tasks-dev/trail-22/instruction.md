A Stronghold Crusader game is paused and waiting for you. Control it with the `crusader` Python package (`from crusader import Game`) or the `crusader` MCP server; the reference is in /bench/docs. Game time moves only when you advance it.

This is the game's own Crusader Trail mission 22, "Red Beak": you (Lord Crusader, player 1) against one computer lord, Caliph "The Scorpion" (player 2). The mission card lists 2000 gold for you and 8000 for the Scorpion, and the game showed 100 wood, 50 stone, 60 bread and 2000 gold as your starting goods; when you take over, your treasury holds 1530 gold and 63 wood and the rest arrives as the game delivers it. Like every Crusader Trail mission it is won when the enemy lord is dead, and lost if yours dies; the game itself decides and ends the match.

Win this mission, as fast as you can. You have at most 48 in-game months (800 ticks each, 38400 ticks); whatever you leave unplayed is run out with no commands. Scoring:

- A win scores 48 plus the game months left when the game ends the mission as won: 48 + (38400 - the tick of the win) / 800. A win at tick 16000 scores 76.0; a win at tick 32000 scores 56.0.
- If your lord dies, the score is 0.
- Otherwise (your lord alive, no win by the end of month 48), at the last month: your kill points divided by 100 (at most 24, from `state()["game_score"]["kill_points"]`) plus 24 times the share of the Scorpion's hp you took off (he starts at 150000; month_end's `enemy_lord_hp`). This is always under 48, so any win beats any run without one.
