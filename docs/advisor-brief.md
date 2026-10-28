# Crusader-Bench: advisor brief (2026-10-28)

We want guidance on what the benchmark should set up next, given where the real-game work landed.
Read this file, then skim the repo (paths below). Answer with ranked, concrete recommendations.

## The original design (summary of the design doc we started from)

Crusader-Bench is a Harbor dataset in which coding agents play Stronghold Crusader 1.41 by writing Python
against a small SDK (also exposed over MCP). Key decisions in the doc:

- Runtime: original Crusader 1.41 under Wine + Xvfb, instrumented through a UCP3 Lua module ("bench-bridge").
- Interface: `crusader-sdk` + MCP so stock Harbor agents (claude-code, codex, terminus-2) run unchanged.
- Time: the game advances only when the agent calls `advance(ticks)` (tick budget + wall-clock cap); a
  real-time track optional.
- Tasks: ~20 short micro-tasks first (economy, crisis recovery, siege defense, offense), full skirmishes
  against AI lords last. Every task starts from an authored map or save (avoid memorized build orders).
- Scoring: `reward.json` normalized between a do-nothing baseline (0) and an oracle bot (1), capped at 1.
  Prefer peak rates over totals (RuneBench: totals reward idling, peak rates reward finding better
  strategies). Hard gates multiply (keep survives, lord killed). 5+ trials per task, report CIs.
- Instructions: two short paragraphs, goal + metric only, no hints (Bercovich task guideline; Terminal-
  Bench authoring rules: outcome-only verification, oracle scores 1.0, red-team every verifier because
  >15% of popular terminal tasks were reward-hackable).
- Isolation: the game runs in a sidecar the agent cannot shell into; the verifier trusts only the
  bridge's hash-chained log.
- Sources it leaned on: Terminal-Bench paper, Bercovich "What makes a good terminal-agent benchmark task",
  Harbor docs (task.toml, multi-container, MCP, artifacts, separate verifier), RuneBench / rs-sdk (code-as-
  action, docs folder, rate metrics, grow the API from agent failure analysis; long runs were noisy, so
  short micro-tasks were the suggested fix).

## What exists now (all committed in this repo, branch main)

- Sim track (works today): `bridge/sim.py` is a stand-in deterministic economy+siege simulator; four Harbor
  tasks in `tasks/` (econ-food-rate, econ-tax-floor, crisis-recovery, defense-siege). Oracle scores 1.0 and
  nop 0.0 on all four via `harbor run`. HMAC-chained log, separate verifier container, artifacts collected
  from the game sidecar.
- Real game (M0 done, on a DigitalOcean droplet): `images/crusader-base` (Wine, 16-bit Xvfb, UCP3 3.0.7 in
  developer mode, our module `bridge/ucp3/bench-bridge-0.1.0/init.lua`). The module hooks:
  (1) the tick increment → exact-tick pause, so `advance(n)` is exact; (2) a per-frame mailbox that calls the
  game's own command queue (place building, tax, rations verified); (3) the granary deposit function →
  exact food-delivered counters.
  `bridge/real_game.py` drives a whole match: menu navigation by watching the game's menu-state variable,
  speed (writing gameSpeedLevel; ~400-1000 ticks/s), 400x400 terrain from tile layers (ASCII map +
  find_sites mirroring the game's own placement rules), building list/costs, player stats. It implements
  the same Game interface as the sim, so `bridge/server.py`, the SDK and MCP are unchanged.
  `tools/real_smoke.py` has the checks (start, speed, sites, map, sdk, oracle).
  Addresses come from OpenSHC (decompilation of the exact same exe) plus live memory scans; see
  `.ultragoal/memory/facts.md`.
- Real-game API coverage today: state, map, find_sites, build (19 building types), set_tax, set_rations,
  advance, events. NOT yet: demolish, trade/market, recruiting, unit orders, AI lords, other players' state,
  loading authored maps/saves (we use the built-in Castle Builder map "A Mighty Oasis").
- In-progress task: `tasks/econ-food-rate-real` (scenario `bridge/scenarios/econ-food-rate-real.json`,
  oracle `tasks/econ-food-rate-real/solution/solve.py`, agent docs `.../environment/docs/README.md`).
  The active goal and rubric: `.ultragoal/goals/active/real-econ-food-slice/goal.md`.

## What we just learned (the reason for this consult)

- An in-game month is exactly 800 ticks (~20 s at normal speed). 24 months ≈ 10 minutes of real gameplay;
  at bridge speed a full 24-month oracle run takes ~80-120 s wall.
- Real food production is small: our oracle (9 woodcutters, 5 orchards, 4 hunters, 2 wheat farms + mill +
  2 bakeries, 45 peasants) peaks at ~15 food delivered in a month; many months read 0-3. Deliveries are
  lumpy (a farmer brings 3 apples per trip; first harvests take many months). Consumption is also tiny
  (47 peasants ate ~6 food in 800 ticks) and popularity sits at 100 in Castle Builder.
- The measurement is verified exact: the deposit-hook counters match the granary stock rises tick by tick.
- So the sim-derived design (peak monthly food over 24 months, threshold "≥ 100 food in best month") does
  not fit the real game's scale or dynamics: monthly peaks are noisy and dominated by delivery timing;
  24 months is short relative to farm maturation; Castle Builder has no pressure (no enemies, popularity
  pinned at 100, 0 gold so tax/rations levers barely matter).

## Questions

1. Given the real game's scale, what should the first real-game task(s) be, and what metric? (e.g. peak
   monthly food vs total delivered vs food rate over a trailing window vs population supported; horizon
   length in months; starting conditions — Castle Builder vs a custom scenario/save with gold, pressure,
   or an existing economy.)
2. How to keep the metric robust to delivery lumpiness and trial-to-trial noise, while still rewarding
   better strategies (the RuneBench peak-rate lesson)?
3. Which of the design's four micro-task families are worth porting next given API coverage, and which
   capabilities to add first (trade, recruit/units, save loading, AI lords)?
4. Sim track: keep it as a fast development/regression track, publish it as its own tier, or retire it?
5. Biggest risks to benchmark validity right now (reward hacking surfaces, determinism, Wine/UCP3
   fragility, licensing) and what to do about each.
6. Anything in the current setup that contradicts the Terminal-Bench/Bercovich/RuneBench guidance and
   should change.

Keep the answer under ~900 words, ranked, concrete, and say where you disagree with the original design.
