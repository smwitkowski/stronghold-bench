**Prioritize a small, demonstrably playable curriculum with scores aligned to its objectives. Keep Trail-22 as a diagnostic challenge, not a model-ranking task.** The infrastructure is promising; reward validity and interface fidelity now matter more than additional model sweeps. This assessment is read-only and uses recorded results and current code, without fresh game runs.

**1. Trail-22: keep it in development; suspend scored comparisons**

The latest nine trials produced **zero wins, eight survivors, and zero enemy-lord damage**. Rescored means are Luna **2.36**, Astra **1.53**, Sol **1.23**, with three trials each. Those numbers establish neither reliable ranking nor progress toward conquest. They measure accumulated kills conditional on survival; the brief attributes Luna’s lead largely to automatic defense by its lord. That is real gameplay, but weak evidence of the intended skill. [Latest brief](/Users/switkowski/Projects/stronghold-bench/logs/next-steps-brief.md)

The new score also hasn’t been tested under optimization: retrospectively scoring agents pursuing victory doesn’t show what agents explicitly chasing kill points will do.

Keep victory, survival, kills, and lord damage as **separate diagnostics**. Don’t tune their weights until a successful policy exists. Failed rushes through a roughly 160-tile route establish that rushing is ineffective; they don’t establish impossibility when a defensive economy hasn’t been tried.

Allow one bounded scripted defensive-economy attempt. If it fails to demonstrate a reproducible win, shelve Trail-22 and select an easier scenario. If defense itself is valuable, author a separate defense task with a fixed threat and horizon.

**2. What most prevents agents from thriving, ranked**

**First: unreliable or incomplete access to information and controls humans use.** Earlier rounds lost 89% of accepted barracks placements and 76% of mercenary posts; the game’s placement check subsequently addressed that problem. Trail-22 then exposed ridges displayed as open ground. These examples justify prioritizing representative gameplay checks over interpreting another batch of low scores. [Trace analysis](/Users/switkowski/Projects/stronghold-bench/docs/trace-analysis-round1.md), [verified fixes](/Users/switkowski/Projects/stronghold-bench/.ultragoal/memory/facts.md)

The current mission-wide ban on lord orders should go: it also prevents retreat and repositioning. Provide a safe soldier-selection example while retaining explicit lord control. Add visible worker activity, accurate health bars, and clear queued-versus-executed action feedback. Restrict observations to what the declared camera/UI permits; don’t expose hidden pathfinding diagnoses as human information. [Lord restriction](/Users/switkowski/Projects/stronghold-bench/bridge/real_game.py:1108), [parity implementation](/Users/switkowski/Projects/stronghold-bench/bridge/parity.py)

**Second: objectives that reward the wrong behavior.** Demolition points can favor delaying victory. Authentic game counters don’t automatically make a valid measure of good play.

**Third: documentation and experimental consistency.** The top-level agent reference still describes the simulator’s **300-tick months**, while real-task references correctly use 800. Establish one authoritative reference per environment version. [Reference](/Users/switkowski/Projects/stronghold-bench/docs/README.md)

**Fourth: latency and budgets.** Game calls consumed a median **15% of agent wall time** in Round 1. Further tick acceleration won’t solve most LLM latency. Freeze model budgets and report timeout rates; don’t extend horizons merely because agents fail.

**3. Portfolio: retain demonstrated signal, require evidence elsewhere**

| Task | Recommendation |
|---|---|
| Food/parity | **Primary benchmark and first training task.** Full-parity means: Astra 29.9, Sol 27.6, Luna 10.3. Strong tier separation; weaker evidence distinguishing the leaders. |
| Tax | **Promising secondary task.** Reference/naive/nop scores of 48/20/0 show controllability, not yet reliable model discrimination. |
| Crisis | **Repair before promotion.** After initial recovery, the current gate checks popularity and nonempty stores but no longer requires feeding or adequate coverage. |
| Siege | **Basic competence/regression task.** Reference 5.75 versus naive 5.0625 offers little demonstrated headroom. |
| Skirmish/parity | **Keep, with victory primary.** Report win rate and victory time; retain demolition-heavy points as secondary diagnostics. |
| Campaign and real time | **Development tracks.** Campaign timing sensitivity and real-time latency introduce additional experimental variables. |

