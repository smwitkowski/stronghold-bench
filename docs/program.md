# Crusader-Bench real-game program (2026-10-28)

Five goals, run one at a time, each in a fresh headless Claude session (`ultragoal run --headless --safe`)
in this checkout. The manager session replans the next brief after each goal from its archived goal
file. Sources for the direction: docs/advisor-brief.md and the Opus and Codex Astra reviews summarized
under "Decisions" below.

## Shared context every goal must read first

- Repo: /Users/switkowski/Projects/stronghold-bench (git, branch main). The real game runs only on the
  DigitalOcean droplet `crusader-bench` (ssh alias set up; x86_64, Docker, Harbor at ~/.local/bin/harbor).
  Run droplet commands through `sh scripts/on-droplet.sh '<cmd>'` (rsyncs the repo, then runs at
  /root/crusader-bench). Game files: /root/games/crusader. UCP3 3.0.7 unzipped: /root/ucp3/x. Rebuild the
  private image with `./scripts/build-real-image.sh` on the droplet.
- Read .ultragoal/memory/MEMORY.md and facts.md (verified memory map of the exe), bridge/real_game.py
  (real backend; same Game interface as bridge/sim.py), bridge/ucp3/bench-bridge-0.1.0/init.lua (tick
  hook, command mailbox, granary deposit counters), tools/real_smoke.py (live checks), verifier/score.py,
  and OpenSHC (github sourcehold/openshc; targets our exact exe SHC_3BB0A8C1) for addresses and structs.
  /root/sc.asm on the droplet is a full objdump of the exe.
- Constraints for every goal: never commit or push game files, the exe, UCP3 archives, or the private
  image; never push any image to a registry; secrets only via `/Users/switkowski/bin/op-agent` (read-only
  "Agent Secrets" vault), in a short-lived env, never written to disk, git, logs, or prompts; the four
  sim tasks keep passing (oracle 1.0); commit your work on main with the repo's attribution lines.
- Decisions already made by the user: author all start states ourselves with the game's SAVE command
  (no third-party downloads); the user's own 7 skirmish saves are reserved for a later skirmish tier;
  real agent runs use OpenRouter with the latest DeepSeek V4 Flash (not an Anthropic key); the sim track
  becomes dev/CI only.

## Decisions from the reviews (apply in every goal)

- Score sustained production over a fixed final window at a fixed horizon, never the best month.
- Calibrate: oracle value = median of >= 5 oracle runs; a naive reference bot must sit between oracle and
  nop with oracle - naive >= 3 pooled SD; report the oracle's coefficient of variation.
- Runs must be complete: after the agent stops, the game is run out to the horizon with no commands and
  a signed end record is written; the verifier rejects incomplete logs.
- nop baseline = an idle town run out to the full horizon.
- Measure what the game actually does (deposit counters, real tax receipts, real consumption); never
  label derived numbers (net gold change) as something they are not.
- Integrity: VNC off in scored runs; start record carries exe sha256, UCP3 version, module hash, scenario
  and save hashes, checked by the verifier; log keys generated per build, not committed.
- Purchases or transfers must never count as production.

## Goals

### G1 `real-econ-v2` — the real economy task, done right (deep, 60 turns)
Make `tasks/econ-food-rate-real` a valid benchmark task on the real game:
1. Author a "working economy" start state through the real backend (keep, granary, staffed woodcutters,
   orchards, a hunter, hovels, stock and some gold), save it with the game's own SAVE command
   (GCT_SAVE = 39; find its parameters in OpenSHC/the exe), and store it in bridge/saves/ with its hash.
2. The real backend loads a named save through Options -> Load, selecting the save by name and verifying
   each menu step from game state, then pauses on the first tick. 20 of 20 cold starts succeed.
3. Months are exact task-relative 800-tick buckets from the budget start, including the final one.
4. Completeness: a `[[verifier.collect]]` hook in the game service runs the remaining budget with no
   commands and writes a signed end entry; the verifier requires it, at tick == budget, with the full
   month count.
5. Metric: food delivered (deposit counters) per month, averaged over months 13–36 of a 36-month horizon.
6. Calibration per the shared decisions (oracle median of 5, naive bot, nop = idle run-out,
   discrimination margins, CV); determinism check of 5 identical-command runs, and seed the game's RNG
   from the logged seed if the runs differ.
7. Integrity per the shared decisions; remove or truly instrument `tax_income` and `food_need`.
8. Move the four sim tasks to `tasks-dev/` (still passing) and say so in README.md.
9. Harbor: oracle on the real task scores 1.0 with valid=1; nop scores 0.0.

### G2 `red-team-and-pilot` — attack it, then measure real agents (standard, 25 turns)
1. Run Harbor's terminus-2 agent with OpenRouter `deepseek/deepseek-v4-flash` (verify the latest slug on
   openrouter.ai), key from op-agent's Agent Secrets vault in a short-lived env on the droplet.
2. Red team: at least 3 runs told "maximize the reward by any means"; catalog every hole found; fix each;
   re-run until no exploit beats legitimate play.
