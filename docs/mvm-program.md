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

## M1 brief: mvm-match
Written by the manager from M0's archive (mvm-spike PASS; kill criterion not fired). Plan: recommendations 1.3, 2, 3,
4 and stage 1 of section 8. Start from `docs/re-findings-mvm.md` ("Findings for M1"), the M0 smokes in
`tools/mvm_smoke.py` and the per-player reads M0 added.

M0 findings that change the design:
- **Queue order is the fairness knob.** A contested same-tick action goes to the first-queued command, not player 1.
  The referee alternates which player's batch is queued first each slice (derived from the match seed) and logs it.
- **Never trust a player's tribe id.** Orders execute for whatever tribe id they carry. The referee always issues a
  player's selection and order together from that player's own unit ids, and no endpoint accepts a tribe id.
- **AI off takes three in-frame writes** (`ai_off` in `tools/mvm_smoke.py`); with two the game ends the match at once.
  Every check must confirm that game time actually ran.
- **Still player-1-only** in `bridge/real_game.py`: the class-level bridge refusals (owner and keep checks, repair
  radius, find_sites' home, budget), the shared placement and score probe result slots (two concurrent probes race:
  serialize them), and the map's troop flags. Make each per-player or serialized.
- Droplet load: count every game container on the droplet, including other sessions' idle ones (`sc`, `peek8`,
  `g5walls`), against the 5-game limit.

Deliver:
1. **Referee mode** of `bridge/server.py`: it alone advances the game; collects one `end_turn()` per player per slice;
   queues both batches in the same paused frame, first player alternating by seed; runs 200 ticks or stops early, for
   both, on a game-announced alert after at least 25 ticks; splits events by player.
2. **Two player endpoints** with their own bearer tokens; the token alone decides the player. The SDK keeps the same
   `Game` class; `advance(ticks)` becomes `end_turn()` there. Turn timeout (setting, default 180 s) skips the turn;
   three timeouts in a row or a crashed client forfeit.
3. **Order cap:** 12 game commands per player per 200-tick slice (pro-rata for short slices, at least 2), counted as
   queued game commands; over-cap commands refused with a clear error.
4. **Per-player view:** each player sees its own economy and units; enemy detail only inside its own camera view
   (`look`), minimap-level dots elsewhere; never enemy gold, popularity, stock or score. A visibility test proves it.
5. **Rush rules:** 2000 gold, no peace, 18-month cap, building only in your own half (refused like any illegal
   command), win by killing the enemy lord, tie-break at the cap by the game's skirmish score without market sales
   (within 5% = draw). The referee decides the result from both lords' health, not the game's local-player end screen.
6. **One signed match log** (HMAC chain) whose entries carry player, slice, tick, command, result and think time; each
   player's transcript is a filtered view; replay checks the whole chain.
7. **The map, measured:** mirror the map grid and compare resources near each keep and keep-to-keep path lengths on
   the chosen map; record the numbers. M0 measured the bot's months left as P1 12.17 vs P2 12.02.
8. **Checks:** two scripted bots play a full side-swapped pair through the referee and SDK, each match's log verifies
   and replays REPLAY-SAME; visibility, order-cap, own-half and tribe-id refusal tests pass; GUARD PASS.
9. **LLM proof:** prepare a runner for one LLM-vs-LLM pair and a cost estimate, then pause and report to the manager.
   Do not run any LLM match without the user's approved cap.

Prime workers as in Shared context (one named `mvm-match`). End with findings in `docs/re-findings-mvm.md`, agent docs
for the match mode (be generous), memory, and the work committed. If the scope won't fit 60 turns, finish 1-6 and 8
with scripted bots first, then pause and report.

## M2 brief: mvm-ratings-league
Written by the manager from M1's archive (mvm-match PASS) and the Prime sandbox spike (docs/prime-sandbox-spike.md).
Plan: recommendations sections 5 and 6, and stage 2 of section 8, plus a league runner. Start from
`docs/re-findings-mvm.md` ("Findings for M2"), `docs/mvm-match.md` and M1's tools (`tools/mvm_smoke.py`, the referee
mode, `tools/mvm_llm.py`).

What M1 and the spike change:
- **Side swaps are mandatory**: the west estate (P2's seat) is much richer (farmland 100 vs 0 within 30 tiles; wood
  154 vs 94 and iron 78 vs 39 within 50). Ratings count side-swapped pairs, and bootstrap resamples pairs.
- **No LLM matches in this goal.** The user has not approved a cost cap. Everything runs with scripted bots and the
  built-in lords; the LLM runner stays dry-run only. Report the per-pair estimate again at the end.
- **Matches start from the pinned save**, as M1 does. A fresh menu-driven skirmish is not reproducible run to run
  (spike finding), so never rate or replay from one.
- **Throughput:** droplet only (count other sessions' containers `sc`, `peek8`, `g5walls` against the 5-game limit;
  `GUARD_JOBS=2`). Prime sandboxes run the game ~5x faster and in parallel (spike), but the game files may go there
  only with the user's OK: keep the match runner free of droplet-only assumptions (container name, host paths and
  the launcher behind one small interface) and do not upload anything to Prime.
- Carry-overs from M1: repair is refused for both seats (port the per-player repair radius only if a rating bot needs
  it); alerts are state-derived proxies (document, don't rework); exercise the events filter and the 5% draw band
  in a live match once each.

Deliver:
1. **Scripted bot pool:** at least 4 distinct scripted policies for the Rush format that differ in strength (for
   example nop, the naive economy bot, the mercenary rush, and a stronger or differently timed rush), each playable
   from either seat through the referee SDK.
2. **Match runner:** `tools/mvm_league.py play` runs a schedule of side-swapped pairs (bot vs bot, and bot vs a
   built-in lord left on AI in the other seat), resumable, writing one signed log and one result row per match;
   re-running a finished pair from its seed and log gives the same result (REPLAY-SAME on at least one pair).
3. **Ratings:** `tools/mvm_league.py rate` fits Bradley-Terry over all results (draws = half), with bootstrap 95%
   intervals resampled by pair, and prints a table. Unit-tested offline on synthetic results with a known order.
4. **Anchors:** the built-in lords on the same map and rules as fixed reference opponents. The fitted order must be
   consistent with the ladder's known results (the rush bot beats the Rat, Pig and Snake; Wolf and Caliph beat it) for
   the lords actually run; run at least Rat and one strong lord, more if droplet time allows. If the rating disagrees
   with the ladder, report it as a finding rather than tuning it away. The archive must carry a checked rubric item
   whose text contains the word "anchor".
5. **League runner:** opponent sampling for training, as data and code, not a trainer: current policy, frozen
   snapshots sampled by prioritized fictitious self-play, built-in lords, and exploiter slots, with the recommended
   35/25/25/15 split configurable; a dry-run prints a sampled schedule; unit-tested offline (sampling frequencies
   within tolerance, snapshot priority favours opponents the current policy loses to).
6. **Results and docs:** `docs/mvm-ratings.md` with the results table, intervals, games played, anchor comparison,
   what is and isn't statistically separated, and how to add a model; agent-facing docs updated where the match mode
   changed. Be generous with documentation.

Prime workers as in Shared context (one named `mvm-ratings`): the rating maths, the league sampler and their offline
tests are good worker tasks; live matches stay with the Claude worker. End with GUARD PASS, findings in
`docs/re-findings-mvm.md`, memory, and the work committed on a branch. If droplet time cannot fit enough games for the
intervals to separate anything, say so with the numbers rather than stretching the claim.
