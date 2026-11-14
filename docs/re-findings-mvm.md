# MvM command-path findings

This is a bounded static audit of SHC 1.41, supplemented by the supervisor's live tests described below. It does not exhaust indirect calls or all game states. The bridge keeps the actual local player unchanged; it does not install an executor swap (B3).

## Confirmed queue and dispatch facts

The following addresses are from the disassembly of SHC 1.41 at `/root/sc.asm`. `GameSynchronyState` (GSS) is `0x0191D768`. At `0x47EAF0`, translation checks GSS+`0x618`; for mode 0 or 99 it reads GSS+`0x109E74` (`0x01A275DC`) and returns the local slot instead of looking up the sender. Other modes compare the argument against the DirectPlay handle slots.

`queueCommand` starts at `0x489100`. Its ring index is GSS+`0x109EE0`, and each entry is `0x4F8` bytes, based at GSS+`0x3C67C`. At `0x48914B`–`0x48915B` it copies GSS+`0x6A4` (`0x0191DE0C`, DPLAYX_PlayerHandle) to entry+4. It writes the command byte to entry+8 at `0x48916E` and active state 1 to entry+9 at `0x48913D`. The timestamp at entry+0 is the larger of GSS+`0x109E9C` and `0x01FE7DA8`, plus GSS+`0x109EE8` (`0x489175`–`0x4891B6`). Payload starts at entry+10 (`0x489117`).

`processWaitingCommands` (`0x4892F0`) loads entry+4 at `0x48932E`, calls translation at `0x489338`, and stores its result at GSS+`0x109E70` = `0x01A275D8` at `0x489349`. It indexes the command byte into the function-pointer array at `0x00B38E10`, four bytes per entry (`0x48937F`–`0x48938E`), then calls the selected function. OpenSHC identifies the enclosing `DAT_ProtocolDefinedData` at `0x00B38B7C` and declares `commandFunctions[120]` at offset `0x294`; that confirms the table base and a maximum of 120 entries, but does not identify the individual targets. This same table is called for serialization in `queueCommand` at `0x4891DF`–`0x4891EE`.

**Immediate dispatch:** `queueCommand` writes action plan 1 at `0x4891C9` before invoking the command callback. A signed non-positive timestamp takes `0x489250`; in mode 99 `transmitCommand` returns at `0x487C83`, and plan 0 at `0x48926E` permits direct execution at `0x4892CD`, with the invoker set from the local slot instead of translated. Plan 0 is possible: callback `0x480640` explicitly writes it at `0x480663`, and callbacks `0x480680`, `0x4843F0`, and `0x484450` also write it. This proves the predicate can occur for some command types, without reentrancy. It does **not** prove that a bench-used callback does so, or that the computed timestamp is non-positive on a paused mailbox frame. The requested yes/no for bench commands is therefore **unresolved**; pause alone is not proof of either result.

## Command table: bench-used entries

The table bytes were read directly using `objdump -s --start-address=0xb38e10 --stop-address=0xb38ff0` on the game executable. Each little-endian 32-bit word gives the function at `0x00B38E10 + 4 * command type`. These are entry addresses, not proof that all branches or callees are understood.

| command type | bench name | table entry target |
| --- | --- | --- |
| 15 | escape | `0x00480DB0` |
| 16 | units select | `0x00480E60` |
| 17 | move | `0x00480F00` |
| 21 | moat | `0x004813C0` |
| 25 | wall | `0x004819D0` |
| 28 | place building | `0x00481D90` |
| 29 | destroy | `0x00481F40` |
| 31 | recruit | `0x004821E0` |
| 33 | workshop product | `0x00482290` |
| 34 | tax | `0x00482360` |
| 35 | rations | `0x004823C0` |
| 36 | unit instruction | `0x00482420` |
| 38 | buy/sell | `0x00482620` |
| 39 | save | `0x00489880` |
| 41 | delete wall | `0x004826C0` |
| 42 | tower engine | `0x004827E0` |
| 43 | sleep | `0x00482A40` |
| 45 | gate | `0x00482BB0` |
| 68 | repair | `0x004844A0` |
| 69 | decoration | `0x004845B0` |
| 70 | stance | `0x004847B0` |
| 71 | waypoint markers | `0x00484850` |
| 74 | dogs | `0x00484A70` |
| 86 | ammo | `0x00485020` |
| 113 | allies | `0x00486140` |

## Queue and direct executor reads

| address | function (OpenSHC name if known) | command type(s) | group | note |
| --- | --- | --- | --- | --- |
| 0x47EAFC | translateMultiplayerIDsIntoPlayerIDs | all queued types | b | Reads local slot in modes 0 and 99; this translation supplies invoker, not an executor-local read. |
| 0x48914B | queueCommand | all queued types | a | Reads DPLAYX handle to stamp the sender. |
| 0x48927C | queueCommand | immediate path, all types | a | Reads DPLAYX handle for immediate dispatch context. |
| 0x489288 | queueCommand | immediate path, all types | a | Reads local slot to set invoker on immediate dispatch; investigate reachability before assuming tagged routing. |
| 0x48211F | executor `0x481F40` | 29 destroy | c | Owner/local equality gates audio calls at `0x48215E` and `0x48216F`; the swap changes local feedback. |
| 0x482A27 | executor `0x4827E0` | 42 tower engine | c | Compares invoker with local slot; equality calls `0x500CF0`. Swapping changes whether this local-player side effect runs; its safety is not established. |
| 0x484792 | executor `0x4845B0` | 69 decoration | c | Compares invoker with local slot; equality calls `0x500CB0`. Swapping changes whether this local-player side effect runs; its safety is not established. |

## Bounded executor and callee classifications

The static audit covers the 25 table roots above and literal direct calls up to two edges, scanning all branches in 202 inferred instruction intervals (288 root/function pairs). Function boundaries combine OpenSHC address mappings and literal call targets; they can be wrong. This is syntactic reachability, not proof that nested conditions are feasible. Indirect calls, tail jumps, deeper calls, aliases and register-computed addresses are outside its coverage. No runtime tests were performed. The classification separately inspected the root phase: the listed reads other than command 39 are reached by paths from mode-0 execution branches, while the command 39 read is mode-1 serialization. This does not prove that every nested branch executes.

Group **a** below denotes the proven serialization read; group **c** denotes a local-slot read on a syntactic execution path, including callees, not proof of runtime reachability. Effects and swap consequences are conditional and downstream calls are not fully understood. Addresses are SHC 1.41 instruction addresses. Each row is a candidate read; shared addresses can occur under multiple commands.