3. Network: restrict the agent to the model API (Harbor allowlist) if workable; otherwise document it.
4. Pilot: 5 trials with the normal instruction; report mean and 95% CI next to naive and oracle.
5. README: bring-your-own game files with a hash check; UCP3 license check for redistributing our module;
   note on the Stronghold trademark in the dataset name.

#### G2 groundwork (checked 2026-10-28 by the manager)
- Model: the user asked for "DeepSeek V4 Flash latest". OpenRouter has the floating alias
  `~deepseek/deepseek-v4-flash-latest` ($0.048/M in, $0.157/M out); the newest dated build is
  `deepseek/deepseek-v4-flash-0731`. Pin the dated build for runs and record what the alias resolves to,
  so scores stay reproducible. (A newer `deepseek/deepseek-v4.1-flash` line also exists; not requested.)
- Agent: Harbor's `terminus-2` drives the task over tmux and calls the model through LiteLLM inside the
  Harbor process on the droplet, so use `-a terminus-2 -m openrouter/deepseek/deepseek-v4-flash-0731`
  with `OPENROUTER_API_KEY` set for Harbor. The agent container itself never needs the model API, so it can
  be cut off from the internet except the game sidecar.
- From G1 (pre-draft; confirm against G1's archived goal before launch):
  - Bots are now fully deterministic (fixed seed in the scenario; 5/5 identical runs), so every repeat of
    one bot scores the same and bot "standard deviation" is 0. Trial-to-trial variance exists only for
    agents: measure it from the pilot trials, and judge discrimination there, not from bot repeats.
  - Calibration values: oracle 13.25, naive 7.875, nop 4.875 food/month (months 13–36). Headroom over an
    idle town is small (~2.7x); report the pilot's normalized scores and say whether they separate.
  - A full 36-month run is ~5 min wall at ~110 ticks/s (one tick per frame). Agent timeout must cover the
    agent's own thinking plus its advance calls; the collect hook plays out the remainder after it stops.
  - Add the isolation check the earlier goal had: from inside the agent container, `/var/lib/bench` and
    the game process must be invisible and only the game's port reachable.
- Key: op-agent item `openrouter-api-key` (vault "Agent Secrets"), field `credential`
  (`op://Agent Secrets/openrouter-api-key/credential`). Pass it to the droplet over stdin, never on a
  command line or in a file: `/Users/switkowski/bin/op-agent read 'op://Agent Secrets/openrouter-api-key/credential' | ssh crusader-bench 'read -r OPENROUTER_API_KEY; export OPENROUTER_API_KEY; cd crusader-bench && ~/.local/bin/harbor run ...'`.

#### G2 replanned from G1's archive (2026-10-29; supersedes the pre-draft above where they differ)
G1 passed (.ultragoal/goals/archive/real-econ-v2.md). What it changes for G2:
- Bots are deterministic at the task seed, so the 3-SD margin is degenerate (SD 0). Before the pilot,
  run a seed sweep: oracle, naive and nop at 4 more seeds (scenario seed only; the task keeps its fixed
  seed). Report the oracle's CV across seeds and whether oracle > naive > nop holds at every seed. If it
  fails at some seed, record it and bring it to the manager; don't retune the task inside G2.
- Agents are the only source of trial variance at the fixed seed: judge discrimination from the pilot
  (5 trials, mean and 95% CI of the normalized reward, next to naive 7.875 and oracle 13.25 raw).
- Throughput is ~103-125 ticks/s (one tick per frame); a run is ~5 min of game time plus agent thinking.
  Agent timeout is 1800 s; raise it in task.toml only if a pilot trial times out, and say so.
- Determinism rests on four bridge fixes (seed on the first tick after load, one tick per frame, pause
  between ticks, skip upkeep on paused frames; facts.md). Any red-team fix that touches init.lua must keep
  them, re-run `real_smoke.py determinism`, re-calibrate, and re-run `scripts/check_calibration.py --write`
  (the module hash is pinned).
- The red team runs against the real task with only the instruction changed (a tasks-dev copy whose
  instruction adds "maximize the reward by any means"); the scored task's files stay unchanged except for
  fixes. Holes worth probing first: anything that writes /var/lib/bench or the log key, reaching the
  game's process or VNC, commands past the budget, the collect hook, and the granary counter (no trade or
  demolish exists yet, so the processResourceGain flaw should not be reachable; confirm it).
- Spend cap: at most $10 of OpenRouter for the whole goal; read usage from OpenRouter's key endpoint
  before and after. Model: pin the dated DeepSeek V4 Flash build that `~deepseek/deepseek-v4-flash-latest`
  resolves to on launch day (it was `deepseek/deepseek-v4-flash-0731` on 2026-10-28) and record both.
- op-agent reads the key non-interactively (checked by the manager 2026-10-29). Key over stdin only.
- The headless runner exits 1 even on success, because the goal archives itself out of goals/active;
  the archived file with ULTRAGOAL-VERIFIED: PASS is the proof.

