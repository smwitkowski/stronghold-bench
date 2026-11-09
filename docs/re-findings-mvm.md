# MvM command-path findings (incomplete)

**Not a completed executor audit.** The group-c determination and AI routing are unresolved. Do not treat the absence of rows below as evidence that an executor has no local-player reads, and do not choose or omit the executor swap based on this file.

## Confirmed queue and dispatch facts

The following addresses are from the disassembly of SHC 1.41 at `/root/sc.asm`. `GameSynchronyState` (GSS) is `0x0191D768`. At `0x47EAF0`, translation checks GSS+`0x618`; for mode 0 or 99 it reads GSS+`0x109E74` (`0x01A275DC`) and returns the local slot instead of looking up the sender. Other modes compare the argument against the DirectPlay handle slots.

`queueCommand` starts at `0x489100`. Its ring index is GSS+`0x109EE0`, and each entry is `0x4F8` bytes, based at GSS+`0x3C67C`. At `0x48914B`–`0x48915B` it copies GSS+`0x6A4` (`0x0191DE0C`, DPLAYX_PlayerHandle) to entry+4. It writes the command byte to entry+8 at `0x48916E` and active state 1 to entry+9 at `0x48913D`. The timestamp at entry+0 is the larger of GSS+`0x109E9C` and `0x01FE7DA8`, plus GSS+`0x109EE8` (`0x489175`–`0x4891B6`). Payload starts at entry+10 (`0x489117`).

`processWaitingCommands` (`0x4892F0`) loads entry+4 at `0x48932E`, calls translation at `0x489338`, and stores its result at GSS+`0x109E70` = `0x01A275D8` at `0x489349`. It indexes the command byte into the function-pointer array at `0x00B38E10`, four bytes per entry (`0x48937F`–`0x48938E`), then calls the selected function. OpenSHC identifies the enclosing `DAT_ProtocolDefinedData` at `0x00B38B7C` and declares `commandFunctions[120]` at offset `0x294`; that confirms the table base and a maximum of 120 entries, but does not identify the individual targets. This same table is called for serialization in `queueCommand` at `0x4891DF`–`0x4891EE`.

**Immediate-dispatch edge, not established reachable:** a signed non-positive computed timestamp branches at `0x48920D` to `0x489250`; this alone does **not** execute the command. The serializer was called after setting GSS+`0x2D828` to 1 (`0x4891C9`), and the direct executor call at `0x4892CD` additionally requires that field to be zero (`0x48926E`–`0x489274`). In modes 0 and 99, the intermediate call `0x487C50` exits at its mode check (`0x487C72`–`0x487C83`) without changing the field. Other direct stores visible in the disassembly are `0x480161` (1), `0x480338` (2), `0x48040B` (zero) and `0x489373` (zero). Excluding reentrancy or indirect writes during serialization requires a call-graph audit. If reached, the direct call sets `protocolInvokerPlayerID` from the local slot at `0x489288`–`0x4892B8`, without translation, so tagging the sender alone does not route this path to player 2.

## Reads established, but not a complete reachable-call audit

| address | function (OpenSHC name if known) | command type(s) | group | note |
| --- | --- | --- | --- | --- |
| 0x47EAFC | translateMultiplayerIDsIntoPlayerIDs | all queued types | b | Reads local slot in modes 0 and 99; this translation supplies invoker, not an executor-local read. |
| 0x48914B | queueCommand | all queued types | a | Reads DPLAYX handle to stamp the sender. |
| 0x48927C | queueCommand | immediate path, all types | a | Reads DPLAYX handle for immediate dispatch context. |
| 0x489288 | queueCommand | immediate path, all types | a | Reads local slot to set invoker on immediate dispatch; investigate reachability before assuming tagged routing. |

## Kill criterion

**Undetermined.** No defensible group-c conclusion can be made without mapping the command function table and following its executor calls. No claim is made that a temporary local-slot swap is sufficient or insufficient.

## AI routing

**Undetermined.** AI call sites have not been traced to sufficient depth. The synthetic translation hook must not be assumed safe for AI until that trace is complete.