| command | read address | group | observed effect and uncertainty |
| --- | --- | --- | --- |
| 16 | `0x00535CA3` | c | Equality gates call 521720 and subsequent unit-selection handling after 480eee passes invoker. Branch changes; selection/UI effects not fully bounded. |
| 16 | `0x00521746` | c | Indexes/filter-compares local player while scanning unit records; reached under 535ca3 equality via 535cb7. Local-player unit selection depends on swap; nested calls not exhaustively traced. |
| 25 | `0x00502FAE` | c | Equality gates 500d30 on object 0xee19d0. Local feedback/selection-like state changes; exact effect unverified. |
| 25 | `0x0050309E` | c | Equality gates 500d60 on 0xee19d0. Same caveat. |
| 25 | `0x0041C216` | c | After 41bd70, equality and two value checks gate writes 0xee19e4/0xee19e8. Local state writes change; not proven cosmetic. |
| 28 | `0x00516603` | c | Equality gates call 522150 on 0x1667f78 during TileMapState::placeBuilding. Changes local selection/handling; downstream unknown. |
| 28 | `0x00516989` | c | Equality gates call 500c20 on 0xee19d0, except a building-type branch. Local state/feedback changes; full downstream unknown. |
| 28 | `0x004BD91D` | c | Tutorial_IsActionAllowed indexes local player field 0x115df84 then affects boolean return. Can change placement authorization, i.e. simulation-affecting if reachable. Caller 51634a checks mode 4: inspect caller branches before extrapolating to bench mode. |
| 28 | `0x004BD954` | c | Same tutorial predicate, different field 0x115df80 and case. Same conditional simulation risk; tutorial reachability unresolved. |
| 28 | `0x00507000` | c | Equality plus thresholds gate call 4f4e00 on 0xee106c. Alters local notification-like effect; function effects unverified. |
| 28 | `0x005086FA` | c | Equality plus thresholds gate analogous 4f4e00 branch. Same uncertainty. |
| 28 | `0x005084D5` | c | Equality plus thresholds gate analogous 4f4e00 branch. Same uncertainty. |
| 28 | `0x0051515B` | c | Equality plus thresholds gate analogous 4f4e00 branch. Same uncertainty. |
| 28 | `0x00515473` | c | Equality plus thresholds gate analogous 4f4e00 branch. Same uncertainty. |
| 28 | `0x005156DF` | c | Equality plus thresholds gate analogous 4f4e00 branch. Same uncertainty. |
| 28 | `0x005159BE` | c | Equality plus thresholds gate analogous 4f4e00 branch. Same uncertainty. |
| 28 | `0x00507B74` | c | Equality plus thresholds gate analogous 4f4e00 branch. Same uncertainty. |
| 28 | `0x00506EDD` | c | Equality plus thresholds gate analogous 4f4e00 branch. Same uncertainty. |
| 28 | `0x00514669` | c | Equality plus thresholds gate analogous 4f4e00 branch. Same uncertainty. |
| 28 | `0x00506CDF` | c | Equality plus thresholds gate analogous 4f4e00 branch. Same uncertainty. These 11 calls are not proven inert; no blanket safety claim. |
| 29 | `0x0048211F` | c | Object owner equals local gates type-specific calls 449dc0 or 44a460. Alters feedback-like calls; downstream not fully established. |
| 29 | `0x00459B56` | c | Equality gates time-throttled call 44a460 and timestamp write in player record; reachable via 421d70. Changes notification and player-indexed timestamp, not proven simulation-inert. |
| 39 | `0x0048991E` | a | Mode-1 only: in loop players 1..8, compare local unless handle is -1; write 0 or 1 into 0x191e400[player]. Broad swap can change save/serialization player flags; mode-0-only swap does not affect this site. Semantics of flags unverified. |
| 41 | `0x005066ED` | c | Indexes 0x117d548 by local player; equality with EDX or global mode==1 allows further TileMapState code, otherwise jumps 506aaa. Can change substantive tile/object processing; inspect downstream before calling visual. NOT safe to assume. |
| 41 | `0x00459B56` | c | Same shared notification/timestamp helper as cmd 29, via 421d70. Equality changes it; guard and feasibility conditional. |
| 43 | `0x00466118` | c | In nonzero toggle branch, compares invoker then unconditionally clears per-player 0x115df8c field before conditional 44a460 sound-like call. Simulation toggle itself independent of comparison at this instruction; local feedback call changes. |
| 43 | `0x0046612A` | c | In zero toggle branch, compares invoker then unconditionally sets same field before conditional 44a460. Same; downstream call 40f750 runs irrespective of equality. |
| 68 | `0x004662A1` | c | Insufficient first resource branch: invoker equality gates 471720(1,5) then returns; unequal also returns. Changes local error/notification only as far as shown; 471720 unverified. |
| 68 | `0x004662C7` | c | Insufficient second resource branch similarly gates 471720(1,6); both outcomes return without resource debit. Same caveat. |
| 69 | `0x00484792` | c | Invoker equality gates 500cb0 on 0xee19d0 after 41bd70. Local state/feedback branch changes; downstream unverified. |
| 69 | `0x00407419` | c | Conditional on global 0x1fe7d78==6, local slot indexes player record and adds value to 0x115c2a0 + slot*0x39f4. Direct player-indexed write changes target under swap, potential simulation corruption. Path 404ae0->407190 is syntactic; mode-6 and other predicates must be proven reachable in bench. |
| 69 | `0x005066ED` | c | Shared local-indexed gate as cmd 41 via 41bd70. Potential substantive effects; conditional reachability unresolved. |
| 113 | `0x004AD339` | c | On valid handle and specific branch, local equality gates string copy to 0x1a1f240 and 47f6a0; player alliance fields are written afterward regardless. Message/network-like side effects change; exact call semantics unverified. |
| 113 | `0x004AD3D8` | c | Alternative branch gates string copy and 47f6a0; player fields follow regardless. Same. |
| 113 | `0x004AD7F3` | c | Two player fields written regardless of equality, then equality gates localized string/call path. Changes message path; writes themselves not gated. |
| 113 | `0x004AD869` | c | Alternative branch similarly writes fields then gates localized string/call path. Same. |
| 113 | `0x004ADE83` | c | Equality gates 449c40 with type-specific argument; nonlocal path rejoins. Sound/feedback-like effect; function semantics unverified. |
| 113 | `0x004ADED1` | c | In mode other than 0/99, equality gates string/message path. Skip in modes 0/99 established by 4adec0-4adecb, subject to no alternate entry. |
| 113 | `0x004ADF3B` | c | Alternative player equality gates string/message path. Same mode exclusion 0/99, subject to no alternate entry. |
| 113 | `0x004AE023` | c | Player fields cleared regardless, then equality gates string/message path. Local message changes; fields are not gated. |
| 113 | `0x004AD138` | c | Valid handle plus state 2 + equality gates localized string and 47f6a0; subsequent player fields cleared regardless. Alters message path, not those subsequent writes. |
| 113 | `0x004AD177` | c | State 1 alternative, same gated message and unconditional field clearing. Same. |
| 113 | `0x004AD208` | c | State 2 alternative helper, equality gates localized string and 47f6a0; fields cleared regardless. Same. |
| 113 | `0x004AD247` | c | State 1 alternative helper, same. Same. |
| 113 | `0x004D0BC8` | c | After 5377f0 succeeds equality gates 4bea90 on 0xee10a0. Message/AI event-like call; exact side effects unverified. |
| 113 | `0x004D0ABE` | c | Following an unconditional player field write, local equality and state/time checks gate timestamp 0xeb0b18 and 4bea90. Local timestamp and event change; cannot call harmless without tracing call. |

