# SDK parity program

Goal: an agent can do, through the SDK, everything a human player can do in Stronghold Crusader 1.41, the way a human
does it. That means the same game command the UI sends, the same refusals, the same costs and timings, and the same
visibility, with no extra powers. The purpose is an RL environment (see `.ultragoal/memory/project-purpose-rl-env.md`).
The research and the full parity matrix are in `docs/sdk-parity-plan.md`; the multi-lord gaps that motivate this are in
`logs/astra-trail-advice.md`.

The program is seven headless goals, run one at a time in the main checkout. A manager goal launches each one, reads
its archive, and rewrites the next brief from what it found.

## Shared context (every goal)
- **User decisions (2026-11-06):**
  - UI actions for the UI-tap recorder are performed by automated xdotool clicks on the droplet, unattended. Clicks
    need mousedown/sleep/mouseup, and UI placement refuses while paused (memory).
  - If the game itself does not refuse something a mission's menu hides, add the check to the SDK and ship new task
    versions with fresh calibration. Old task versions stay frozen.
  - Lean rigor (one fresh verifier per goal). Frontier execution (each goal implements itself).
- **Scope:** skirmish and Crusader Trail (game mode 3) first. Campaign mode (0) gets its determinism re-check in G7
  only.
- **Out of scope:** the map and scenario editor, menus outside a match, multiplayer and chat, speed and view controls,
  Definitive Edition content and cheats (plan §1).
- **Parity rules** (plan §4, apply to every new command):
  - the UI-tap equivalence record;
  - game costs and refusals, never bridge constants;
  - new `state()` fields only when a panel shows them, and parity tasks filter them by camera;
  - queued only through the mailbox. UI writes use the in-frame op, never a host write mid-frame.
- **Each new command ships with:**
  - an SDK method (`sdk/crusader/__init__.py`);
  - a `Game` method (`bridge/real_game.py`) and a `ParityGame` override (`bridge/parity.py`);
  - a `@command` in `bridge/server.py`, gated per scenario `"commands"` so existing tasks stay byte-identical;
  - agent docs only in the tasks that offer it;
  - a `tools/real_smoke.py <name>` check that prints `<NAME> PASS|FAIL`, with a counterfactual run.
- **Every goal ends with:**
  - `scripts/reproduce.sh` printing `GUARD PASS` (shipped tasks unchanged);
  - a determinism and replay check of a run that uses its new commands (`tools/film.py compare` → REPLAY-SAME).
- **Hard constraints:**
  - Never commit game files, the exe, UCP3, images or secrets. Never touch /root/saves/user. Never `git reset main`.
    `.ultragoal/` and `logs/` stay out of commits. There is no git remote.
  - No model spend, and no droplet resize or paid service without asking the user.
  - VNC stays off in scored runs. The game runs only on `crusader-bench` (`sh scripts/on-droplet.sh <cmd>`).
  - Commit messages end with "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>".
- Read `.ultragoal/memory/MEMORY.md` and the facts, patterns and failures topic files first.

## Program map
| # | Goal slug | Phases | Depth | Why it is its own goal |
|---|---|---|---|---|
| G1 | parity-foundations | P0: UI-tap recorder, in-frame write op, order helper, availability gate (S2), siege lifecycle spike (S1) | deep 60 | The two riskiest unknowns. Their findings rewrite G3 and maybe shipped tasks. |
| G2 | unit-commands-recruits | P1 and P2: stances, stop, disband, patrol, waypoints, attack ground and wall; guilds, stables, cathedral, apothecary; engineers, laddermen, tunnelers, monks, knights | deep 60 | Cheapest and broadest; needs G1's recorder and order helper. |
| G3 | siege-engines | P3: siege tents, the six engines, crews, ammo, cows, ladders, tunnels | deep 60 (split in two if S1 says deeper hooking) | Highest value and risk; its scope is set by S1. |
| G4 | economy-upkeep | P4 and P6: ox tether, pitch rig, repair, sleep; workshop product switch, granary food bans, good and bad things | deep 60 | Economy mechanisms, checked with delivery and eaten counters. |
| G5 | castle-defences | P5: gates, drawbridge, moat, pitch ditch and fire, killing pits, oil, dogs, mounted engines, low walls, crenellations, gatehouse orientation | deep 60 | Uses G3's engines and G2's diggers. |
| G6 | allies-and-information | P7 and P8: ally orders, goods and answers; report panels, building info, merit | deep 60 | Its own spike (the ally handler is not decompiled) and screenshot-checked panels. |
| G7 | parity-regression-witness | P9: refusal matrix, budget audit, red-team pass, campaign re-check, docs, an SDK-only witness using siege on trail 3 or 7 | deep 60 | Fresh eyes over the whole surface before calling parity done. |

