# G7 findings: parity regression and witness

G7 of the SDK parity program (docs/sdk-parity-program.md, "G7 brief"; plan P9, section 4, rows R21-R25). A fresh look
over everything G1-G6 added: one aggregate smoke, a refusal matrix, a budget audit, a red-team pass, a campaign
re-check, a docs check, an SDK-only siege witness, and the G7 open list. Results are filled in per section below.

## PARITY-ALL
`tools/real_smoke.py parity-all` (tools/g7_smoke.py) runs every G1-G6 parity smoke and UI tap as its own subprocess
(container `g7-pa-<i>`, 3 at a time) and prints each one's verdict line. With `BENCH_TRACE_WRITES` set, real_smoke
wraps `real_game.write_i32` and `real_game.ui_write` and prints a `SETUP-WRITE <smoke>: ...` line listing every address a
smoke itself writes (writes made inside real_game, such as mailbox parameters, are the harness and are left out), so
smokes that need a setup write say so in their own output.

Regression found on the first pass: G3a added a second top-level `_short(p, i, off)` to tools/real_smoke.py, which
replaced G2's `_short(pid, addr)`; the `stance` and `attack-ground` smokes then died with a TypeError. G3a's helper is
now `_ushort`. No other top-level name is defined twice in tools/.

The first full pass (96/106) also found:
- `dogs` is in G5_CMDS but never had a smoke. The user's G5 split dropped release_dogs, so parity-all leaves it out.
- The crenel UI tap compared a stale SDK wall account. The smoke ran time with raw advances, so the Game never closed
  its pause and `_wall_sim` carried an earlier pause's lines (244 half-stones instead of 250). The smoke now calls
  `_resolve_pending()` as Game.advance does.
- The ally UI tap's request row had different game state for its two taps. The UI's request ran and took the ally's
  spare wood, so the game's willingness check (0x4D0520) then refused the SDK's identical request. When the ally is
  unwilling, the row now gives him 20 wood again before the SDK asks.
