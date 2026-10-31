# Partial (dense) rewards for Crusader-Bench RL (Opus, 2026-10-31)

Scope: a design review, done by reading the code only. Nothing ran: no game, no droplet, no tests. File and line references are to the working tree. Measured game dynamics are quoted from `.ultragoal/memory/facts.md`.

## The recommendation in one paragraph

Use one design for every task. The shaping is potential-based (Ng, Harada and Russell 1999). The potential Φ is "the score the verifier would give if things carried on as they are now". Pay the shaped reward r'ₜ = rₜ + γ^Δ·Φ(sₜ₊₁) − Φ(sₜ), where rₜ is the existing sparse reward (0 until the end, then the verifier's number), Δ is the step's length in months (ticks / 800), and Φ(terminal) = 0. Then:

- The optimal policy does not change.
- With γ = 1, the shaped return of every episode equals the benchmark score exactly, so the two cannot drift apart.
- Every hack that "farms" Φ is cancelled when the episode ends.

Where the verifier's own metric already gives the right answer on a partial log, Φ calls it directly (crisis after recovery, siege after the defeat, skirmish at any time). That way, gate fixes in `verifier/score.py` reach the shaping automatically. Before that point, Φ is a per-task forecast built from fields that really exist in `month_end` (`bridge/real_game.py:1321-1340`) or in `state()` (`bridge/real_game.py:1375`). Shaping changes how fast a learner finds the optimum, not what the optimum is. A badly chosen Φ can slow learning, but it cannot change which policy is best. The validation below tests for exactly that.

## Fields that actually exist

`month_end` has these fields: `month`, `food_produced` (worker deliveries only; purchases, refunds and gifts are filtered), `produced{}`, `food_eaten`, `eaten{}`, `tax_receipts`, `bribes_paid`, `gold`, `popularity`, `population`, `food_stock`, `rations`, `tax`, `army`, `enemy_army`, `lord_alive`. In skirmish and missions it also has `enemy_buildings`, `enemy_lords_alive` and `game_score{score, gold_earned, market_sales, building_points, kill_points, lord_kills, months}`. `enemy_lord_hp` exists for missions only (`real_game.py:1347-1349`), not for the skirmish.

The events are `build_refused`, `demolish_refused`, `lord_died`, `enemy_lord_died`, `siege_arrived{attackers, units}`, `siege_defeated`, `match_end{result, game_score}`, `game_over{reason}`, `order_stalled` (missions only), `clock_started` and `runout_fast`.

**There is no `starvation` event on the real game.** Only `bridge/sim.py:316` emits one. The docstring at `bridge/server.py:170` and `docs/README.md:25` both list it, and so does the brief. Hunger has to be read from `food_stock`, `food_eaten` and `rations`.

## Per-task designs

All the designs below are potential-based. That fixes the answer to "is it potential-based, and why" for every task: yes, because each one is a Φ difference with Φ(terminal) = 0 and the verifier's score paid at the end. Each subsection names Φ, the cheapest hack, and why the hack fails.

### Food (`mean_food_13_36`, 36 months)