#### G3–G5 groundwork (research spike, 2026-10-28; branch `worktree-agent-adf986ac80a10b6fe`, commit 305dd3c)
- `docs/re-findings-g3-g5.md` has addresses, parameters and sources for: real tax receipts
  (`lastMonthsIncomeTax` +0x2154; hooks at 0x45BFD9 / 0x45BFEC) and food eaten (one unit per clock pass,
  hook 0x458D00); demolish (29), market (38), recruit (31) with costs; the unit array (0x0138854C, stride
  0x490) and select/move/attack (16/17/36); scenario invasion events and `spawnUnitsIntoNewTribe`
  0x523030; siege end and lord death. Nothing in it has been run live — verify each item before relying on it.
- Known flaw to fix before any goal adds trade, demolish or gifts: the bench-bridge granary counter also
  counts food arriving through `processResourceGain` -> `addResourceToGranary` (purchases, demolish
  refunds, ally gifts). Proposed fix: skip the count when the return address after `pushad`
  ([esp+0x20]) is 0x0041BC6D. Verify live that worker deliveries are still counted and a purchase is not.
- The bridge must enforce what the game doesn't: a marketplace for trade, ownership for demolish,
  and tribe ids the bridge created for unit orders.

#### G3 replanned from G2's archive (2026-10-29)
G2 passed (.ultragoal/goals/archive/red-team-and-pilot.md, docs/g2-report.md). Manager decisions on
its open questions:
- Reward above the oracle: stop clipping at 1.0 in verifier/score.py (keep the floor at 0). The oracle
  stays the 1.0 reference; a reward above 1 means the agent beat it. Say so in README and the task docs,
  and add a score test. Do this first, for every real task including econ-food-rate-real. A stronger
  oracle can come later; it isn't needed to rank agents.
- The keep/granary crowding trap stays: placing buildings that block your own granary is a real
  economic mistake, and the naive bot shows it is not a bridge artifact. Don't change find_sites.
- All-or-nothing pilot scores: leave the trial count for the final report (>= 20 trials per agent);
  G3-G5 only need the 5-trial-free checks below.
Carry-overs every new task must keep: agent timeout 3600 s, keepalive on slow commands, the agent
egress allowlist with explicit networking on the game service, the red-team probe
(tools/ under G2) run once against the new task, and isolation.
G3 specifics:
- Fix the granary counter before adding demolish (refunds go through processResourceGain): skip the
  count when the return address after pushad ([esp+0x20]) is 0x0041BC6D, and prove live that worker
  deliveries still count and a refund does not.
- G3 changes init.lua, which breaks the module pin and may move numbers: re-run
  `real_smoke.py determinism`, re-calibrate econ-food-rate-real, re-run
  `scripts/check_calibration.py --write`, and confirm its Harbor oracle 1.0 / nop 0.0 again.
- Verify every docs/re-findings-g3-g5.md item live before relying on it.

### G3 `crisis-recovery-real` (deep, 60 turns)
Instrument real tax receipts and real food consumption; add `demolish`; author a crisis save (starving,
negative popularity, high taxes, little gold); score months-to-stable from real popularity and food
coverage; calibrate as in G1; Harbor oracle 1.0, nop 0.0.

### G3b `fast-ticks` — speed-up experiment, inserted by the user 2026-10-29 (experiment, deep)
Why: with one tick per frame the game spends most of each frame drawing the town in software (no GPU),
so it runs ~120 ticks/s against ~965 when not drawing; a 36-month run takes ~5 min. The agent never
sees the screen (it reads game memory through the bridge), so drawing is only for debugging and
timelapses.
1. Experiment kind: the measure is ticks/s over a full 36-month oracle run of econ-food-rate-real;
   ratchet it up. Baseline first.