All goals are sequential. They share `bridge/real_game.py`, the bench-bridge `init.lua`, `tools/real_smoke.py` and the
droplet's Docker daemon, so none can run in parallel.

## G1 brief: parity-foundations
Build the shared plumbing and settle the two riskiest unknowns of the SDK parity program (docs/sdk-parity-program.md;
plan docs/sdk-parity-plan.md P0 and §6). Deliver:
1. **A UI-tap recorder.** A bench-bridge hook copies every `queueCommand` type and p0..p5 (0x00489100) into a ring
   buffer. `real_smoke.py uitap --action <name>` drives the action in the real UI with xdotool on a slowed match and
   prints the queued tuple. Prove it on set_tax and one building placement: the tuple equals what the SDK already
   queues.
2. **An in-frame UI-write op** for writes the UI itself makes, never a host write mid-frame.
3. **A generic order helper:** `Game._order(unit_ids, instruction, *params)`.
4. **Spike S2, the availability gate.** Find out whether the game refuses buildings and troops a mission's menu hides.
   Locate the per-map availability flags. If the game does not refuse them, add the refusal to build, recruit and
   find_sites. Ship new versions of affected tasks with fresh calibration (user decision), and show `AVAILABILITY PASS`:
   refused on a mission that hides the item, accepted where offered.
5. **Spike S1, the siege lifecycle.** With the recorder, find:
   - the command that places a siege tent;
   - how gold is charged;
   - how an engine spawns as a unit;
   - the crew instruction parameters.

   Get one catapult built and crewed through raw commands on a skirmish save. Write the findings and a verdict
   ("P3 is wrapper work" or "P3 needs deeper hooking") to `docs/re-findings-siege.md`.

End with a `GUARD PASS` from reproduce.sh, and with these facts recorded in memory.

## G2 brief: unit-commands-recruits
Written by the manager from G1's archive (.ultragoal/goals/archive/parity-foundations.md). Plan: docs/sdk-parity-plan.md
P1 and P2, rubric rows R3-R7. Build on G1's tools: the UI-tap recorder (`real_smoke.py uitap`), the in-frame write op
(0x7F000003) and `Game._order`. Deliver:
1. **Unit commands** (P1): `set_stance`, `stop`, `disband`, `patrol`, `move(..., waypoints=)`, `attack_ground`,
   `attack_wall`. Each one's queued tuple is recorded from the real UI with uitap first and must equal what the SDK
   queues. Live checks STANCE, STOP, DISBAND, PATROL, ATTACK-GROUND, ATTACK-WALL as specified in the plan, each with a
   counterfactual run.
2. **Military buildings and recruits** (P2): engineers' guild, tunnelers' guild, stables, cathedral, apothecary; and
   engineer, laddermen, tunneler, monk, knight. Checks GUILDS and RECRUIT2. **G1 found the game recruits engineers with
   no engineers' guild**, so the SDK must refuse every recruit whose producing building is missing (guild, cathedral,
   stables plus horse for knights), the way the UI greys it out. Verify each refusal in the UI first (uitap or a
   screenshot of the greyed button) so the SDK refuses exactly what a human cannot do, no more.
3. **The availability gate covers everything new:** new buildings and recruits go through G1's menu gate
   (`Game.menu`, `game_refuses(..., menu=True)`), with a refusal test on a map that hides one.