**Design.** Φ = the projected window mean: (sum of `food_produced` over the window months seen so far + (window months still to come) × the last month's `food_produced`) / 24. Before month 13 this is simply the current monthly rate. Inside the window, it becomes the real partial sum plus a forecast. Once month 36 closes, it equals the score. If `game_over` is set, Φ = 0.

This gives months 1-12 a signal. Those months are exactly where the sparse reward gives none and where the pilot's agents failed: they buried the granary in months 1-2 (facts.md, the G2 pilot).

**Cheapest hack.** Spike one month's deliveries, for example by letting workers hold goods and then flushing them, so the forecast reads high, and then let production fall. Under PBRS the gain from the spike is paid back at the next Φ step, so it nets to zero, and with γ < 1 it nets slightly negative. Buying food is already blocked twice: by the deposit-hook filter and by the per-task command allowlist. Do not put `food_stock` into Φ: it would reward hoarding through `rations = "none"`.

### Tax (`net_tax_floor`, 24 months, window 13-24, popularity floor 50)

The brief says "12-18 months" for the other tasks, but this one is 24 (`expected.json`).

**Design.** If any window month so far has `popularity < 50`, then Φ = 0 for the rest of the episode. In the window, Φ = max(0, (net so far + remaining window months × last month's (`tax_receipts − bribes_paid`)) / 12). Before the window, Φ = 0.8 × `population` × min(1, `popularity` / 100). That is roughly what tax +4 would yield (about 0.2 gold per tax level per peasant per month), scaled by how much popularity is banked (facts.md: "Popularity is a bank").

**Cheapest hack.** Tax at +8 in month 13 so the projection reads high, then crash below 50. The first violation sets Φ to 0, and the score is 0 anyway, so the hack pays back all the shaping it collected. Before the window, Φ rewards banking popularity and population, which is the oracle's actual strategy (tax 0 until month 11, then +4). A policy that tops up popularity with bribes (−3) before month 13 gets Φ credit, but the window's net counts the bribes, so it gains nothing in the end.

### Crisis (`crisis_months_stable`, 18 months, hold 3)

**Design.** Once the stable streak has reached `hold`, Φ = the verifier's own `crisis_months_stable(prefix)` value if its gate holds so far, else 0, permanently. This is 18 − the recovery month, and it drops to 0 the moment a later month fails. Before recovery, Φ = max(0, 18 − (m + hold − streak)) × q, where q = min(1, popularity / 50) × [rations ≠ "none"] × min(1, `food_stock` / max(`food_eaten`, 1)). In words, Φ is "the score if you became stable now", discounted by how far this month is from stable. The streak is history, so it goes into the potential's state, which is legal: the env state includes the log.

**Cheapest hacks.**
- **Old exploits.** Rations "none" with 1 food, and starving after the streak, were closed in the metric. Φ uses the same predicate, so it inherits both fixes.
- **Streak oscillation.** Build the streak to 2, break it, rebuild it. This nets to zero under PBRS.
- **Half rations.** Eat little so the stock covers the meal. This stays legal because the metric allows it.

Recommendation: move the `ok` predicate (`score.py:72-73`) into a small helper so the shaping imports it instead of copying it.

### Siege (`siege_defense`, 12 months, attack in month 3)

**Design.** Once `siege_defeated` has happened and `lord_died` has not, Φ = the verifier's `siege_defense(prefix)` value, which is (budget − defeat tick) / 800. Before that, Φ = ((budget − tick) / 800) × (killed / `siege_arrived.attackers`), where killed = attackers − live enemy units in `state()["units"]` (owner ≥ 2). Before arrival, Φ = 0. If `lord_died`, Φ = 0, permanently.

Monthly records are too coarse here, because the fight lasts weeks. Compute Φ from `state()` at each step.

**Optional pre-arrival term.** Add 0.25 × min(army, 28) / 28, rewarding a garrison raised in months 1-2.

**Cheapest hack.** Kill attackers slowly, or not at all, while racking up the kill fraction. This fails because the (budget − tick) factor shrinks every step and the kills telescope. Putting the lord in the line to speed up kills fails too: `lord_died` sends Φ to 0 and pays back everything.

### Skirmish (`skirmish_score`, up to 18 months)

**Design.** Φ = `sk_formula` applied to the latest `month_end.game_score` (gold_earned − market_sales, building_points, kill_points, lord_kills, months), which equals `skirmish_score(prefix)` (`score.py:126`). Multiply it by (1 + 0.25 × (1 − Rat lord hp / 150000)), read from `state()["enemy"]["lords"]`, as a forecast of the 1.25× lord-kill bonus, because month records do not have the skirmish lord's hp. If `lord_died`, Φ = 0.

**Cheapest hack.** This is a metric problem that shaping cannot fix. The metric pays 100 × building points and the Rat rebuilds, so a raze loop that never kills the lord is likely a strong policy (the last review round flagged this). Dense shaping makes that loop easier to discover. Market pumping is blocked by subtracting market sales. Decide the target before training: either accept "score" as the objective, or train on a versioned metric that caps building points or requires `won` (`score.py:240` already reports `won`).

### Built-in missions

**trail-1 and trail-3 (paused).** Φ = Σ over enemy lords of (1 − `enemy_lord_hp` / 150000) / the number of enemy lords, with the reward being `mission_outcome` (1 for a win) or `mission_months_left`. Use `state()["enemy"]["lords"]` per step. The month-record `enemy_lord_hp` works as a check. If `lord_died`, Φ = 0, which matters for trail-3, where the game plays on after your lord dies.

**Cheapest hack.** If lords regenerate hp, a raw "damage dealt" reward could be farmed by wounding and retreating. PBRS on hp level cannot be farmed that way.

**trail-1-rt.** Out of scope for `rl_env`. In real time `advance` only waits and the policy's inference time becomes game time, so `step` has no fixed semantics. An episode is also about 1 hour at 172 months. Train paused trail-1, and evaluate in real time.

## Validation (using what exists)

1. **Offline first, with no game time.** Φ is a pure function of `month_end` records, events and per-step `state()` snapshots. So apply it to logs you already have: the calibration runs (nop, naive, oracle) and the `reproduce.sh` baselines. Check two things:
   - **Bookkeeping:** at γ = 1, the sum of the shaped stream equals `score.py`'s reward for every log.
   - **Ordering:** Φ ranks oracle ≥ naive ≥ nop at every month from month 3 onward.
   One caveat: every calibration file holds 5 identical seed-1 runs, so this is a single instance. Use `seed_sweep.json`'s seeds 2-5 for food and add a similar sweep for the other tasks.
2. **Predictive power.** Run about 40 episodes, which takes about 20-30 minutes at 2 workers. Use random game seeds and a mixed policy population: ε-perturbed oracle and naive policies, random tax schedules, random build orders. Report Spearman ρ(Φ at month k, final score) for each k, and compare it with the naive alternative, the cumulative raw counter. Accept a Φ when ρ ≥ 0.7 by mid-horizon and it beats the counter.
3. **Hack bots.** Script the cheapest hack for each task: the tax spike, the delivery spike, streak oscillation, the slow siege, the raze loop. Check that their discounted shaped return, at the trainer's γ, ranks below the oracle's. At γ = 1 this holds by construction. At γ < 1 it is the real test.
4. **Learning A/B, last and only on one task.** The test has to use a learner that uses per-step credit, such as PPO with GAE or anything bootstrapped. **Black-box search (CEM, `climb.py`-style hill-climbing) sees identical returns with shaping on and off, because at γ = 1 the shaped return equals the score.** So it cannot show any benefit. Use the same episode budget for both arms (200 episodes take about 1.5-3 hours), 3 learner seeds, and evaluate on held-out game seeds.

Determinism helps throughout. Month records do not depend on how a policy splits its advances (`real_smoke.py months`), so a Φ computed from month records cannot be gamed by choosing the step size.

## Granularity and the API

- **Econ tasks** (food, tax, crisis): Φ changes only when a month closes. Steps of 200-800 ticks are fine, and the shaped reward is non-zero only on steps that close a month.
- **Siege, skirmish, missions**: compute Φ per step from `state()`. Keep the decision interval fixed at about 100-200 ticks.
- **Discount by game time, not by step count**: use γ^(ticks/800) in F. Otherwise a policy that picks its own `ticks` picks its own discount, and the invariance only holds in the SMDP sense with matching discounts.
- **API**: `CrusaderEnv(task, shaping=False)` keeps today's behaviour, so `bench` and throughput numbers stay unchanged. With `shaping=True`, `reward` is the shaped value (what trainers read), plus:
  - `info["potential"]` = Φ(s′);
  - `info["score"]` = the verifier number, set only on the terminal step, and the only number comparable to the benchmark;
  - `info["months"]` as now.
- **Strict separation**: shaping lives in `tools/`. It never writes to the signed log, `details.json` or `reward.json`. Benchmark results come only from `score.py` on the signed log. Nothing reported as a benchmark result may be derived from `env.step` rewards.

## Code sketch (`tools/shaping.py`, about 60 lines, plus 8 lines in `rl_env.py`)

```python
"""Potential-based shaping for tools/rl_env.py. phi(exp, events, s) -> projected score; never used for benchmark results."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "verifier"))
import score as V  # noqa: E402

TPM, LORD_HP = 800, 150000


def _split(events):
    months = [e for e in events if e["type"] == "month_end"]
    firsts = {}
    for e in events:
        firsts.setdefault(e["type"], e)
    return months, firsts


def _projected_mean(months, p, value):
    w = [m for m in months if p["first"] <= m["month"] <= p["last"]]
    n = p["last"] - p["first"] + 1
    return (sum(map(value, w)) + (n - len(w)) * value(months[-1])) / n


def food(exp, months, firsts, s):
    p = {"first": 13, "last": 36, **exp["params"]}
    return _projected_mean(months, p, lambda m: m["food_produced"]) if months else 0.0


def tax(exp, months, firsts, s):
    p = {"floor": 50, **exp["params"]}
    if not months or any(m["popularity"] < p["floor"] for m in months if m["month"] >= p["first"]):
        return 0.0
    if months[-1]["month"] < p["first"]:  # ponytail: +4-tax forecast from facts.md's curve; refit if the save changes
        return 0.8 * months[-1]["population"] * min(1.0, months[-1]["popularity"] / 100)
    return max(0.0, _projected_mean(months, p, lambda m: m["tax_receipts"] - m["bribes_paid"]))


def crisis(exp, months, firsts, s):
    p = {"hold": 3, "popularity": 50, **exp["params"]}
    raw, gate = V.crisis_months_stable(months, firsts, None, p)
    if raw > 0 or not gate:  # recovered (verifier's own number), or recovered and then failed (0 for good)
        return raw if gate else 0.0
    streak = 0
    for m in months:
        streak = streak + 1 if V_ok(m, p) else 0
    if not months:
        return 0.0
    m = months[-1]
    q = min(1, m["popularity"] / p["popularity"]) * (m["rations"] != "none") * min(1, m["food_stock"] / max(m["food_eaten"], 1))
    return max(0, p["months"] - (m["month"] + p["hold"] - streak)) * q


def V_ok(m, p):  # move to verifier/score.py as crisis_month_ok and import it from there
    return m["popularity"] >= p["popularity"] and m.get("rations") != "none" and m["food_stock"] >= max(m["food_eaten"], 1)


def siege(exp, months, firsts, s):
    start = {"tick_budget": s["tick"] + s["ticks_left"]}
    if firsts.get("lord_died"):
        return 0.0
    if firsts.get("siege_defeated"):
        return V.siege_defense(months, firsts, start, exp["params"])[0]
    arrived = firsts.get("siege_arrived")
    if not arrived:
        return 0.0
    alive = sum(1 for u in s["units"] if u["owner"] >= 2)
    return s["ticks_left"] / TPM * (1 - alive / arrived["attackers"])


def skirmish(exp, months, firsts, s):
    if firsts.get("lord_died") or not months:
        return 0.0
    hp = min((l.get("hp", 0) for l in s["enemy"]["lords"]), default=0)
    return V.skirmish_score(months, firsts, None, {})[0] * (1 + 0.25 * (1 - hp / LORD_HP))


def mission(exp, months, firsts, s):
    lords = s.get("enemy", {}).get("lords", [])
    if firsts.get("lord_died") or not lords:
        return 0.0
    return sum(1 - l.get("hp", 0) / LORD_HP for l in lords) / len(lords)


PHI = {"mean_food_13_36": food, "net_tax_floor": tax, "crisis_months_stable": crisis, "siege_defense": siege,
       "skirmish_score": skirmish, "mission_outcome": mission, "mission_months_left": mission}


def phi(exp, events, s):
    months, firsts = _split(events)
    return 0.0 if s["game_over"] and s["game_over"] != "match won" else PHI[exp["metric"]](exp, months, firsts, s)
```

In `rl_env.py`, store `self.phi = 0.0` in `reset` and then, in `step` (around lines 53-56):

```python
        events = self.sdk.events()
        if self.shaping:
            phi = 0.0 if done else shaping.phi(self.exp, events, s)
            reward += self.gamma ** (ticks_run / 800) * phi - self.phi
            self.phi = phi
        info = {"months": months, "errors": errors, "potential": self.phi, **({"score": base} if done else {})}
```

Here `base` is `_final_reward()`, and `ticks_run` is the tick difference over the step. The self-check is one assert in `_episode`: at γ = 1, the sum of the rewards equals `info["score"]` on the terminal step. That check is cheap, and it catches every bookkeeping slip. (This is a sketch, not run.)

## Critical issues with the idea and with what exists

1. **Default resets give a single, memorizable episode.** `reset(seed=None)` passes no `SEED`, so `server.py:49` uses the scenario's `"seed": 1`. Every default episode is therefore identical, and a policy can memorize an open-loop script. Shaping only speeds up that memorization. Sample seeds per episode and keep a held-out set; otherwise no RL result means anything.
2. **Shaping does not fix the metric.** It makes the existing objective easier to optimize, including its loopholes. In the skirmish, the raze loop becomes easier to find. Settle the skirmish target (score or win) before training on it.
3. **The `starvation` event is documented but does not exist on the real game** (`server.py:170`, `docs/README.md:25`). Agents, and any trainer, that wait for it will never see it. Fix the docs or emit it from `_close_month` when `food_stock == 0` and `rations != "none"`.
4. **Step size and discounting.** `step(ticks=...)` lets the policy choose the step length. If the trainer's γ is per step, the policy also chooses its discount, so PBRS invariance holds only if F discounts by game time. Either fix the decision interval or use γ^(ticks/800).
5. **Validating with black-box search shows nothing.** At γ = 1 the shaped return equals the score, so CEM and hill-climbing (`climb.py`) cannot see a difference. Only a learner that uses per-step credit can show a benefit.
6. **Throughput limits RL more than reward density does.** At 74-137 episodes an hour, 10⁴ episodes take 3-6 days on the droplet. Shaping improves credit per episode, not the number of episodes. Realistic RL here means few-episode LLM-policy fine-tuning, or a fleet of machines. In-process reset is still the biggest lever, as the last review said.
7. **Minor issues in `rl_env._final_reward` (lines 58-68).**
   - It builds `firsts` without the verifier's `tick <= tick_budget` filter.
   - It never calls `check_complete`, so a partial log scores here where `score.py` would reject it.
   - It reads the log with the smoke key and does not check the HMAC chain.
   None of this matters for training, but `info["score"]` should go through `score.score()` itself, so that "the verifier's number" really is the verifier's number.