Sources: [parity results](/Users/switkowski/Projects/stronghold-bench/docs/human-parity-audit.md), [calibration](/Users/switkowski/Projects/stronghold-bench/docs/program.md), [crisis gate](/Users/switkowski/Projects/stronghold-bench/verifier/score.py:64).

Beating a weak food reference does **not** demonstrate saturation: rewards remain uncapped.

Build an easy–medium–hard ladder using authored skirmishes and candidate Trail 1/2 scenarios. Admit each only after a reference wins through the same supported interface across multiple seeds, a weaker policy performs worse, and replay checks pass. Vary resources, geography, and opponents; changing RNG alone doesn’t test transfer beyond one map. Exclude contaminated historical pilots from rankings.

**4. RL readiness: suitable for a small experiment after adapter repairs**

Recorded throughput is **137 advance-only episodes/hour with two workers**, with roughly **31 of 50 seconds spent resetting**. That supports a small learning experiment, not a claim of economical large-scale training. Revalidate determinism on every added scenario; existing guards don’t cover arbitrary missions. [Measurements](/Users/switkowski/Projects/stronghold-bench/.ultragoal/memory/facts.md)

Current blockers include:

- Parity filters out production counters that food shaping requires. Compute rewards through a trusted trainer channel while keeping policy observations filtered.
- `elapsed_ticks` starts after submitted commands, omitting their parity charges.
- Shaping’s return-preservation contract assumes **undiscounted rewards and terminal reconciliation**. Discounting, clipping negative corrections, or dropping interrupted episodes breaks that contract.
- Reserved seeds exist, but held-out starts and demonstrated learning don’t. [Adapter](/Users/switkowski/Projects/stronghold-bench/tools/rl_env.py), [shaping](/Users/switkowski/Projects/stronghold-bench/tools/shaping.py)

The smallest worthwhile experiment: a small trainable food-parity controller over fixed legal action primitives, initialized from a reference policy. Run **three learner seeds × 200 episodes**, then compare initial and trained policies on 20 matched held-out game seeds each: **720 episodes total**. Use the signed verifier score for evaluation. This tests learning and integration, not LLM fine-tuning or shaping’s incremental benefit.

**5. Next steps, in order**

Estimates below are planning budgets, not current provider quotes; engineering effort is separate.

1. **Freeze objectives and versions.** Quarantine Trail-22 rankings, make conquest victory-primary, tighten crisis recovery. Done: written contracts and adversarial score checks. **½–1 day; $0 model spend.**
2. **Repair the gameplay contract.** Restore lord control, resolve observation/docs gaps, verify placement and navigation. Done: representative action checks plus replay and existing regression guards. **2–4 days; $0 model spend.**
3. **Qualify two combat scenarios.** Cap Trail-22 investigation at one day; prioritize an easy and medium alternative. Done: reproducible reference wins and weaker-policy separation across five seeds. **1–3 days; $0 model spend.**
4. **Run a focused comparison.** Two contrasting models, food plus qualified combat, 20 trials per cell: **80 trials**. Done: per-task intervals, wins, validity, timeouts, cost, and failure categories. **1–2 days; budget $20–60.**
5. **Repair the adapter and run the learning experiment.** Done: valid episodes, exact reward reconciliation, and held-out before/after results—including a clear negative result if learning fails. **3–5 days; $0 model API spend, measure infrastructure cost in a short pilot.**

Stop broad model-by-effort sweeps, post-hoc reward tuning to manufacture separation, and further real-time expansion until this sequence establishes measurable improvement.

