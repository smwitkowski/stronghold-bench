# Human parity audit of the crusader SDK

Question: can an agent using the SDK see or do only what a human player could at that moment? Mostly no.
The game decides every outcome, but the SDK gives the agent three advantages a player doesn't have:
- it acts while the game is paused;
- it reads exact state from anywhere on the map;
- it gets numbers the game never shows.

Stronghold Crusader has no fog of war in a skirmish: a player sees the whole map, at least through the minimap. Here
the human limit is what fits on screen at once, plus what the UI actually displays, not what has been explored.

Audited: bridge/real_game.py `Game` (state, commands, events), bridge/server.py tools, the five tasks' docs and
instructions, as of 6da7b88.

## Already human-like

- Outcomes come from the game: builds, recruits, fights, popularity and tax are all the game's own results.
- Placement uses the game's own check (checkPlacement), and refusals carry the game's own message text.
- Prices, trade lot sizes, recruit costs and wall costs are the game's own.
- Orders go through the game's command queue (the same commands the UI sends), not memory writes.
- The terrain map (ascii_map) is about what a player sees by looking at the map, and the skirmish map is fully revealed.

## Gaps, worst first

| # | Gap | What a player has | What the SDK gives | Fix |
|---|---|---|---|---|
| 1 | Acting while paused | The game refuses UI placement while paused; play is real time at a chosen speed | Every command is issued in a pause, with unlimited thinking time between ticks; a whole turn of builds, recruits and orders lands in the same tick | Real-time mode (exists for trail-1-rt: speed 40, the clock starts on the first call) for every task, or an action budget, e.g. at most N commands per 100 ticks, while paused planning stays allowed |
| 2 | Exact global state | The camera shows about a 30 x 25 tile area in detail; the minimap shows colored dots | `state()["units"]` lists every unit on the map with id, type, tile and exact hp; `enemy.buildings` lists every enemy building with hp/max_hp; enemy lord position and hp | Camera view: full detail only inside a view the agent moves (`look(x, y)`, the real camera at ViewportRenderState 0x021AEBD8); outside it, minimap-level owner dots with no ids, types or hp |
| 3 | Numbers the game doesn't show | Gold, popularity, population/housing, the granary and stockpile counts, the tax screen's per-month estimate, the popularity report | Hidden values (table below) | Drop those fields, or derive them only from what the UI shows |
| 4 | Bridge-made help | A player hovers a building ghost tile by tile (green or red) | `find_sites` searches the whole 400 x 400 map and runs the game's check up to 500 times in one call; `order_stalled` diagnoses stuck orders; `siege_arrived` counts the attackers by type | Limit find_sites to the camera view (still the game's check, one hover per tile); drop order_stalled; give siege_arrived only the game's own announcement |
| 5 | Orders by id, anywhere | A player box-selects units on screen and right-clicks a target on screen | `move` / `attack` take any set of unit ids and any target id on the map | Require the units and the target to be in the camera view when ordered (or allow saved control groups, as the game does with Ctrl+number) |
| 6 | Push events with exact fields | Popups and messages ("the enemy approaches", "granary is full") | `advance()` returns structured events with exact fields | Keep the events the game itself announces (with its text); drop the rest |

### Hidden values (gap 3)

| Field | Where | Shown in game? |
|---|---|---|
| `game_score` and its parts during the match | `state()`, `month_end` (skirmish) | No: only on the "Greatest Lord" screen at the end |
| `food_produced` / `produced`, `food_eaten` / `eaten` per month and type | `month_end` | No (only granary stock and the popularity report) |
| `tax_receipts`, `bribes_paid` per month | `month_end` | Partly: the tax screen shows an estimate, and the treasury change is visible |
| `idle_peasants` | `state()` | Only by looking at the campfire |
| Unit and lord exact `hp`; enemy building `hp`, `max_hp` | `state()` | As health bars for selected or hovered objects |
| `army` / `enemy_army` counts | `month_end` | No counter; seen by looking |
| Stable unit and building ids | everywhere | No ids; a player tracks objects by sight |

Gap 3 is also a scoring question. The economy tasks score food produced or net tax, and month_end hands the agent its
score signal every month. A player would have to infer it from granary stock and the treasury.

## Suggested order

1. **Action budget (gap 1)**: cheapest and biggest.
   - Count commands per 100-tick window, and refuse them past a human-level rate (a strong player manages about 150-300
     actions a minute; at an assumed 25 ticks/s, which is unverified, that is roughly 10-20 commands per 100 ticks).
   - Opus review: this rarely limits an LLM, which makes few calls per advance. A fixed tick cost per call (decision
     latency) is the better first fix; see the review summary in the session.
   - Every reference bot and calibration stays valid if the cap sits above what they use.
   - Real-time mode is the stricter version and already works for missions.