The bounded scan found no matching literal read in its inferred intervals for commands 15, 17, 21, 31, 33, 34, 35, 36, 38, 45, 70, 71, 74 and 86; this is not evidence of absence outside that scan. Its `0x0053B906` offset match for command 42 is a word write to `0x6a4(%esi)`, not an established handle read: the base is unproven. No absolute `0x0191DE0C` operand matched in the scanned intervals; indirect and base-relative reads can be missed. Representative paths are described in the classification table; deeper and indirect paths were not followed.

### Narrow traces: graphics gate and stockpile warning

`0x5066ED` is in `updateBuildingGraphicsLayer` (`0x506370`), not a command handler. The gate itself writes nothing. For building type 67 with a non-positive field at `0xF9864C`, it compares values from `0x117D548` indexed by the building field and local slot. If unequal and `[0x1FE7D78] != 1`, it skips that iteration's GfxLayer and AlphaGFXLayer word writes; otherwise those graphics writes run at `0x506788`/`0x5067B4` or `0x5067EB`–`0x506882`, according to orientation. Earlier per-building writes and a call to `0x4F9880` occur regardless. If `[0x1FE7D78]` is 99, the comparison does not exclude the gate, but the audit did not prove the target match reaches it or equate that global with GSS game mode. Commands 41 and 69 are command IDs, not building-type IDs; their syntactic call paths alone do not establish a killing-pit instance.

`0x459B56` compares the affected player with the local slot and returns on inequality. Equality can play the stockpile-full WAV and write its first clock reading to `0x115BE48 + player * 0x39F4`; the prior value is tested for zero, and the nonzero case compares two successive clock readings, not elapsed time since the stored value. Via `0x421D70`, a nonzero amount and failed resource insertion can reach the warning when `[0x1FE7D78]` is 99; equality and timing additionally gate its write. This is static conditional reachability, not a match trace. The relationship between that global and GSS mode 99 has not been proved.

### Selection without a local-slot swap

For command 16, `0x480EEE` passes the invoker to `0x535BC0`. The unit-selection fields and tribe creation/population use that invoker before the local-slot comparison at `0x535CA3`. Thus, with invoker 2 and local player 1, these selection and tribe writes still target player 2. Making the local slot 2 enables additional handling, including the player-2 majority-type scan at `0x521746` and calls at `0x535CBE` onward. The effects of those calls are not fully bounded. This static path does not establish that a swap is needed for selection, or that it is safe for other commands.

### Direct-read effects

A narrower direct-read audit identifies the conditional destroy calls at `0x48215E` and `0x48216F` as audio routines. OpenSHC indicates sound scheduling and bookkeeping or speech playback, respectively. This establishes a presentation/bookkeeping consequence, not an unfixable simulation change. For command 42, `0x500CF0` starts unit destruction confirmation; for command 69, `0x500CB0` starts entity destruction confirmation. OpenSHC indicates both return without writes in `GM_SKIRMISH_AND_MULTIPLAYER` and `GM_SIEGE_THAT`, but otherwise change confirmation state and trigger UI. The actual `gameMode_2` must be verified; do not equate it with `currentGameMode` 99.

## Kill criterion

| Row group | Verdict | Reason |
| --- | --- | --- |
| a: serialization and UI | Not fired within the audited paths | Serialization uses the real local context; the bridge tags the queued sender rather than swapping that context. Immediate dispatch remains a separate provisional risk below. |
| b: translated invoker | Not fired for tested paths | The supervisor reports successful player-2 placement, tax and rations with player 1 unaffected. This is not an exhaustive command test. |
| c: local-player reads | Provisional | Selection ownership uses the invoker before local feedback. Other reads alter feedback, graphics or conditional state; bounded analysis does not prove every branch harmless or reachable in the target match. No row establishes an unfixable player-2 simulation effect, but the audit cannot rule one out. |
| Immediate dispatch | Provisional | Some callbacks can set plan zero; bench callback and paused-frame timestamp reachability are not established. If taken, this bypasses translation and uses the local invoker. |

**Decision: no B3 swap.** [INFERRED] A real multiplayer peer executing a remote player's command also retains its own local slot while using the translated invoker. Local-equality branches therefore naturally select that peer's local feedback, and swapping the local slot could produce feedback or graphics intended for a different peer. This analogy supports leaving the slot unchanged; it is not proof that every path is deterministic or that the single-player mode exactly matches multiplayer.

## AI routing

AI chat explicitly calls `queueCommand`. Inspected AI movement routines directly call `TribesState::commandUnitsToLocation` (`0x00526F00`); its downstream implementation was not established, so this does not prove whether that work later enters the queue. The hook only recognizes synthetic `0xBE000001`–`0xBE000008` senders in modes 0 and 99, otherwise preserving translation. AI handle collisions and all AI gameplay paths have not been exhaustively verified.

## Live checks (mvm-spike, crusader-bench, 2026-11-09)

Every check below is a `tools/real_smoke.py` command (code in `tools/mvm_smoke.py`), run on the skirmish save
bench-skirmish-v1 (Inches Apart vs the Rat, seed 1) with player 2's AI switched off, each with a counterfactual.
Each smoke's `adv()` asserts that the requested ticks really ran and the match did not end.

| Check | Result | Counterfactual |
| --- | --- | --- |
| MVM-HOOK | `translateMultiplayerIDsIntoPlayerIDs` called in-frame in mode 99: 0xBE000002 -> 2, 0xBE000001 -> 1, 0xBE000008 -> 8 | the real DirectPlay handle (-1), 0 and 0xBE000009 -> local player 1 (original path) |
| P2-AIOFF | AI off: 0 new buildings, 0 new soldiers in 3 months, no game over | AI on: 10 buildings, 14 soldiers |
| P2-PLACE | granary owner 2; P2 paid (wood, stone, iron, pitch) (5, 0, 0, 0) = buildingCosts; P1 goods unchanged; on P2's keep refused for P2 (checkPlacement reason 7), nothing placed | the same spot untagged: refused for P1 (reason 17, too close to the enemy), nothing placed |
| P2-TAX, P2-RATIONS | P2's record 4 -> 0 (tax), 2 -> 0 (rations); P1's unchanged | untagged moves P1's (3 -> 0, 2 -> 0) |
| P2-RECRUIT | P2's mercenary post (placed by a tagged command) hires 3 Arabian swordsmen, owner 2, 240 gold from P2; at P2's barracks (P2-tagged market buys of 20 stone and 5 spears, then armory and barracks) 3 spearmen, owner 2, 3 spears used | untagged hire at P2's post or barracks: no P2 unit |
| P2-MOVE | P2 tribe 1248 from getAvailableTribeID(2); P2 units' distance to the target 15 -> 4; a P1 spearman in the same bitset stays | the same order untagged: P2 units stay (15 -> 15) |
| P2-ATTACK | P2 soldiers ordered at P1's lord: hp 150000 -> 138800 in 2400 ticks | untagged order: 150000 after 1200 ticks |
| P2-SIEGE | P2 recruits 2 engineers, their tribe places a catapult tent (mapper 190); the catapult spawns with owner 2; P2 paid 150 gold | - |
| BOTH-SAME-TICK | a hovel tile both players may build on, both commands queued while paused (same tick): **the command queued first wins** (P2 first -> owner 2; P1 first -> owner 1) | the two queue orders are each other's counterfactual |
| P2-READS | `read_state(pid, player)`, `gold`, `lord`, `army`, `own_buildings` match each player's record and units; P1's `read_state` is byte-identical to the pre-spike code; a tagged P2 tax change moves only P2's read | P1 vs P2 values differ (lords 3 vs 5) |
| MVM-SYMMETRY | rush bot as P1 vs nop: enemy lord dead at tick 4666, 12.168 months left; as P2 vs nop: tick 4783, 12.021 months left | - |
| Speed | real time at game speed 50 (every frame drawn, one-tick cap undone): 46.6 ticks/s, so a 200-tick slice is ~4.3 s; bench speed (cap on, drawing off): 493-675 ticks/s on a loaded droplet | - |

