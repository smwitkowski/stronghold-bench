# MvM command-path findings (incomplete)

**Not a completed executor audit.** The bounded static audit identifies execution-local reads, but their reachability and swap effects are not fully resolved. AI routing and the kill criterion remain undetermined. Do not treat absence from the rows below as evidence that an executor has no local-player reads.

## Confirmed queue and dispatch facts

The following addresses are from the disassembly of SHC 1.41 at `/root/sc.asm`. `GameSynchronyState` (GSS) is `0x0191D768`. At `0x47EAF0`, translation checks GSS+`0x618`; for mode 0 or 99 it reads GSS+`0x109E74` (`0x01A275DC`) and returns the local slot instead of looking up the sender. Other modes compare the argument against the DirectPlay handle slots.

`queueCommand` starts at `0x489100`. Its ring index is GSS+`0x109EE0`, and each entry is `0x4F8` bytes, based at GSS+`0x3C67C`. At `0x48914B`–`0x48915B` it copies GSS+`0x6A4` (`0x0191DE0C`, DPLAYX_PlayerHandle) to entry+4. It writes the command byte to entry+8 at `0x48916E` and active state 1 to entry+9 at `0x48913D`. The timestamp at entry+0 is the larger of GSS+`0x109E9C` and `0x01FE7DA8`, plus GSS+`0x109EE8` (`0x489175`–`0x4891B6`). Payload starts at entry+10 (`0x489117`).

`processWaitingCommands` (`0x4892F0`) loads entry+4 at `0x48932E`, calls translation at `0x489338`, and stores its result at GSS+`0x109E70` = `0x01A275D8` at `0x489349`. It indexes the command byte into the function-pointer array at `0x00B38E10`, four bytes per entry (`0x48937F`–`0x48938E`), then calls the selected function. OpenSHC identifies the enclosing `DAT_ProtocolDefinedData` at `0x00B38B7C` and declares `commandFunctions[120]` at offset `0x294`; that confirms the table base and a maximum of 120 entries, but does not identify the individual targets. This same table is called for serialization in `queueCommand` at `0x4891DF`–`0x4891EE`.

**Immediate-dispatch edge, not established reachable:** a signed non-positive computed timestamp branches at `0x48920D` to `0x489250`; this alone does **not** execute the command. The serializer was called after setting GSS+`0x2D828` to 1 (`0x4891C9`), and the direct executor call at `0x4892CD` additionally requires that field to be zero (`0x48926E`–`0x489274`). In modes 0 and 99, the intermediate call `0x487C50` exits at its mode check (`0x487C72`–`0x487C83`) without changing the field. Other direct stores visible in the disassembly are `0x480161` (1), `0x480338` (2), `0x48040B` (zero) and `0x489373` (zero). Excluding reentrancy or indirect writes during serialization requires a call-graph audit. If reached, the direct call sets `protocolInvokerPlayerID` from the local slot at `0x489288`–`0x4892B8`, without translation, so tagging the sender alone does not route this path to player 2.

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

## Reads established, but not a complete reachable-call audit

| address | function (OpenSHC name if known) | command type(s) | group | note |
| --- | --- | --- | --- | --- |
| 0x47EAFC | translateMultiplayerIDsIntoPlayerIDs | all queued types | b | Reads local slot in modes 0 and 99; this translation supplies invoker, not an executor-local read. |
| 0x48914B | queueCommand | all queued types | a | Reads DPLAYX handle to stamp the sender. |
| 0x48927C | queueCommand | immediate path, all types | a | Reads DPLAYX handle for immediate dispatch context. |
| 0x489288 | queueCommand | immediate path, all types | a | Reads local slot to set invoker on immediate dispatch; investigate reachability before assuming tagged routing. |
| 0x48211F | executor `0x481F40` | 29 destroy | c | Compares an object owner with local slot; conditional calls at `0x48215E` and following remain to be identified. Swap effects are not established. |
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

### Selection without a local-slot swap

For command 16, `0x480EEE` passes the invoker to `0x535BC0`. The unit-selection fields and tribe creation/population use that invoker before the local-slot comparison at `0x535CA3`. Thus, with invoker 2 and local player 1, these selection and tribe writes still target player 2. Making the local slot 2 enables additional handling, including the player-2 majority-type scan at `0x521746` and calls at `0x535CBE` onward. The effects of those calls are not fully bounded. This static path does not establish that a swap is needed for selection, or that it is safe for other commands.

### Direct-read effects

A narrower direct-read audit identifies the conditional destroy calls at `0x48215E` and `0x48216F` as audio routines. OpenSHC indicates sound scheduling and bookkeeping or speech playback, respectively. This establishes a presentation/bookkeeping consequence, not an unfixable simulation change. For command 42, `0x500CF0` starts unit destruction confirmation; for command 69, `0x500CB0` starts entity destruction confirmation. OpenSHC indicates both return without writes in `GM_SKIRMISH_AND_MULTIPLAYER` and `GM_SIEGE_THAT`, but otherwise change confirmation state and trigger UI. The actual `gameMode_2` must be verified; do not equate it with `currentGameMode` 99.

## Kill criterion

**Undetermined.** A scoped swap changes real local-player-dependent branches. The direct reads alone do not establish a local-player state change that an in-frame swap cannot fix, nor do they establish safety or sufficiency. In particular, the command 28 tutorial authorization reads are conditional on mode 4, command 69's player-indexed write is conditional on mode 6, and the shared command 41/69 tile-processing gate needs deeper tracing. Their feasibility in the target bench is unproven. Preserve actual-local presentation semantics, and investigate reentrancy, determinism and deeper callees before a decision.

## AI routing

**Undetermined.** The static source audit finds that AI chat explicitly calls `queueCommand`, while inspected AI movement routines directly call `TribesState::commandUnitsToLocation` (`0x00526F00`). Its implementation and downstream behavior were not established, so universal queue routing is neither demonstrated nor conclusively disproven. The source shows waiting commands processed before `processGameTick`, but does not establish when new AI actions become visible or connect the tick routine to AI behavior. Trace the original tick, movement, building and economy paths or observe runtime calls; separately verify timing and ownership. Do not assume the synthetic translation hook is safe for AI.
