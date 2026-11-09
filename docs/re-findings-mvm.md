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

## M1 implementation and f-series live observations

The opt-in referee uses bearer-token seats, a shared lockstep clock, independent virtual cameras, and per-seat command batches. The seed selects the first seat and it alternates each slice. Three consecutive timeouts forfeit; simultaneous third timeouts void the match. `BENCH_TURN_TIMEOUT` overrides the 180-second default. The SDK offers `end_turn` with an optional maximum-tick hint. See `mvm-match.md` for the protocol and rule details.

Alerts sample game state each tick, not actual game announcement text. The territory proxy requires an existing enemy soldier to move into the owner's keep-bisector half within 20 tiles of an own building; it is not the game's territory boundary. Other proxies are own soldier HP loss, building damage or disappearance, own lord damage, food stock transitioning to zero, and a newly appearing own siege engine. Soldier disappearance alone is ignored; some transitions can have noncombat causes. Events without a confirmed player tag are suppressed. The f-series referee smoke observed a staged attack stopping both players after 149 ticks, with an own-soldier-damaged alert only for the affected player. The turns smoke also observed a quiet 200-tick slice with no alert. These observations do not establish coverage of all proxies.

On commit `d29e610`, the live checks reported `MVM-REFEREE PASS 13/13`, `MVM-TURNS PASS 11/11`, `MVM-CAP PASS 14/14`, `MVM-VISIBILITY PASS 9/9`, `MVM-LOG PASS 9/9`, and `MVM-MAP PASS`.

The f-series map measurement used a point mirror fitted to keep centres (238, 197) and (160, 204), with fit distance 2.236 tiles. The mismatch fraction was **0.0283**, comparing rendered terrain/building plus raw tree, iron, farmland and farmable flags. Four-neighbour conservative buildable-terrain paths between passable tiles adjacent to the keeps measured **74 tiles in each direction**; units were excluded. Resource counts below use the measurement's raw flags within each radius; stone and oasis were unknown, not zero.

| Seat | Radius | Wood | Iron | Farmland | Farmable | Stone | Oasis |
| --- | ---: | ---: | ---: | ---: | ---: | --- | --- |
| P1 | 30 | 0 | 0 | 0 | 229 | unknown | unknown |
| P2 | 30 | 8 | 0 | 100 | 475 | unknown | unknown |
| P1 | 50 | 94 | 39 | 8 | 2029 | unknown | unknown |
| P2 | 50 | 154 | 78 | 100 | 2420 | unknown | unknown |

The west estate (P2) is richer in these measurements: within 30 tiles it has 100 farmland tiles versus P1's zero; within 50 tiles it has 154 wood and 78 iron versus 94 and 39. Side swaps are therefore required.

In the f-series side-swapped pair, both matches ended at the tick cap with seat 1 winning. Each signed log verified and each replay reported `REPLAY-SAME`, but repeated bot submission failures made the pair vacuous; it is not evidence of competitive matches or balanced seats. The visibility smoke passed 9/9 assertions and turns passed 11/11. The result smoke failed 3 of 4 assertions: its market-sales counterfactual did not distinguish decisions, and both lord-death cases reached the cap with both lords alive. The rules smoke verified P1's 2,000 gold but failed when repair was refused as unsupported; it did not establish the remaining rules checks. These failures remain open.