Determinism (MVM-DETERMINISM) and the guard are recorded in the goal archive.

### Turning P2's AI off

Writing `currentAIArray[2]` (0x0191DE84) and P2's `aiType` (+0x2300) to 0 alone is not enough: one tick later the game
sets `gameOver` (0x0117D500), because player 2 is then neither AI nor human (`currentPlayerFullIDArray[2]` = -1). Also
write `currentPlayerFullIDArray[2]` (0x0191DE14) = 2 (player 1 holds 1 there). All three are in-frame writes
(`mvm_smoke.ai_off`). A first AI-OFF "pass" without that write was vacuous: no tick ran after the game ended.

### Immediate dispatch is not reachable for bench commands

`queueCommand`'s direct-execution branch (`0x4892CD`, invoker = local slot, no translation) needs a timestamp `<= 0`
(`0x48920D`). The timestamp is max(GSS+0x109E9C, tick) plus the command delay, and every bench command is queued after
tick 0 (skirmish saves load at tick 252), so it never takes that branch [INFERRED from the disassembly above; consistent
with every tagged smoke acting for player 2].

## Findings for M1

- **Contested actions go to the first-queued command, not to player 1.** Recommendations 1.1 / 3.3 expected the game's
  sort by player id to favour player 1; in mode 99 the queue order decides. The referee controls that order, so it owns
  the bias: alternate (or seed-randomise) which player's batch is queued first each slice, and log it.
- **Unit orders trust the tribe id.** A P2-tagged move with player 1's tribe id walked player 1's units (probe on the
  live game): the move executor does not check the tribe's owner. A P2-tagged *selection* does filter out P1 units.
  The bridge must always issue select(player) and the order(player) together and never accept a tribe id from a player.
- **No local-slot swap needed.** Executors act for the invoker; the local-player reads gate feedback (sounds, messages,
  selection UI) and were left as they are. Placement, tax, rations, recruit, move, attack and siege all act for P2.
