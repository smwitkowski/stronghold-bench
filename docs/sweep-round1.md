# Model sweep, round 1 (31 Oct – 1 Nov 2026)

Codex on the ChatGPT plan, 8 models × 3 thinking levels × 2 tasks × 3 trials = 144 trials, all valid.
The round ran on `crusader-bench` from 17:07 to 01:47 UTC in 3 lanes (3 games at once at most).
Data: `/root/sweep/r1/labels.json` on the droplet; `python3 tools/compare.py report /root/sweep/r1` for the full table.
Dashboard: https://claude.ai/artifact/NsdnovJSQu1G3J1n4rnqQm

## Results

Food (`econ-food-rate-real`, mean food per month, months 13–36; oracle 13.25, naive 7.9, nop 4.9):

| model | low | medium | high | all |
|---|---|---|---|---|
| gpt-6-astra | 22.8 | 31.8 | **34.5** | 29.7 |
| gpt-6.1-sol | 27.4 | 26.9 | 32.5 | 28.9 |
| gpt-6.1-terra | 23.1 | 23.4 | 23.3 | 23.3 |
| gpt-6-sol | 16.5 | 18.5 | 19.6 | 18.2 |
| gpt-5.6-terra | 17.7 | 15.4 | 20.9 | 18.0 |
| gpt-6-luna | 13.5 | 14.6 | 20.8 | 16.3 |
| gpt-5.6-sol | 15.3 | 15.5 | 14.1 | 15.0 |
| gpt-5.6-luna | 10.5 | 15.9 | 16.2 | 14.2 |

Skirmish (`skirmish-ai-real`, the game's own score; oracle 1,529, naive 332, nop 63):

| model | low | medium | high | all |
|---|---|---|---|---|
| gpt-6.1-sol | 2,520 | 3,529 | **4,898** | 3,649 |
| gpt-6-astra | 2,989 | 3,305 | 4,298 | 3,531 |
| gpt-6-sol | 1,859 | 3,041 | 1,875 | 2,258 |
| gpt-6.1-terra | 1,097 | 581 | 1,455 | 1,044 |
| gpt-5.6-sol | 115 | 344 | 2,603 | 1,020 |
| gpt-5.6-terra | 233 | 355 | 553 | 380 |
| gpt-6-luna | 29 | 147 | 143 | 106 |
| gpt-5.6-luna | 28 | 35 | 96 | 53 |

Each cell is a mean of 3 trials. The 95% intervals are wide (skirmish setups often ± 2,000 or more), so the order
inside a tier is rough; the gaps between tiers are clear.

## Findings

- **Two leaders.** gpt-6-astra and gpt-6.1-sol top both tasks. gpt-6.1-sol@high is the cheapest of the top setups
  ($1.20 per 3 trials at API prices against $5–6 for astra@high; the round ran on the plan, so this is an estimate).
- **Thinking helps the strong models.** High beats low by 5–12 food and 1,300–2,400 skirmish points for astra and
  gpt-6.1-sol, and agents think longer (median agent time 2.3 min at low, 3.6 at medium, 5.3–6.0 at high).
  For terra and luna the level barely matters, with one exception: gpt-5.6-sol on skirmish (115 → 2,603, driven by one
  6,150 game).
- **Food is saturated.** 67 of 72 food trials beat the oracle; the best is 2.9× it. The oracle no longer marks a
  ceiling, so the task cannot separate good from very good much longer.
- **Skirmish razing.** The top games raze the Rat's buildings before killing his lord (the filmed 5,990 game sent no
  `demolish`; its building points came from enemy buildings). The Rat rebuilds, so delaying the kill pays until the
  month decay catches up; whether that is a loophole is still undecided. (An earlier draft said they razed their own
  buildings; see docs/trace-analysis-round1.md.)
- **Zeros.** Two gpt-5.6-sol@low skirmish games scored 0 (one lost the match). One gpt-5.6-luna@low food game
  scored 0.0, worse than doing nothing (nop 4.9), in 82 s and 66 calls; its cause is not investigated yet.
- **Wasted commands.** gpt-5.6-luna retries refused builds in a loop: woodcutters without wood 800 times, orchards
  without wood or on blocked tiles about 1,000 times. gpt-5.6-terra did the same with orchards (260). The strong models
  waste little; their most refused command is a granary on tiles that are not free (astra 45, gpt-6.1-sol 31).
- **Docs.** gpt-6-luna skipped the task docs in 9 of 18 trials and gpt-6-sol in 5 of 18; every other model read them.
- **Harness.** 4 trials failed with `AgentSetupTimeoutError`, all started in the same second when 3 lanes launched
  together; all were rerun and nothing else failed. Stagger lane starts (recorded in `.ultragoal/memory/failures.md`).
- **Login hygiene.** The ChatGPT login was deleted when the round ended; the leak scan found no `auth.json` or
  `refresh_token` in the output.

Totals: 10.5 agent hours, about $76 at API prices (not billed), about 7% of the plan's usage (estimated from about 1% per 20 trials).

## Proposal: round 2 (needs your approval)

Round 1 ranked the models; round 2 should test the leaders on the tasks no model has played yet, and tighten the
intervals where it matters.

1. **Before the round** (each your call):
   - decide whether delaying the lord kill to keep razing the Rat's rebuilt buildings should pay;
   - fix the crisis loophole noted in the reviews before running crisis;
   - optionally a stronger food reference (or retire food from ranking, keep it as a smoke test).
2. **Setups:** gpt-6.1-sol@high, gpt-6-astra@high, gpt-6.1-sol@medium, gpt-6-astra@medium, plus gpt-6.1-terra@low as
   a cheap baseline. Drop the luna models and gpt-5.6.
3. **Tasks:** `econ-tax-floor-real`, `defense-siege-real`, `crisis-recovery-real` (after the fix), k = 3 each; and
   3 more skirmish trials per setup (k = 6 in total) to separate the two leaders.
4. **Size:** 5 setups × (9 + 3) = 60 trials, about 4–5 hours at 3 games, about 3% of the plan.
   Lanes start 2 minutes apart.
