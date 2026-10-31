# Real-time mode: advice (Opus)

## Recommendation
Keep real time as a secondary demo track until two things are true: you know why the reference bot loses, and a
real-time bot that acts with almost no delay wins most runs. Paused stays the headline mode.

The key fact is the bot loss, not the Codex loss. `tasks-dev/trail-1/solution/solve.py` acts every 200 ticks (about
5 s), so thinking time costs it almost nothing, and it still loses. Real time is changing the game itself, not just
punishing slow thinking. Memory already names a likely cause: real-time-paced timed flags (flag 20 freezes the weekly
tax and popularity update; `.ultragoal/memory/failures.md`). Until this is explained, a real-time score mixes "slow
model" with "different economy rules".

Codex's one trial says little about latency. It used about 5 of its 60 minutes and lost on strategy: gold gone by
month 4, its lord sent in to die.

## Short answers
**1. Keep it? What does it measure?** Yes, as a second track. It measures whether a model writes a control loop
quickly and supervises it. FLE agents also act by writing programs, but its game waits for them
([FLE](https://arxiv.org/abs/2503.09617)). The latency confound is real. VideoGameBench added a Lite version that
pauses during inference, and models still mostly failed ([VideoGameBench](https://www.emergentmind.com/papers/2505.18134)).
Real-Time Reasoning Gym counts time in tokens so hardware and API speed drop out
([Wen et al.](https://arxiv.org/abs/2511.04898)). Counting real inference time is defensible because deployed agents
pay it. Report each model's paused score, real-time score and seconds per command side by side, never blended.

**2. Proving it winnable.** A state-driven scripted bot ("army ≥ N", "enemy lord exposed", not fixed ticks) must win
at least 4 of 5 runs at speed 40 on a quiet droplet. A win at a slower speed proves nothing about speed 40. A human
run through the viewer is a nice reference but not needed.

**3. Non-determinism.** The headline is win rate with a Wilson 95% interval. At 5 trials, 0/5 means 0–43% and 5/5
means 57–100%, so claim only gaps like 0/5 against 4/5. Also report the median months left among wins. Log ticks per
second in every run and reject runs outside 30–45 (`tools/rt_check.py` measures this), so CPU steal can't pass for
skill. Log per-call wall time; don't correct for it. ALE's sticky actions show that random evaluation is fine when
reported over repeated runs ([Machado et al.](https://arxiv.org/abs/1709.06009)).

**4. Score, speed, budget, instruction.** Keep months left. With 172 months it is nearly win rate times 160: a
month-5 win scores 167 and a month-18 win 154. Don't credit damage to the enemy lord; Codex's losing assassin
chip-damage loop is exactly what it would reward. Use damage as a diagnostic only. The unused budget is fast-forwarded,
but the 4500 s agent timeout lets a stuck agent hold the droplet over an hour. Cut the budget to about 48 months
(about 17 minutes, still 2.5 times the paused win month) and lower the timeout to match. `task.toml` still says
"24-month horizon".

**5. Smallest next experiment.** See below.

## Top 3 risks
1. **Real time changes the rules, not just the clock.** Timed flags follow wall time, so the economy freezes
   depending on when frames land. *Mitigation:* diff month records (gold, popularity, army, flag 20) between paused
   and real-time bot runs. If flag 20 is the cause, add the virtual timeGetTime clock from failures.md, then rerun the
   15/15 paused reproduce check.
2. **Noise decides the ranking.** *Mitigation:* Wilson intervals, at least 5 trials per model, the ticks-per-second
   gate, one trial at a time, no ranking from fewer trials.
3. **It ranks API speed and the harness, not the model.** *Mitigation:* one harness for every model, per-call latency
   and time to first command in the log, and real time shown as a gap next to paused, never in place of it.

## Next experiment (about 4–5 droplet hours)
1. **Diagnosis (1.5 h).** Run the reference bot 3 times in real time and once paused. Find the first month the
   records differ (around month 5). Check flag 20 and whether the weekly update ran.
2. **Winnability (1.5 h).** Fix the cause or write a state-driven real-time bot; run it 5 times at speed 40.
3. **Model (2.5 h, only if step 2 passes).** 5 Codex trials on a 48-month budget.

**What would change the plan:**
- Bot wins fewer than 4 of 5 after a fix: shelve real time, or move to speed 20 and say so.
- Bot wins 4 or more of 5 and Codex wins none: real time measures something paused doesn't. Keep the second track
  and add a model.
- Codex matches its paused result: real time adds cost without signal. Keep it as a viewer demo.