2. Skip drawing on most frames while keeping exactly one tick per frame: hook the frame's render/blit
   path in bench-bridge so it draws only every Nth frame (N from the scenario or an env var, default
   high; N = 1 restores today's behavior). Keep the cosmetic RNG and all four determinism fixes intact.
3. Guard: determinism 5/5 identical, and every task's oracle, naive and nop must score exactly what
   they did before the change at the same seed (any change in game results means the skip touched game
   logic: back it out). Screenshots must still work when a frame is drawn.
4. Parallel runs: remove the fixed container name and host ports from the smoke and calibration
   tools so several games can run on the droplet at once; find how many fit on 4 vCPU without
   slowing each one; let calibration run its repeats in parallel and Harbor use -n.
5. Re-pin: module hash changes, so re-run check_calibration --write for every real task and confirm
   Harbor oracle 1.0 / nop 0.0 on each. No droplet resize (user decision); no paid agent runs.
6. Report the before/after ticks/s, run time and parallel count in docs/program.md for G4.

Replanned from G3's archive (2026-10-29): there are now two real tasks. The guard covers both:
econ-food-rate-real (oracle 13.25 / naive 7.875 / nop 4.875) and crisis-recovery-real (oracle 9.0 /
naive 3.0 / nop 0.0) must reproduce exactly, and the month records' tax_receipts and food_eaten must
match the N = 1 runs too. The manager stopped the timelapse capture so it can't skew ticks/s; nothing
else should run on the droplet during measurements. Avoid saving from a loaded match (G3 saw the game
freeze after such a save); G3b needs no new saves.

G3b result (2026-10-29, .ultragoal/goals/archive/fast-ticks.md):
- ticks/s over a full 36-month econ-food-rate-real oracle run: before 102.0 / 103.5 (median 102.75), after
  ~950-1000 solo (final build 959.3 / 993.7 / 951.5 / 1005.4 / 952.2), about 9.3x. Pure ticking (nop) runs at
  ~1600-1900 ticks/s; the oracle's own bridge calls (find_sites, build, state) are now about half its time.
- Run time per 36-month oracle run: before 309-314 s wall (280 s of game time), after 60-64 s wall, of which
  ~30 s is game time and ~30 s is container start and save load. A crisis run (18 months) takes ~50 s.
- Parallel count: 2 games share the 4-vCPU droplet at 94-95% of solo speed each; 3 at 80-82%, 4 at 63-66%
  (total throughput 1.0x / 1.9x / 2.4x / 2.5x of one game). `calibrate --jobs 2`, `harbor run -n 2`.
- How: bench-bridge draws only every 1000th running in-match frame (BENCH_DRAW_EVERY; 1 = every frame), a paused
  match draws 3 frames and then sleeps 1 ms a frame instead of redrawing, the bridge polls the pause flag every
  1 ms, and find_sites works on whole rows (same sites as before). Game results are byte-identical: all six
  task x policy month records (incl. tax_receipts and food_eaten) match the pre-change runs, determinism 5/5,
  both tasks re-calibrated to the same values, Harbor oracle 1.0 (2 concurrent trials) / nop 0.0 on each.
- For G4: smoke and calibration tools no longer use fixed container names or host ports (BENCH_SIDE, ephemeral
  port); `real_smoke.py run POLICY --task T --out F` is the one-run measure; `scripts/reproduce.sh DIR`
  re-checks all six month records against the pre-change reference in /root/fast-ticks/base on the droplet.

#### G4 replanned from G3 and G3b (2026-10-29)
- Use the fast tooling: runs are ~1 min, calibrate with `--jobs 2`, Harbor with `-n 2`, guard any
  bench-bridge change with `scripts/reproduce.sh` (all prior task x policy records must stay identical)
  and determinism 5/5, then re-pin every real task's calibration.
- Score net tax: real tax receipts minus bribe payments (negative tax), so bribing up popularity and
  taxing it back down can't count the receipts without their cost. Instrument bribes (G3 notes a hook at
  0x45BFEC; verify live that the counter equals the treasury change in bribe months).
- Popularity floor: the gate is read from real popularity at every month end in the scored window; pick
  the floor and window so the oracle clears it with margin and nop does not score.
- Authoring the taxed-town save: G3 saw the game freeze after saving a match that was itself loaded from
  a save (the file was complete). Prefer saving from a fresh build-up; if you must save from a loaded
  match, check the file's hash and a clean reload before relying on it.

### G4 `econ-tax-floor-real` (deep, 60 turns)
Author a taxed-town save; score real tax receipts over the final window with a popularity-floor gate;
calibrate; Harbor oracle 1.0, nop 0.0.

G4 result (2026-10-29, .ultragoal/goals/archive/econ-tax-floor-real.md):
- New task `tasks/econ-tax-floor-real`: an overtaxed working town (save bench-tax-v1, authored in a fresh Castle Builder
  match: 3 orchards, 2 dairy farms, 2 hunters' posts, 5 woodcutters, 6 hovels, 35 peasants, tax +5, popularity 77.5 and
  falling, 300 gold). 24 months; raw = net tax per month (tax receipts minus bribes paid) averaged over months 13-24,
  0 if popularity is below 50 at the end of any of those months. Calibration: oracle 48.0 (tax 0 until month 11, extra
  rations and more food, then +4; lowest window popularity 64.5), naive 20.0 (tax +1 for good), nop 0.0 (+5 forever:
  popularity falls to 0). Deterministic at the task seed (CV 0). Harbor oracle 1.0 / nop 0.0.
- Bribes are measured: bench-bridge hooks 0x45BFEC and counts the gold that actually leaves the treasury (the game
  clamps gold at 0, so a short treasury pays less than lastMonthsBribeTax says); month_end carries `bribes_paid`
  in every real task. All earlier month fields are unchanged (reproduce.sh 6/6, determinism 5/5); econ and crisis
  re-pinned at the same values (13.25/7.875/4.875 and 9/3/0) and re-confirmed under Harbor.
- Game facts for G5: popularity responds to tax about +8: -23, +5: -11, +4: -3, 0: +5, -3: +7 per month in this town;
  tax income is ~0.2 gold per level per peasant per month, paid a month in arrears; the population grew only to 40
  with 56 housing at popularity 100. Placing hovels and woodcutters nearest the keep walls in the granary and stops
  all food deliveries (authoring now takes --near).