4. **The ladders move to the gated tasks:** G1 left both ladders (README "Skirmish ladder" and "Trail ladder",
   tools/ladder_check.py) pointing at the ungated v1 tasks, where an agent can place a hunter's post a human can't.
   Point them at the `-v2` versions. Re-admit by the existing rule; G1 showed the v2 calibrations equal v1, so reuse
   that evidence where it applies and re-run only what changed. The GUARD set stays on v1 (it proves frozen tasks are
   unchanged). Every task that offers a new command gets a new version; the old ones stay byte-identical.
5. **Agent docs:** the new commands appear only in the docs of tasks that offer them.

End with `GUARD PASS`, a REPLAY-SAME check of one run that uses the new commands, `ladder_check.py` and
`ladder_check.py --trail` both PASS on the v2 ladders, the findings in memory, and the work committed. Out of scope:
siege engines and the crew order (G3; also fix the siege smoke's no-order control there), and anything in G4-G7.

## G3 is split in two (manager, from G1 and G2's archives)
S1's verdict was "P3 is wrapper work", so no deeper hooking is needed. P3 still holds a crew spike, six engines and
four mechanisms, which is more than one 60-turn goal should hold, so it runs as G3a and then G3b. Both build on G1's
uitap recorder and order helper, and on G2's `sdk_level` gating: new siege commands exist only where a scenario sets
`"sdk_level": 3`, so v1, v2 and v3 tasks stay byte-identical. Every new building or engine goes through G1's menu
gate. Plan: docs/sdk-parity-plan.md P3, rows R8-R10; findings: docs/re-findings-siege.md.

## G3a brief: siege-engines-core
1. **The crew spike first** (user decision 2026-11-06, deferred from G1). Settle what crew does in 1.41 and when the
   game accepts a man order:
   - record a real UI man order with uitap, with engineers selected and the man cursor showing over an own engine;
   - read the instruction-16/17 handler (around 0x527C80);
   - measure, over >= 3 runs each, fire rate and first-hit delay for a crewed engine versus one whose builders were
     sent away.

   Write the answer into docs/re-findings-siege.md under "## Crew". If crew changes nothing measurable for some
   engine, say so with the numbers and do not invent a refusal the game does not make. If the man order cannot be
   made to work after 3 documented approaches, pause and report to the manager rather than rewording the rubric.
2. **`build_siege`, `man`, `unman`**, and engine ids accepted by move, attack and attack_building. `state()` lists
   engines with type names, but only what the UI shows.
3. **Engines:** catapult, trebuchet and battering ram, each with a live check and a counterfactual (plan R8-R9; the
   ram reduces a gatehouse's hp).
4. **`buy_ammo` (the AMMO check).**
5. **Refusals:** too little gold, an engine the map does not offer, and a short crew only if the spike shows the game
   enforces one.
6. **Fix the siege smoke's no-order control** so it reuses the ordered run's target (G1's verifier note).

End with `GUARD PASS`, REPLAY-SAME on a run that uses siege commands, the findings in memory, and the work committed.

## G3b brief: siege-engines-assault
Written by the manager from G3a's archive (.ultragoal/goals/archive/siege-engines-core.md). Same rules as G3a:
- new commands only at `"sdk_level": 3`;
- everything through G1's menu gate, recorded from the real UI with uitap first;
- one live check per item with a counterfactual.

G3a's facts to build on:
- crew is all-or-nothing and the game enforces it;
- the siege tower is mapper 192 / unit 58 (hp 240000), the ram is 193 / unit 59;
- buy ammo is GCT 86;
- the shared game-process lookup is race-safe now;
- the test scenario is `skirmish-siege-v1`.

Deliver:
1. **Siege tower:** it docks on an enemy wall, and a swordsman walks onto the wall top over it (his tile gets wall
   height); a counterfactual without the tower.
2. **Portable shield:** an escorted unit loses less hp to arrows than in the counterfactual.
3. **Fire ballista:** kills infantry, against a counterfactual.
4. **`throw_cow`:** the cow count drops by 1 and a carcass lands, plus the game's refusal with no cows.
5. **`set_ladder`** (laddermen against a wall tile; a unit climbs it) and **`dig_tunnel`** (tunnelers; the target loses
   hp when the tunnel collapses).
6. **A playable siege task:** a gated version (sdk_level 3) of trail-3 or trail-7, whichever better needs siege, plus a
   level-3 version of skirmish-ai-real.
   - Agent docs list the siege and G2 commands only in these tasks.
   - Each gets fresh calibration by the existing rule, nop at least.
   - The trail task is the one G7's SDK-only witness will use.
   - Old versions stay byte-identical.

End with `GUARD PASS`, REPLAY-SAME on a run using the new commands, the findings in docs/re-findings-siege.md and
memory, and the work committed. If any one engine or mechanism is infeasible after 3 documented approaches, pause and
report to the manager rather than rewording the rubric. Out of scope: tower-mounted engines and anything in G4-G7.

## G4 brief: economy-upkeep
Written by the manager from G1-G3b's archives. Plan: docs/sdk-parity-plan.md P4 and P6, rows R11, R12 and R16-R18.

Patterns established so far, to reuse:
- record every new command from the real UI with `real_smoke.py uitap` first;
- route everything through G1's menu gate;
- gate new commands behind a new `"sdk_level": 4`, so every older task version stays byte-identical (G2 used 2,
  G3 used 3);
- one live check per item, each with a counterfactual;
- G3b's lesson: when the game does something on its own (idle archers, a crewed fire ballista), the counterfactual is
  "without the thing", not "without the order".

Deliver:
1. **P4, upkeep:**
   - the ox tether, checked with a delivery counter (OXCHAIN);
   - the pitch rig on marsh (PITCH);
   - `repair`, with the game's own wood and stone cost, refused with an enemy within the game's radius. Check the
     radius in the game; don't assume 30 tiles;
   - `set_building_active` (SLEEP).
2. **P6, workshops, granary, fear factor:**
   - `set_workshop_product` (WORKSHOP), only for products the map can make;
   - `set_food_allowed` (FOODBAN, closing the month identity stock change = delivered - eaten);
   - every good and bad thing the 1.41 town menu offers, buildable through `build()`;
   - FEAR: fear level and its popularity term move as the game's own numbers say, and production per worker changes
     against the counterfactual.
3. **A playable task:** `tasks/skirmish-ai-real-v5`, v4 plus sdk_level 4. Agent docs list all commands up to level 4
   only there. Fresh calibration by the existing rule.

End with `GUARD PASS`, REPLAY-SAME on a run that uses the new commands, the findings in a `docs/re-findings-economy.md`
and in memory, and the work committed. If one item is infeasible after 3 documented approaches, pause and report to
the manager rather than rewording the rubric. Out of scope: P4's oil smelter, braziers, killing pits, dog cages and
water pots (G5 castle defences), and anything in G5-G7.

## G5 brief: castle-defences
Written by the manager from G1-G4's archives. Plan: docs/sdk-parity-plan.md P5, rows R13-R15.

Same rules as before:
- record each new command from the real UI with uitap first;
- route everything through G1's menu gate;
- new commands only at `"sdk_level": 5`, so every older task version stays byte-identical;
- one live check per item, each with a counterfactual. When the game acts on its own, the counterfactual is "without
  the thing" (G3b).

Where the game's raw command skips a check its UI makes, call the game's own check through G4's bench-bridge op, and
don't copy constants. G4 lessons for the smokes:
- read the state before the queued command can land;
- UI taps wait for the button's command to appear in the ring.

Deliver:
1. **Gates and the drawbridge:** `set_gate` (GATE). Gatehouse orientation as the UI offers it.
2. **Moat:** `plan_moat` (plan and un-plan), `dig_moat` with the game's diggers only, and `fill_moat` on an enemy moat
   (MOAT: water tiles appear, the cost is charged, crossing is blocked).
3. **Walls:** low walls and crenellations through `build_wall(kind=...)`, and `delete_wall` for own walls, moat plans
   and pitch tiles (the Delete tool).
4. **Pitch and oil:**
   - the pitch ditch and `light_pitch` near a brazier (PITCH-FIRE);
   - the oil smelter, `oil_duty` and `pour_oil` (OIL).
5. **Killing pits** (KPIT), **dog cages** with `release_dogs`, **braziers** and **water pots**. The last four were
   deferred from G4.
6. **Tower-mounted engines:** mangonel and ballista built on a tower and manned (MOUNTED). G1 saw GCT 42 sent from
   building panels with mangonel and ballista ids.
7. **The tunnel mystery from G3b:** every save except the Rat's refuses all tunnel spots. Find out why from the game
   (moats and terrain are this goal's ground), and fix the SDK if it refuses something the UI allows.
8. **A playable task:** `tasks/skirmish-ai-real-v6`, v5 plus sdk_level 5. Agent docs list commands up to level 5 only
   there. Fresh calibration by the existing rule.

End with `GUARD PASS`, REPLAY-SAME on a run that uses the new commands, the findings in `docs/re-findings-defences.md`
and in memory, and the work committed. If one item is infeasible after 3 documented approaches, pause and report to
the manager rather than rewording the rubric. If the scope will clearly not fit 60 turns, finish items 1-3 and 8
first, then pause and report rather than rushing the rest. Out of scope: anything in G6-G7.

## G5b brief: castle-defences-live
Written by the manager from G5's archive, after the user chose "Split" (2026-11-07). G5 shipped the level-5 commands;
six of them are recorded from the UI but have no live effect shown, and three (`light_pitch`, `pour_oil`,
`fill_moat`) refuse every request. Start from `docs/re-findings-defences.md`, "Open (moved to G5b)": it has the
addresses, cursors and what was already tried.

Same rules as G5: uitap first, G1's menu gate, one live check per item with a "without the thing" counterfactual, the
game's own checks through G4's bench-bridge op. Stay at `"sdk_level": 5` and update `tasks/skirmish-ai-real-v6` in
place (it has not been used for training); any change that alters behaviour below level 5 must re-version instead.

First, a spike: read the game's handler for each mechanism (decompile with the tools in memory, or a mailbox probe)
before any more live tries. G5 tried each one live 3 times without the handler, which is why it stalled.

Deliver:
1. **Crenellations:** find what the kind-26 line needs to change a tile, then show a crenellated wall tile appears and
   protects (archers on it take less damage than on a plain wall).
2. **Tower-mounted engines (MOUNTED):** find how the game crews a tower engine (it is not instruction 16 or a move),
   then a crewed tower mangonel or ballista fires at enemies; the counterfactual is the same tower without crew.
3. **Lighting pitch (PITCH-FIRE):** find the brazier table the light-pitch cursor reads, enable `light_pitch` on
   exactly what the UI allows, and show a lit ditch burns invaders; the counterfactual is the unlit ditch.
4. **Pouring oil (OIL):** find the pot field on an oil engineer, enable `pour_oil` once a pot is carried, and show the
   oil damages units; the counterfactual is the same engineer without a pot.
5. **Water pots (WATERPOT):** measure fire fighting: a fire near a water pot burns less than one without.
6. **Filling an enemy moat:** complete the fill-cursor rule (our own finished moat answers non-zero but shows no
   cursor), enable `fill_moat` on exactly what the UI offers, and show an enemy moat tile filled and crossable.
7. **G5 verifier notes:** `tools/allow_check.py` and `scripts/reproduce.sh` must use the container name they are given
   (this caused clicks into another session's game in G5); `build_wall(kind="low_wall")` must report its real cost;
   the two lord-based refusal rows must use a unit that is refused for the reason the row names; the v6 agent docs
   must say which commands work. Delete G5's verifier leftovers on the droplet (`/root/vfg5`,
   `/root/fast-ticks/vf-g5c`) and nothing else.
8. Recalibrate v6 by the existing rule if items 1-6 change what its oracle or naive can do.

End with `GUARD PASS`, REPLAY-SAME on a run that uses the newly enabled commands, findings in
`docs/re-findings-defences.md` and memory, and the work committed. If a mechanism is still infeasible after the
handler spike plus 3 documented live approaches, keep its command refusing, document it, and pause and report to the
manager rather than rewording the rubric. Out of scope: anything in G6-G7. Never touch containers you did not create.

## G6 brief: allies-and-information
Written by the manager from G1-G5b's archives. Plan: docs/sdk-parity-plan.md P7 and P8, rows R19-R20.

Same rules as G2-G5b: uitap first, G1's menu gate, one live check per item with a "without the thing" counterfactual,
the game's own checks through G4's bench-bridge op rather than copied constants. New commands only at
`"sdk_level": 6`, so every older task version stays byte-identical (GUARD PASS 24/24, ALLOW-CHECK). Lessons to reuse:
- read the game's handler before live tries (G5b's spike unblocked what G5 stalled on after 3 live tries each);
- read the state before a queued command can land, and wait for the panel button's command in the ring (G4);
- pass the container name through every tool; never touch `sc`, `peek8`, `g5walls` or any container you did not create.

First, a spike: the ally handler is not decompiled. Find the Allies panel's commands (attack, defend, request goods,
send goods, answer a request) with uitap and read their handlers before writing SDK code.

Deliver:
1. **Ally orders (ALLY-ATTACK):** `ally_order(ally, "attack"|"defend", target)` on a trail mission with an AI ally.
   After an attack order the ally's army moves toward the target's keep and the target takes damage within the
   window; without the order it does not. If the AI refuses, record the game's answer; acceptance is not required.
2. **Ally goods (ALLY-GOODS):** `ally_send_goods` takes goods from our stock into the ally's;
   `ally_request_goods` and `ally_answer` follow the game's answer. `state()["allies"]` shows only what the Allies
   panel shows (requests, needs help, attacking or defending).
3. **Reports (REPORT):** `report(page)` for each scribe page the UI has. Every popularity factor equals the number
   drawn on the panel, checked by screenshot (`tools/shot.sh`) on one save at three moments (crowding, tax, food).
4. **Building info:** `building_info(id)` returns only fields the building panel prints, gated to buildings on screen
   as the parity view rules say.
5. **Merit (MERIT):** merit gold and troop counts equal an independent unit scan.
6. **Playable task:** a level-6 trail task (e.g. `tasks-dev/trail-3-v4`, v3 plus sdk_level 6) so allies exist; agent
   docs list commands up to level 6 only there. Fresh calibration by the existing rule (G3b's nop-count rule for trails).

End with `GUARD PASS`, ALLOW-CHECK PASS, REPLAY-SAME on a run that uses an ally command, findings in
`docs/re-findings-allies.md` and memory, and the work committed. If one item is infeasible after the spike plus 3
documented live approaches, pause and report to the manager rather than rewording the rubric. Out of scope: G7's list.

## G7 open list (collected by the manager)
Status after G7 (2026-11-09; details and evidence in docs/re-findings-g7.md, "G7 open list"):
- Sleep-button panel scope (G4): **closed**. Only 25 building types carry the zz button, and `set_building_active`
  now refuses the rest (it used to sleep granaries, hovels, guilds, towers and gatehouses).
- allow_check's level-3 engine-name rows (G3): **closed**. The engine name is read before the unit ids, and a
  bogus-engine row proves it.
- Ladder and tower smokes use an ownership write (G3b): **closed by disclosure**. parity-all prints a SETUP-WRITE line
  for every smoke that writes game memory.
- Ladders still sit on v2 tasks without the G2+ commands: **open**, for the user. Both ladder checks still PASS.
- Water-pot fire fighting: **open** (no fire reached a building). parity-all prints it OPEN by USER-DECISION
  2026-11-08 (1).
- Oil pour click, and `pour_oil` staying refused: **open** after G5b's five approaches. Its smoke and UI tap print OPEN
  in parity-all.
- `light_pitch` UI tap: **closed**. The light cursor needs the hovered frontmost tile to be the pitch tile, so the
  ditch must be on the camera side of the wall; the UI tap now passes.
- `man_mounted` UI tap: **open** after three approaches (the occlusion filter 0x4347F0 is the lead). It prints OPEN in
  parity-all. The command works live.
- Wall stone timing (README and `build_wall` docstring): **closed in code** and in defense-siege-real-v2's docs.
  **Open** in the other frozen task READMEs (46 of them), until their next versions.
- The wall stone account ignores other commands' stone in the same pause: **open, documented**. The game stops a line
  short, which is not an extra power.
- `real_smoke.cold_container` removed `rg`: **closed**.
- MERIT gold check reads the same word as the SDK: **closed**. There is no second gold word; screenshots and the
  budget audit are the independent sources.
- MERIT start row 9840 vs 9850: **closed** (the docs note the run-to-run variation).
- Granary panel's popularity faces missing from `building_info`: **closed** (rations_popularity, variety_popularity).
- `ally_order` reply says only "queued": **closed**. The reply's note points to `state()["allies"]`.
- Verifier leftovers on the droplet: **closed** (removed).
- Added by G7: defense-siege-real (frozen) never documented `attack_building` and `build_wall`. **Closed by
  versioning**: defense-siege-real-v2 ships the same game with complete docs (USER-DECISION 2026-11-08 (2)).
- Added by G7: the campaign lord's attack order is proved by a code read, not a live run, because campaign mission 2
  has no enemies (USER-DECISION 2026-11-08 (3)). A later campaign mission with enemies would let it run live.

## G7 brief: parity-regression-witness
Written by the manager from G1-G6's archives. Plan: docs/sdk-parity-plan.md P9, section 4 and rows R21-R25, plus the
campaign re-check (plan lines 77-78 and the lord-control row). This is the last goal: fresh eyes over the whole surface.

Deliver:
1. **One aggregate smoke:** `tools/real_smoke.py parity-all` runs every parity smoke from G1-G6 in one fresh pass and
   prints `PARITY-ALL PASS` with no FAIL lines. Smokes that need a setup write say so in their output.
2. **Refusal matrix (R21):** `tools/parity_check.py --refusals` covers every command added in G1-G6, one UI-refused and
   one UI-allowed call each on the same save, and prints `REFUSALS PASS n/n`.
3. **Budget audit (plan 4.3c):** across one level-6 trial, gold charged by new commands equals the treasury drop.
4. **Red-team pass (plan 4.3d):** `scripts/make-redteam-task.sh` on the level-5/6 tasks; any extra power found is
   fixed or refused, with a counterfactual.
5. **Campaign re-check:** each new command in a historical campaign mission (mode 0): replay determinism, and lord
   moves refused in mode 0 as the manual says.
6. **Docs (R24):** `tools/allow_check.py` proves each task's agent docs list exactly the commands its level offers,
   and the agent image holds README.md only.
7. **SDK-only witness (R25):** a trail-3 or trail-7 run using only SDK calls that builds a siege engine, crews it and
   fires it; its signed log verifies with `bridge/finish.py`, and it replays REPLAY-SAME. Record both in the archive
   as a checked rubric item naming R25 or witness, with the `finish.py` OK in its evidence line.
8. **The G7 open list above:** close each item or record why it stays open in `docs/re-findings-*.md`. Ladders stay on
   their current tasks (the user decides that separately); `python3 tools/ladder_check.py` and
   `python3 tools/ladder_check.py --trail` must still print PASS.

End with `GUARD PASS` from `sh scripts/reproduce.sh`, findings and memory updated, the work committed, and no game
files, exe, UCP3 or secrets in git. If one item is infeasible after 3 documented approaches, pause and report to the
manager rather than rewording the rubric. Never touch `sc`, `peek8`, `g5walls` or any container you did not create.

## G6-G7 briefs
These are written by the manager after each previous goal, from that goal's archive. The starting point for each is
the plan's phase section and its rubric rows: R3-R7 for G2, R8-R10 and R25 for G3 (whose first spike is the crew order: the user deferred it from G1 on 2026-11-06; see docs/re-findings-siege.md), R11, R12 and R16-R18 for G4,
R13-R15 for G5, R19 and R20 for G6, and R21-R25 plus the campaign re-check for G7.

## Follow-up brief: ladders-level6
Written by the manager after the program closed (2026-11-09). The user asked to move both ladders onto the full SDK
("make everything v6", meaning sdk_level 6, the level that has every G1-G6 command).

Today the ladders admit only v2 tasks, which have none of the new commands: skirmish pig, ai (the Rat), snake, saladin
and wolf (`tasks/skirmish-*-real-v2`), and trail 1, 2, 4 and 6 (`tasks-dev/trail-N-v2`). Caliph, trail-3, 5, 7 and 8
were rejected candidates.

Deliver:
1. **A level-6 version of every rung**, named with that task's next version number: `skirmish-ai-real-v7`,
   `skirmish-{pig,snake,saladin,wolf}-real-v3`, `trail-{1,2,4,6}-v3` (trail tasks stay in tasks-dev). Each is its v2
   plus `"sdk_level": 6` and whatever the newer versions changed (`skirmish-ai-real-v6` and `tasks-dev/trail-3-v4` are
   the templates). The v2 tasks and every other existing task stay byte-identical (GUARD PASS 24/24).
2. **Agent docs:** each new README lists exactly the level-6 commands (ALLOW-CHECK PASS), says which commands are
   refused and why (the G5b/G7 open list: `pour_oil`), and is generous: costs, refusals, timing, the ally reply note on
   trail tasks. Copy from v6/trail-3-v4's README and adjust to the mission.
3. **Calibration** of every new rung by `tools/ladder_check.py`'s admission rule: nop 0 on >= 5 runs, the winning bot
   identical on seed 1 (>= 3 runs), winning >= 4 of seeds 1-5, naive's median below the bot's. The v2 bots should
   still win; if a rung's bot no longer wins at level 6 (for example the AI uses the same new powers), improve the bot
   with level-6 commands rather than dropping the rung, and record why.
4. **Ladder switch:** `tools/ladder_check.py --all` and `--trail` check the level-6 rungs (the Rat rule becomes
   `skirmish-ai-real-v7`), and a `--v2` flag keeps the old ladders checkable as a fixed baseline. Both new ladders print
   PASS with >= 4 admitted rungs each, and the v2 ladders still pass.
5. **Build script:** `scripts/build-real-image.sh` writes the log key into the new tasks.
6. **Docs:** the program doc, `docs/` findings and memory say which tasks the ladders now use and why.

End with GUARD PASS, ALLOW-CHECK PASS, a REPLAY-SAME on one level-6 rung's bot run, and the work committed. Use
parallel containers where the droplet allows (median of >= 3 runs; CPU steal makes single runs noisy). If a rung
cannot be admitted after 3 documented bot improvements, pause and report to the manager. Never touch `sc`, `peek8`,
`g5walls` or any container you did not create. No model spend; no droplet resize without asking.

### Outcome: ladders-level6 (2026-11-09)
Both ladders now use sdk_level 6 rungs. `python3 tools/ladder_check.py --all` checks the skirmish ladder
skirmish-ai-real-v7 (the Rat rule) and skirmish-{pig,snake,saladin,wolf}-real-v3, and `--trail` checks
tasks-dev/trail-{1,2,4,6}-v3. Each rung is its v2 task plus `"sdk_level": 6`, so agents training on the ladder get every
G1-G6 command (unit panel, siege engines, upkeep, castle defences, allies and information). The game, the save, the seed
and the bots are the v2 ones. The frozen v2 rungs stay a fixed baseline: `--v2` and `--v2 --trail` print the same
admitted sets as before. Every rung reproduced its v2 calibration exactly (the bots use no level-2+ command, and sdk_level writes nothing into the game), so no bot needed changing. Calibration, bot results and doc notes are in docs/re-findings-g7.md ("Ladders at level 6").
