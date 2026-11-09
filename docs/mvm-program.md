# Model-vs-model program

Goal: two models play each other in one Stronghold Crusader 1.41 match, fairly and reproducibly, and the bench can
rate models against each other and against the built-in lords. The design and its sources are in
`docs/model-vs-model-recommendations.md` (section numbers below refer to it); the reader-facing version is the blog
post "Two Models, One Keep". Memory: `.ultragoal/memory/project-model-vs-model.md`.

The program is three headless goals, run one at a time in the main checkout. A manager goal launches each one, reads
its archive, and rewrites the next brief from what it found.

## Program map
| # | Goal slug | Recommendations | Depth | Why it is its own goal |
|---|---|---|---|---|
| M0 | mvm-spike | 1.4 (stage 0) | deep 60 | The one risky unknown: can one game process take orders for player 2? Its findings rewrite M1, and a failure stops the program. |
| M1 | mvm-match | 1.3, 2, 3, 4 (stage 1) | deep 60 | The referee, two endpoints, per-player views, lockstep turns, Rush rules and the measured map. A new verification regime: whole matches between two clients. |
| M2 | mvm-ratings-league | 5, 6 (stage 2 + league runner) | deep 60 | Statistics and match scheduling over finished matches; no game internals. |

All goals are sequential: they share `bridge/`, the bench-bridge `init.lua`, `tools/real_smoke.py` and the droplet.

## Shared context (every goal)
- **User decisions (2026-11-09):**
  - Scope: stages 0-2 plus a league runner (opponent sampling, snapshots, built-in lords, exploiter slots) ready for
    training. No actual RL training runs.
  - Model spend: every check runs with scripted bots. A few LLM-vs-LLM pairs are live proof only, and a goal must
    pause and report to the manager with a cost estimate before running any; the user approves a cap first.
  - Prime workers implement, Claude reviews (see below).
  - If player-2 control in one process fails (the kill criterion in 1.4), pause and report. Do not start the
    networked-copies fallback (option B) without the user.
- **Prime workers** (prime-agent, gpt-6.1; read the `prime-agent:prime-worker` skill first):
  - One worker per goal, named after it (`mvm-spike`, ...), in its own worktree:
    `git worktree add ../stronghold-bench.prime-<name> -b prime/<name>`. Never point it at the main checkout.
  - Its first task is self-contained: goal, paths, constraints, definition of done, output shape. Pass a real
    `gate_cmd` to `prime-worker wait` wherever an offline check exists (e.g. a Python import or unit check).
  - It may read the droplet with `ssh crusader-bench` for analysis (disassembly, logs) but never runs
    `scripts/on-droplet.sh`, never writes under `/root/crusader-bench`, never starts or stops containers, and never
    touches `sc`, `peek8` or `g5walls`. Live game runs, smokes, the guard and the verifier stay with the Claude worker,
    from the main checkout.
  - The Claude worker reviews every diff, merges it into the goal's branch itself, and treats the prime worker's
    numbers as claims to re-check. Never pass a secret to a prime worker. Stop the worker when the goal ends.
- **Repo conventions** (as in the SDK parity program, `docs/sdk-parity-program.md` Shared context): game commands only
  through the mailbox and the game's queue; in-frame writes, never host writes mid-frame; `tools/real_smoke.py <name>`
  checks print `<NAME> PASS|FAIL` with a counterfactual; old task versions stay byte-identical (`scripts/reproduce.sh`
  prints `GUARD PASS`); determinism shown with `tools/film.py compare` (REPLAY-SAME).
- **Docs:** be generous. Every new command, endpoint or rule gets agent docs, findings (`docs/re-findings-mvm.md`) and
  memory in the same change (`.ultragoal/memory/feedback-generous-docs.md`).
- **Hard constraints:** never commit game files, the exe, UCP3, images or secrets; never touch /root/saves/user; never
  `git reset main`; `.ultragoal/` and `logs/` stay out of commits; no git remote; no droplet resize or paid service
  without asking; VNC off in scored runs; secrets only through `/Users/switkowski/bin/op-agent`, never printed or
  logged; commit messages end with "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>".
- Read `.ultragoal/memory/MEMORY.md` and the facts, patterns and failures topic files first.

## M0 brief: mvm-spike
Written by the manager from the recommendations, section 1.4. This is a spike: its findings rewrite M1.

Deliver:
1. **Code read (no game run).** Confirm the mode check in `translateMultiplayerIDsIntoPlayerIDs` (0x0047EAF0;
   `currentGameMode` 0x0191DD80 is 99 in skirmish). List every read of `currentPlayerSlotID` (0x01A275DC) and
   `DPLAYX_PlayerHandle` (0x0191DE0C) reachable from the command function table, sorted into (a) serialize side only,
   (b) executor using `protocolInvokerPlayerID`, (c) executor reading the local player directly. Record the table in
   `docs/re-findings-mvm.md`. OpenSHC (github.com/sourcehold/openshc) targets this exe and is the map.
2. **Hook.** In bench-bridge, map a tagged sender (`0xBE000000 | p`) to player p in modes 0 and 99, leave every other
   command on the original path, and handle any group (c) executor by swapping the local player in-frame around that
   command. Bridge commands get a `player` field (default 1), so nothing changes for existing tasks.
3. **AI-OFF.** Start a skirmish as today; at the first paused tick, switch off player 2's AI with in-frame writes
   (`currentAIArray[2]`, P2's `aiType`, and `currentPlayerFullIDArray[2]` if needed). With no commands, P2 places 0
   buildings and recruits 0 units in 3 months; the counterfactual (AI left on) builds as today.
4. **Player-2 smokes**, each with a counterfactual: P2-PLACE (owner 2, P2's stock pays the game's cost, P1's stock
   unchanged, an illegal spot refused through the game's own check for P2), P2-TAX, P2-RATIONS, P2-RECRUIT,
   P2-MOVE, P2-ATTACK, P2-SIEGE, and BOTH-SAME-TICK (record which player wins a contested tile).
5. **Per-player reads.** The bridge state functions that M1 needs (stock, gold, popularity, units, buildings, lord) take
   a player argument; the player-1 results stay byte-identical.
6. **Determinism.** A scripted two-player 18-month match (the rush bot on both sides) replays identically 3 of 3.
7. **Side symmetry and speed.** The same bot as P1 vs nop and as P2 vs nop on the current map, months-left recorded for
   both; ticks per second at game speed 50 measured.
8. **Guard.** `scripts/reproduce.sh` prints `GUARD PASS` with the hook installed.

End with findings in `docs/re-findings-mvm.md` and memory, and the work committed. Kill criterion (recommendations
1.4): if a group (c) executor changes state for the local player in a way the in-frame swap cannot fix, or P2's
commands do not replay identically after 3 documented approaches, set the goal paused and report to the manager. Do
not start option B. Out of scope: the referee, endpoints, views and match rules (M1).

## M1-M2 briefs
Written by the manager after each previous goal, from its archive. Starting points: recommendations sections 1.3, 2, 3,
4 and stage 1 of section 8 for M1; sections 5, 6 and stage 2 of section 8 plus the league runner for M2.