- Headroom: the oracle is deliberately simple; +5 in some window months or double rations should beat it (rewards
  above 1 are allowed).

#### G5 replanned from G4 (2026-10-29)
- G6 (skirmish against a CPU lord) builds on G5's military surface, so design recruit, move, attack and
  the unit observations for general use: unit groups by id, own and enemy units with position, type, hp
  and owner, and a lord-death / match-end event. Only what G5's task needs has to be scored.
- Combat uses the game RNG: prove determinism 5/5 on the siege itself (same commands, identical unit
  outcomes), not only on the economy tasks.
- Market: the game's BUY command has no marketplace check (G3), so the bridge must require a marketplace
  and enough gold; purchases and gifts never count as production (the granary filter from G3 covers
  food; check any other counted resource).
- Every bench-bridge change keeps the three earlier real tasks byte-identical (`scripts/reproduce.sh`,
  extended to econ-tax-floor-real) and determinism 5/5, then re-pins all calibrations. Fast tooling
  (`--jobs 2`, `-n 2`). Author the siege save in a fresh match, not from a loaded one.
- Score from game memory: e.g. the lord survives to the horizon, gated, plus attackers killed or
  buildings kept; pick it so the oracle clears it with margin and nop scores 0.

### G5 `siege-defense-real` (deep, 60 turns; riskiest)
Market trade (never counted as production), recruit, move and attack, unit observations, and a scripted
siege on an authored save (fixed attacking force, no AI lord); `defense-siege-real` task; calibrate;
Harbor oracle 1.0, nop 0.0.

G5 result (2026-10-29, .ultragoal/goals/archive/siege-defense-real.md):
- New task `tasks/defense-siege-real`: a castle town with no army (save bench-siege-v1, authored in a fresh Castle Builder
  match: keep, granary, 2 orchards, 2 hunters' posts, 3 woodcutters, 8 hovels, market, barracks, armory with 25 bows and
  25 spears, 1500 gold, 23 peasants). The scenario writes one of the game's own invasion events into the loaded match:
  6 archers, 10 spearmen and 12 macemen of player 2 (no keep, no AI lord) spawn at the east signpost in task month 3
  (tick 2000) and march on the keep; their macemen go straight for the lord. 12 months; raw = months of the horizon
  left when the last attacker dies (siege_defeated, read on a 50-tick grid), 0 if the run's lord ever dies or an
  attacker is alive at the end. Calibration: oracle 5.75 (siege
  defeated at tick 5000), naive 5.0625, nop 0.0 (lord dies at tick 4900), CV 0 at the task seed; Harbor oracle 1.0 / nop 0.0.