- **P2's views.** `read_state`, `gold`, `lord`, `army`, `own_buildings` take a player. Still player-1-only: the class
  `Game` (bridge refusals: owner checks, keep check, repair radius, find_sites' home, budget), the shared placement and
  score probe result slots (two concurrent probes would race), and the map's troop flags (`troop_offered`).
- **Kill criterion: not fired.** No group-c read changed P2's game state in the live checks, and P2's commands replay
  identically (see the determinism result), so the spike's kill criterion (recommendations 1.4) did not fire and
  option B (networked copies) is not needed.

## LLM cost estimate (prices checked 2026-11-09)

The runner resets model conversation history at the start of every slice, but resends the growing tool-call
history on each request within a slice. For an illustrative full 72-slice match, assume both players use
four requests per slice, with 3,000 input tokens in the first request, 750 more input tokens per subsequent
request, and 250 output tokens per request. This gives 576 requests, 2,376,000 input tokens and 144,000
output tokens for the match. These are planning assumptions, not measured usage; tool results, batching,
reasoning tokens, early stops, retries and timeouts can change them. The runner caps requests at 24 per turn.
No prompt caching, batch discounts, taxes or other provider fees are assumed. Check provider terms and actual
usage before budgeting. Different models on the two seats require calculating each seat separately.

Illustrative same-model match costs, using standard text prices in USD per million tokens from
[Anthropic's official pricing](https://platform.claude.com/docs/en/about-claude/pricing), checked
2026-11-09:

| Model | Input | Output | Estimated match |
| --- | ---: | ---: | ---: |
| Claude Haiku 5.5 (inputs up to 100k tokens) | $0.10 | $0.50 | $0.31 |
| Claude Sonnet 5.5 | $2.00 | $10.00 | $6.19 |
| Claude Opus 5.5 | $4.00 | $20.00 | $12.38 |

These are pricing comparisons only: the runner requires a compatible Chat Completions endpoint; direct
Anthropic API compatibility is not asserted. For other rates use `--input-price` and `--output-price` together;
without both the estimate reports `null` cost instead of suggesting a free match. Override the token and request
assumptions with `--prompt-tokens`, `--output-tokens`, `--requests-per-turn`, and `--history-growth`.
No model was called to obtain these estimates.

## M1 final live results

The f-series checks ran on `d29e610`. The supervisor reported the g-series results on `c9584f9`; the g-series log files were not available in the local status folder when this table was written, so their details below are limited to the supervisor's report.

| Smoke | Final result | Key observations |
| --- | --- | --- |
| Turns | `MVM-TURNS PASS 11/11` | Quiet slice ran 200 ticks; both seats timed out on slices 0, 1 and 2, producing a void. |
| Referee | `MVM-REFEREE PASS 13/13` | A staged attack stopped both seats after 149 ticks; the damage alert was private to the affected seat. |
| Cap | `MVM-CAP PASS 14/14` | A move with 10 waypoints counted as 11 orders; the thirteenth order was refused for each seat. |
| Visibility | `MVM-VISIBILITY PASS 9/9` | Independent views and enemy economy filtering passed. |
| Log | `MVM-LOG PASS 9/9` | Signed log verification passed and tampering was rejected. |
| Map | `MVM-MAP PASS` | Point-mirror mismatch 2.83%; conservative four-neighbour keep-to-keep paths 74 tiles each way. |
| Rules | `MVM-RULES PASS 21/21` | Supervisor-reported g-series result. |
| Result | `MVM-RESULT PASS 4/4` | Supervisor reported both lord deaths and the market-sales counterfactual passed. |
| Pair | `MVM-PAIR PASS` | Supervisor reported RushBot beat EconomyBot by lord death from both seats; both bots had 100% submission acceptance and both matches reported `REPLAY-SAME`. |

The map's fitted keep centres were (238, 197) and (160, 204), with a 2.236-tile fit distance. Mismatch compares rendered terrain and buildings plus tree, iron, farmland and farmable flags. The path uses conservative buildable terrain, excludes units, and runs between passable tiles adjacent to the keeps. Resource counts use raw terrain flags; unknown does not mean zero.

| Seat | Radius | Wood | Iron | Farmland | Farmable | Stone | Oasis |
| --- | ---: | ---: | ---: | ---: | ---: | --- | --- |
| P1 | 30 | 0 | 0 | 0 | 229 | unknown | unknown |
| P2 | 30 | 8 | 0 | 100 | 475 | unknown | unknown |
| P1 | 50 | 94 | 39 | 8 | 2029 | unknown | unknown |
| P2 | 50 | 154 | 78 | 100 | 2420 | unknown | unknown |

### Findings for M2

- Repair is refused for both seats in this scenario. Port and verify the per-player repair radius before enabling it.
- Stone and exact oasis terrain classes remain unknown.
- The 20-tile enemy-territory alert is a state-derived proxy, not the game's own territory or announcement. Other alert transitions are proxies too.
- The west estate is richer: P2 has 100 versus 0 farmland tiles within radius 30, and 154 versus 94 wood and 78 versus 39 iron tiles within radius 50. Side swaps are mandatory.
- The LLM runner requires a Chat Completions-compatible endpoint; direct Anthropic API compatibility is not asserted.
- Referee `find_sites` explicitly searches without the old probe limit. Existing non-referee callers retain the legacy `10 * limit` probe budget.

## M2 findings (mvm-ratings-league, crusader-bench, 2026-11-10)

Live checks ran on the test image `crusader-base:mvm2` (bridge with the `ai_seat` referee key).

| Check | Result | Key observations |
| --- | --- | --- |
| AI-held seat | `MVM-AI-SEAT PASS 7/7` | With `"mvm": {"ai_seat": 2}` the Rat kept playing: 7 -> 21 own buildings in 10 slices (ticks 251 -> 2118). Counterfactual on `mvm-rush-v1` (AI off): 7 -> 7. A player-2-token command is refused with "seat 2 is controlled by the built-in AI". |
| Events filter | `MVM-EVENTS PASS 4/4` | RushBot vs RushBot until combat: each seat's `events()` held only its own `match_alert`s; the raw log held events of players 1 and 2. |
| Draw band | `MVM-DRAW PASS 2/2` | NopBot vs NopBot to a 4,000-tick cap (`mvm-league-cap`): market-excluded scores 0 vs 1, 20 x gap = 20 > 1, so not a draw; the referee gave player 2 the win, equal to `decide()`. Even two idle seats are not exactly level on this map. |

- **Lords can only hold seat 2.** They exist as player 2 in their pinned saves (`bench-skirmish-v1` for the Rat,
  `bench-skirmish-<lord>-v1` for the others). Lord matches are therefore not side-swapped: the lord's seat is part
  of the anchor. Putting a built-in AI in seat 1 was not attempted.
- **Seat 2 decides the close pair.** Five of the six bot pairs were won by the same policy from both seats on both
  seeds, by lord death (rush beats economy, turtle and nop; economy beats turtle and nop). Nop vs turtle split 2-2:
  all four games went to the tick cap and seat 2 (the west estate) won each one. Neither bot attacks, so the richer
  seat's cap score decides. This is the asymmetry side-swapped pairs exist to cancel; the pair counts as even.
- **The SDK RushBot is not the ladder's rush.** The ladder's rush bot (mercenary Arabian swordsmen sent at the lord every
  200 ticks from the start) beat the Rat in 5/5 seeds. M1's SDK RushBot recruits Arabian swordsmen every slice it can (at most 10 per slice, bounded by idle peasants and gold): 9 accepted orders of 1-4, about 31 swordsmen by tick ~1770 on both seeds, and orders every swordsman it has at the lord's keep each slice.
  Against the Rat it made 135 and 132 accepted attacks from tick 400 but never killed the lord, and lost at the cap on
  both seeds. The cause is not established (untested candidates: piecemeal arrival of 3-4 swordsmen per slice, the
  attack target, how the cap score counts kills). This disagrees with the ladder and is reported as is, not tuned.
- **Cap scores are not transitive with fighting strength.** NopBot (no orders) beats the Rat on score at the cap on both
  seeds, while EconomyBot and RushBot lose to it on both seeds and TurtleBot wins only on seed 1. A likely reason (inferred, not measured): NopBot gives the Rat nothing
  to kill, while the active bots feed it kill points. Bradley-Terry therefore puts nop above turtle; head to head they split 2-2 (seat 2 wins each).
- **Runner lessons.** The droplet copy has no `.git` (rsync excludes it), so `play` takes the commit from
  `BENCH_GIT_SHA` and otherwise records `unknown`. A local ssh session that dies mid-run breaks the remote stdout pipe,
  and the bots' prints then fail the match (`BrokenPipeError`, two rows). Run long schedules detached
  (`nohup ... > logs/<run>.log 2>&1 < /dev/null &`); `play` now retries error rows on resume.
- **Throughput.** With three other games on the droplet, a bot match takes about 16 s per 200-tick slice. Lord-death
  matches end around ticks 3,900-4,650 (about 5-6.5 minutes); cap matches take about 20 minutes. The 40-match schedule took
  about 4 hours at two matches at a time.

## Seat fairness (2026-11-10)

- **Seat 2's advantage in `mvm-rush-v1` is the Rat's opening left in the save**, not the map or the queue order: seat 2
  starts with a granary, an apple orchard, 36 bread and tax +1; seat 1 with none and tax 0. Seat 1's popularity drains to 0
  by tick 12000 in an idle game, and seat 2's tax income wins the cap score. Details, tables and the counterfactual:
  docs/mvm-ratings.md "Seat fairness".
- **`mvm.equal_start`** (scenario `mvm-rush-v2`) gives seat 1 what seat 2 has: player-1 build orders for a granary and
  an apple orchard, a player-2 tax order, and disband orders for the troops that differ (seat 1's 5 archers, 5 of seat
  2's spearmen; 7 spearmen each remain). 400 setup ticks run with the raw `advance` and `game.start_tick` moves with
  them, so the match starts at tick 0 with the full budget and both seats reading the same on every probed number.
- A first version demolished seat 2's granary and orchard instead: demolition destroys the bread in the granary (seat
  2 ended 36 bread short) and refunds half the wood. Building for seat 1 leaves both stocks equal.
- With identical starts seat 2 still wins every mirrored rush (6 of 6): the position gives its army the lord a little
  sooner. With seat 1's 5 archers left in place it was seat 1 that won 6 of 8. Side-swapped pairs cancel both.

## F1 castle audit

How each castle-defence command reaches the game, and what seat 2 needed (goal `mvm-castle-two-seat`, crusader-bench,
2026-11-10). Every command below goes through the game's own command queue (`queue_command`, the bench-bridge mailbox)
with the player tag in mailbox word 7, so the game runs it as that player's click; no command uses a UI click, and the
one host write (the gate note) is to the player's own record. Before F1 they sent untagged (player 1) commands and
checked ownership, stock and walls against player 1. Live smokes are `tools/mvm_castle_smoke.py` through
`tools/real_smoke.py mvm-castle-*`; each runs one referee match, both seats, with seat 1 as the counterfactual.

| Command | How it reaches the game | What seat 2 needed | Smoke |
|---|---|---|---|
| `build_wall` (wall, stairs, crenel, low_wall) | GCT 25 PLACE_WALL (x1, y1, x2, y2, kind, half-stones), tagged | the tag; stone and the quarter-stone carry from the player's own record (+0x2150 + STRIDE·(p-1)); the pending-lines stone account kept per player; stairs must touch a wall whose owner byte is the player's | walls, slice |
| `delete_wall` | GCT 41 (tile, 50% refund), tagged | the tag; the tile's wall-owner byte must be the player's | walls |
| `lookout_tower` (and perimeter, turret, square, round) | `build`: GCT PLACE_BUILDING with the tower mapper (110-114), tagged | nothing new (build was already two-seat); the referee's own-half rule applies | slice, buildings |
| `gatehouse` (small and large, both orientations) | `build`: PLACE_BUILDING mapper 144/146, p4 81/80 for the orientation, tagged | nothing new; a turned gatehouse reads back under another type, so smokes match owners by position | buildings |
| `drawbridge` | `build`: PLACE_BUILDING 105, p4 = 2·side from TileMapState 0x4FA2D0, tagged | nothing (0x4FA2D0 reads no player slot); it must sit on the gate axis 5 tiles out from a gatehouse of the player's | buildings |
| `brazier` | `build`: GCT 69 DECORATE (x·8, y·8, height, kind 14), tagged | BRAZIER_SPOT (0x4FFF10) and TOP_HEIGHT called with the player instead of 1, so only the player's own wall or tower top is offered; tag | buildings, fire-traps |
| `killing_pit` | `build`: PLACE_BUILDING 98, tagged | nothing new | fire-traps |
| `dog_cage` | `build`: PLACE_BUILDING 312, tagged | nothing new; the dogs are the game's (see the findings below) | fire-traps |
| `set_gate` | GCT 45 (building id, state, uid), tagged, then a host write of the state to the player's record +0x4 (the UI's note of the last gate state) | the tag; the gatehouse must be the player's; the note written into that player's record (+STRIDE·(p-1)), not player 1's | gates-moats |
| `plan_moat` | GCT BRUSH (x, y, moat brush, moat bit, dig/undig) per every other tile of the drag, tagged | the tag (the game marks the plan with the tagged player's owner) | gates-moats |
| `dig_moat` | select the units into a tribe (commands 15, 16), then GCT 36 instruction 6 (x, y, 1000), tagged | own-army check against the player; tagged select and order | gates-moats |
| `fill_moat` | tribe select, then GCT 36 instruction 7 (x, y, 1000), tagged | the "enemy's dug moat" test compares teams with the player's team, not player 1's | gates-moats |
| `light_pitch` | tribe select, then GCT 36 instruction 34 (the pitch record's spot), tagged | the ditch must be of the player's team; tagged select and order | fire-traps |
| `oil_duty` | tribe select, then GCT 36 instruction 15 (smelter id, uid), tagged | the smelter must be the player's; tagged select and order | fire-traps |
| `pour_oil` | instruction 20 (x, y) would follow, but the bridge refuses first (`POUR_KNOWN` false: the game's pour click is not reproduced, docs/re-findings-defences.md "Open") | nothing to add: refused for both seats, with the same reason ("pouring oil is not available yet" or "carries a pot") | fire-traps (refused case) |
| `pitch_ditch`, `oil_smelter` | `build`: PLACE_BUILDING 99 / 180, tagged | nothing new | fire-traps |
| `set_stance` | tribe select, then command 70 (tribe, stance), tagged | already two-seat before F1 (G2); stance store per tribe | units |
| `stop` | tribe select, then instruction 31, tagged | already two-seat | units |
| `patrol` | tribe select, a move with p3 = 1, then command 71 per marker, tagged | already two-seat | units |
| `disband` | tribe select, then instruction 30, tagged | already two-seat | units |
| mounted engines (mangonel, ballista on towers) | `build`: GCT 42 on a tower top | refused for both seats in referee matches (the referee refuses them before the Game; `_mount` is still player-1 only). They are siege engines and belong to F2 | buildings (refused case) |

### Findings

- **Every castle command works for seat 2 by tag alone.** No command needed a UI click or a host write into player 1's
  data; the work was replacing player-1 assumptions in the bridge's checks (owner bytes, stock, carry, team, the gate
  note). The game itself charged, owned and refused identically for both seats in every smoke.
- **Wall stone is charged when the line is laid, then partly recovers.** A 40-tile line took 19 stone at once, and the
  record's count came back 1-2 stone a few ticks later; a 20-tile line nets 8. Identical for both seats, so smokes
  compare the two seats' drops rather than the table.
- **A market buy needs free stockpile room.** With the 4 starting stockpiles full, `trade` buys are accepted and do
  nothing; 3 extra stockpiles first. Stone 14 gold each (70 per 5), iron 225 per 5, pitch 100 per 5 (also a 20-iron
  lot at 900 and a 15-pitch lot at 300 in the smoke's buys). Both saves, both seats.
- **The drawbridge spot:** build the gatehouse first; the drawbridge goes on its gate axis, at (gx, gy+5) for an
  unturned small gatehouse. Its game record is type `drawbridge` only when read with level-5 building names (BT 49).
  Other buildings placed first can take the spot.
- **The order cap scales with the turn:** 2 orders for a 20-30-tick turn, 12 for 200. Castle smokes use 200-tick turns.
  A moat drag or a wall line is one order however long it is; only `move` counts its waypoints.
- **Wall stairs:** a 3-step stair from the ground does not reach a stone wall top; 6 steps do. Archers sent in one move
  onto the wall tile climb (height 98); a two-step move (first to the stairs' foot) left seat 2's archers below the wall.
- **Killing pits kill units that stop on them, not units that walk over them.** Three spearmen walking the length of an
  8-pit row lost 2 hp in total; two of three sent to stand on the row died (10000 to 0), and a clear row next to it cost
  nothing. A 3-unit group sent to a tile stands at it and at (-1,-1) and (+1,-1).
- **A dog cage puts 4 war dogs (type 67) in front of it at once**, for both seats; while caged they read owner 0 and the
  cage's held count (+0x19A) stays 0. In no run did the dogs come out at an enemy: seat 1's spearmen 12 tiles off (one
  dog moved a tile), then 3 tiles off, then a 400-tick watch with both seats' cages. UpdateDogCage (0x4206A0) sends only
  the dogs it counts as held, and nothing counted them. Same for both seats; recorded as the game's behaviour, not
  changed. `p2-cage-dogs-stay-unprovoked` asserts what does hold (4 dogs, unmoved without an enemy).
  **Known gap, both seats:** releasing the dogs at enemies works for neither seat. The F1 contract asserts parity only
  (each seat's cage holds 4 dogs that stay put unprovoked), so a model should not count on caged dogs as a defence.
  Reopen only with a fresh idea about what makes UpdateDogCage count dogs as held.
- **No campfire entity on the skirmish map:** `mvm-rush-v3` has no kind-14 entity to light pitch from, so lighting
  needs a brazier on a wall (an own 6-tile wall, 6-step stairs, a brazier one tile in). The lit brazier then shows as a
  kind-14 entity in state 2.
- **Pitch and oil:** the pitch list (`FIRE_SPOTS`, record +4: serial, owner, x, y; state short at +0xC: 0/1 armed, 2
  lit, 3 burning) carries the owner, so seat 2's ditch lit to 3 while seat 1's stayed 1. Oil duty puts engineers in state
  9 (short at unit +0x2C0).
- **Costs, both seats alike:** mercenary post 10 wood, engineers' guild 10 wood + 100 gold, oil smelter 10 iron + 100
  gold, killing pit 6 wood, dog cage 10 wood + 100 gold, drawbridge 10 wood.
  Pitch ditches cost less than the table's 1 pitch each: 7 single-tile ditches took 2 pitch from each seat's stock
  (`pitch-same-cost`). A brazier costs nothing (wood, iron, pitch and gold unchanged) and has no owner field: it is a
  kind-14 fire entity, and it is the seat's because it can only stand on the seat's own wall (`pN-braziers-on-own-wall`).
- **Wall stone per seat:** a 3-tile low wall puts 3 quarters into the laying seat's carry (`+0x2150 + STRIDE*(p-1)`) and
  takes no stone; a 5-tile wall on a carry of 3 takes 3 stone and leaves a carry of 1. The other seat's stone and carry
  do not move (`pN-wall-charge`, `pN-wall-other-seat-same`).
- **A closed gate stops its own seat's units:** in a closed ring of seat 2's wall with seat 2's gatehouse in its side, 3
  spearmen inside stayed in for 1600 ticks once seat 2 closed the gate; seat 1's 3 in the same ring with its gate open
  all walked out (`p2-units-stopped-by-own-gate`).
- **`ascii_map` shows every wall as `^` with no owner**, both seats' walls alike (parity's renderer, frozen by older
  replays). Enemy walls with owners are in `state()["enemy"]["walls"]`, inside the camera only, at sdk_level 5.

## F2 siege and economy audit

All commands below are gated by `mvm.siege_economy`; legacy scenarios keep their existing refusals. Each row was
proven live in a referee match on `mvm-ltn-v3` (crusader-bench, image `crusader-base:siege`): the seat acting alone on
a 200-tick turn, the same command from seat 1 as the counterfactual, at least one refused case, and the other seat's
stock, soldiers/engineers/engines, sleep bytes, last weapon, food flags and cows checked after every turn. Results:
MVM-SIEGE-SLICE, MVM-SIEGE-ENGINES, MVM-SIEGE-CREW, MVM-SIEGE-ASSAULT, MVM-ECON-CONTROLS and MVM-ECON-REPORTS all PASS
(run with `BENCH_SIDE=sie1r CRUSADER_CONTAINER=sie1 BENCH_IMAGE=crusader-base:siege python3 tools/real_smoke.py <name>`).
No command had to be refused for both seats.

| Command | How it reaches the game | Seat 2 requirement | Smoke |
| --- | --- | --- | --- |
| `build_siege` | Select engineers and queue the siege order, tagged | Own engineers, seat stock and refusal check; tag selection and order | mvm-siege-slice, mvm-siege-engines |
| mounted engines | `build` queues GCT 42 at tower | Own tower, seat passed to CAN_PAY and tagged order | mvm-siege-engines |
| `man` | Select crew and issue engine order, tagged | Own engine and crew; REACHABLE uses requesting player | mvm-siege-crew |
| `unman` | Issue engine order, tagged | Own engine and tagged order | mvm-siege-crew |
| `buy_ammo` | Queue ammunition command, tagged | Own engine and seat stock | mvm-siege-crew |
| `throw_cow` | Issue engine order, tagged | Own engine and seat cow count | mvm-siege-crew |
| `set_ladder` | Select laddermen and issue order, tagged | Own laddermen; wall must not be own | mvm-siege-assault |
| `dig_tunnel` | Select tunnelers and queue order, tagged | Own tunnelers and seat refusal check | mvm-siege-assault |
| `set_workshop_product` | Tagged PRODUCT and in-frame UI write | Own workshop and seat LAST_WEAPON; WEAPON_UI is global | mvm-econ-controls |
| `set_building_active` | Tagged SLEEP | Own building and seat sleep byte | mvm-econ-controls |
| `set_food_allowed` | In-frame UI write | Own granary and seat food flag; AI_MATCH is global | mvm-econ-controls |
| `building_info` | Read selected building and player record | Own building and requested player's record | mvm-econ-reports |
| `report` | Read player record, stock and report-specific data | Requested player's record, stock, units and population history; leaderboard remains global | mvm-econ-reports |

### Findings

- Static disassembly, not a multiplayer result: sleep at `0x4660ff–0x46610f` indexes the executor's player by `0x39f4`; the resulting byte is `PLAYER+0x2194+(player-1)*0x39f4+building_type`. `PLAYER=0x115f7ec`.
- Workshop UI at `0x465286–0x465292` writes the player-indexed `LAST_WEAPON` at record offset `0x10`. The comparisons at `0x46520a–0x465250` use absolute `WEAPON_UI` globals, not player-indexed locations.
- Food at `0x43fbcc–0x43fbdb` indexes the player and XORs a word at record offset `0x2280 + 2*slot`. The `AI_MATCH` test at `0x43fbb0` is global.
- The cow check at `0x528813–0x528830` indexes the order's player by `0x39f4` and tests record offset `0x2278`; `0x569066` and `0x56909a` check and decrement that indexed count. The UI also indexes it at `0x438d5f–0x438d71`. An engine panel must not expose the other player's cows.
- Population history uses a distinct row stride, not the player-record stride: `0x43f882–0x43f892` reads shorts from `0x117d590 + player*0x258`; the month count at `0x117eaa8` is shared (`0x43f6b4`).
- These addresses come from read-only static disassembly of SHC 1.41; the live smokes above confirm each one in a
  referee match (seat 2's sleep byte, last weapon, food flag and cow count move, seat 1's do not, and the reverse).
- **Live: a siege tent's BuildingType is its engine's** (catapult 80, trebuchet 81, siege tower 82, ram 83, shield 84,
  fire ballista 54), not a shared tent type (`pN-<engine>-tent-owner`).
- **Live: the game takes a tunnel entrance only within about 64 tiles of an enemy wall.** Probing `game_refuses("tunnel")`
  along the keep-to-keep line: with seat 1's wall at x=231, seat 2 was accepted from x=168 to 257 and refused (reason 0)
  nearer its own keep; with seat 2's wall at x=104 behind its keep, seat 1 was refused everywhere in its own half.
  Both seats behave alike, so this is the game's rule, not seat routing; it explains the G3b saves that refused every
  spot. Under the own-half rule a seat can only tunnel when the enemy's wall comes within that reach of the middle.
- **Live: `throw_cow` needs a target in range.** At the enemy keep (~130 tiles) the order is queued and nothing happens;
  at 18 tiles one cow unit leaves and the seat's count drops by one, stone ammo unchanged. A carcass that lands by the
  thrower's own stockpiles sickens its own soldiers.
- **The other seat's town keeps moving on its own** during a single-seat turn: peasants and workers change job type or
  leave, the dairy breeds cows, the fletcher takes wood and the town eats bread. The isolation checks therefore compare
  soldiers, engineers, the lord and engines exactly, the other seat's cows as never falling, and stock without the goods
  that seat eats itself.

## F2 ring test

Static disassembly of `0x4A5320` on SHC 1.41 shows that it compares the team of its player argument with the team of each path connection's owner at `0x4A53AD–0x4A53C1`. A connection on the same team is included. A different-team connection is skipped when the associated building's short at `+0x2DA` is zero (`0x4A53C3–0x4A53D3`); a nonzero value permits it. Therefore a query for the enemy's path must pass the enemy seat, not the keep owner's seat. This static finding does not establish the meaning of every possible `+0x2DA` state or prove the live ring test.

Although callers can read region IDs without writing `/proc/<pid>/mem`, the game function itself is not strictly read-only: it increments `[this+0xC4]` at `0x4A535F` and writes `[this+0xC0]` at `0x4A540C`. Its mailbox invocation also uses the existing command queue. The diagnostic accepts explicit `inside` and `outside` coordinate objects and refuses off-map or nonpositive path regions. The caller must establish that the inside sample is walkable and inside the intended perimeter near the keep, and the outside sample is walkable and outside it. Before building, check that these exact samples are reachable; otherwise an isolated region can produce a false closed result. Even that baseline does not prove the samples remain connected to the keep or exterior after other construction. A live wall-deletion counterfactual is still needed to establish whether the samples and gate state measure a closed ring.

In the first live smoke, both seats tested open before construction and closed afterwards, but deleting one top-left corner tile left both tests closed. The log did not verify the wall layer, so it does not establish why. The revised smoke removes a three-wide strip across one side, verifies the surrounding wall layer before and after, and waits 600 ticks after the last deletion. Own wall tiles carry no `L_LAND` bit, so the corridor check accepts them without it. Live: MVM-CASTLE2-RING PASS 21/21, both seats' rings read closed once built and open after the breach. The `path` diagnostic uses the calling seat instead of the enemy for the bot’s archer-to-tower path query.

## Market storage and referee food buys

The game's resource-gain dispatch uses the granary for bread, cheese, meat and apples; the stockpile for wood, hops, stone, iron, pitch, wheat, ale and flour; and the armory for bows, crossbows, spears, pikes, maces, swords and both kinds of armor. The goods lists are in `bridge/real_game.py` (`FOODS`, `STORE_GOODS`, `WEAPON_GOODS`); the dispatch and granary call are documented in `docs/re-findings-g3-g5.md` §3, including addresses 0x41C310, 0x40BFD0 and 0x41BC10. Hops is not granary food. Gold cannot be traded.

Paused MVM refuses a food buy if the seat did not own a granary at the start of the turn. A granary queued in that turn counts from the next turn. Non-MVM behavior is unchanged. Missing stockpile or armory refusal is not established by these sources. A full stockpile can prevent purchases (see the market-buy finding above).

GCT 38 executes each queued trade lot through `Actions::ProcessBuyOrSell` at 0x00465E60. The supervisor identified successful buy payment at 0x00465EA4, after the resource-gain call succeeds, and successful sell payment at 0x00465EF0. The bridge hooks those instructions to count completed lots by player, resource and direction. After the first tick, it attributes each counter delta to accepted orders in order, earliest first, and reports missing or partial lots as `trade_refused`. These sites and their semantics are supplied by the supervisor; live verification remains pending. Aggregate stock and gold snapshots alone cannot identify individual trade outcomes, and a queue acknowledgement is not proof of delivery.

## Paused-turn snapshot audit

For non-realtime MVM, the referee captures both seats' stock, idle peasants, horses, and wall carry, as well as terrain, units and buildings, at the start of each pause. Accepted game commands and UI effects are deferred until immediately before ticks advance. Resource reservations and trade credits are per seat; queued building and wall tiles are shared. Unit selection is resolved during the ordered flush. Single-player and realtime commands keep their existing immediate behavior.

Native probes still execute immediately against the game process. These include placement and menu checks (`game_refuses`); drawbridge orientation; brazier placement, height and proximity; decoration height; repair cost and nearby enemies; store room, ally willingness and payment; ale coverage and game text; worker classification; wall adjacency; and reachability. The worker classifier also uses an immediate scratch write. Player-facing observations and some command prerequisites still read live memory rather than the Python snapshots.

These probes run in a fixed order while accepted game-side effects are deferred, so the supervisor's design treats their answers as deterministic against the unchanged pause-start game state. This is not a claim that every probe is pure: `REACHABLE` writes bookkeeping fields. The mailbox acknowledges queuing rather than proving command completion; the supervisor notes that the previous bridge likewise queued before running ticks and matched replay slice fingerprints. Live soak and historical replay validation remain with the supervisor.

### Queued builds and game placement

The pause-start placement check cannot see buildings queued earlier in the same turn. The first diagnostic found the game dropped a hovel accepted six rows below a queued mercenary post; a later isolated-pair diagnostic found drops beyond the provisional three-tile clearance. Round 3 found further drops through observed gaps of eight, but dropped controls limited the comparison. Round 4 compared native checks before and after placement: its sampled, sometimes confounded results were explicitly undetermined and did not establish a geometric rule. A hops farm had an irregular building-ID layer while its logic layer marked all 81 tiles as farmland; tile-layer shape alone does not establish buildability.

The paused-MVM queued overlay checks only building footprints, without speculative clearance. After time advances, the referee reports accepted `build` and `build_wall` orders the game did not place as refused in that same turn, with `the game did not place it`; partial wall lines report built and total tiles. Seat-tagged refusal events expose the same outcome. Immediate single-player placement is unchanged. The `mvm-queued-footprint` smoke checks reported versus unreported drops; live confirmation remains with the supervisor.

**Known limit:** `build_siege` and `dig_tunnel` are outside this change. Their order results are not converted to same-turn placement refusals. The existing pending resolver can emit a `build_refused` event for a siege tent; `dig_tunnel` does not currently register a pending placement, so this mechanism does not report its drops. Neither command's first-tick placement timing has been established.

The referee identifies new buildings by their ID and UID, owner and building type, preferring an exact recorded origin before using an occupied footprint tile. The fallback supports sparse building-ID footprints, but can be ambiguous if multiple same-type buildings overlap the candidate footprints without an exact origin match. Resolution observes the first tick; a building removed later in the slice may be absent from the smoke’s end-of-slice map even though it was placed.

Referee result events now pass through event redaction and can include fields such as `seq` and `reason` that older result events omitted. Old recordings may therefore differ in event fields on replay, even when the underlying game outcome is unchanged; strict replay compatibility needs live verification.