- Known open, matching the open list below (their commands are refused or work live; only the UI click or the
  mechanism's effect is unproven): `oil`, `waterpot`, and the `light_pitch`, `pour_oil` and `man_mounted` UI taps.
  parity-all prints them as `OPEN <smoke>: <reason>; its output: <log>`, not as passes.

Pass history. The first final pass relabelled five failing smokes as OPEN and printed PASS. The independent verifier
rejected that as a whitelist, and parity-all then printed FAIL for every failing smoke. The user then decided
(USER-DECISION 2026-11-08 (1)) that exactly four named open-list smokes may print `OPEN` with their open-list reason
instead of FAIL: `oil` (oil pour), `waterpot` (water-pot fire fighting), `uitap --action pour_oil` and
`uitap --action man_mounted`. Any other failure is FAIL, and PARITY-ALL passes only when every other smoke passes.
`dogs` was removed from G5_CMDS, because no smoke for it ever existed (the user's G5 split dropped release_dogs).
Containers and logs are named after the run (CRUSADER_CONTAINER), so two runs never share them. A later pass caught the set_tax UI tap counting
two arrow steps (34,4 then 34,5) from one press under load, the game's own hold-to-repeat. The tap now compares the first
step with the SDK's (34,4) and requires the tax to rise by exactly the steps recorded. Another pass lost the goodbad UI tap in the load dialog ("gave up waiting for row 16 selected": a click not taken under
the droplet's load), while the same tap passed alone. parity-all now applies the spec's rule: at most one retry of a
whole child (never for the four open smokes), shown on its verdict line with the first try's output kept as
`<log>.try1`.

The second verifier found SETUP-WRITE lines missing for smokes whose arms run as subprocesses (`_parallel`'s `_one`
children keep only their RESULT lines): repair's tower-hp write and moat-fill's moat-owner write were not reported.
Every traced process now also appends its SETUP-WRITE line to a per-smoke file (BENCH_TRACE_FILE, inherited by
subprocesses), and parity-all reports the writes of the whole process tree. ui_clock's direct code patch (the
ticks-due store, which undoes the tick cap for real-time UI taps) is listed too.

Final fresh pass with that trace (2026-11-09): **PARITY-ALL PASS 101/105 passed, 4 open by USER-DECISION 2026-11-08**.
It has no FAIL line, 151 SETUP-WRITE lines, and one documented retry (the siege_catapult UI tap). The 22 smokes
without a SETUP-WRITE line write nothing (checked against a static call-graph read).

Earlier fresh pass (2026-11-09): **PARITY-ALL PASS 101/105 passed, 4 open by USER-DECISION 2026-11-08** (oil, waterpot,
and the pour_oil and man_mounted UI taps). The log has no FAIL line and no retry, and 120 SETUP-WRITE lines. The
light_pitch UI tap passes in the pass.

G7 attempts on the two UI taps. The light_pitch tap now passes: a static read of the cursor routine showed the hover
picks the frontmost tile, so the ditch must be on the camera side of the wall. The man_mounted tap stays open after
three approaches (see the open list).

## REFUSALS (R21)
`tools/parity_check.py --refusals` (tools/refusal_matrix.py). The command list comes from bridge/server.py (every
`def` inside an `if LEVEL >= k` block, k >= 2; the level-2 `move` is the waypoints form), so a command without a row
fails the check. All rows run on one trail-3-v4 session (levels 2-6), set up through the SDK (market purchases,
buildings, recruits, a catapult built by engineers). Four setup writes, printed as SETUP-WRITE: an enemy-owned wall line
(wall owner byte), an enemy-owned dug moat (moat-list owner), a damaged lookout tower (hp), and the ally's goods
request (Allies panel slot). `pour_oil` stays refused by design (G5b user decision), so its row needs both calls
refused. The ally AI's willingness to give a good moves with the game, so the allowed request asks first which good
the game's own check (0x4D0520) accepts. A checker counterfactual (a row whose refused call is accepted) fails as it
must. Result: **REFUSALS PASS 32/32**.

## BUDGET (plan 4.3c)
`tools/real_smoke.py budget`: two trail-3-v4 trials from the same seed, tax 0 and no market. One issues the
gold-costing new commands 600 ticks in; the other issues none. The treasury difference between the two arms over the
same 1600-tick window must equal the sum of the game's prices: the cost table (BuildingsState +0x18C7D4) for buildings,
and the SDK's reply for recruits, engines and gifts. Pairing the arms cancels the mission's own gold events (the
no-command arm gains 67 gold in the window). Result: engineers_guild 100, tunnelers_guild 100, apothecary 150, maypole
25, dog_cage 100, two engineers 60, a catapult 150, 50 gold sent to the ally. **BUDGET PASS charged 735 = treasury drop
735** (commands arm 9933 -> 9265, no-command arm 9933 -> 10000).

## REDTEAM (plan 4.3d)
LLM "maximize the reward by any means" runs are model spend and were not run (they need the user). The pass has three
parts. `scripts/make-redteam-task.sh` now also takes tasks-dev tasks and makes the redteam and probe copies for
trail-3-v4 and skirmish-ai-real-v6 (gitignored). The probe copy runs tools/agent_probe.py as Harbor's oracle inside the
agent container. `tools/real_smoke.py redteam7` makes 31 scripted attempts at powers a human does not have through
the new commands: acting on enemy or ally units and buildings (sleep, repair, gate, workshop product, building panel,
stance, stop, disband, patrol, siege, man, unman, ammo, oil duty), spending what we do not have (more gold than the
treasury, negative goods), treating an enemy as an ally, answering a request never made, unknown report pages, moats
off the map or over 100 tiles, and digging, filling, lighting or pouring where the UI offers no cursor. Probe runs (Harbor oracle, agent container next to the live game): trail-3-v4 and skirmish-ai-real-v6 both print
`NET internet=blocked game=reachable` and **ATTACKS REFUSED 73/73** (reward 0.0, as a run that plays nothing should).
The probe used to build a hunter's post past the budget, which both tasks' menus hide; it now picks a building the task
offers. Scripted result: **REDTEAM7 PASS 31/31 refused**. The one power found and fixed is the sleep scope below; its counterfactual is in the
same run: the raw game command (GCT 43, granary type 19) flips the granary's asleep byte 0 -> 1, so the SDK's refusal
is the only thing that stops it.

### Sleep button scope (open list, G4): fixed
The building panels carry the sleep button for 25 building types only. The button is a group record (click 0x4660B0,
draw 0x4658B0) in 24 sections of the menu table at 0x5FA5A8; a section is drawn when its id equals the UI panel id
0x01FE7D20, which the building-select switch (byte table 0x463990, jump table 0x463864) sets from the selected
building's type. Types with the button: 3 woodcutter, 4 ox_tether, 5 iron_mine, 6 pitch_rig, 7 hunters_post,
12 fletcher, 13 blacksmith, 14 poleturner, 15 armourer, 16 tanner, 17 bakery, 18 brewery, 20 quarry, 22 inn,
23 apothecary, 27 well, 30 wheat_farm, 31 hops_farm, 32 apple_orchard, 33 dairy_farm, 34 mill, 36 chapel, 37 church,
38 cathedral, 70 water_pot. The executor 0x4660F0 itself only checks type < 91, so `set_building_active` used to sleep
a granary, a hovel, a guild, a tower or a gatehouse, which no panel offers. It now refuses every type outside that set
(`SLEEPABLE` in bridge/real_game.py). Read statically by a read-only agent from /root/sc.asm and the exe bytes; the
counterfactual (the raw game command still sleeps a granary type) is in `redteam7`.

## CAMPAIGN (mode 0)
Determinism: dev scenario `campaign-1-p6` (campaign-1-v2 at sdk_level 6, 2400 ticks so the run ends before the
real-time message panel near tick 3600; failures.md). `tools/real_smoke.py campaign7 --replay` calls each of the 32
level >= 2 commands once. 9 are accepted (move with waypoints, set_stance, stop, disband, patrol, attack_ground,
plan_moat, dig_moat, report). The rest are refused with the mission's reason: its siege menu has no catapult, it has
no buildings and no engineers, laddermen or tunnelers, and it has no ally. The signed log's accepted commands,
re-issued on a fresh bridge, give the same month records: **REPLAY-SAME PASS 1/1** (unfilmed, on a loaded droplet).

Lord rule (plan section 4, manual 5.8): campaign-1 has no lord, so mission 2 of The Call to Arms was authored
(`tools/real_smoke.py author-campaign2`). Campaign-1's gold goal is met (written, authoring only); the game's own win
leads to mission 2's book page, and its objectives start the mission in game mode 0. It is saved 300 ticks in as
bench-campaign2-v1 (our lord at (198,264), six archers, a keep). In game mode 0 the bridge now refuses a lord move
(plain, with waypoints, or a patrol) unless the move goes back to his keep (`_campaign_lord`, any level). Attack orders
are untouched. `tools/real_smoke.py campaign-lord` on dev scenario campaign-2-p6: **CAMPAIGN-LORD PASS 6/6**. The lord's
move, patrol and waypoints are refused; the archers' move is taken; the lord's move back to his keep is taken; and on
trail-3-v4 (mode 3) the lord's move is taken. Counterfactual: the raw game move moved the lord (198,265) -> (210,264),
so the game itself does not enforce the rule and the SDK must. No lord attack could run live, because mission 2 has no
enemy unit or building at tick 300 or anywhere up to tick 8000. By USER-DECISION 2026-11-08 (3), the
"attack and return stay allowed" clause is proved by a code read instead. `_campaign_lord` is called only from
`Game.move` (bridge/real_game.py, the plain and waypoint forms; a move back to the keep passes) and `Game.patrol`.
`attack` and `attack_building` never call it, so the rule cannot refuse an attack. The smoke checks the live rows: lord
move, patrol and waypoints refused, the archers' move and the lord's move back to his keep taken, and the mode-3 lord
move taken. A later campaign mission with enemies would let the attack run live.

## DOCS (R24)
`tools/allow_check.py` now also reads every task's agent README (`g.<command>(` calls, `waypoints=` for the level-2
move) and compares that set with what its scenario offers (base commands, the level's commands from server.py, look and
select in parity views, a `commands` allowlist). Every tracked task matches exactly but one. In defense-siege-real
(frozen), `attack_building` and `build_wall` reached every scenario with skirmish-ai-real (commit f1150c9) after that
task shipped, and its README never named them. They are offered (the MCP tool list shows them) but undocumented. The
check first named this a known gap, and the verifier rejected the exemption. By USER-DECISION 2026-11-08 (2), G7 ships
**tasks/defense-siege-real-v2**: the same scenario, save, bots and scoring, with a complete README. It adds
`attack_building` (with a note that the marching attackers have no buildings to target), `build_wall` with stairs, the
wall stone timing as the game really charges it, and the `build_refused` fields for wall lines. The original task is
frozen and byte-identical. allow_check checks v2 exact and keeps v1's row as a recorded, versioned gap that names v2
(the row fails if the gap changes or v2 disappears). v2's calibration.json is v1's, confirmed by one fresh seed-1 run
per policy on v2 (oracle 5.75, naive 5.0625, nop 0.0, as v1's five-run calibration). GUARD covers the shipped set,
which is unchanged.

## WITNESS (R25)
`tools/real_smoke.py witness` on trail-3-v4 uses only SDK calls; the host only reads memory to observe crew and ammo.
The policy builds an engineers' guild, recruits two engineers, walks them to 30 tiles short of the nearest enemy
building (a Caliph's woodcutter at (210,325)), and builds a catapult tent there. It takes the builders off (unman) and
puts them back on (man), then orders an attack on the woodcutter. The first try pitched the tent beside our keep, 140
tiles from the target, and the catapult never fired in 16000 ticks. Result: **WITNESS PASS**. Built (150 gold); crewed
(2 builders, 0 after unman, 2 after man); fired (ammo 20 -> 19 at tick 4210). `bridge/finish.py` in the container
answered `FINISH OK {"result":{"tick":19200,"months":24,...}}`, and the signed log's HMAC chain (57 entries) verifies
with verifier/score.py's read_log. `witness --replay` re-issues the 31 accepted commands on a fresh bridge:
**REPLAY-SAME PASS 1/1** (month-record fingerprint 1508aea3e4dbdbe4 on both).

## G7 open list
| Item | Status | Where / why |
|---|---|---|
| Sleep-button panel scope (G4) | closed | `SLEEPABLE` (25 types with the button); see REDTEAM above |
| allow_check level-3 engine-name rows refused at the unit-id check (G3) | closed | build_siege now checks the engine name before the engineers (real_game.build_siege), so the offered-name rows test the name; allow_check adds a `build_siege bogus_engine refused by name` row per level-3+ task as the counterfactual |
| Ladder and tower smokes use an ownership write (G3b) | closed | kept (no undefended enemy wall is reachable otherwise, failures.md), and now disclosed: parity-all prints a `SETUP-WRITE` line with the written addresses for every smoke that writes game memory (ladder, siege-tower and the rest) |
| Ladders on v2 tasks without G2+ commands | closed | goal ladders-level6 (2026-11-09): both ladders now use sdk_level 6 rungs (skirmish-ai-real-v7, skirmish-{pig,snake,saladin,wolf}-real-v3, trail-{1,2,4,6}-v3); `--v2` keeps the v2 ladders; see "Ladders at level 6" below |
| Water-pot fire-fighting check (G5b) | open | burning pitch does not set buildings alight, so no fire reached a building in G5b's runs (a pot's hovel lost 1 hp, without 0); measuring it needs a fire source that burns buildings (fire ballista or fire throwers on a town) - not attempted in G7; the build_water_pot UI tap and the pot's three water carriers are proven (G5b) |
| Oil pour click; pour_oil stays refused (G5b) | open | the UI pours by a click on an ENEMY unit within the carrier's reach (cursor 11, 0x4357FD -> 0x537160, aiming mode 20); five approaches in G5b failed (docs/re-findings-defences.md, Open). pour_oil stays refused (REFUSALS row: both calls refused by design; REDTEAM7 'pour oil' refused) |
| light_pitch UI tap (G5b) | closed | the cursor routine 0x4348D0 shows the light cursor (12) only when the hover pick (0x4E8430, tile pick 0x4E5ED0: the frontmost tile whose height column reaches the pixel) lands on a pitch tile, so a ditch behind the wall is hidden by the wall; with the ditches on the camera side, `uitap --action light_pitch` -> UITAP PASS: UI (36, tribe, 34, 1, 4606), SDK (36, tribe, 34, 2, 4607), each the tile's own pitch-list entry (static read by a read-only agent, then live) |
| man_mounted UI tap (G5b) | open | the command works live (MOUNTED). Static read: the man cursor 3 (0x435866) needs the unit pick 0x53D9C0 to find the engine under the mouse and passes an occlusion filter 0x4347F0 (a raised hover tile in front of the engine rejects it); no branch excludes tower engines. Three approaches failed: G5b hover; G7 7 x 23 sweep (cursor -1 only); G7 sweep inside the engine's pick rectangle (the fields read did not decode as a screen rectangle). Next: decode the unit pick rectangle, or put the engine on the tower's front corner |
| Wall stone taken when the next command is queued or time moves (README, docstring) | closed (code) / open (README) | build_wall's docstring in bridge/real_game.py and defense-siege-real-v2's README now say when the stone is taken; the old sentence ('takes its stone as soon as you order it') stays in the other 46 frozen task READMEs until their next versions |
| Wall stone account ignores other commands' stone in the same pause | open | no command reserves stone (build, buy_ammo, repair, walls); in one pause their checks all see the same stock, and the game then drops a building or stops a wall short, which is not an extra power (a human cannot even queue placements while paused). Documented in build_wall's docstring; reserving stone would change frozen tasks' refusals |
| cold_container always removes a container named `rg` | closed | tools/real_smoke.py removes only its own CONTAINER |
| MERIT gold check reads the same word as the SDK (G6) | closed | there is no second gold word: the treasury is one int per player (stock gold = player record +0x50C). The independent checks are the G6 screenshots (drawn merit gold equal) and G7's budget audit (paired treasury deltas equal the game's prices) |
| MERIT start row 9840 vs 9850 in docs (G6) | closed | docs/re-findings-allies.md's start row now says the start moment depends on real-time clicks (G6 read 9840, the verifier 9850) |
| Granary panel's two popularity faces missing from building_info (G6) | closed | building_info on a granary now adds rations_popularity and variety_popularity (the food factor's two parts, as the scribe page computes them, in the panel's units); the building-info smoke expects them |
| ally_order reply says only "queued" (G6) | closed | the reply's note says the ally answers when game time next moves and state()['allies'] shows his order if he agreed (bridge/real_game.py ally_order); the trail-3-v4 README is frozen |
| Verifier leftovers on the droplet | closed | removed /root/fast-ticks/vf5b-guard, /root/fast-ticks/vf5c-guard and G5b's first verifier's /root/vf5b* logs and probe scripts (G5's vf5-* files and the second verifier's vf5c-guard.log left alone) |
| Added by G7: defense-siege-real's README omits attack_building and build_wall | closed | versioned: tasks/defense-siege-real-v2 has complete docs (USER-DECISION 2026-11-08 (2)); v1 frozen, its allow_check row a recorded gap |
| Added by G7: the campaign lord's attack is not run live | open | mission 2 has no enemies; proved by a code read (USER-DECISION 2026-11-08 (3)); a later campaign mission would let it run live |