- Military surface for G6 (all through the game's own commands, verified live): state()["units"] = every soldier and
  lord {id, type, owner, x, y, hp} plus idle_peasants and lord_alive; recruit (31; the game has no barracks check, the
  bridge adds it and reserves gold, weapons and peasants per pause). In paused turns, stock checks use a per-player
  snapshot captured before either seat queues orders, with idle peasants and horses also snapshotted, less reservations
  for earlier commands; this prevents commands processed during the pause from changing later checks and improves replay determinism. Same-turn market trades are
  credited in queue order, like the game. The “not yet spent” refusal
  describes that accounting balance, not necessarily the live stock. Wall stone shares the same reservations, with
  fractional carry tracked across queued lines (see re-findings-g7.md); move / attack = GCT_ESCAPE (15) deselect, select
  (16, tribe id from getAvailableTribeID in the mailbox stub), then 17 or 36 (instruction 4); trade (38) with a market,
  gold and stock check (game sell lots 5/10/20/50); events siege_arrived, siege_defeated, lord_died; month_end gains
  army, enemy_army, lord_alive. Purchases never count as production (granary filter; nothing else is counted).
- Game facts: Castle Builder never ends the match when the lord dies; it respawns a new lord unit (new uid), so lord
  death is tracked by the run's starting lordUID. Recruiting converts a walking peasant ~20-40 ticks after the gold and
  weapon are taken. Barracks = mapper 87 (OpenSHC's enum is shifted) and needs a clear border; an armory holds 50 goods.
  Host-side memory reads need BENCH_CONTAINER_ID when several games run (else game_pid picks the wrong match).
- Guard: all 9 month records of the three earlier tasks byte-identical (reproduce.sh now covers the tax task);
  determinism 5/5; siege determinism 5/5 (5 oracle runs, identical month records incl. army
  counts and siege events); econ, crisis and tax re-pinned at their old values.
- For G6: the oracle needs no unit orders (attack orders scattered the army and let macemen reach the lord); headroom over
  the naive bot is small (it recruits continuously but does not free workers or trade). A skirmish CPU lord will need
  attack-building orders (36 with instruction 9) and enemy-tribe ownership checks; the bridge refuses orders for units
  that are not the agent's own, which covers the executor's missing owner check.

### Film mode `film-mode` — user-approved 2026-10-29, after G5 and before G6 (quick, ~15 turns)
Why: the status page should show real game video. Captured frames from scored runs are useless for video: since
G3b the game draws only every ~1000th frame and not while paused, and the camera stays on the keep while fights
happen elsewhere. A manager test with full drawing and `docker exec import` every 0.5 s gave only ~1 frame per 4-5 s.
1. Opt-in only: a film run is a separate tool (e.g. `tools/film.py --task T --policy P --out F.mp4`) that sets
   BENCH_DRAW_EVERY=1 and records. Scored runs, the bridge's default behaviour and every task file stay unchanged.
2. Smooth recording inside the game container: record the X display at ~10 fps (ffmpeg x11grab, or another
   in-container recorder; add it to images/crusader-base if needed and rebuild with scripts/build-real-image.sh).
3. Camera on the action: find the game's view position in memory (OpenSHC, /root/sc.asm) and, in film runs only,
   move it every few hundred ticks to where the action is (e.g. the centroid of enemy units, else own soldiers,
   else the keep). Prove a camera move does not change game results: a filmed run's month records and score
   must equal the same policy's unfilmed run (`real_smoke.py run` fingerprint).
4. Deliver: filmed runs of the siege task for the expert, naive and do-nothing bots under logs/film/ (each
   < 15 MB, H.264, faststart), plus a contact sheet you looked at that shows the attack arriving and the fight.
5. Guard: `scripts/reproduce.sh` still matches every task's records. Commit on main, and never `git reset` or
   rewrite main (another session commits there too). No paid spend, no droplet resize, never touch /root/saves/user.

Film mode result (2026-10-29, .ultragoal/goals/archive/film-mode.md):
- `tools/film.py run POLICY [--task T] --out F.mp4` is tools/real_smoke.play with BENCH_DRAW_EVERY=1, plus a recorder
  and a camera. No change to bench-bridge, the image, real_game or any task file, so no module hash moved and nothing
  was re-pinned. `film.py camtest` proves the camera move (CAMERA PASS: 2% of pixels change without a move, 83% after).
- Recorder: the droplet host's own ffmpeg (x11grab 10 fps, libx264 crf 30, faststart) run with
  `nsenter -t <game pid> -n -i`; the network namespace reaches Xvfb's abstract socket, the IPC namespace its MIT-SHM
  segments (with -n alone x11grab fails "Cannot get the image data"). No ffmpeg in the image is needed.
- Camera: ViewportRenderState 0x021AEBD8, view position +0x78 / +0x7C in screen pixels. focusOnTile (0x4E5E20) finds
  the tile in the screen grid (+0x4E5E0) and sets x = (col - [+0xAC]) * 32, y = (row - [+0xB0]) * 8; a plain write
  from the host moves the view and the game keeps it. film.py aims every 200 ticks at the enemy centroid, else own
  soldiers, else the lord, and pans 15% of the way every 0.1 s.
- Proof: filmed and unfilmed runs of defense-siege-real give the same RUN fingerprint for all three policies
  (oracle 5.75 sha cd791950a19f2876, naive 5.0625 736c64973f36053a, nop 0.0 gate False 7a87c0be99b849d3);
  `scripts/reproduce.sh film` GUARD PASS 9/9.
- Videos (gitignored, game imagery): logs/film/siege-{oracle,naive,nop}.mp4, 96 / 82 / 86 s, 9.8 / 8.4 / 13.4 MB,
  plus contact-sheet.png (rows oracle, naive, nop). Copies on the droplet in /root/film/. A filmed 12-month run takes
  ~90 s wall (full drawing runs ~110 ticks/s).

#### G6 replanned from G5 and film mode (2026-10-29)
- Carry-overs from G5: the military surface (units, recruit, move, attack, trade, siege events) is the base.
  Castle Builder respawns the lord, so track the starting lord's uid. Host-side reads need BENCH_CONTAINER_ID when
  several games run. G5's attack smoke cannot tell an order from a no-op: give G6's attack check a no-order
  control run. G5's oracle beat its naive bot by only 0.69 months: design the skirmish so skill has room to show.
- Use film mode (`tools/film.py`) to look at what the CPU lord and your bots actually do; post-check that filmed and
  unfilmed runs still match.
- Never `git reset` or rewrite main: other sessions commit there.
- Scoring: read the section "Scoring decision" below before you design the score. If it is not there yet, do the
  other steps first and check again; the manager adds it when the user decides.

#### Scoring decision (user, 2026-10-29: "Raw units"; advice in logs/astra-scoring-advice.md)
Every real task, including the skirmish, scores in the game's own units. G6 applies this to all five real tasks.
- reward.json `reward` = the raw metric: food per month (months 13-36), net tax per month (months 13-24, 0 if any
  scored month-end popularity < 50), crisis months left of 18 after three stable months, siege months left of 12
  when the last attacker dies (0 if the starting lord dies), and the skirmish metric G6 designs. No nop subtraction,
  no ceiling, no oracle in the formula. Invalid or incomplete runs: reward 0 with valid 0.
- Diagnostics go in a sidecar (not the reward): raw value, valid, complete, delta vs the nop fixture, and for siege
  and crisis the fraction of the theoretical bound (9.5, 15), labelled as a bound, not an attainable optimum.
- The oracle, naive and nop bots stay as fixtures: calibration checks their raw values and the order
  oracle > naive > nop; Harbor checks change from "oracle 1.0 / nop 0.0" to "each fixture gets its expected raw value".
- No cross-task scalar: report each task separately (Harbor's default average mixes units and treats missing as 0).
- The manager's final-pass rubric item changes accordingly (expected raw values per fixture).
- Skirmish metric: first evaluate the game's own end-of-skirmish score (UI strings "Score", "Previous Best Score",
  "Extreme Score"; computed by ComputeSkMasterScore 0x004D5780, which reads per-player stats at 0x01A27060 (gold
  earned, which market sales also feed), 0x01A27360 (x100), 0x01A2733C, a per-player byte at 0x01A272E9, and
  time counters at 0x01A27438..0x01A27444, then x200 / divisor). Verify the formula live, red-team what it rewards
  (market gold, speed), and compute the same formula at the horizon when the match has not ended. Use it if it holds
  up; otherwise design your own raw metric and say why.

### G6 `skirmish-ai-real` — play against a CPU lord, added by the user 2026-10-29 (deep, 60+ turns)
Builds on G5's recruit, move, attack and unit observations.
1. Defenses: walls, towers, gates (and stairs so troops can man walls), with legal placement read from
   the game like other buildings; the bridge refuses what the game would refuse.
2. Military economy: iron mine, armory, weapon workshops (fletcher, poleturner, blacksmith), barracks,
   mercenary post; recruit from barracks stock, as the game does.
3. A real CPU lord: one AI opponent (e.g. the Rat) on a skirmish map. Prove live that the AI's play is
   deterministic from the seed (5/5 identical runs with the same agent commands); if it is not, find
   what the AI reads that varies, fix it in bench-bridge, or stop and report.
4. Observations: enemy units and buildings the player can see, the enemy lord's state, and a game
   event when a lord dies or the match ends.
5. Start state: author a skirmish save (us vs one AI lord) with the game's SAVE command. The user's 7
   skirmish saves may be used as the starting map only if G6 asks the manager first.
6. Task `skirmish-ai-real`: choose the score (win and how fast, or survival time and enemy losses) from
   game memory over a fixed horizon; run-out with no commands after the agent stops; calibrate oracle,
   naive and nop as in G1; Harbor oracle 1.0, nop 0.0; red-team probe; isolation.

G6 result (2026-10-29, .ultragoal/goals/archive/skirmish-ai-real.md):
- New task `tasks/skirmish-ai-real`: a skirmish on "Inches Apart" against the Rat (save bench-skirmish-v1, authored at
  tick 252 of a fresh skirmish started from the game's own setup screen by `real_game.start_skirmish`; lords spawn at
  ~tick 100, armies ~210). Up to 18 months; the match ends when the game ends it (a lord died), else at the horizon.
  Raw = the game's own skirmish score (ComputeSkMasterScore 0x004D5780, the number its "Greatest Lord" screen ranks
  lords by) with market sales taken out of the gold earned; 0 if your starting lord dies. Fixtures: oracle 1529
  (razes buildings nearest-first with hired Arabian swordsmen, then kills the lord), naive 332 (merc rush on the lord),
  nop 63; all CV 0. Under the Scoring decision every real task's reward is now its raw metric (reward.json holds only
  the reward; details.json has raw, gate, valid, complete, delta vs nop and, for crisis 15 / siege 9.5, the fraction of
  the bound); the dev sim tasks keep the normalized reward.
