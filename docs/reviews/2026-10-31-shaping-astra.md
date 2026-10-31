Add an opt-in **potential-based training reward with terminal reconciliation**, while keeping the benchmark reward unchanged. This can move feedback earlier without changing the objective. Whether it improves learning still needs an experiment.

I reviewed the current code and ran small, in-memory checks of the metric functions and reward accounting. I didn’t edit files, run the game, or train a policy.

**Use one reward contract across tasks.** Let the shaping state include elapsed ticks, observed months, and persistent event history. Define:

```text
training_reward = benchmark_reward + γΦ(next) − Φ(current)
```

For the first implementation, use **γ = 1**, `Φ(reset) = 0`, and `Φ(terminal) = 0`. Then every completed episode satisfies:

```text
sum(training_reward) = final benchmark score
```

This is potential-based shaping on the augmented state. The terminal transition removes outstanding shaping credit, including after a failed gate. Don’t clip negative corrections or award only positive changes. These conditions follow the policy-invariance construction in [Ng, Harada, and Russell](https://people.eecs.berkeley.edu/~russell/papers/icml99-shaping.pdf).

If the learner uses another discount, shaping must use the same discount. With variable-duration steps, use elapsed-time discounting, such as `γ_month ** (elapsed_ticks / 800)`. That preserves the corresponding **discounted** objective; it doesn’t establish equivalence to the undiscounted benchmark.

**The following are concrete starting potentials, all potential-based under that contract.** Their coefficients are proposed training settings, not validated measurements. Let `C(x) = min(1, max(0, x))`.

1. **Food: credited production plus a small signal during setup.**

   ```text
   Φ = sum(food_produced in completed months 13–36) / 24
       + 0.1 × mean(food_produced over the latest three months)
   ```

   The first term redistributes the actual metric. The second supplies feedback during months 1–12, when farms and production chains are being established. Use delivered food, without subtracting consumption: that matches the benchmark. [Metric](/Users/switkowski/Projects/stronghold-bench/verifier/score.py:39), [record fields](/Users/switkowski/Projects/stronghold-bench/bridge/real_game.py:1321).

   **Cheapest hack:** inflate granary stock through purchases, collect building-placement bonuses, or produce briefly during setup and then collapse. This design awards neither stock nor construction. The delivery hook excludes direct purchases, and the current economy command allowlist also blocks trading. Setup credit is temporary and is removed through later decreases and terminal reconciliation. [Delivery filter](/Users/switkowski/Projects/stronghold-bench/bridge/ucp3/bench-bridge-0.1.0/init.lua:260), [allowlist](/Users/switkowski/Projects/stronghold-bench/bridge/scenarios/econ-food-rate-real.json:7).

2. **Tax: actual net receipts plus a bounded popularity reserve.**

   ```text
   A = sum(tax_receipts − bribes_paid in completed months 13–24) / 12
   B = 4 × C(population / 40) × C((popularity − 50) / 50)
   Φ = A + B
   ```

   Permanently set `Φ = 0` after any scored month ends below popularity 50, or after abandonment. Months 1–12 cannot trigger the floor failure. Keep negative net receipts; don’t replace them with zero.

   `B` gives the setup phase a modest signal for maintaining taxpayers and building popularity before collecting taxes. Actual receipts remain authoritative because tax is paid in arrears. The current task lasts **24 months**, not 12–18. [Metric](/Users/switkowski/Projects/stronghold-bench/verifier/score.py:82), [measured dynamics](/Users/switkowski/Projects/stronghold-bench/.ultragoal/memory/facts.md:44).

   **Cheapest hack:** collect heavy taxes, violate the floor later, or repeatedly bribe and tax the town. A floor violation removes accumulated potential permanently; bribes reduce `A`; popularity cycles have no net shaping return. Treasury changes and tax-setting commands earn nothing themselves.

3. **Crisis: progress toward the first qualifying streak, then provisional recovery credit.**

   For the latest month, define:

   ```text
   u = C(popularity / 50) × C(food_stock / max(food_eaten, 1))
   ```

   Set `u = 0` when `rations == "none"`. Let `k` be the consecutive stable-month count using the scorer’s exact predicate. Before the first three-month streak:

   ```text
   Φ = (18 − month) × (u + k / 3) / 2
   ```

   Once the streak completes at month `m*`, freeze `Φ = 18 − m*`. Permanently clear it if the scorer’s subsequent-survival condition fails. Don’t restart recovery credit after that failure: the current scorer commits to the first qualifying streak. [Metric](/Users/switkowski/Projects/stronghold-bench/verifier/score.py:64).

   **Cheapest hack:** toggle rations off, shrink consumption, or repeatedly earn the first two stable months. Rations-off months cannot build the streak, the denominator never falls below one, and lost progress produces negative shaping. Tiny towns can legitimately eat zero units in a month, so requiring `food_eaten > 0` would introduce another error.

   There is still a residual feeding loophole in the benchmark itself, described below. Shaping cannot remove it while preserving the objective.

4. **Siege: attrition of the actual invasion, followed by provisional victory credit.**

   Before `siege_arrived`, use `Φ = 0`. Record `A0 = siege_arrived["attackers"]`; initialize remaining attackers to `A0`, then update from `month_end["enemy_army"]`.

   ```text
   Φ = (12 − tick / 800) × C(1 − enemy_army / A0)
   ```

   After `siege_defeated`, freeze the potential at `(9600 − siege_defeated.tick) / 800`. Any `lord_died` permanently clears it. Continue to the benchmark’s actual end; defeating the wave doesn’t terminate the survival obligation. [Events](/Users/switkowski/Projects/stronghold-bench/bridge/real_game.py:1274), [metric](/Users/switkowski/Projects/stronghold-bench/verifier/score.py:96).

   **Cheapest hack:** claim the empty map before invasion as victory, recruit a large useless army, or kill most attackers while sacrificing the lord. The arrival latch blocks the first, recruitment earns nothing, and incomplete defense or lord death ultimately returns zero. This intentionally provides little guidance before combat starts.

5. **Skirmish: changes in the exact adjusted score.**

   Use the latest month’s `game_score` inputs to recompute `sk_formula` with:

   - `gold_earned − market_sales`
   - `building_points`
   - `kill_points`
   - `lord_kills`
   - the score’s own `months` field

   Set `Φ` to that score, floored at zero, unless `lord_died` has occurred. Preserve integer rounding and the time denominator. The terminal benchmark must use `match_end["game_score"]` when present, including matches ending between month boundaries. [Scoring implementation](/Users/switkowski/Projects/stronghold-bench/verifier/score.py:115).

   **Cheapest hack:** repeatedly receive an unchanged score, pump market sales, or gather points before losing the lord. Potential differences prevent repeated payouts, market sales cancel, and death removes outstanding credit.

   **Razing rebuilt enemy buildings is different:** it can improve the real metric. A policy-invariant shaper cannot prohibit that behavior. This task rewards points; victory is a separate reported outcome. Don’t quietly turn it into `skirmish_win`.

6. **Built-in missions: progress toward the actual mission objective.**

   For Trail missions, use `month_end["enemy_lord_hp"]`, normalized by each enemy lord’s HP from the reset observation:

   ```text
   D = mean(C(1 − current_hp[player] / initial_hp[player]))
   ```

   Track the initial enemy set; an `enemy_lord_died` event establishes zero HP. Allies are excluded. Use `Φ = D` for binary `mission_outcome`, and `Φ = remaining_months × D` for `mission_months_left`. Any own `lord_died` permanently clears the potential. Only the game’s `match_end` determines the terminal reward. These HP month fields exist for missions, not the scored skirmish. [Fields](/Users/switkowski/Projects/stronghold-bench/bridge/real_game.py:1342).

   For **campaign-1**, use `Φ = C(gold / 450)` from monthly `gold`, matching its acquisition objective. Selling goods is legitimate progress here. Don’t use its skirmish-score fields as an objective proxy. [Mission instruction](/Users/switkowski/Projects/stronghold-bench/tasks-dev/campaign-1/instruction.md:3).

   **Cheapest hacks:** damage/healing cycles, attacking the same target repeatedly, accumulating gold then spending it, or letting an ally win after your death. Reversals remove potential, commands earn nothing, and the death latch prevents later team victory from restoring credit.

   **Real-time Trail 1** can use the same HP potential, with its 172-month horizon. It needs tick-consistent observations and events, and actual elapsed ticks: inference time advances the game. Keep it outside the first paused-adapter experiment.

**Use monthly accounting with responsive decisions.** Start with 200-tick decision steps; combat may justify 100 ticks. Food, tax, and crisis progress updates should come from completed 800-tick month records. Process combat events on the first subsequent step; their recorded ticks preserve the existing 50-tick outcome precision. Don’t interpolate monthly production or tax receipts into invented per-tick measurements.

Expose `build_refused` and `order_stalled` as diagnostics, without extra reward penalties. Such penalties would introduce an additional objective. Also, `starvation` is emitted by the simulator, **not the current real backend**; it cannot support real-game shaping.

Keep the API explicit:

- `reward`: unchanged terminal benchmark reward.
- `info["shaped"]["reward"]`: the complete alternative training reward.
- `info["shaped"]["bonus"]`: just the potential difference.
- `info["events"]`: newly observed events.
- `info["months"]`: cumulative month records, preserving compatibility.
- `info["elapsed_ticks"]`: actual advancement.

A training wrapper selects `info["shaped"]["reward"]`; it must not add that value to `reward` again. Event `seq` already supports incremental reads through `events(since=...)`. [Existing API](/Users/switkowski/Projects/stronghold-bench/bridge/server.py:168).

A small implementation sketch follows. `potential(...)` dispatches the definitions above by metric and mission; `_finish_verified(...)` is a proposed trusted-finalization helper, not an existing method.

```python
# tools/shaping.py — example potential
def food_phi(months, first=13, last=36):
    credited = sum(
        m["food_produced"] for m in months
        if first <= m["month"] <= last
    ) / (last - first + 1)
    recent = months[-3:]
    preview = (
        sum(m["food_produced"] for m in recent) / len(recent)
        if recent else 0.0
    )
    return credited + 0.1 * preview


# tools/rl_env.py — reset bookkeeping
self._since, self._phi, self._done = 0, 0.0, False
self._months, self._events = [], []

# At step entry, before executing any commands:
if self._done:
    raise RuntimeError("reset required")

# After command execution and advancement:
done = s["ticks_left"] <= 0 or bool(s["game_over"])
if done:
    # Verify the sealed log; include any run-out events and final state.
    reward, s, new = self._finish_verified(since=self._since)
else:
    reward, new = 0.0, self.sdk.events(since=self._since)

if new:
    self._since = max(e["seq"] for e in new) + 1
self._events.extend(new)
self._months.extend(e for e in new if e["type"] == "month_end")

phi = 0.0 if done else shaping.potential(
    self.exp, s, self._months, self._events
)
bonus = phi - self._phi                 # gamma = 1
self._phi, self._done = phi, done

return s, reward, done, False, {
    "months": self._months,
    "events": new,
    "elapsed_ticks": s["tick"] - old_tick,
    "shaped": {"reward": reward + bonus, "bonus": bonus},
}
```

An external interruption isn’t automatically a benchmark terminal state. Resume or run out and reconcile the episode, or handle/discard the interrupted rollout explicitly. Never retain a positive prefix as a completed training return while dropping its correction.

**Validate accounting before learning quality.**

1. **Replay reference trajectories offline.** Require exact full-return equality with the verified score, within numerical tolerance. Check the current calibration ordering:

   | Task | Nop | Naive | Oracle |
   |---|---:|---:|---:|
   | [Food](/Users/switkowski/Projects/stronghold-bench/tasks/econ-food-rate-real/tests/calibration.json:2) | 4.875 | 7.875 | 13.25 |
   | [Crisis](/Users/switkowski/Projects/stronghold-bench/tasks/crisis-recovery-real/tests/calibration.json:2) | 0 | 3 | 9 |
   | [Tax](/Users/switkowski/Projects/stronghold-bench/tasks/econ-tax-floor-real/tests/calibration.json:2) | 0 | 20 | 48 |
   | [Siege](/Users/switkowski/Projects/stronghold-bench/tasks/defense-siege-real/tests/calibration.json:2) | 0 | 5.0625 | 5.75 |
   | [Skirmish](/Users/switkowski/Projects/stronghold-bench/tasks/skirmish-ai-real/tests/calibration.json:2) | 63 | 332 | 1529 |

   Calibration files contain totals, so this requires the corresponding month/event traces. Identical deterministic repetitions establish repeatability, not learning effectiveness.

2. **Exercise the accounting failures cheaply.** Replay identical events under different step groupings, including steps crossing several months. Test duplicate reads, reset isolation, late tax-floor failure, broken recovery, lord death before victory, between-month match endings, and terminal settlement exactly once. Purchase/refund and market-pump cases should retain their existing exclusions.

3. **Measure prefix usefulness separately.** Across references and deliberately weakened policies, measure rank correlation between cumulative training return at fixed game-time checkpoints and final verified score. Include failed gates and delayed production chains. Don’t demand oracle dominance at every early checkpoint. Full-episode correlation is guaranteed by construction and therefore provides no evidence of better guidance.

4. **Run a paired learning pilot.** Start with food and tax: sparse versus shaped rewards, identical observations, action cadence, initialization, and environment-seed schedules. A pilot of three learner seeds × two variants × 100 episodes is 600 training episodes per task. At the recorded **74–137 nop episodes/hour**, that is approximately **4.4–8.1 environment-hours per task**, before evaluation and policy overhead—not a throughput promise for active policies. [Measurements](/Users/switkowski/Projects/stronghold-bench/logs/checks-2.log:1).

   Compare held-out verified-score learning curves, gate failures, and valid episodes per wall-clock hour. Use independent learner seeds for uncertainty; repeated deterministic bot runs aren’t independent learning trials. Adopt shaping only if it improves held-out benchmark performance under a comparable budget.

**Two current issues need explicit treatment.**

First, `_final_reward()` reads a signed log but directly invokes `METRICS`; it doesn’t verify the HMAC chain, pins, seed, or completeness. Its comment overstates equivalence to the verifier. Route final training rewards through the actual verification path, with the intended episode seed pinned for randomized training. [Adapter](/Users/switkowski/Projects/stronghold-bench/tools/rl_env.py:58), [verifier](/Users/switkowski/Projects/stronghold-bench/verifier/score.py:197).

Second, the crisis feeding fix remains incomplete if sustained feeding is the intended objective. My pure metric check returned **`(15.0, True)`** for three qualifying months followed by fifteen months with `rations="none"`, popularity 60, one food stored, and zero eaten. The later check examines only popularity and nonempty stores. This establishes a scoring gap, not a demonstrated live strategy. Applying the full stability predicate throughout the remaining horizon would close it, but that is a separately versioned benchmark change. [Current condition](/Users/switkowski/Projects/stronghold-bench/verifier/score.py:77).

Finally, a trainer that reduces every episode to one scalar return gains nothing from this zero-sum redistribution: that scalar is unchanged. The benefit requires consuming intermediate rewards for credit assignment or value learning. Potential-based shaping preserves the objective; it doesn’t guarantee faster learning.

