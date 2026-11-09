# Model vs model in Stronghold Crusader 1.41: recommendations

Date: 2026-11-09. Scope: two LLM agents play one Stronghold Crusader 1.41 match against each other, for model-vs-model
ratings and as an RL environment. Repo facts are cited by file (mostly `.ultragoal/memory/facts.md`); web claims by URL.
Tags: **[REPO]** verified in this repo, **[SRC]** read in OpenSHC source, **[WEB]** from the cited page,
**[INFERRED]** my reasoning, **[UNVERIFIED]** not confirmed.

## Summary

Run both players **in one game process** and switch the executing player per command. Do not use two networked copies.
The game's multiplayer is classic deterministic lockstep: every command is stamped with the sender's DirectPlay id and a
future tick, sent to every peer, and run on all peers at that tick in player-id order. Peers compare a unit-array hash to
detect desyncs (OpenSHC `queueCommand`, `getCommandIDFromCommandSelectionStuff`, `checkGameSync`). Single-player and
skirmish modes skip only one step of that: `translateMultiplayerIDsIntoPlayerIDs` (0x0047EAF0) returns the local player
slot (`currentPlayerSlotID`, which is the bridge's `localPlayer` at 0x01A275DC) for every command. So one hook there,
plus tagging each bridge command with its player, should let one deterministic process take orders for player 2. A
one-week spike settles it (section 1.4).

On top of that, a **referee sidecar** owns the clock and runs **lockstep slices of 200 ticks**. That is about 4-5 s of
play at the competitive game speed 50 and a quarter of a game month. Both sides submit orders while the game is paused,
and the orders land on the same tick. A game alert ends a slice early, after at least 25 ticks. Each slice allows up to
12 game commands, which is human APM. Each player gets its own SDK endpoint, its own parity view (camera plus minimap),
and its own token. The match keeps one HMAC-signed log.

Matches are side-swapped pairs on a symmetric two-estate map with a shared seed. There are two formats:
- **Rush:** no peace time, 2000 gold, an 18-month cap, close to today's ladder.
- **Standard:** about 6 months of "no rush", 3000 gold, a 30-month cap, close to the old GameRanger 1v1 events (speed 50,
  5-10 minutes of no rush, 2000-3000 gold).

A match is won by killing the enemy lord. At the cap, the tie-break is the game's own skirmish score with market sales
removed. Ratings use Bradley-Terry/Elo with built-in AI lords as fixed anchors, played on the **same** map by leaving
player 2 to its AI. Training uses a league: the current policy, frozen past snapshots, all 16 built-in lords, and
exploiters.

---

## 1. Architecture

### 1.1 How the game's own multiplayer works

These findings come from OpenSHC, the decompilation of this exact exe (SHC_3BB0A8C1; `docs/program.md`).

| Finding | Evidence |
|---|---|
| Transport is DirectPlay. Multiplayer goes peer-to-peer through `IDirectPlay4::SendEx`, guaranteed and async. | [transmitCommand.cpp](https://github.com/sourcehold/openshc/blob/main/src/OpenSHC/Synchrony/GameSynchronyState/transmitCommand.cpp) [SRC]; the readme's DirectPlay ports ([readme](https://www.slideshare.net/YohanesArgo/readmedoc-253610779)) [WEB] |
| `queueCommand` (0x00489100) stamps each command with `playerUnk = DPLAYX_PlayerHandle` and `time = commandDelay + now`, runs the command's serializer, and transmits it. A command with time 0 is a "meta" command that runs at once. | [queueCommand.cpp](https://github.com/sourcehold/openshc/blob/main/src/OpenSHC/Synchrony/GameSynchronyState/queueCommand.cpp) [SRC] |
| Each tick, the game takes the commands whose `time <= mapTimeInTicks` (at most 100), maps each one's sender to a player slot, **sorts them by player id (lower first)**, and runs them with `protocolInvokerPlayerID` set to the sender. | [getCommandIDFromCommandSelectionStuff.cpp](https://github.com/sourcehold/openshc/blob/main/src/OpenSHC/Synchrony/GameSynchronyState/getCommandIDFromCommandSelectionStuff.cpp), [processWaitingCommands.cpp](https://github.com/sourcehold/openshc/blob/main/src/OpenSHC/Synchrony/GameSynchronyState/processWaitingCommands.cpp) [SRC] |
| Desync detection: peers exchange a per-player hash and match time. On a mismatch at the same time, the host queues a desync command, the delay becomes 30 ticks, and a resync of the logical tile map follows. | [checkGameSync.cpp](https://github.com/sourcehold/openshc/blob/main/src/OpenSHC/Synchrony/GameSynchronyState/checkGameSync.cpp), `broadcastDesyncResyncCommands`, `GCT_SEND_RESYNC_LOGICALTILEMAP` [SRC]. Players see a re-sync timer, and laggers are ejected after 60 s ([Steam multiplayer guide](https://steamcommunity.com/sharedfiles/filedetails/?id=1270447651)) [WEB] |
| Sync heartbeats run on the wall clock: a sync message every 180 ms and a type-126 packet every 1.8 s. | [sendPeriodicSyncMessages.cpp](https://github.com/sourcehold/openshc/blob/main/src/OpenSHC/Synchrony/GameSynchronyState/sendPeriodicSyncMessages.cpp) [SRC] |
| **In single player (mode 0) and skirmish (mode 99), the sender's id is ignored:** `translateMultiplayerIDsIntoPlayerIDs` returns `currentPlayerSlotID` (GSS+0x109E74 = **0x01A275DC**, the address bench-bridge pushes as `localPlayer`). `transmitCommand` returns early in those modes. | [translateMultiplayerIDsIntoPlayerIDs.cpp](https://github.com/sourcehold/openshc/blob/main/src/OpenSHC/Synchrony/GameSynchronyState/translateMultiplayerIDsIntoPlayerIDs.cpp), [GameMode.hpp](https://github.com/sourcehold/openshc/blob/main/src/OpenSHC/Game/GameMode.hpp) [SRC]; `bridge/ucp3/bench-bridge-0.1.0/init.lua` pushes `[0x01A275DC]` [REPO] |
| A player counts as AI only if `currentPlayerFullIDArray[p] == -1` (GSS+0x6A8 = 0x0191DE10) and `currentAIArray[p] != 0` (GSS+0x714 = 0x0191DE7C, the repo's AI slot array). | [isAIPlayer.cpp](https://github.com/sourcehold/openshc/blob/main/src/OpenSHC/Synchrony/GameSynchronyState/isAIPlayer.cpp), [GameSynchronyState.hpp](https://github.com/sourcehold/openshc/blob/main/src/OpenSHC/Synchrony/GameSynchronyState.hpp) [SRC]; facts.md "AI slots" [REPO] |
| Executors already act for the executing player. For example, `playerMakeUnitSelection` keeps only units whose owner equals the executing player, and `checkPlacement` takes a player argument. | `docs/re-findings-g3-g5.md` GCT 16; facts.md checkPlacement [REPO] |
| Game speed in multiplayer is a host option, shown with Strong Walls, No Cow Throwing, No Dogs and the autosave interval. | [Steam multiplayer guide](https://steamcommunity.com/sharedfiles/filedetails/?id=1270447651) [WEB] |

**What this means.** The engine already models "N players' commands, all executed for their senders in one simulation".
Only the sender-to-slot mapping is collapsed in single player. Restoring it in one process recreates the multiplayer
data path without any networking [INFERRED, high confidence; the spike checks it].

### 1.2 Options compared

| | A. One process, player switching (recommended) | B. Two networked game copies (DirectPlay) |
|---|---|---|
| Change needed | A hook on 0x47EAF0, a player tag on bridge commands, P2's AI switched off, per-player bridge reads | Two Wine prefixes with native DirectPlay (winetricks), a container network, lobby automation through the menus |
| Determinism | Existing guarantees hold: one RNG, one tick per frame, pause at the tick decision (facts.md "Determinism needs FOUR things") | Turn pacing comes from `timeGetTime` heartbeats. The bench's one-tick-per-frame patch must hold in both copies, and the desync and resync paths come into play |
| Replay | The current signed-log replay (`tools/film.py compare`) works unchanged | Two logs that must agree. The resync path changes state |
| Cost | One game at ~950 ticks/s; 2 games per 4-vCPU droplet (facts.md throughput) | Twice the CPU per match, plus `wineserver` |
| Known risk | Executors or UI code that read `localPlayer` directly instead of the executing player | Wine DirectPlay is fragile: it needs native DLLs, worked Linux-to-Linux in one report, and hangs on exit ([WineHQ forum](https://forum.winehq.org/viewtopic.php?p=130637), [Lutris installer](https://lutris.net/games/install/4680/view), [Wine bug 5534](https://list.winehq.org/pipermail/wine-bugs/2006-June/032739.html)) [WEB] |
| Visibility | Each player's view is computed by the bridge. The real screen belongs to one player | Each copy has a real screen |

Keep B as the fallback only if A's kill criterion fires (1.4).

### 1.3 Target architecture (option A)

```
  model A ──MCP/SDK──▶ player endpoint P1 ─┐                      ┌─▶ signed match log (HMAC chain, one per match)
                       (token A, view P1)   ├─▶ referee sidecar ───┤
  model B ──MCP/SDK──▶ player endpoint P2 ─┘    (owns advance)     └─▶ bridge mailbox ─▶ bench-bridge ─▶ game (1 process)
```

- **Referee sidecar.** This is a new mode of `bridge/server.py`. It alone calls the game's advance. It collects one
  `end_turn()` from each player per slice, queues both batches in the same paused frame (P1's batch, then P2's; the
  game re-sorts by player id anyway), runs the slice, and splits the events by player.
- **Player endpoints.** Each player gets an endpoint on its own port or path, with a bearer token. That token is the only
  thing that sets which player a command is for. The SDK stays the same `Game` class, so the existing agent docs carry
  over. `advance(ticks)` becomes `end_turn()`, which returns at the next slice boundary. A `max_ticks` hint can ask for a
  shorter slice; the referee takes the minimum of both players' requests (see 2.3).
- **Mailbox.** Add a player field. The frame stub then (a) writes the tag into `DPLAYX_PlayerHandle` (GSS+0x6A4 =
  0x0191DE0C) around `queueCommand`, or patches `playerUnk` of the entry it just queued, and (b) pushes the player number
  instead of `[localPlayer]` for `getAvailableTribeID` on GCT 16.
- **Signed log.** Keep one HMAC chain per match. Each entry carries `player`, slice number, tick, command, result and
  think time. Each player's transcript is a filtered view of that chain. Replay checks the whole chain.
- **Per-player bridge reads.** `bridge/real_game.py` has the player 1 record hard-coded (`PLAYER = 0x0115F7EC`, stride
  0x39F4, and about 19 owner-1 or 0x0115F/0x01161 references) [REPO]. Make these functions of `player`. Bridge-side
  refusals (owner checks, the keep check, repair radius) need the same treatment.

### 1.4 The spike that decides it

Goal: show that player 2 can be driven like player 1, through the same command data path, deterministically. Budget:
one 60-turn goal. It is G1-sized, and like G1 it uses uitap.

1. **Read the code (no game run).** Disassemble 0x0047EAF0 to confirm the mode check: `GameSynchronyState.currentGameMode`
   at 0x0191DD80 is 99 in skirmish. The repair-radius note in facts.md already reads "0x191DD80 != 0" as "AI match".
   Then find every read of 0x01A275DC (`currentPlayerSlotID`) and 0x0191DE0C (`DPLAYX_PlayerHandle`) that is reachable
   from the `ProtocolDefinedData.commandFunctions` table (OpenSHC `DAT_ProtocolDefinedData`). Sort each read into one of
   three groups:
   - (a) serialize side only (UI fill, which the bridge bypasses);
   - (b) executor that uses `protocolInvokerPlayerID` (fine);
   - (c) executor that reads `localPlayer` directly (must be handled).
2. **Hook.** In bench-bridge, patch `translateMultiplayerIDsIntoPlayerIDs`. When the mode is 0 or 99 and
   `playerUnk == 0xBE000000 | p` with p in 1..8, return p; otherwise run the original. UI commands keep their real
   handle, so they still map to the local player, and shipped tasks stay byte-identical. For any group (c) executors,
   also save and restore 0x01A275DC around each command in the `processWaitingCommands` loop (0x004892F0), setting it to
   `protocolInvokerPlayerID`. Do this inside the frame, never as a host write mid-frame (failures.md, the pause-flag
   lesson).
3. **Silence P2's AI.** Start the skirmish vs the Rat as `start_skirmish` does today, so player 2 gets an estate, keep,
   lord and starting goods. At the first paused tick, use an in-frame write to:
   - set `currentAIArray[2]` (0x0191DE84) to 0;
   - set P2's `aiType` (+0x2300) to 0;
   - if needed, set `currentPlayerFullIDArray[2]` to a non -1 value, so that `isAIPlayer(2)` is false.

   **Check AI-OFF:** with no commands, P2 places 0 buildings and recruits 0 units in 3 months. The counterfactual (AI
   left on) builds about as it does today.
4. **Smokes**, each printing `NAME PASS|FAIL` with a counterfactual, as the parity program does:
   - **P2-PLACE:** P2 places a granary. The building has owner 2, and P2's gold and wood fall by the game's cost while
     P1's stock is unchanged. Also check an illegal spot: the game refuses it for P2 through `checkPlacement(2, ...)`.
   - **P2-TAX, P2-RATIONS:** P2's record moves and P1's does not.
   - **P2-RECRUIT:** P2's barracks spawns units with owner 2.
   - **P2-MOVE, P2-ATTACK:** the tribe id comes from `getAvailableTribeID(2)`, P2's units walk, and P1's units in the
     same bitset are ignored by the owner filter.
   - **P2-SIEGE:** `build_siege` with P2's engineers.
   - **BOTH-SAME-TICK:** both players place on the same tile in one slice. Player 1 wins, because the game sorts by
     player id. Record this bias (see 3.3).
5. **Determinism.** Run a scripted two-player match (the Arabian-swordsman rush bot for both sides) over 18 months,
   3 times, and confirm REPLAY-SAME. Also run with BENCH_THINK pauses, as `scripts/think_check.sh` does.
6. **Side symmetry.** Run the same scripted bot as P1 vs nop, then as P2 vs nop, on the chosen map. Record months-left
   for both. A large gap means the map or the hook is not symmetric.
7. **GUARD.** `scripts/reproduce.sh` prints `GUARD PASS`, with the hook installed and untagged.

**Kill criterion.** Fall back to option B, or narrow the command set, if either holds:
- a group (c) executor changes game state for `localPlayer` in a way that swapping 0x01A275DC cannot fix;
- after 3 documented approaches, P2's commands do not replay identically.

**Note.** The score probe already calls `ComputeSkMasterScore(player)` (cdecl, per player; facts.md), so both scores are
readable.

---

## 2. Time model

### 2.1 Grounding numbers

| Quantity | Value | Source |
|---|---|---|
| One month | 800 ticks (4 weeks of 200) | facts.md [REPO] |
| Default game speed | 40, about 38 ticks/s with every frame drawn | facts.md [REPO] |
| Competitive speed | 50 ("GS 50" in every round of a 48-player 2011 1v1 event) | [SHC tournaments, May 2011](http://shctournaments.weebly.com/may-2011-1v1-tournament.html) [WEB] |
| Ticks/s at speed 50 | about 48-50 | [INFERRED] from speed 40 ≈ 38 ticks/s; measure it in the spike |
| A month at speed 50 | about 16-17 s of wall time | [INFERRED] |
| Human input rate | community events banned fast-click programs ("crusader5click", 2x/3x mouse), so click rate mattered | [SHC tournaments](http://shctournaments.weebly.com/may-2011-1v1-tournament.html) [WEB] |
| AlphaStar cap | at most 22 non-duplicate agent actions per 5 s | [Vinyals et al., Nature 2019](https://www.nature.com/articles/s41586-019-1724-z) [WEB] |
| Our audit's human figure | about 150-300 APM for a strong player | `docs/human-parity-audit.md` gap 1 [REPO; external source not re-checked] |

### 2.2 Slice length: 200 ticks, with early stop

- **200 ticks ≈ 4 s at speed 50 ≈ a quarter month.** That gives 72 decision points per side in an 18-month match and
  120 in a 30-month one. Fewer slices make each LLM turn more expensive. More slices make the match track serving
  latency instead of play.
- It matches cadences already known to work here. The ladder's winning rush re-issues "attack the lord" every
  200 ticks. Soldiers appear about 40 ticks after a recruit, and siege-tent costs land on the next tick (facts.md, agent
  README).
- **Early stop:** the referee ends a slice for **both** players at the first alert either one would see. Use only
  alerts the game itself announces (gap 6 in the parity audit):
  - enemy units entering the player's territory or view;
  - one of the player's buildings or units attacked;
  - the lord damaged;
  - a building destroyed;
  - a siege engine finished;
  - the granary empty.

  A slice is at least **25 ticks** (about 0.5 s), so alert spam cannot stall the match. An early stop is symmetric and
  public: both sides are told "slice ended early at tick t", but each sees only its own alert text.
- **Ticks per slice is a referee setting.** Use 200 for rated play. Offer 100 as a "fast" variant once costs are known.
- **Thinking time** is unlimited inside a slice for fairness. Set a wall-clock timeout per turn (e.g. 180 s; make it a
  setting). A timeout counts as an empty turn, not a forfeit. Three timeouts in a row, or a crashed agent, forfeit the
  match. Log think time per turn, for analysis only.

### 2.3 Action cap per slice

- **Count game commands**, i.e. queued `queueCommand` calls (the UI-tap equivalents), not SDK calls. A `move` with 4
  waypoints is several commands, as it is several clicks in the UI. Read-only calls (state, look, map) are free but are
  bounded by the camera rules in 3.1.
- **Cap: 12 commands per 200-tick slice.** At about 4 s per slice that is about 180 commands a minute. That is roughly
  the middle of human APM, and of the same order as AlphaStar's 22 per 5 s (264/min), counted per command rather than
  per keypress. A short slice gets a proportional cap: ceil(12 × ticks/200), at least 2.
- Commands over the cap are refused with a clear error. They are not queued for the next slice.
- Optional, after the MVP: a burst allowance, e.g. unspent commands carry over up to 24. This mirrors a human pausing
  to plan. Leave it out until the data shows it is needed.

### 2.4 Live-clock exhibition (optional, not rated)

Run at speed 40-50 with `ui_clock` (facts.md: undo the one-tick cap, draw every frame). Each agent's commands land when
they arrive, through the same tagged mailbox. This is for show and for "latency matters" studies. It mostly measures
serving speed: the prior research found that real-time results track model latency more than skill (VideoGameBench
Lite, Orak's StarCraft II real-time = 0 for all models). Never rate from it. Speed changes and pauses are refused in
this mode, as in real multiplayer, where only the host sets speed.

---

## 3. Fairness and visibility

### 3.1 What each side may see

| Information | Policy |
|---|---|
| Own economy (gold, popularity, population/housing, granary and stockpile counts, tax and rations) | Yes. These are the book and panels a human sees (audit gap 3) |
| Own buildings and units | Yes, with ids, as today. Exact hp only for selected or looked-at units (the parity rule) |
| Map terrain | Yes, the whole map. A skirmish has no fog of war; the agent README says "a skirmish shows the whole map" [REPO] |
| Enemy units and buildings | Full detail only inside the player's own camera view (`look(x, y)`, about 32 × 80 grid cells); minimap-level owner dots elsewhere (the existing `ParityGame`) |
| Enemy gold, popularity, stock, score | **No.** The game shows none of these for an opponent until the end screen |
| Opponent's camera position, think time, command count | No |
| Game alerts | Only one's own, with the game's text |

**Implementation.** Each player has its own virtual camera in the referee. The real camera (ViewportRenderState) belongs
to whichever player is `localPlayer`; never use it for P2. `bridge/parity.py` computes the footprint from known half
sizes (facts.md "Screen footprint"), so it can be computed per player.

### 3.2 Maps, starts and seeds

- **Map:** a built-in two-estate map that the game marks balanced. The host list puts a "BL" icon on unbalanced maps
  ([Steam guide](https://steamcommunity.com/sharedfiles/filedetails/?id=1270447651)) [WEB]. Check its symmetry yourself:
  - mirror the 400 × 400 `map()` grid and compare;
  - compare wood, stone, iron, farmland and oasis tiles within a radius of each keep;
  - compare BFS keep-to-keep path lengths.

  The current map, Inches Apart, has estates east (x ~235) and west (x ~157) (facts.md). It is a candidate, but measure
  it before using it.
- **Side swaps:** every pairing is played as a **pair**, A as P1 then B as P1, with the **same seed**. This cancels
  side and estate advantage, and also the in-tick bias where the game runs player 1's commands first (1.1).
- **Seeds:** the existing logged-seed mechanism (facts.md determinism (1)). Use a fixed public seed set for rating, and
  a separate held-out seed set for evaluation reports.
- **Lord type:** both players get the same lord and starting troops. In multiplayer, the lord choice (Crusader or
  Arabian) changes starting troops ([readme](https://www.slideshare.net/YohanesArgo/readmedoc-253610779)) [WEB].

### 3.3 Known structural biases to log

- Player 1's commands run first within a tick. Side swaps cancel this.
- The real screen, sounds and UI panels belong to `localPlayer`. Nothing a player is given may come from the screen.
  That also means no uitap or screenshot checks for P2; use memory reads instead.
- Event-detection code written for player 1 (lord death, match end) must be made symmetric. Today `gameOver` and the
  "Greatest Lord" screen follow the local player (facts.md "Skirmish end"). The referee decides the result from both
  lords' liveness itself.

---

## 4. Match rules

### 4.1 What the community did

- **Speed 50**, **"no rush" 5-10 minutes**, and **2000-7000 gold** (most rounds 3000), on custom 1v1 event maps, in
  every round of a 48-player 2011 1v1 event
  ([shctournaments](http://shctournaments.weebly.com/may-2011-1v1-tournament.html)) [WEB]. That event also banned:
  - fast-click programs and trainers;
  - "WC blocking";
  - building outside one's own side ("Players must build only on their own side").

  The rule codes "no f", "fs" and "kok" are not defined on the site [UNVERIFIED meaning].
- **"No rush"** is a game option: "a timed amount of peacetime before any players can attack each other or build
  troops" ([readme](https://www.slideshare.net/YohanesArgo/readmedoc-253610779)) [WEB]. Whether the single-player
  skirmish menu exposes it is [UNVERIFIED].
- A 2014 Stronghold Nation rule set [WEB,
  [thread](https://www.stronghold-nation.com/forums/topic/200-stronghold-crusader-multiplayer-rules/)]:
  - capped woodcutters at 30, mills at 5 and water pots at 5 (to stop non-working population pumping taxes);
  - banned portable shields (seen as too strong);
  - banned the "laddermen trick" (train cheap units and disband them to inflate population);
  - banned walls around quarries.

  Fire and cow throwing were left legal.
- **Host toggles:** Strong Walls, No Cow Throwing, No Dogs
  ([Steam guide](https://steamcommunity.com/sharedfiles/filedetails/?id=1270447651)) [WEB].
- **Starting gold:** 2000 a side by default. Deathmatch starts at 10000 a side. These numbers come from a Definitive
  Edition guide ([Crusader's Handbook](https://steamcommunity.com/sharedfiles/filedetails/?id=3542689162)) [WEB;
  1.41 values UNVERIFIED].
- There is no current official ladder. GameRanger was the usual venue
  ([heavengames thread](https://stronghold.heavengames.com/cgi-bin/forum/display.cgi?action=st&fn=14&tn=3686)) [WEB].

### 4.2 Recommended formats

| | **Rush** (start here) | **Standard** |
|---|---|---|
| Purpose | Close to today's ladder (the rush is the known winning line); short and cheap | Close to human competitive play; tests economy and defence |
| Start | Skirmish start, 2000 gold, default goods, same lord type | 3000 gold, otherwise the same |
| Peace | None | 6 months (4800 ticks). Use the game's no-rush flag if the spike finds it; otherwise the referee refuses recruits and any order that targets enemy units or buildings, or moves units into the enemy half, until tick 4800. That is the readme's definition |
| Cap | 18 months (14400 ticks, as the skirmish tasks today) | 30 months (24000 ticks) |
| Building | Only in your own half (tournament rule; also stops tower-rushing the keep). The bench refuses it like any other illegal command | Same |
| Banned | Nothing else at first | Nothing else at first. Add the 2014 caps (woodcutters 30, mills 5) only if population-pumping shows up in self-play |
| Win | Enemy lord dead (as in skirmish; keeps cannot be damaged, per the agent README) | Same |
| Tie-break at the cap | The bench skirmish score: `ComputeSkMasterScore` without market sales (facts.md: a buy-and-resell bot raises the raw score 0 → 193). If the scores are within 5%, call it a draw | Same |

Notes:
- **Keep portable shields legal.** The 2014 ban was a human balance judgment. For models it is useful to see whether
  they find the strength. Revisit only if it dominates.
- **Bridge-level exploits stay closed as now.** The parity program closed every case where the SDK could do what the UI
  cannot.
- **Disconnects or crashes:** a game-side crash voids the match and replays it from its seed and log. A crash on one
  agent's side counts as that agent's forfeit after the timeout rule in 2.2.

---

## 5. Rating and evaluation

- **Model.** Use Bradley-Terry (Elo-equivalent), fit by maximum likelihood over all games. Draws count as half. Use
  TrueSkill only if team or FFA formats come later. Report the rating with a bootstrap 95% CI, resampling side-swapped
  pairs as units.
- **Anchors.** Built-in lords play on the **same map and rules**: player 2 is simply left to its AI. Pin a few lords to
  fixed ratings so ratings stay comparable over time. The ladder gives a measured order:
  - the scripted rush beats the Pig, the Rat and the Snake 5/5 and Saladin 4/5;
  - the Wolf and the Caliph beat every scripted variant tried (facts.md "Skirmish ladder").

  Community opinion also puts the Rat at the bottom
  ([Reddit](https://reddit.birdcat.cafe/r/stronghold/comments/1jd87g4/weak_bots_in_the_stronghold_crusader)) [WEB].
  Suggested pins: Rat = 1000, Wolf = 1400, Caliph = 1500. Re-fit the others.

  The lords are deterministic from the seed (facts.md, 5/5 identical), so an anchor's variance comes only from the
  model and the seed.
- **Optional, stronger anchors.** UCP3 ships replacement AI files (AIC/AIV) and can put a different AI in a slot
  ([UCP README](https://github.com/UnofficialCrusaderPatch/UnofficialCrusaderPatch)) [WEB]. Pin one UCP3 version and
  one AI file set per rating epoch, because AI behaviour changes with them. A search summary claimed that mismatched UCP
  features desync multiplayer, but no page confirmed it [UNVERIFIED].
- **How many games.** Two-sided test, alpha 0.05, power 0.8, counting each side-swapped pair as 2 games:

  | True win rate | Games needed |
  |---|---|
  | 70/30 | about 50 |
  | 60/40 | about 200 |
  | 55/45 | about 800 |

  Plan 20-30 pairs (40-60 games) per new model against 3-4 opponents and anchors. Add pairs adaptively where the CI
  overlaps a neighbour.
- **Throughput.** A match is bounded by agent turns: 72 turns per side in Rush mode. At about 20 s per turn and
  parallel thinking, that is about 25-30 minutes. Game time adds only seconds, at about 950 ticks/s. Two matches fit on
  the droplet (facts.md: 2 games per 4 vCPU at about 95% speed each).
- **Eval hygiene.** Keep held-out seeds and a held-out map for the published table. Keep secondary metrics too:
  - months-left at a win (the existing `skirmish_win` shape);
  - score margin;
  - commands per slice used;
  - think time per turn.

---

## 6. RL training

- **League, not plain self-play.** The opponent pool:

  | Share | Opponent |
  |---|---|
  | 35% | the current policy (self-play) |
  | 25% | frozen past snapshots, sampled by prioritized fictitious self-play (more often the ones it loses to) |
  | 25% | the 16 built-in lords (cheap, varied play styles, deterministic) |
  | 15% | exploiters trained only to beat the current main policy |

  This follows AlphaStar's league ([Nature 2019](https://www.nature.com/articles/s41586-019-1724-z)).
- **Curriculum from what exists.** In order:
  1. the econ and tax tasks;
  2. the trail ladder;
  3. the skirmish ladder vs the Pig, Rat, Snake and Saladin;
  4. Wolf and Caliph;
  5. MvM Rush;
  6. MvM Standard.

  Gate each stage on the earlier stage's win rate. All of these run on the same SDK level 6
  (`ladders-level6` commit d625f58).
- **Reward.** Use the terminal win, loss or draw (+1, -1, 0) as the main signal. Add a small months-left bonus on wins,
  as `skirmish_win` does, to favour decisive play. Shaping rules:
  - use only the existing potential-based shaping (`tools/shaping.py`), which keeps optimal policies unchanged;
  - keep its weight small, and anneal it to zero;
  - never reward raw game score, gold earned or kill points directly. The market pump, raze-for-points and
    population pumping (the human community's reason for its caps) are known hacks.
  - zero-sum: P2's reward is minus P1's.
- **Throughput limits.** About 950 ticks/s means the game is never the bottleneck; LLM turns are. For RL, use the
  100-tick slice variant and a smaller model, or put a scripted "micro" layer under the model (the fast/slow
  dual-system idea from the prior research). Keep the slice length and cap identical between training and rated play.
- **Data.** Every signed log is a replay with both sides' commands. Use it for behaviour cloning of winners and for the
  exploiters' training sets.

---

## 7. Strategy knowledge: what goes in agent docs, what is left to learn

**Put in docs.** These are mechanics and rules a human reads in the manual or sees in the UI.

| Topic | Content |
|---|---|
| Rules of this format | Win condition, cap, tie-break, peace, own-half building, slice length, action cap, alerts |
| Unit roster and prices | Already in the agent README: barracks units and their weapons and armour; mercenaries (Arabian archer 75, slave 5, slinger 12, assassin 60, horse archer 80, Arabian swordsman 80, fire thrower 100) |
| Tax and popularity table | The game's own numbers: tax level → popularity per month, and bribes. The repo already measured several (facts.md); the [Crusader's Handbook](https://steamcommunity.com/sharedfiles/filedetails/?id=3542689162) lists all levels, for the DE, so verify them in 1.41 |
| Religion and ale | Church +1, cathedral +2, blessing up to +8; an inn's coverage. From the handbook, DE; verify in 1.41 |
| Fear factor | Good things cost production, bad things raise it, and both change troop strength by ±5% per level. From the handbook; verify |
| Killing a lord | Ends the match. Keeps cannot be damaged |

**Leave for the model to learn.** These are strategy, which is what we are measuring.
- Openings and build orders. The community has no single standard one
  ([Steam DE thread](https://steamcommunity.com/app/3024040/discussions/0/596280900528081132/)).
- Rush timing. The repo's own result: a rush before about tick 2000 beats the Rat, and a later one fails (facts.md).
  Do not put this in the MvM docs.
- Unit counters, such as spearmen < macemen/pikemen < swordsmen, or ranged units vs melee
  ([handbook](https://steamcommunity.com/sharedfiles/filedetails/?id=3542689162)). These are folklore, and partly DE.
- Castle layout, siege tactics, and harassment of farms, mines and oxen.

**AI-lord habits** (useful only for anchor games; keep them out of docs): early attacks on quarries, mines and
woodcutters; assassins used on gatehouses; no portable shields; constant wall repair
([handbook](https://steamcommunity.com/sharedfiles/filedetails/?id=3542689162)) [WEB, DE].

**No prior art.** No LLM or RL agent that plays Stronghold Crusader was found. Community "AI" work is AIC/AIV file
tuning
([UCP AIC docs](https://unofficialcrusaderpatch.github.io/aic/overview.html),
[Krarilotus efficient AI](https://awesome.ecosyste.ms/projects/github.com%2FKrarilotus%2FStronghold-Crusader-efficient-AI))
[WEB].

---

## 8. Staged plan

| Stage | Work | Acceptance check |
|---|---|---|
| **0. Spike** (1 goal) | Section 1.4: read the code, hook 0x47EAF0, tag commands, switch P2's AI off, P2 smokes, determinism, side symmetry | `real_smoke.py` P2-PLACE, P2-TAX, P2-RECRUIT, P2-MOVE, P2-ATTACK, P2-SIEGE and AI-OFF all PASS with counterfactuals; a scripted 2-player 18-month match REPLAY-SAME 3/3; `GUARD PASS`; ticks/s at speed 50 measured; the side-symmetry gap recorded |
| **1. Minimum viable match** | Referee mode, two player endpoints and tokens, per-player bridge reads, per-player parity view, 200-tick slices with alert early stop, 12-command cap, one signed log, Rush rules, the map chosen and measured | Two scripted bots play a full side-swapped pair through the SDK; the log verifies and replays; the visibility test passes (P1 sees nothing of P2 outside its camera, no enemy gold); the action cap and own-half refusals are tested; one LLM-vs-LLM pair completes without a referee error |
| **2. Rating** | Bradley-Terry fit with bootstrap CIs, anchor games (Rat, Pig, Wolf, Caliph as P2's AI on the same map), held-out seeds, results table | Anchor order reproduces the ladder (rush bot > Pig/Rat/Snake/Saladin; < Wolf/Caliph); 3 models × 20 pairs give non-overlapping CIs where differences are large; re-running one pair from its seed and log gives the same result |
| **3. Training** | League runner (self-play, snapshots, built-in lords, exploiters), the curriculum gates from section 6, the 100-tick variant, potential shaping that anneals to zero | A trained policy beats its starting checkpoint at least 60% over at least 100 held-out games, and its rate vs the fixed anchors does not drop (no forgetting); exploiter win rates are tracked |
| **4. (Optional)** | Standard format; live-clock exhibition; UCP AI anchors | Standard: a scripted bot respects the peace (refusal tests), and a match reaches the 30-month cap with a score tie-break |

---

## 9. Risks

1. **Executors that read `localPlayer` directly.** This is the main unknown. The fix is to swap 0x01A275DC per command
   in the processing loop. If that breaks determinism or the UI state, fall back to two processes (option B), which
   would cost weeks.
2. **P2 with its AI switched off may not be a real player.** Other code may branch on `isAIPlayer` or on `aiType`: AI
   gold ratio, the score, match end, AI-only upkeep. The AI-OFF check and side-symmetry runs should catch this. Also
   check that P2's tax and food paths run (P2-TAX).
3. **Match-end logic is built around the local player.** `gameOver` and the "Greatest Lord" screen follow the local
   player. If P1's lord dies, the game may stop ticking before the referee logs the result. The referee should log the
   lord death first (as the bridge does now, every 50 ticks) and treat what the game does afterwards as cosmetic.
4. **The map may be asymmetric.** Side swaps only cancel what is constant. Measure the map, and run scripted mirror
   matches before rating.
5. **Cost and slowness.** About 30 minutes and 144+ LLM turns per match. Ratings need hundreds of games. Budget before
   running, and use the 100-tick or smaller-model variants for training only.
6. **The action cap is still a guess.** 12 per 200 ticks is grounded in human APM and AlphaStar, but no human 1.41 APM
   data was found. Log commands per slice, and check whether winners hit the cap.
7. **Rules drift away from the human meta.** Rush-only play may reward one known cheese. Standard mode and the no-rush
   peace guard against this. The 2011-2014 community sources are old and incomplete ("no f/fs/kok" undefined).
8. **Reward hacking in training.** Score-based tie-breaks invite score farming. Keep the market-sales exclusion, keep
   ties within 5% as draws, and watch for population pumping.
9. **One shared screen.** Any future feature that uses screenshots or uitap for evidence works only for `localPlayer`.
   P2-side checks must use memory reads.

## Sources (web)

- OpenSHC source: <https://github.com/sourcehold/openshc>; files under `src/OpenSHC/Synchrony/GameSynchronyState/` and
  `src/OpenSHC/Commands/` (`queueCommand`, `processWaitingCommands`, `getCommandIDFromCommandSelectionStuff`,
  `translateMultiplayerIDsIntoPlayerIDs`, `transmitCommand`, `checkGameSync`, `sendPeriodicSyncMessages`, `isAIPlayer`,
  `GameSynchronyState.hpp`, `GameCommand.hpp`, `Game/GameMode.hpp`)
- Steam "Official Multiplayer Guide": <https://steamcommunity.com/sharedfiles/filedetails/?id=1270447651>
- Stronghold Crusader readme (no rush, lords, DirectPlay): <https://www.slideshare.net/YohanesArgo/readmedoc-253610779>
- SHC tournaments, May 2011 1v1: <http://shctournaments.weebly.com/may-2011-1v1-tournament.html>
- Stronghold Nation multiplayer rules (2014): <https://www.stronghold-nation.com/forums/topic/200-stronghold-crusader-multiplayer-rules/>
- Heavengames "world competition" thread: <https://stronghold.heavengames.com/cgi-bin/forum/display.cgi?action=st&fn=14&tn=3686>
- Crusader's Handbook (DE): <https://steamcommunity.com/sharedfiles/filedetails/?id=3542689162>
- DE build-order thread: <https://steamcommunity.com/app/3024040/discussions/0/596280900528081132/>
- UCP3 README: <https://github.com/UnofficialCrusaderPatch/UnofficialCrusaderPatch>; AIC docs:
  <https://unofficialcrusaderpatch.github.io/aic/overview.html>
- Wine DirectPlay: <https://forum.winehq.org/viewtopic.php?p=130637>, <https://lutris.net/games/install/4680/view>,
  <https://list.winehq.org/pipermail/wine-bugs/2006-June/032739.html>
- AlphaStar: <https://www.nature.com/articles/s41586-019-1724-z>
- Reddit on weak bots: <https://reddit.birdcat.cafe/r/stronghold/comments/1jd87g4/weak_bots_in_the_stronghold_crusader>
- Krarilotus AI: <https://awesome.ecosyste.ms/projects/github.com%2FKrarilotus%2FStronghold-Crusader-efficient-AI>