2. **Hide the non-UI numbers (gap 3)**: a small diff in `state()` and `month_end`.
   - The verifier still reads the true values from the signed log; only the agent's view loses them.
3. **Camera view (gaps 2, 4, 5)**: the largest change.
   - A `look(x, y)` command plus filtering of units, buildings, find_sites and order targets to the view rectangle.
   - The camera address is verified and moving it doesn't change game results in skirmish or trail modes. Campaign mode
     does change ([facts.md](../.ultragoal/memory/facts.md)), so missions would need a view tracked by the bridge only.
   - Needs new bot logic (pan, then act) and recalibration of every task.

Any of these makes earlier rounds incomparable. Run them as a new task version (for example `*-real-v2`), not in place.

## Not checked

- I didn't find the blog post you mentioned; this audit uses the general rule (the same observations and actions as
  a player), as in AlphaStar's camera-limited version.
- "Shown in game?" is from my knowledge of the game's UI, not checked on screen this session. A screenshot pass over
  the tax screen, the popularity report and the unit tooltips would confirm it.

## Built (2026-11-01)

Two parity tasks, following the Opus review's order: hide what the screen doesn't show, charge time per call, then
add a camera. The normal tasks are unchanged (reproduce guard 15/15 identical).

- `econ-food-rate-parity` and `skirmish-ai-parity`: the real tasks' scenarios plus `"parity": {"tick_cost": 20}`.
- `bridge/parity.py` (`ParityGame`): the camera, its view-gated commands, the filtered state and events.
  - The camera is tracked by the bridge with the game's own screen footprint, measured on screen: about 2,760 tiles
    above the panel, a diamond about 75 tiles across. The real view is not moved.
  - `look(x, y)` moves the camera. `state()["view"]` gives the view's rows; `state()["minimap"]` gives unit dots off
    screen.
  - Units and enemy buildings show a health bar instead of exact hp.
  - Hidden: the skirmish score, month_end production, tax and army fields, `order_stalled`, siege head counts.
    `idle_peasants` shows only with the keep on screen.
- `bridge/server.py`: each call but `advance` first runs 20 ticks, logged as a `charged` advance. Events reach the
  agent filtered; the signed log keeps every field.
- Reference bots pan the camera.

| | Oracle | Naive | Nop |
|---|---|---|---|
| Food, normal | 13.375 | 7.875 | 4.875 |
| Food, parity | 12.25 | 6.75 | 4.875 |
| Skirmish, normal | 1,643 | 332 | 63 |
| Skirmish, parity | 1,537 | 323 | 63 |

`tools/parity_check.py` checks that nothing hidden reaches the agent, that off-screen builds are refused and that each
call costs 20 ticks. It passes.

Not done:
- Replaying a parity log (`real_smoke.py run replay`) would charge the replayed calls again.
- The real camera isn't moved, so films don't follow the agent's view.
- The unit health bar uses the highest hp seen, so a unit first seen hurt shows full.
- Recruit errors still state the idle-peasant count.

## Round p2 (after the Opus and Astra reviews, 2026-11-01)

Fixes from the reviews (docs/reviews/2026-11-01-parity-*.md):
- **Events:** `advance` returns every event since the previous `advance`, including charged ticks.
- **Leaks:** refusals no longer say where off-screen things are; recruit errors no longer give the idle-peasant count;
  `map()` names only your own buildings.
- **Camera fixes:** a building is on screen when any of its tiles is; the tile math stays on map tiles; a health bar is
  measured against the highest hp seen for that unit type.
- **Orders across a pan:** `select()`.
- **Costs per action:** 10 ticks to look, 20 per command, +2 per extra item. The game's own default speed is 40
  (about 38 ticks/s), so that is about 0.26 s per look and 0.5 s per command.
- **Replay:** look and select are logged, and `BENCH_NO_CHARGE` replays a parity log to the same result.

Calibration:
- Food: reference 14.375, naive 6.25, nop 4.875.
- Skirmish: reference 1,126, naive 325, nop 63.
- Stronger reference: the best agent runs so far, replayed to the same score (calibration.json `strong_reference`).
  Food 32.75 (astra), skirmish 6,839 (sol).