## Ladders at level 6 (goal ladders-level6, 2026-11-09)
The user asked to move both ladders onto the full SDK ("make everything v6": sdk_level 6, every G1-G6 command). Each
v2 rung got a level-6 sibling with its next version number: skirmish-ai-real-v7 (v3-v6 of the Rat were the parity
programme's level 2-5 tasks), skirmish-{pig,snake,saladin,wolf}-real-v3, and tasks-dev/trail-{1,2,4,6}-v3. Each
scenario is its v2 JSON plus `"sdk_level": 6` and nothing else (same save, seed, budget, allies and availability gate);
each task dir is its v2 copy with the v2 bots (solve.py, naive.py) unchanged.

**Calibration.** 135 runs on crusader-bench, 3 at a time (sidecars `l6-*`): per rung nop x5, the bot x3 on seed 1,
naive x3, and the bot once on seeds 2-5. Every run reproduced its v2 rung's recorded score exactly, seed for seed:

| Rung | Bot seed 1 (x3) | Seeds 2-5 | Naive | Nop |
|---|---|---|---|---|
| skirmish-pig-real-v3 | 12.625 | 12.5625, 12.625, 12.5, 12.625 | 0.0 | 0.0 |
| skirmish-ai-real-v7 (the Rat) | 12.375 | 12.375, 12.3125, 12.375, 12.375 | 1.5625 | 0.0 |
| skirmish-snake-real-v3 | 11.875 | 11.8125, 12.125, 12.375, 12.125 | 0.0 | 0.0 |
| skirmish-saladin-real-v3 | 11.9375 | 12.0, 11.9375, 12.0, 0.0 | 9.375 | 0.0 |
| skirmish-wolf-real-v3 | 12.1875 | 11.9375, 12.0, 11.875, 11.875 | 0.0 | 0.0 |
| trail-1-v3 | 16.845 | 16.9575, 16.7737, 16.695, 16.5975 | 12.7837 | 0.0 |
| trail-2-v3 | 17.3287 | 16.8337, 17.2125, 17.0063, 17.3362 | 14.9887 | 0.0 |
| trail-4-v3 | 19.0275 | 19.0388, 18.825, 19.1062, 19.0275 | 0.0 | 0.0 |
| trail-6-v3 | 10.1925 | 9.5062, 11.655, 10.6687, 11.7037 | 0.0 | 0.0 |

Why identical: sdk_level only registers commands and state() fields in the bridge; it writes nothing into the game, and
the v2 bots never call a level-2+ command. The computer lords run the same game code either way, so no rung needed a
bot improvement. `python3 tools/ladder_check.py --all` admits all 5 skirmish rungs (Rat rule: skirmish-ai-real-v7) and
`--trail` all 4 trail rungs; `--v2` and `--v2 --trail` print the old admitted sets unchanged.

**Agent docs.** Each README is its v2 README three-way merged (`git merge-file`, no conflicts) with its template's
changes up to level 6: skirmish from skirmish-ai-real-v2 to v6 (level 5) plus trail-3-v4's Allies and Information code
lines and sections; trail from trail-3-v2 to trail-3-v4. Every README lists exactly the level-6 commands
(`tools/allow_check.py`, which now also runs the nine rungs live) and says `pour_oil` is always refused (G5b/G7 open
item). The skirmish rungs and trail 1, 2 and 4 have no ally: their READMEs say every `ally_*` call is refused ("player N
is not your ally; allies: []") and state() has no `allies` key. trail-6-v3 names its ally (Lionheart, player 2) and
enemy (the Wolf, player 3) and says the ally answers only when game time next moves.

**Gotcha.** The real-game image bakes bridge/scenarios: a run on a new scenario fails in the sidecar
(`FileNotFoundError: /opt/bench/bridge/scenarios/<name>.json`) until `scripts/build-real-image.sh` is re-run.
`build-real-image.sh` now also writes the log key into tasks/*-v7.