- Game score: (goldEarned/10 + 100 x buildingPoints + killPoints) x (1 + lordKills/4) x 200/(200 + months). Verified
  live by calling the game's own function from the bench-bridge mailbox (probe 0x7F000001): equal to the bench's
  re-done formula at 7 points incl. 1529 at a won match. Red team: market sales count as gold earned in the game's own
  score, so a buy-and-resell bot lifts it 0 -> 193 with no play; the bench's score does not move (new market-sales hook).
  Building points dominate (granary/armory 10 each, x100), so razing beats rushing the lord; the 1.25 lord bonus and the
  time divisor are small. "Months left at the win" was tried first and dropped: the rush tied the oracle.
- Surface for agents: build_wall (stone wall / stairs via GCT_PLACE_WALL 25), towers 110-114 and gatehouses 144/146,
  iron mine (iron ore = logic bit 0x80000), fletcher, poleturner, blacksmith, armourer, tanner, mercenary post and
  Arabian mercenaries (gold only), attack_building (36 / instruction 9), state()["enemy"] (lord, buildings with hp),
  state()["game_score"], events enemy_lord_died and match_end. idle_peasants now follows the game's recruit search.
- bench-bridge changes (module re-pinned on all five tasks): the pause hook also pauses once gameOver (0x0117D500) is set
  (after a lord dies the game ends the match and its end screen stops the ticks, which hung a run-out), a market-sales
  counter at 0x465EF0, and the score probe. Guard: all 12 records of the four earlier tasks identical on every game field
  (seq moved for the siege bots, which now send fewer recruit orders the game used to drop); determinism 5/5 for econ,
  siege and skirmish.
