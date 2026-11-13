# Head-to-head roadmap (adopted 2026-11-12)

Adopted by the user after an outside review (Fable 5.2) of the whole project: the harness is built and the full 1v1
game works for both seats (program `mvm-full-game-program`, `docs/mvm-full-game-program.md`), but no model comparison
is yet defensible (every pairing is one seed, 2-4 games). Three milestones, in order:

| # | Milestone | Done when |
|---|---|---|
| R1 | Close and freeze | one paused-turn snapshot (no more live reads), a determinism soak test passing 3 of 3, the enemy-walls view fixed, a draw-at-cap scenario for R2, per-match model settings recorded, one tagged image on `crusader-bench-pml`, small cleanup |
| R2 | One real result | Haiku 5.5 vs GPT-6 Luna, ~20 side-swapped pairs on `mvm-ltn-v4` (draw at the tick cap), plus ~5 pairs of each model against the scripted anchors, analysis declared in advance (the pair is the unit); the ratings separate them or the doc says they do not at that size |
| R3 | Why page | one page over R2's matches gives three quantified reasons for the result, each linking to match reports |

Deferred: Prime fan-out (only if R2 takes over a day of droplet time), the real-graphics free camera, filming every
match by default (film on demand), the `real_smoke.py` split, new game features or maps, a third model, the peace
variant, RL training.

User decisions (2026-11-12): LLM spend cap raised to $50 in total (about $15.1 spent before R1); new scenarios count a
game where no lord dies by the tick cap as a draw (old scenarios keep the skirmish-score rule); standing permission to
fix bridge determinism bugs when the guard passes and to rename check patterns, without asking (memory
`feedback-preauthorized-fixes.md`); implementation through prime-agent workers, Claude reviews and runs every live
check.

## R1 brief: mvm-freeze

Start from: `docs/mvm-ratings.md` (F3 section, its "Known difference: refusal wording", the assault section),
`docs/re-findings-mvm.md`, `docs/mvm-match.md`, `tools/mvm_replay.py` (`compare`, `--allow-refusal-wording`),
`.ultragoal/goals/archive/mvm-llm-full-seat.md` (decision journal: the gold, buy-then-build and idle-peasant/horse
races, found one at a time) and memory (`facts.md` "mvm walls", `failures.md`).

Deliver:
1. **One snapshot per paused turn.** Every check the bridge makes while a turn is paused (stock, gold, idle peasants,
   horses, map tiles and placement, anything else the races showed) reads from one snapshot taken when the pause
   starts, updated only by the orders queued so far in that turn in queue order (buy-then-build stays allowed, as the
   game allows it). After this, refusal text is deterministic: a strict replay (no `--allow-refusal-wording`) of the
   same match is identical every time.
2. **Determinism soak test** (`tools/mvm_soak.py` or a `real_smoke.py` command): a scripted mirror on the newest
   scenario where both seats spam the order cap every turn with buys, sells, recruits (including ones that must be
   refused for gold, peasants and horses), builds near the limit, walls and moves; play it, then replay it twice while
   other games load the droplet; every replay strict `REPLAY-SAME`. Passes 3 of 3 runs. Show it would have caught the
   old races: it fails on a build before the snapshot fix (counterfactual).
3. **Enemy-walls view:** `state()["enemy"]["walls"]` lists only breakable wall tiles: not the keep compound (logic 0x2
   or building tiles such as the starting stockpiles) and not towers or gatehouses (memory `facts.md` "mvm walls").
   The assault bot keeps working (its own filter stays as a second guard). Only scenarios at sdk_level 5 show walls, so
   frozen older scenarios are unaffected; say so with evidence.
4. **R2 scenario:** a new scenario version on Love Thy Neighbour with the full 1v1 command set (as `mvm-ltn-v3`) where
   a match with no lord killed by the tick cap is a draw (the referee's result engine; old scenarios keep their rule).
   R2 uses `mvm-ltn-v4`; older scenarios retain their score-based cap rule.
5. **Per-match model settings:** the LLM seat records per request and per match the model id, temperature (set it
   explicitly; pick and document one value), the OpenRouter provider that served it, and a hash plus version of the
   game reference text; the results row carries them. Offline check.
6. **One machine, one image:** run everything on `crusader-bench-pml` (`BENCH_HOST=crusader-bench-pml`); build the
   final image and tag it `crusader-base:r1` (and `1.41`); the guard passes on it; old head-to-head logs that are
   promised to replay still do (F2's castle/siege pairs, the assault run `assault3`, llm4). Do not promise the replay
   of pre-F3 LLM logs on the new bridge if the snapshot changes their refusal text: record which still replay.
7. **Small cleanup** (user-approved scope): fix `tools/mvm_timeout_check.py` (fake referee lacks `ai_seat`),
   `tools/mvm_siege_smoke_offline_check.py` (import path), move `tools/live/mission_fix_check.py` (not offline) next to the
   live smokes; one shared helper for starting a game container and choosing its name in the mvm smokes; a
   `scripts/offline-checks.sh` that runs every pure offline check and prints a pass count.
8. **Docs and memory** for each of the above.

No LLM spend in R1 except a tiny smoke for item 5 (under $0.50). Never touch containers `sc`, `peek8`, `g5walls` or
the droplet `crusader-bench` (other sessions still use it). Prime workers implement (`prime-agent:prime-worker`, one
worker named `mvm-freeze`); Claude reviews every diff and runs every live check. Prime-worker commits are exempt from
the Co-Authored-By line; Claude's commits end with "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>". A resumed
headless session needs `--allowedTools`.
