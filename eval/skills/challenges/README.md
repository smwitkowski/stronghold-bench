# Skills challenges

24 challenges, 3 per category. Each JSON file here is one challenge spec; `python -m eval.skills list` reads them, and the Skills track section of the top-level README explains the schema, the handoff and `verify`.

Every objective is read from the signed `match_end` record at the end tick (or earlier, if a lord dies first). `agent` is seat 1, `opponent` is seat 2 or the CPU. `live-validated` means that on the real engine the positive scripted policy passed and the negative failed at the spec's seed, plus a second public seed for every challenge with a fight. Each spec's `limits` and `status_reason` say what that does and doesn't show.

Held-out variants are not in this repository; each spec commits to them with `variants.heldout_commitment` (SHA-256).

| id | category | title | stressor | handoff / end | objective (pass) | positive / negative policy | status |
|---|---|---|---|---|---|---|---|
| econ-1 | economy | Tax under a popularity floor | none | - / 6000 | `agent.tax_net >= 100; requires agent.popularity >= 45` | taxman / gouger | live-validated |
| econ-2 | economy | Grow the treasury | none | - / 6000 | `agent.gold >= 1150` | taxman / spender | live-validated |
| econ-3 | economy | Tax a town beside a CPU lord | cpu | - / 6000 | `agent.tax_net >= 100; requires agent.popularity >= 45; requires agent.lord_hp > 0` | taxman / gouger | live-validated |
| res-1 | resources | Fill the granary | none | - / 6000 | `agent.food_delivered >= 8` | farmer / nop | live-validated |
| res-2 | resources | Grow the workforce | none | - / 6000 | `agent.population >= 20` | farmer / nop | live-validated |
| res-3 | resources | Fill the granary on a second map | none | - / 6000 | `agent.food_delivered >= 30` | farmer / nop | live-validated |
| plan-1 | planning | An army by the deadline | none | - / 3000 | `agent.army_gold >= 1000` | guard / nop | live-validated |
| plan-2 | planning | A siege train | none | - / 6000 | `agent.siege_gold >= 400` | engineer / nop | live-validated |
| plan-3 | planning | Food and a garrison | none | - / 6000 | `min(ratio(agent.food_delivered, 8), ratio(agent.army_gold, 800)) >= 1` | steward / farmer | live-validated |
| spat-1 | spatial | Enclose the keep | none | - / 6000 | `agent.enclosed == 1` | waller / castle | live-validated |
| spat-2 | spatial | Enclose the keep on a second map | none | - / 6000 | `agent.enclosed == 1` | waller / nop | live-validated |
| spat-3 | spatial | Fortify for value | none | - / 6000 | `agent.fort_gold >= 450; requires agent.enclosed == 1` | waller / castle | live-validated |
| def-1 | defense | Survive a rush | bot:rush | - / 6000 | `ratio(agent.lord_hp, agent.lord_max_hp) >= 0.5` | guard / nop | live-validated |
| def-2 | defense | Repel the raiders | bot:rush | - / 6000 | `agent.kill_points >= 20; requires agent.lord_hp > 0` | guard / nop | live-validated |
| def-3 | defense | Hold out on a second map | bot:rush | - / 6000 | `match.end_tick >= 4500` | guard / nop | live-validated |
| adapt-1 | adaptability | Feed the town from an empty treasury | none | - / 6000 | `agent.food_delivered >= 8` | farmer / nop | live-validated |
| adapt-2 | adaptability | Keep a treasury while a rival rushes | bot:rush | - / 6000 | `agent.gold >= 250; requires agent.lord_hp > 0` | guard / spender | live-validated |
| adapt-3 | adaptability | Tax on a second map | none | - / 6000 | `agent.tax_net >= 100; requires agent.popularity >= 45` | taxman / gouger | live-validated |
| lt-1 | long-term | A garrison that fights on | bot:rush | 1600 / 6000 | `agent.kill_points >= 30` | garrison / nop | live-validated |
| lt-2 | long-term | An economy that runs itself | none | 2400 / 6000 | `agent.food_delivered >= 8; requires agent.popularity >= 45` | farmer / gouger | live-validated |
| lt-3 | long-term | Set the tax and walk away | cpu | 2400 / 6000 | `agent.tax_net >= 60; requires agent.popularity >= 50` | steady / taxman | live-validated |
| ci-1 | competitive | Wound the CPU lord | cpu | - / 6000 | `ratio(opponent.lord_hp, opponent.lord_max_hp) <= 0.5` | rush / nop | live-validated |
| ci-2 | competitive | Out-earn the CPU lord | cpu | - / 6000 | `diff(agent.tax_net, opponent.tax_net) > 0` | taxman / nop | live-validated |
| ci-3 | competitive | Out-kill the rusher | bot:rush | - / 6000 | `diff(agent.kill_points, opponent.kill_points) > 0` | garrison / nop | live-validated |