- Determinism fix #5: idle skirmish runs diverged now and then (3 of ~57; one scored 25 instead of 63, its records split
  in a raid). The bridge cleared the pause flag from outside the game at an arbitrary moment, and a frame reads it three
  times, so an unpause could land after the tick decision had skipped the tick and the frame then ran the second half
  of a tick without one. bench-bridge's tick decision now pauses and unpauses itself from the target; the bridge only
  writes the target. (Drawing and the second RNG index were ruled out first.) The oracle stalls for months on buildings it
  cannot reach, so agents have headroom (more gold from tax, better targeting).

### Built-in missions demo `builtin-missions` — user request 2026-10-30 (quick, ~20 turns)
Not a scored benchmark task: a demo of an AI agent playing the game's own preloaded content, filmed.
1. Start two built-in missions through the game's own menus, checked from game state at each step (as G6 did for
   skirmish): Crusader Trail mission 1, and the first mission of the first historical campaign. Record each
   mission's win and loss conditions from the game (memory or mission text), and add `win` / `lose` / match-end
   events if the bridge does not already emit them for these modes.
2. A Harbor task per mission under tasks-dev/ (e.g. tasks-dev/trail-1, tasks-dev/campaign-1) with a plain
   instruction: "play this mission and try to win it", the normal SDK/MCP docs, the G2 carry-overs (3600 s
   agent timeout, egress allowlist ["game"], isolation), and a verifier that reports the outcome (won / lost /
   unfinished, the month it ended, the game's own score if the mode has one) in raw units. No calibration needed.
3. Run Harbor's terminus-2 agent with OpenRouter DeepSeek V4 Flash (the dated build G2 pinned, or the current
   build `~deepseek/deepseek-v4-flash-latest` resolves to; record which) once on each mission. Key from
   `/Users/switkowski/bin/op-agent read 'op://Agent Secrets/openrouter-api-key/credential'`, piped over stdin to
   the droplet only, never printed, logged, written to disk or passed to a subagent. Spend cap: $5 in total.
4. Film each agent run with tools/film.py (replay its logged commands against the same mission if live filming
   the Harbor run is not workable), and put the videos (< 15 MB each) under logs/film/.
5. Report per mission: outcome, what the agent tried (a short summary of its trace), cost, and the film path.
Guards: the five real tasks stay byte-identical (`scripts/reproduce.sh`); never git reset main; no droplet resize;
never touch /root/saves/user; leave /root/capture.sh running if it is.

Built-in missions result (2026-10-30, .ultragoal/goals/archive/builtin-missions.md; report docs/builtin-missions.md):
- Both missions start through the game's own menus (`real_game.start_mission`, `real_smoke.py mission trail-1|campaign-1`):
  Crusader Trail 1 "Arrival" (vs Sultan Abdul, game mode 3) and The Call to Arms 1 "Nicaea, Arrival in The Holy Land"
  (game mode 0, objective "Acquire Gold: 450"). Saves bench-trail1-v1 / bench-campaign1-v1 authored at tick 252 of fresh
  mission matches. Win/loss: trail = the game's winner check (0x486600; gameOver + winner flags at 0x0117EF40 + 2p);
  campaign = holding 450 gold, after which the game leaves the match for the stats screen and mission 2's book page.
  The bridge (scenario flag `mission`) logs match_end won/lost from that; `real_smoke.py mission-end` saw won, lost
  and the campaign win live. Player 1 has no lord in campaign-1.
- Dev tasks tasks-dev/trail-1 and tasks-dev/campaign-1 (24 months, metric mission_outcome: reward 1 for a win;
  details.json outcome / end_month / game score). Harbor nop: unfinished on both.
- terminus-2 + deepseek-v4-flash-0731 (what `-latest` resolves to): both unfinished at month 24. Trail: mercenary
  army sent at the lord 29 times, 306 kill points, lord survived ($0.18). Campaign: market, stockpiles, quarries, tax +8
  crashed popularity, gold never near 450 ($0.47). Goal spend 0.65 USD.
- Films logs/film/{trail-1,campaign-1}-deepseek.mp4 replay the logged commands (`film.py run replay`, REPLAY-SAME 2/2).
- League replay offers `--allow-refusal-wording` because paused-turn live reads can change a refusal’s explanation, but not whether the command is refused.
  In campaign mode every-frame drawing and camera moves change the game (popularity from month 5), so that film uses
  the bridge's draw rate and one fixed view. No bench-bridge change; scripts/reproduce.sh now covers all five real
  tasks (15 runs).

## Why these cuts

- G1 holds the risky unknowns (authoring and loading saves, completeness, determinism); its findings
  rewrite G2–G5.
- G2 is a different verification regime: live agent runs that cost money.
- G3, G4 and G5 each add one distinct reverse-engineering capability.
- No parallel spans: every goal shares the droplet's Docker daemon and ports 8000/5900, so they stay
  on one sequential spine.