Agents (5 trials each, all valid; mean, with the normal task's round-2a mean in brackets):

| Setup | Food | Skirmish | Skirmish wins |
|---|---|---|---|
| gpt-6-astra@high | 29.9 (32.8) | 3,855 (6,059) | 3/5 |
| gpt-6.1-sol@high | 27.6 (28.3) | 4,161 (5,009) | 2/5 |
| gpt-5.6-luna@medium | 10.3 (16.2) | 51 (463) | 0/5 |

- Agents made 67-177 calls per trial and spent 3-16% of the budget on call costs, with 8-19 looks per trial.
  Off-screen refusals were rare (0-2.4 per trial).
- The top skirmish scores come mostly from razed buildings (about 3,200-3,800 points per trial on average). Tax gold
  adds about 100, so the camera matters there.

## Ablations, round p3 (2026-11-01)

To separate the camera from the call costs, skirmish ran in two more versions with 5 trials per model:
- **Cost only** (`skirmish-ai-parity-nocam`): calls cost game time, but the agent sees the whole map.
- **Camera only** (`skirmish-ai-parity-nocost`): the camera and on-screen rules apply, but calls are free.

Calibration passed for both (cost only: reference 1,638, naive 325, nop 63; camera only: 1,133, 341, 63). The
reproduce guard stayed 15/15 identical.

Mean skirmish score, with match wins (normal is round r2a, 3 trials; the rest have 5):

| Setup | Normal | Camera + cost (p2) | Cost only | Camera only |
|---|---|---|---|---|
| gpt-6-astra@high | 6,059 (3/3) | 3,855 (3/5) | 4,910 (4/5) | 3,179 (3/5) |
| gpt-6.1-sol@high | 5,009 (1/3) | 4,161 (2/5) | 4,079 (3/5) | 3,547 (4/5) |
| gpt-5.6-luna@medium | 463 (0/3) | 51 (0/5) | 80 (0/5) | 139 (1/5) |

- Every parity version scores below the normal task, but **no single factor stands out**. The spread inside each
  cell is large (95% intervals of ±1,000-2,300 for astra and sol), so none of the differences between the three parity versions
  is significant at n=5 (astra cost only vs camera only: Welch t ≈ 1.5).
- Wins barely move: the strong models win about as often under every version. The score loss comes from razing
  fewer buildings before the win, not from losing.
- With free calls the agents look far more: sol made 24-59 looks per trial (8-19 when looks cost time) and astra
  9-34. Free calls also cost more money (astra $12.32 vs $8.42 for cost only).
- Luna stays near nop in every version.
- Sizing a real effect would need about 15-20 trials per cell.

## Pooled ablations, rounds p4 and p5 (2026-11-02)

Round p4 added 10 trials per model to each skirmish version (normal, full parity, cost only, camera only). Round p5
ran the two food ablations, `econ-food-rate-parity-nocam` (cost only) and `econ-food-rate-parity-nocost` (camera
only), with 5 trials per model. Food calibration passed:
- Cost only: reference 13.375, naive 7.875, nop 4.875.
- Camera only: reference 14.375, naive 6.25, nop 4.875.

The reproduce guard stayed 15/15 identical after the image rebuild.

- p4's first food lanes failed their health check before any agent ran, at no model cost. The image had been built
  before the two food scenarios existed. Calibration uses the repo's bridge, so it did not catch this; a new
  scenario needs an image rebuild. The food trials were rerun as p5.
- Agent setup timed out in one full-parity trial per model in p4, when five lanes started together, so those cells
  have 14 trials.

Pooled with r2a, p2 and p3: mean score and sd, with match wins (skirmish n = 13-15 per cell; food normal n = 3,
the rest 5):

| Setup | Normal | Camera + cost | Cost only | Camera only |
|---|---|---|---|---|
| astra skirmish | 4,969 ± 913 (8/13) | 3,884 ± 1,515 (11/14) | 4,567 ± 1,204 (12/15) | 3,678 ± 1,499 (11/15) |
| sol skirmish | 4,524 ± 1,720 (8/13) | 3,563 ± 1,517 (8/14) | 3,948 ± 1,125 (9/15) | 4,127 ± 1,640 (12/15) |
| luna skirmish | 213 ± 327 (0/13) | 143 ± 251 (1/14) | 127 ± 217 (0/15) | 90 ± 74 (1/15) |
| astra food | 32.9 ± 2.8 | 29.9 ± 3.0 | 32.5 ± 3.5 | 30.5 ± 3.5 |
| sol food | 28.3 ± 4.7 | 27.6 ± 2.3 | 33.3 ± 3.1 | 29.3 ± 3.2 |
| luna food | 16.2 ± 2.1 | 10.3 ± 2.5 | 17.7 ± 3.7 | 10.9 ± 2.2 |

What the ablations show (Welch t):
- **Call costs at 10-20 ticks a call change nothing measurable.** Cost only is within noise of normal in every row
  (|t| ≤ 1.65).
- **The camera is the cost of parity, where there is one.**
  - Luna's food score drops by a third with the camera, whether or not calls cost time (normal vs camera only
    t = 3.4; cost only vs camera only t = 3.5).
  - Astra's skirmish score drops about 1,300 with the camera (normal vs camera only t = 2.8; cost only vs camera
    only t = 1.8).
  - Sol shows no clear effect on either task.
- **Winning is not harder under parity.** Astra and sol win 8/13 normal skirmish matches, and 8-12 of 14-15 in each
  parity version. The lost points are razed buildings and tax gold before the win.
- **Ranking is unchanged:** astra ≈ sol ≫ luna in every version.
