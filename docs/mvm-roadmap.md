# Head-to-head roadmap (adopted 2026-11-12)

Adopted by the user after an outside review (Fable 5.2) of the whole project: the harness is built and the full 1v1
game works for both seats (program `mvm-full-game-program`, `docs/mvm-full-game-program.md`), but no model comparison
is yet defensible (every pairing is one seed, 2-4 games). Three milestones, in order:

| # | Milestone | Done when |
|---|---|---|
| R1 | Close and freeze | one paused-turn snapshot (no more live reads), a determinism soak test passing 3 of 3, the enemy-walls view fixed, a draw-at-cap scenario for R2, per-match model settings recorded, one tagged image on `crusader-bench-pml`, small cleanup |
| R2 | One real result (done 2026-11-14: not separated; R2b re-run after harness fixes: still not separated; see R2 and R2b status) | Haiku 5.5 vs GPT-6 Luna, ~20 side-swapped pairs on `mvm-ltn-v4` (draw at the tick cap), plus ~5 pairs of each model against the scripted anchors, analysis declared in advance (the pair is the unit); the ratings separate them or the doc says they do not at that size |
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

## R2 brief: mvm-result

Written by the manager after R1 (`.ultragoal/goals/archive/mvm-freeze.md`, PASS). Start from R1's results section in
`docs/mvm-ratings.md`, `docs/mvm-match-reports.md` (telemetry, reports, `tools/mvm_report.py`), `tools/mvm_rating.py`
and `tools/mvm_league.py`.

**Step 0, before any LLM spend: fix the order-acceptance bug R1 found.** The bridge treats a mercenary post queued
earlier in the same turn as smaller than the area the game blocks, so a later build there is reported "accepted" and the
game then drops it: a model is told an order worked when it did not (`docs/mvm-ratings.md`, R1, the llm4 known
difference). Make the bridge's footprint for every building queued in the turn match the area the game blocks; prove
it live with a counterfactual; the soak test (`scripts/offline-checks.sh` and the R1 soak) and the guard still pass.
Fixing bridge determinism and acceptance bugs with the guard passing is pre-authorized.

**The analysis, declared before playing (do not change it after seeing results):**
- Scenario `mvm-ltn-v4` (Love Thy Neighbour, full 1v1 command set, a match with no lord killed by the tick cap is a
  draw). Models: Haiku 5.5 (`anthropic/claude-haiku-5.5`) and GPT-6 Luna (`openai/gpt-6-luna`), temperature 0 as R1 set,
  the R1 game reference version recorded per match.
- Head-to-head: seeds 1-20, one side-swapped pair per seed (40 games). The pair is the unit. Pair score = Luna's wins
  minus Haiku's wins in the pair (-2..2; a draw counts 0).
- Primary test: two-sided sign test over pairs with a non-zero score, alpha 0.05; also the mean pair score with a 95%
  bootstrap interval (resampling pairs, 10,000 resamples, seed 1). State the conclusion in one sentence either way,
  including "not separated at this sample size" if so.
- Secondary: each model against the three scripted anchors `rush`, `castle2` and `assault`, seeds 1-3, side-swapped
  (36 games); a Bradley-Terry fit over every R2 game (draws as half a win) with bootstrap intervals anchored on
  `castle2`. Report the draw rate, lord kills, how many games ended at the cap, and a seat effect.
- Order of play: the 20 head-to-head pairs first, then the anchors. If the budget runs out, report on what finished
  and say so.

**Budget and running:** LLM spend at most $33 in this goal (`MVM_LLM_BUDGET_USD` on every run; the user's total cap is
$50 and about $15.2 is spent; F3 measured about $0.53 per Haiku-vs-Luna game, about $0.40 Haiku and $0.13 Luna). Play
on `crusader-bench-pml` (`BENCH_HOST=crusader-bench-pml`) with `--jobs 4`, traces on (`MVM_LLM_TRACE`), the OpenRouter
key only through `scripts/with-or-key.sh`. Every match: signed log verified and a strict replay with telemetry
(`REPLAY-SAME`); films on demand only (film the most interesting 2-3 games).

**Deliver:** the result section in `docs/mvm-ratings.md` (tables, the primary test, the intervals, the anchors fit), the
per-match reports built with `tools/mvm_report.py`, the analysis script committed with an offline check, docs and
memory. R3 (the why page) is the next goal, not this one.

Prime workers implement (one worker named `mvm-result`); Claude reviews every diff and runs every live check and LLM
run. Never use the droplet `crusader-bench`; never touch containers `sc`, `peek8`, `g5walls`.

### R2 status (2026-11-14): done
Haiku 5.5 vs GPT-6 Luna on `mvm-ltn-v4`, image `crusader-base:r3`: **not separated at this sample size.** The
head-to-head stopped under the amended stop rule (first 5 pairs, 10 games, all draws at the tick cap); against the
anchors both models rate at castle2's level (Haiku 998, Luna 988, castle2 1000), below rush (1251) and assault (1210).
46 games, $14.51. Details in docs/mvm-ratings.md "R2". Next: R3 (why page).

### R2 status (2026-11-13)
Step 0 done and merged. Paused before play: the shared OpenRouter key hit its $50 monthly limit (the user will raise
it). Declared analysis amended before any head-to-head game (dated in the goal's journal): the anchor games first,
and stop the head-to-head if its first 5 pairs are all draws. Play on image `crusader-base:r3` (the referee fix the
anchor ladder found). The anchor ladder (docs/mvm-ratings.md) confirms the anchors give a consistent order and shows a
75% seat-1 effect on `mvm-ltn-v4`.

## R2b brief: mvm-truth (harness fixes, then re-run R2)

### R2b status (2026-11-14): done, pending sign-off
Harness fixes merged and live-checked on image `crusader-base:r4` (guard 24/24, soak 3/3); R2 re-run as declared:
**still not separated.** The first 5 head-to-head pairs held one decisive game (Luna's rush), so the full head-to-head
ran until the $19 budget stopped it at 9 complete pairs (one non-zero pair, sign test p = 1.0). Both models now win
some anchor games (BT: Haiku 1050, Luna 1050, castle2 1000, assault 1136, rush 1263). Haiku's food-buy loop and Luna's
empty or broken replies are gone; ranged units ordered to attack from beyond 54 tiles now walk (the UI's rule, mvm
only). Spend $19.0052 ($0.0052 over: four parallel games each passed the per-call guard). Details in
docs/mvm-ratings.md "R2b". Next: R3 (why page) on R2b's games.

Written by the manager after R2 (`.ultragoal/goals/archive/mvm-result.md`, PASS: not separated) and the "Why R2 drew"
analysis in `docs/mvm-ratings.md` (scripts `tools/r2why/`, data `logs/r2data/` locally; copy it to the droplet or
recompute from the droplet's run folders `logs/mvm-league/r2-h2h`, `r2-anchors`, `logs/telemetry/r2`). User decision
2026-11-14: "Do all of these, use prime workers".

Fix, each with a live check and a counterfactual on `crusader-bench-pml`, guard and soak passing at the end:
1. **Ranged attack orders.** Find out live whether the game itself leaves ranged units standing when ordered to attack
   an out-of-range unit, by comparing the bridge's attack command with what the game's own UI sends for the same click
   (the UI-tap recorder and `docs/re-findings-units.md`). If the bridge differs, fix it to send what the UI sends. If the
   game behaves this way for a human too, keep the game's behaviour and state it plainly in the reference and the
   `attack` tool's description (ranged units must be moved into range first). Measure with `tools/r2why/ranged_vs_melee.py`
   on fresh scripted games.
2. **Food buys without a granary** are refused at submission with a clear message (the game cannot store them), like
   other refusals; and every accepted trade is checked after the turn runs (delivered and charged) and reported as
   refused if the game did nothing, the same pattern as the build check from R2 step 0.
3. **The reference states the scenario's real cap rule**, generated from the scenario (draw at the cap when
   `draw_at_cap` is set, the score rule otherwise); its version and hash change and are recorded per match.
4. **State and tool results:** show goods at 0 in the state summary (at least food, weapons, wood, stone, gold); raise
   the 6,000-character cut on tool results (or page them) so `state` and `events` arrive whole; raise the reply limit
   (max_tokens) so replies are not cut; fix `building_info`'s "No access to keep" on working mercenary posts and
   barracks (find what the game's panel really says).
5. **Checks:** offline checks; a one-game LLM smoke per model (under $1) showing no truncated replies, zero stocks
   shown and the new reference version; guard 24/24; soak 3/3; tag the new image `crusader-base:r4`.

Then **re-run R2 as declared** (same analysis, same amendments: anchors first, then the head-to-head with the
5-all-draw-pairs stop rule) on r4, as a new run (`r2b-anchors`, `r2b-h2h`), budget at most $19 in all (the user's $50
total cap; about $29.7 spent). Verify, replay strictly with telemetry, reports, the declared analysis, and rerun
`tools/r2why/` on the new data to show which causes are gone. Write the result next to R2's in `docs/mvm-ratings.md`.

Prime workers implement (`prime-agent:prime-worker`, one worker named `mvm-truth`); Claude reviews every diff and runs
every live check and LLM run. Never the droplet `crusader-bench`; never containers `sc`, `peek8`, `g5walls`. Determinism
fixes are pre-authorized when the guard passes; these acceptance and reference changes were approved by the user.

## R2c brief: mvm-peace (same two models under two rules)

### R2c status (2026-11-15): done, pending sign-off
On `mvm-ltn-v4` Sol beats Luna 16/2/0 over 9 side-swapped pairs (sign test p = 0.0039, BT Sol 1446 vs Luna 1000), no
lost turns. New frozen scenario `mvm-ltn-peace-v4` (image `crusader-base:r5`, guard 24/24; scripted rush vs castle2:
no attack landed during peace, draw at the cap). Behaviour measure declared and committed before the first peace game
(`docs/mvm-behaviour-measure.md`), validated on castle2 (enclosed) and rush (open) after fixing a row-stagger bug in
replay telemetry. `cdx-peace`: the first 3 pairs were all draws, so the stop rule ended it; not separated. Peace grew
both economies and moved every accepted attack order past tick 4,800 (one
was tried and refused), but no keep was enclosed in any game under either rule:
"economy, then attack" appeared, "economy and defence, then attack" did not. Units in range still fight during peace
(the rule refuses orders only). Details in docs/mvm-ratings.md "R2c". Next: R3 (why page).

Adopted 2026-11-15 on Fable 5.2's advice after the Codex head-to-head on `mvm-ltn-v4` (gpt-6.1-sol 6 lord kills, 2 draws,
Luna 0 after 8 games). In those games both models build one small opening economy, attack from about tick 400-2,000,
then spend nearly every turn re-issuing move/attack orders; nobody encloses a keep (5 wall pieces and 2 towers in 8
games). The v4 rules pay for that rush (draw at cap, 2,088 starting gold, cheap mercenaries, unwalled keep). So: keep v4
unchanged as the rush scenario, and test whether the same models build first when a rule makes it worthwhile. The
reference stays neutral: no strategy advice in the reference, the turn view or the harness.

All games run through the Codex relay (`docs/mvm-ratings.md`, "Testing the LLM seat with Codex"; $0 OpenRouter) with
retries on (`MVM_LLM_RETRIES=3`, `MVM_LLM_HTTP_TIMEOUT=300`, `CODEX_RELAY_TIMEOUT=280`), on crusader-bench-pml, image
crusader-base:r4. The relay runs on the Mac (only it has the Codex login) behind a reconnecting reverse tunnel; if it is
down, restart it as documented, never on the droplet.

1. Finish the v4 Codex head-to-head as declared (run `cdx-h2h`, schedules `codex-h2h-first5` then `codex-h2h`, seeds
   1-9, launched by `logs/cdx/league.sh` on the droplet; it is running, do not restart finished games). Then: `LOGS
   VERIFIED` for every game, strict replay (`REPLAY-SAME`) with telemetry for every game, `LOST TURN` count per match
   (a game with lost turns > 5% of a seat's turns is reported and excluded), pair scores, a sign test over pairs, and
   the anchor-free rating of the two. The first run (`cdx-h2h-aborted1`, 113 lost turns) stays set aside.
2. New frozen scenario `mvm-ltn-peace-v4`: `mvm-ltn-peace-v3` plus `draw_at_cap` (peace 4,800 ticks, cap 14,400, equal
   start, siege economy). v3 decides by score at the cap, which Luna farmed with gardens; v4 counts no lord kill by the
   cap as a draw. Register it wherever frozen scenarios are checked, check the generated reference states both the peace
   rule and the draw rule, and run one scripted game (e.g. rush vs castle2) that shows no attack lands during peace and
   the cap result is a draw.
3. Declare before the first peace game (committed): a behaviour measure per seat at tick 4,800 (end of peace) and at the
   end: population, building count by category (economy, military, defence), wall tiles, and whether the keep is
   enclosed (define enclosure precisely, e.g. no walkable path from outside the keep compound to the keep tiles, and
   check it against a scripted castle2 game, which must read as enclosed, and a rush game, which must not). Apply the
   same measure to the v4 games.
4. Peace head-to-head, gpt-6.1-sol vs gpt-6-luna on `mvm-ltn-peace-v4`, seeds 1-5, both seat orders (10 games), run
   `cdx-peace`, after `cdx-h2h` has finished (never more than 5 games on the droplet; Codex at `--jobs 2`). Stop rule:
   stop after 3 pairs if all 6 games are draws; stop any time a game loses more than 5% of a seat's turns, and fix the
   cause before going on. Then verify, replay, rate, and measure as in 1 and 3.
5. Write the comparison into `docs/mvm-ratings.md` next to R2b: per rule, who won, what each side built by tick 4,800
   and by the end, when each first attacked, wall tiles and enclosure, unspent gold, lost turns. State plainly whether
   "economy and defence, then attack" appeared. This is the data for R3's why page (R3 itself is not part of this goal).

Not in this goal: reference or prompt changes, harness changes to the turn view (Fable's "neutral economy lines" idea
is a later harness version), more models, OpenRouter spend, R3's page.

## R3 brief: mvm-why (the why page, on R2c's runs)

Adopted 2026-11-15. R3's "done when" (top table) was written for R2's matches. R2 and R2b were not separated, so the
page is built on R2c instead: the same two models (GPT-6.1 Sol, GPT-6 Luna, via Codex) under two rules, `mvm-ltn-v4`
(run `cdx-h2h`, 18 games, Sol 16/2/0) and `mvm-ltn-peace-v4` (run `cdx-peace`, 6 games, all draws). R2b's games may be
cited for contrast, not required. Fable 5.2 is the advisor: consult it (a subagent on model fable, read-only, given the
data and drafts, never secrets) at three points: (a) choosing the reasons and the evidence each needs, before
building; (b) on the first full draft of the page; (c) a last read before the verifier. Record each consultation and
what changed because of it in the goal's Decision journal.

1. One self-contained HTML page, generated by a committed script from the run data (signed logs, traces, telemetry,
   `results.jsonl`, `mvm_behaviour` output), never hand-edited, so it can be rebuilt after any future run. It answers
   two questions: why Sol beats Luna on v4, and why the peace rule produced draws and no enclosed keep. For each, at
   least three quantified reasons; every number on the page is recomputed by the script, and every reason links to
   the match reports (`tools/mvm_report.py`) of the games that show it, at the moment that shows it where the report
   supports that.
2. A "how a game goes" section per rule: a typical decisive v4 game and a typical peace game as a timeline (economy,
   army, first attack, first damage, lord hp, end), drawn from telemetry, with the models' own turn notes quoted at the
   key moments (short quotes, from the traces).
3. Honest limits on the page: game counts, seeds, the stop rule, Codex's own agent prompt around every call, the
   peace rule refusing orders only (units in range still fight), lost turns (none), what was not measured.
4. A check: a script mode that recomputes every number on the page and fails if any differs from the data, and an
   offline check over a small fixture. Match reports for all 24 games are generated and linked (they live under logs/,
   not committed; the page links by relative path and the docs say how to rebuild them).
5. Docs: how to rebuild the page; the R3 status in this roadmap; a short pointer from `docs/mvm-ratings.md` R2c.

Not in this goal: new games, model or OpenRouter spend, reference or harness changes, publishing anywhere outside the
repo (the user decides on sharing).

### R3 status (2026-11-15): built, pending sign-off
`tools/mvm_why.py` builds the why page from R2c's run data (`reports`, `build`, `check`); reasons were declared first in
[mvm-why.md](mvm-why.md) (8 reasons, after advisor consult (a)), and the page states each with a computed verdict
against its declared falsifier. On the real data (crusader-bench-pml, `logs/why/mvm-why.html`, 24 reports in
`logs/why/reports/`): `WHY-CHECK PASS` with 445 numbers recomputed and 0 mismatched, 99 report links at their moments,
both typical-game timelines picked by rule, 7/7 limits, and a rebuild is byte-identical. All 8 declared reasons are
not falsified; where a reason's own numbers weaken it the page says so ("Against:" lines: v4 wins without horse
archers ended sooner, peace recruits per game rose for both models), and the declared draws context line is
shown as not holding (1 of the 2 draws is among Luna's two largest tick-4,800 populations). In short: on v4 Sol spends
its gold on assassins and horse archers at once and fights at Luna's keep, where Luna's lord is hit (17 of 18 games
within 30 units of its keep), runs and mostly dies in the open (13 of 16 deaths); under peace both models bought goods and ranged armies that died in the field, and Sol's 7 accepted wall
orders never formed a ring. The behaviour measure's wall tiles also count stockpile
tiles (same telemetry layer), which only biases toward "enclosed", so R2c's "no keep enclosed" stands. Rebuild steps are in mvm-why.md; reports and the page stay under `logs/`.

## R3b brief: mvm-why-plain (the why page, rewritten for people)

Adopted 2026-11-15. R3's page is correct and checked (445 numbers recomputed, 0 mismatches) but reads like a stats
dump: verdicts such as "Not falsified by the declared matching test", long runs of raw "metric median 2210.0 ;" text and
dozens of bare links per reason. The user wants it in simplified technical English, more detailed, with a real
presentation of what the agents are doing. Same data, same checks, new presentation. Fable 5.2 advises (a subagent on
model fable, read-only, never secrets) on (a) the outline before building, (b) the first full draft, (c) a last read
before the verifier; record each consult and what changed in the goal's Decision journal.

1. Audience: a technical reader who has never seen this project. Short sentences, plain words, every term defined on
   first use (tick, seat, pair, lord, peace rule, mercenary, enclosed keep). Numbers rounded for reading, exact values
   on hover or in a table. Verdicts in words: "Holds", "Partly holds", "Does not hold", with one sentence on why.
2. Structure:
   - **Summary**: what was run (two models, two rules, game counts, how a game is won), the headline result, and the
     one-paragraph answer to each question.
   - **How an agent plays a turn**: a diagram of the turn loop (the game pauses, the model sees a summary, calls tools,
     queues up to 12 orders, the game runs 200 ticks), the tools it has, and one real turn from a trace shown in full
     (what it saw, which tools it called, the result, the note it left itself).
   - **What each model actually does**: per model and rule, charts over game time (median with range across games) of
     gold, army size and population; when it builds economy, military and defence, recruits and first attacks; its
     order mix; where its units die (home, field, enemy keep), drawn on the map where telemetry allows.
   - **Two typical games told as stories**: one v4, one peace, chosen by R3's declared rule, as a timeline of key
     moments with the models' own notes quoted and links into the match report at each moment.
   - **The reasons**: per question, each declared reason as a short claim, what was measured, the key numbers in a
     sentence and a small chart, the verdict, and the evidence against. Evidence links collapsed by default (the three
     clearest games first, "show all" for the rest).
   - **Limits**: as in R3, in plain words.
3. Same rules as R3: generated by the committed script from the run data, never hand-edited; every number and every
   chart's data recomputed by the check mode (extend it to the new charts); byte-identical rebuild; tamper test; the
   offline fixture check updated; the declared reasons in `docs/mvm-why.md` unchanged (wording may be simplified only
   on the page, the claim may not change). Charts follow good practice: one y-axis, a legend for two or more series,
   identity never by colour alone, readable in light and dark mode, a table view. Browser check on desktop and a
   390 px phone width with no console errors.
4. Docs: how to rebuild; R3b status here.

Not in this goal: new games, model or OpenRouter spend (Fable advisor calls excepted), harness or reference changes,
publishing outside the repo (the user decides).

### R3b status (2026-11-16): built, pending sign-off
`tools/mvm_why.py build` now writes the plain-language why page from the same data. The presentation rules were declared in
[mvm-why.md](mvm-why.md) "R3b presentation rules" before the build code changed, and the declared reasons are
unchanged. The sections are Summary, the turn loop with one real turn shown in full (Sol, cdx-h2h-s7-luna-p1, turn
14, tick 1,577), two typical games as stories, what each model does, the 8 reasons and the limits. The charts cover
gold, army and population over time; first build, recruit and attack timing; order mix; death maps per seat
arrangement; and one chart per reason. Every chart has an embedded data block and a table view, and the verdicts are
Holds, Partly holds or Does not hold. Each comes with one sentence naming the test behind it, plus the margin where the
test has a threshold.

On the real data (crusader-bench-pml, `logs/why/mvm-why.html`):
- `WHY-CHECK PASS`: 715 numbers recomputed with 0 mismatched, 34 charts checked with 0 mismatched, and chart lint 34 of 34.
- TURN 10 of 10 pieces verified; TERMS 7 of 7; VERDICTS 8 of 8; SECTIONS 6 of 6.
- Prose: mean sentence 8.7 words, longest 24.
- The rebuild is byte-identical, and `--tamper-number --tamper-digit --tamper-chart` gives `TAMPER-CAUGHT 3/3`.

Browser check on a local copy, in light and dark mode at 1280 px and 390 px:
- no horizontal page scroll at 390 px;
- smallest chart text 16 px at 390 px (wide charts scroll inside their own frame);
- minimum contrast 6.09 in light mode and 10.16 in dark mode;
- 0 console errors and 0 outside requests;
- hover shows exact values, and "Show all" reveals the hidden links.

Fable 5.2 advised three times: on the outline, the first draft and the final read.

Backlog:
- Use one y-scale for Sol and Luna's over-time charts so they can be compared.
- Use one x-scale for the order-mix charts.
- Redraw the 1.2 and 1.4 stacked bars with fill and hatch.
- Label the 1.1 dot-plot rows with match ids.
- Hint that wide charts scroll sideways at phone width.

## R4 brief: mvm-standard (a longer game, economy facts in the turn view, then Fable)

Adopted 2026-11-15. In R2c's peace games both models built more economy but no lord died in the 9,600 ticks after
peace, and no keep was enclosed. Two of Fable 5.2's open suggestions address that: a longer "standard" format (the
2026-11-09 recommendations: about 6 months of peace, 3,000 gold, a 30-month cap) and neutral economy facts in the turn
view (the view lists every army unit but shows the economy only as counts). This goal does both, plays Sol vs Luna
through Codex, and ends with a Fable consult on the results and the R3b page.

1. Harness version: add neutral economy facts to the LLM turn view (`tools/mvm_llm_bot.py` `summary`): gold change
   since the seat's last turn, months of food left at the current ration and population, population against housing,
   and idle peasants. Facts only, no advice, no thresholds or warnings. Record the view version in the per-match model
   settings so runs are comparable; old logs still verify and replay (replay does not call the model). Offline check
   for the new fields on a fixture.
2. Scenario `mvm-ltn-std-v1` (new, frozen): `mvm-ltn-peace-v4` with a 30-month cap (24,000 ticks), 3,000 starting gold
   per seat (add a scenario field for the equal-start gold, default unchanged at 2,000 so every older scenario plays
   and replays exactly as before; the determinism guard must pass 24/24), peace 4,800 ticks, draw at cap. Check the
   generated reference states the cap, gold and peace rules; one scripted game (rush vs castle2) shows no attack lands
   during peace and the cap result follows the rule. New image tag; rollback tag kept.
3. Declare before the first game (committed): the same behaviour measures as R2c (population, buildings by category,
   wall tiles, keep enclosed, unspent gold, first attack, first damage) at tick 4,800, at 14,400 (R2c's cap, for a
   like-for-like comparison) and at the end, plus pair scores. Name the confound plainly: this run changes the format
   and the view together, so a difference from R2c cannot be split between them; if the result is interesting, a
   follow-up isolates the view change.
4. Head-to-head, gpt-6.1-sol vs gpt-6-luna via the Codex relay (it now needs `CODEX_RELAY_TOKEN`; the seat sends the
   same value as `OPENROUTER_API_KEY`; see `docs/mvm-ratings.md`), retries on, seeds 1-5 side-swapped (10 games), run
   `cdx-std`, `--jobs 2`, at most 5 games on the droplet. Stop rule: stop after 3 pairs if all 6 games are draws; stop
   any time a game loses more than 5% of a seat's turns and fix the cause. Verify, replay strictly with telemetry,
   rate, measure.
5. Write the comparison into `docs/mvm-ratings.md` next to R2c (v4, peace-v4, std-v1): who won, what each side built,
   walls and enclosure, when each attacked, lost turns. Add the std run to the why page if its generator supports a
   third run cheaply; otherwise note it as a follow-up.
6. Fable consult (a subagent on model fable, read-only, never secrets): give it R2c, R3b's page, this run's results and
   the open items from its earlier advice; ask what to do next. Write its advice and your recommendation into
   `docs/mvm-roadmap.md` as the next-steps section. Do not start any of it.

Not in this goal: reference wording changes beyond stating the scenario's rules, strategy advice anywhere, more
models, OpenRouter spend.

### R4 status (2026-11-16): done, pending sign-off

Economy facts are in the turn view (view version 2), `mvm.start_gold` exists (default 2,000), and the frozen scenario
`mvm-ltn-std-v1` is on image `crusader-base:r6` (guard 24/24, older logs replay unchanged). The declaration
([mvm-std-declaration.md](mvm-std-declaration.md)) was committed before the first game. Run `cdx-std` (Codex relay, $0
OpenRouter, 10 games, 0 lost turns, all verified and replayed strictly): Sol 8/2/0 against Luna, every pair
Sol-positive, sign test p = 0.0625 (the floor for 5 pairs), so not separated by the declared test; no keep enclosed.
Details and the comparison with v4 and peace-v4: [mvm-ratings.md](mvm-ratings.md), section R4.

Why page: `cdx-std` is not on it. `tools/mvm_why.py` is built around R2c's two runs; adding a third run was
estimated at 1-2 days of generator and check changes, so it is a follow-up (next steps, item 4).

## Next steps after R4 (2026-11-16): not started

Advisor consult: Fable (a subagent on the Agent model `fable`, read-only, no secrets) read this roadmap, the 2026-11-09
recommendations, the R2c and R4 results, the R4 declaration and the why page. Nothing below has been started.

**Fable's read of R4.** The Sol-over-Luna direction held in every pair, and with a draw at the cap 8 of 10 games were
still decided, 6 of them after tick 14,400. R4 does not show that std-v1 separates the models (5 pairs cannot meet the
declared test), that the economy facts changed anything (no view-1 control), or why the late kills happened. For a
training curriculum the important fact is negative: 34 LLM games over three rules, no keep ever enclosed, and building
stops by about tick 5,400 with most of the game left. On v4 the scripted ladder rates the enclosed bot lowest
(assault 1260, rush 1130, castle2 1000), so enclosure may simply not pay on this map; on std-v1 that is unmeasured.
Fable also found five overclaims in the first draft of the R4 section (a causal sentence about the cap, an optimistic
Bradley-Terry interval at 5 same-sign pairs, Luna's gold read as "no effect", hp loss read as combat, and the missing
Codex-wrapper caveat); all five are fixed in the R4 section.

**Fable's ranked next steps.**
1. **Anchor std-v1 with the scripted bots.** Rush, castle2 and assault against each other (3 seeds, side-swapped,
   about 18 games, free, about an hour), then Sol and Luna against each (12-18 Codex games, about a day). Answers
   whether the standard format rewards defence at all, without any model, and gives std-v1 a castle2 = 1000 anchor so
   std and v4 ratings are comparable (open since 2026-11-09). Check: a Bradley-Terry ladder on std-v1 with castle2
   pinned, and one sentence on whether the enclosed bot beats the open ones under peace.
2. **Finish std-v1 to 9 pairs** (seeds 6-9, 8 Codex games, about a day). Nine pairs is the smallest sample that can
   meet the declared test, and matches v4. Check: sign test p = 0.0039 if all pairs are Sol-positive, otherwise "not
   separated". Add a standing rule: no sign test is declared at fewer than 8 pairs.
3. **Isolate the view on a behaviour endpoint, not wins**: std-v1 with view 1, seeds 1-3 (6 Codex games). Luna's gold
   at tick 4,800 (median 2,028 on std-v1, 57.5 on peace-v4) has far more power than the win rate at this size. Check:
   if view-1 Luna also sits near 2,000 at 4,800, the format explains it and the confound closes; if it drops to the
   peace-v4 level, the view changed play.
4. **R4 why, cheap version.** Do not extend the why page generator yet. Run the match-report facts over the 10 std
   games and write one paragraph with three numbers: when Sol's army arrived, where Luna's lord was when it died, and
   Luna's population at Sol's arrival. Extend the page only once a format is frozen as the standard.
5. **Third model.** Needs OpenRouter budget (a user decision; the $50 cap is nearly used). A std game has about 1.7
   times v4's turns; worth it only after 1 and 2.

Also open since 2026-11-09 and relevant to the learning signal: the 100-tick slice variant, commands per slice and
think time (did the winners hit the 12-order cap?).

**My recommendation.** Do 1 first: it is free, takes about an hour of games, and decides whether "economy and
defence, then attack" is a fair expectation on this map at all. If the scripted castle2 still loses to rush under
peace, stop pushing the models toward enclosure and treat the environment's reward for defence as the next design
question. Then do 3 before 2: six games settle the confound R4 declared, while 2 only firms up a direction no pair has
contradicted. Do 4 alongside (no games). Leave 5 until the user raises the budget.

## R5 brief: mvm-std-ladder (all five of Fable's next steps after R4)

Adopted 2026-11-16: the user said "do all" to the ranked list in "Next steps after R4". One goal, run in this order;
each part has its own check and the declared tests are committed before the games they cover. All model games go
through the Codex relay ($0 OpenRouter; relay token, timeouts and retries as in R4); at most 5 games on the droplet,
`--jobs 2` for Codex games. Scripted-bot games may run alongside Codex games only if the droplet total stays at or
under 5.

1. **Anchor std-v1 with the scripted bots.** Rush, castle2 and assault against each other on `mvm-ltn-std-v1`, seeds
   1-3, side-swapped (about 18 games, no model). Then gpt-6.1-sol and gpt-6-luna each against each bot, seeds 1-2,
   side-swapped (24 Codex games; a stop rule per model-bot pairing: stop after the first pair if both games are
   decided the same way by lord kill and nothing else is learned, declared before play). Output: a Bradley-Terry ladder
   on std-v1 with castle2 pinned at 1000 (so std-v1 and v4 ratings are comparable), and one plain sentence on whether
   the enclosed bot beats the open ones under peace. If it does not, say so plainly: then expecting the models to
   enclose is not fair on this map, and the environment's reward for defence is the next design question.
2. **Finish the std-v1 head-to-head to 9 pairs**: Sol vs Luna, seeds 6-9 (8 Codex games), added to `cdx-std`. Report
   the declared sign test over all 9 pairs. Add the standing rule to the ratings doc: no sign test is declared at
   fewer than 8 pairs.
3. **Isolate the turn view on a behaviour endpoint**: std-v1 with view version 1 (no economy facts), Sol vs Luna,
   seeds 1-3 (6 Codex games). Declared endpoint: Luna's unspent gold at tick 4,800 (std-v1 view 2 median 2,028;
   peace-v4 57.5). If view-1 Luna also sits near 2,000, the format explains it; if it falls toward the peace-v4 level,
   the view changed play. Wins are reported but are not the endpoint. The view version must be a recorded per-run
   setting, not a code edit.
4. **R4 why, cheap version**: over the std-v1 games (R4's 10 plus part 2's), one paragraph with three numbers: when
   Sol's army arrived at Luna's keep, where Luna's lord was when it died, and Luna's population at Sol's arrival, from
   the match-report facts. Do not extend the why page generator.
5. **Third model, free**: gpt-6.1-terra through Codex (no OpenRouter budget needed). Terra vs Sol and Terra vs Luna on
   std-v1, seeds 1-3 each, side-swapped (12 Codex games), plus Terra vs castle2 and vs rush, seeds 1-2 (8 games), so
   Terra joins the std-v1 ladder. Stop rule per pairing: after 2 pairs if all games are draws.
6. Write everything into `docs/mvm-ratings.md` (an R5 section: the std-v1 ladder with all three models and the bots,
   the 9-pair result, the view isolation, the three-number why) and update the roadmap status. Then a Fable consult
   (Agent model fable, read-only, never secrets) on the whole picture; record its advice and your recommendation as
   "Next steps after R5". Start none of it.

Not in this goal: OpenRouter spend, reference wording or strategy advice, scenario changes beyond recording the view
version, changes to the why page generator.

### R5 status (2026-11-18): done, pending sign-off

All six parts done on crusader-bench-pml under [mvm-r5-declaration.md](mvm-r5-declaration.md) (committed before the
first game); every game verified and replayed strictly, $0 OpenRouter (20,233 Codex calls). Details:
[mvm-ratings.md](mvm-ratings.md), section R5.

1. **Ladder** (70 std-v1 games, castle2 = 1000): rush 1259, Sol 1116, Terra 1066, assault 1039, castle2 1000, Luna
   809. Only rush > castle2, rush > Luna and castle2 > Luna separate; Sol, Terra, assault and castle2 overlap. The
   enclosed bot does not beat the open ones under peace: castle2 won none of its 22 games, drawing all 12 against rush
   and assault and losing 4 to models. Whether enclosing and then attacking wins is not measured.
2. **Nine pairs**: Sol 14/4/0 against Luna, 8 pairs Sol-positive, sign test p = 0.0078, separated. Standing rule
   added: no sign test is declared at fewer than 8 pairs.
3. **View control**: with view 1 Luna's median unspent gold at tick 4,800 is 1,531.5 (view 2: 2,028, about 25%
   higher; seeds not matched), above the declared 1,043, so by the declared rule the format explains it. A
   description of six games, not a test.
4. **What Sol's wins look like** (18 games): Sol arrives at Luna's keep at a median tick of 6,840; Luna's lord dies a
   median 28.6 cells from its keep (10 of 14 in the facts' field zone); Luna's population at arrival is a median 29.
   These describe the games, not a cause.
5. **Terra** (Codex): draws Sol 4/4 (stop rule fired), beats Luna 5/1/0, loses to rush 4/4, 1/3/0 against castle2.

Lost turns: 16, all Luna seats, from a three-hour Codex rate limit (429) on gpt-6-luna; the worst seat lost 2.37%, under
the declared 5%, so nothing was re-played.

## Next steps after R5 (2026-11-18): not started

Advisor consult: Fable (a subagent on the Agent model `fable`, read-only, no secrets) read this roadmap's R4 and R5
sections, the R5 declaration and the R5, R4, R2c, v4-ladder and Codex sections of the ratings doc. It rebuilt every
W-D-L in the ladder from the per-pairing tables (all consistent) and found nine overclaims in the first R5 draft (the
castle2-over-Luna separation read as head-to-head, "enclosure buys a draw" from one scripted build, "rush beats all
three models", the optimistic nine-pair interval, Luna's gold as "most", the why numbers read as a cause, the ladder
read as an order, and two smaller ones). The R5 section and status above carry the fixes. Nothing below has been
started.

**Fable's read of R5.** R5 settled the measurement questions (Sol beats Luna, Terra sits between them, the gold
hoarding comes with the format) and left the curriculum question open. On std-v1 the best known policy is a scripted
rush that no model beats consistently, the only defensive policy can only draw, and no model has enclosed its keep in
over 100 games. So the current signal says "rush harder", which is not the skill the bench was built to teach.

**Fable's ranked next steps.**
1. **Does anything beat rush on std-v1?** A scripted hybrid, castle2's build during peace and then assault's attack
   (both halves exist in `tools/mvm_bots.py`), against rush, assault and castle2, seeds 1-3 side-swapped (18 free
   games, about 2 hours, plus about a day of bot code). Answers whether "defend, then attack" can win on this map at
   all. Check: the hybrid on the std-v1 ladder and one sentence "hybrid vs rush X/6".
2. **Can versus won't: an enclosure probe.** A diagnostic scenario, not rated: one seat, no opponent, 4,800 ticks,
   scored by the existing enclosure check; Sol, Luna, Terra, 3 seeds each (9 short Codex games, about a day). Answers
   whether wall placement through the interface defeats the models (an environment bug) or they choose not to wall.
   Check: enclosed Y/3 per model, with refused or failed wall orders counted from the trace.
3. **Diagnose the Terra-Sol draws (no games).** Behaviour and why measures over the 4 draws: did either attack, army
   size and hp loss at the cap, who was ahead. Decides between a longer cap and a tiebreak at the cap. Check: a
   paragraph and table in the ratings doc with a recommendation.
4. **Models vs rush to 5 pairs.** Sol and Terra against rush, seeds 2-5 and 3-5 (14 Codex games, 2-3 days). The
   model-rush margin is the cleanest curriculum signal. Check: 5 pair signs per pairing and the Sol/Terra/assault
   overlap restated.
5. **Seed-matched view check.** Luna's gold at 4,800 for view-2 seeds 1-3 from R4's telemetry beside the view-1
   values per seed (free); if the gap stays near 500, view-1 seeds 4-5 (4 Codex games). Check: a per-seed table
   replaces the unmatched comparison.

A third model through OpenRouter remains the user's budget call.

**My recommendation.** Do 2 first: it is cheap, and if the interface stops models from closing a ring, every
enclosure result so far measures the tooling, not the models, and that is the highest-value fix for a training
curriculum. Do 1 alongside, since it needs no model games and answers whether enclosure can pay on this map at all.
If both hold (models can wall, and defend-then-attack beats rush), losses to rush become trainable gaps and 4 is
next. If either fails, the next work is scenario and tooling design, not more rated matches. Do 3 and 5 as free
analysis whenever there is a gap; they need no games until 5's first half says so.

## R6 brief: mvm-beat-rush (does anything beat rush, and can the models wall in?)

Adopted 2026-11-17: the user chose steps 1 and 2 of "Next steps after R5". One goal, two parts that can run side by
side (part A is scripted only; part B is short Codex games). Declarations are committed before the games they cover.
At most 5 games on the droplet; Codex as in R5 (relay on the Mac with a fresh token, timeouts, retries, caffeinate;
watch for HTTP 429 rate limits per model and back off rather than losing turns).

**A. Does anything beat rush on `mvm-ltn-std-v1`?**
1. A scripted hybrid bot in `tools/mvm_bots.py` (e.g. `castle_assault`): during peace it builds and encloses its keep
   the way castle2 does (reuse castle2's code), keeps an economy and recruits; after peace it attacks the way the
   assault bot does (reuse assault's code), while its keep stays enclosed. Offline tests for the bot's decision logic;
   a live smoke that shows its keep reads as enclosed by the existing enclosure check at tick 4,800 and that it sends
   an attack after peace.
2. Declared before play: the hybrid against rush, assault and castle2, seeds 1-3, side-swapped (18 games, no model).
   Report "hybrid vs rush X/6" (wins/draws/losses), its place on the std-v1 ladder (castle2 = 1000, refit with the R5
   games), and whether its keep stayed enclosed through each game.
3. If the first hybrid loses to rush, one tuning round is allowed (declared change, e.g. army size or attack timing,
   written before replaying), then report both versions. Do not tune against the test seeds beyond that one round.
4. Plain sentence for the doc: can "defend, then attack" beat rush on this map, yes or no, with the numbers.

**B. Can the models wall in? An enclosure probe (diagnostic, not rated).**
1. A diagnostic scenario (new, frozen, e.g. `mvm-wall-probe-v1`): one model seat on the std-v1 map, no opponent
   (the other seat idle or absent), 4,800 ticks, same starting gold, scored only by the existing enclosure check. The
   task text the model sees states the goal neutrally ("enclose your keep with walls so no path leads from outside
   to the keep") — this is a capability probe, so the goal is stated, but no method or layout advice is given.
2. Sol, Luna and Terra, 3 seeds each (9 Codex games). Report per model: enclosed Y/3 at tick 4,800, wall tiles, and
   from the traces every wall-related order with its result (accepted, refused with reason, accepted but not placed),
   plus whether the model used the map/look tools to plan the ring.
3. Diagnose: if models fail, classify why from the traces — interface or bridge problems (refusals the model could
   not avoid, placement silently dropped, a reference gap about wall placement) versus model choices (never tried,
   gave up, left gaps). Interface problems found here are fixed only in a follow-up with its own check, not in this
   goal; list them.
4. Plain sentence for the doc: can these models enclose a keep through our interface when asked, yes or no, and if
   not, whose fault.

**C. Write-up and advice.** An R6 section in `docs/mvm-ratings.md`; R6 status here; a Fable consult (Agent model
fable, read-only, never secrets) on what A and B mean for the curriculum, recorded as "Next steps after R6", nothing
started.

Not in this goal: OpenRouter spend, changes to the rated scenarios or the LLM reference for rated play, interface
fixes beyond listing them.

### R6 status (2026-11-18): done, pending sign-off

Both parts done on crusader-bench-pml under [mvm-r6-declaration.md](mvm-r6-declaration.md) (committed before the
first game); all 27 games verified and replayed strictly, $0 OpenRouter (574 Codex calls). Details:
[mvm-ratings.md](mvm-ratings.md), section R6.

1. **Hybrid vs rush 6/6 (6 W, 0 D, 0 L).** `castle_assault` (castle2's ring, then gate sorties and assault's attack)
   went 6-0-0 against rush, 0-0-6 against assault and 0-6-0 against castle2. Rush never fights it: in all 6 games rush's
   army stayed near its own keep although its orders were accepted (cause not established), and the hybrid killed
   rush's undefended lord. Assault wins the open fight and
   breaks in. The tuning round did not fire. Ladder refit (castle2 = 1000): rush 1132, assault 1112, Sol 1081, hybrid
   1079, Terra 1024, castle2 1000, Luna 782; only castle2 > Luna and rush > Luna separate.
   Its keep was enclosed at 4,800 and 14,400 in all 18 games and at the end in all but the 6 assault losses.
2. **Probe: Sol 3/3, Terra 3/3, Luna 0/3 enclosed at tick 4,800.** Sol and Terra each closed a rectangle of four lines
   in their first turns. Luna's failures are mainly its own planning (lines over tiles its map showed taken), made harder by
   three listed interface problems: no map legend, own walls drawn with the water glyph `~`, and whole-line wall
   refusals that name one tile with no reason. Not fixed in R6.

Found before the declared games (seed 4 smokes), handled in the hybrid only: castle2 never gets archers (its stairs
order is always refused and it stops; castle2 itself is unchanged, so the ladder refit is valid); mercenary recruits appear at the campfire inside the ring, not at the post, so the hybrid needs gate
sorties; `find_sites` limit is 1-50.

## Next steps after R6 (2026-11-18): not started

Advisor consult: Fable (a subagent on the Agent model `fable`, read-only, no secrets) read this roadmap's "Next steps
after R5", the R6 brief and status, the R6 and R5 sections of the ratings doc, the R6 declaration and the bots in
`tools/mvm_bots.py`. It rebuilt the ladder totals (176 game-sides = 2 x 88 games; wins = losses = 54; each policy moved
from R5 by exactly its six hybrid games) and the probe counts (all consistent), and found seven wording problems in
the first R6 draft (castle2 described as fixed though it is unchanged, Terra's map reads, which models hit the corner
refusal, Luna's line counts, the 92 seats including Luna, rush's idle army claimed from four games and given a cause,
and a dropped "mainly" for Luna). The R6 section and status above carry the fixes. Nothing below has been started.

**Fable's read of R6.** A: "enclose, then attack" beats rush, but for a weak reason. Rush as written stays home against
an enclosed keep and never defends its lord, while against assault the hybrid's army loses the open fight 6/6. So
the top of the scripted ladder is a cycle (hybrid > rush > assault > hybrid), not an order, and nothing scripted yet
rewards a full build, defend, then attack game: the signal is still "field the bigger army first". B: the interface does
not stop Sol and Terra from walling (they close a ring in a turn or two when told to), so their zero enclosures in
rated play are a choice under the rated task text. That is a real curriculum question (is enclosing ever worth it on
std-v1?), not a tooling one. Luna's result is partly tooling.

**Fable's ranked next steps.**
1. **Fix the three probe interface problems** (interface fix, not rated play): a map legend in the seats' reference,
   a wall glyph distinct from water, and wall refusals that say what blocks the tile. About a day of code, then the
   probe again for Luna seeds 1-3 plus one Sol seed as a regression (4 Codex games). Check: a new reference version
   (frozen tasks keep theirs) and a Luna probe row beside the R6 one.
2. **Explain and fix rush's idle army** (scripted; a new rush version is a new ladder policy). Free first: from the
   hybrid-vs-rush telemetry, what happens to rush's accepted attack and move orders, and whether rush also sat idle in
   R5's six draws against castle2. Then a `rush2` that at least walks to the enemy keep and attacks walls or waits
   outside the gate; hybrid vs rush2 and castle2 vs rush2, seeds 1-3 side-swapped (12 free games). Check: a
   one-paragraph cause in the ratings doc and "hybrid vs rush2 X/6". Until then, R5's step 4 (models vs rush to 5
   pairs) would measure a broken opponent and should wait.
3. **Does enclosure pay for a model in rated play?** (rated-play change: a new scenario version). Free first: scan the
   R5 Sol and Terra traces for any wall order or wall reasoning ("never considered" vs "considered and rejected").
   Then Sol vs assault and Sol vs rush2 on a std-v2 whose task text mentions walls neutrally as one option, seeds 1-3
   side-swapped (12 Codex games). Check: enclosed Y/N per Sol seat at 4,800, W-D-L beside R5's, and one sentence on
   whether a model that walls survives assault.
4. **A tiebreak at the cap** (free analysis, then a rated-play change if adopted). Castle2 drew 24 of 28; Terra-Sol drew
   4/4 (R5's step 3, still not done); add the 6 hybrid-castle2 draws. Who was ahead in army, gold and lord hp at the
   cap. Check: a table and a recommendation on a tiebreak or a longer cap, the rated scenario frozen until declared.
5. **Hybrid v2 as a real defender** (scripted, free): towers manned (the hybrid has no archers because of castle2's
   stairs refusal) and a larger sortie army, against assault only, seeds 1-3 side-swapped (6 free games). Check:
   "hybrid2 vs assault X/6" and the end-state enclosure column. If a scripted defender cannot hold against assault,
   the map rewards the open fight and the curriculum question moves to scenario design.

**My recommendation.** Do 2's free analysis first: it takes no games, and rush is the current ladder leader and the
planned opponent for model games, so if its army goes idle against any walled keep, every result against rush
measures that bug. Do 1 alongside: it is small, and it makes the next probe and any future wall result a fair test of
the models. Then 5 before 3: a free scripted answer to "can defence hold against assault on this map at all" should
come before spending Codex games and a new rated scenario on whether models should wall. 4 is free analysis for any
gap. Steps 3 and 4 change rated play and need your decision and a declaration.

## R7 brief: mvm-fix-rush-walls (steps 2 and 1 of "Next steps after R6")

Adopted 2026-11-18: the user chose steps 2 and 1. One goal; part A first (it decides whether results against rush mean
anything), part B alongside. Declarations are committed before the games they cover. At most 5 games on the droplet;
Codex as in R6 (relay on the Mac with a fresh token, timeouts, retries, caffeinate; back off on HTTP 429).

**A. Why does rush's army stay home, and a fixed rush.**
1. Free analysis first, from existing logs and telemetry: in the 6 hybrid-vs-rush games (R6) and R5's rush-vs-castle2
   draws, what happens to rush's accepted attack and move orders (target chosen, path found or not, units moving or
   not, orders re-issued or cancelled). Name the cause with evidence in one paragraph for `docs/mvm-ratings.md`; if it is a
   bridge or game-interface bug rather than a bot bug, say so and keep the fix in scope only if the determinism guard
   still passes (pre-authorized for bridge determinism bugs; otherwise list it).
2. `rush2`: a new scripted policy (rush stays as it is; frozen results keep it). It at least walks its army to the
   enemy keep and, when the keep is enclosed, attacks the walls or gate (reuse the assault bot's wall logic) instead
   of idling. Offline tests for the decision logic; a live smoke showing rush2's army arrives at a walled keep and
   damages a wall.
3. Declared before play: hybrid vs rush2 and castle2 vs rush2 on `mvm-ltn-std-v1`, seeds 1-3, side-swapped (12 free
   games). Report "hybrid vs rush2 X/6" and "castle2 vs rush2 X/6", and refit the std-v1 ladder with rush2 added
   (castle2 = 1000).

**B. The three wall-interface fixes, then the probe again.**
1. A map legend in the seats' reference (what every glyph of the ASCII map means); a wall glyph distinct from water;
   wall-line refusals that say which tile is blocked and why (and, if the game allows it, place the buildable part or
   say clearly that nothing was placed). These are interface changes: bump the reference/view version; frozen tasks
   and rated scenarios keep their recorded versions, old logs still verify and replay, and the guard passes 24/24.
2. Re-run the R6 enclosure probe for Luna seeds 1-3 plus Sol seed 1 as a regression (4 Codex games). Report Luna's
   enclosed Y/3 and refusal counts beside R6's, and Sol's row beside R6's.

**C. Write-up.** R7 sections in `docs/mvm-ratings.md`, R7 status here, and a Fable consult (Agent model fable,
read-only, never secrets) recorded as "Next steps after R7", nothing started.

Not in this goal: rated-scenario changes (walls in the task text, a tiebreak), OpenRouter spend, models vs rush2.

### R7 status (2026-11-18): done, pending sign-off

Both parts done on crusader-bench-pml under [mvm-r7-declaration.md](mvm-r7-declaration.md) (committed before the
first declared game); all 16 declared games verified and replayed strictly, $0 OpenRouter (291 Codex calls). Details:
[mvm-ratings.md](mvm-ratings.md), section R7.

1. **Why rush idles.** Rush's only military order after peace is `attack` on the enemy lord. Against a walled keep there is no
   path, the accepted attack moves no unit, and rush re-issues it every slice; it never falls back to `move`. A bot
   gap, not a bridge bug (listed: the bridge reports such an attack as executed). Assault has a related gap: its
   stall branch looks at its own army, so its attack on the lord is refused as out of view.
2. **rush2: hybrid vs rush2 6/6 for the hybrid (6-0-0); castle2 vs rush2 0/6 (0-0-6).** rush2 marches to the reachable
   tile nearest the lord and breaks a wall tile when stalled. It breaks into castle2 in all 6 games, but loses the race
   to the hybrid, whose sortie kills rush2's unguarded lord before rush2 breaks the hybrid's ring (rush2's 1,600-tick
   stall wait had not even run out, so it never attacked the hybrid's wall). Two smoke defects
   (a one-tile staging pocket; re-staging forever 27 tiles out) were fixed before the declared games. Ladder refit
   (castle2 = 1000): hybrid 1202, rush 1185, assault 1170, Sol 1116, rush2 1099, Terra 1055, castle2 1000, Luna 813;
   separated: castle2 > Luna, rush > castle2, hybrid > Luna, rush > Luna.
3. **Interface v2 (probe scenario only): Luna enclosed 1/3 (R6: 0/3), Sol 1/1 as before.** A map legend, `#` for
   walls, and refusals that name the tile and reason. Image r8: guard 24/24, and three old games replayed `REPLAY-SAME`. Luna's refused
   wall lines fell from 47/36/49 to 23/8/11; trees were its largest reason (16 of 42). Three games are not a measured
   improvement.

## Next steps after R7 (2026-11-18): not started

Advisor consult: Fable (a subagent on the Agent model `fable`, read-only, no secrets) read "Next steps after R6", the
R7 brief and status, the R7 and R6 sections of the ratings doc, the R7 declaration and the bots in
`tools/mvm_bots.py`. It rebuilt the ladder totals (200 game-sides = 2 x 100 games; wins = losses = 66; only the hybrid
(+6 W), castle2 (+6 L) and rush2 moved), the probe refusal counts (23/8/11 = 42; trees 16, own wall 12) and the Codex
count (291), all consistent. It flagged eight wording problems in the first R7 draft: two seed 1 rush order counts
that looked contradictory (they are the two seat orders, now said), a stall length (13,800, not 14,000), "the cycle"
for results that are not one, "neither side defends its lord" (the hybrid's ring is its defence), an incomplete cause
for rush2's loss to the hybrid (its 1,600-tick stall wait had not run out), Sol's row called "the same" (wall tiles
differ), rush's "only order" (it also recruits), and "old logs replay the same" from three games. The R7 section and
status above carry the fixes. Nothing below has been started.

**Fable's read of R7.** A: rush2 fixes what it was built to fix, and the ladder puts it below rush with a wide
interval, which is right. The hybrid result says little: a wall tile takes about 3,000 ticks to fall, rush2 arrives
near 9,600 and its lord dies near 10,400, so even an immediate wall attack loses this race. The real variable is
whether the attacker keeps a home guard. Rush2 vs assault is missing, so R6's cycle is neither confirmed nor broken.
B: interface v2 removed the blind overlaps (own-wall refusals 58 to 12) and the guessing about why a line failed, and
Luna behaved visibly differently (fewer map reads, one enclosure); three games cannot show a rate change. The "queued
this turn" refusals (10 of Luna's 42, both of Sol's) are still an interface artefact: the bridge could drop tiles
already queued that turn instead of refusing the line. The rest is the model drawing through trees it was shown.

**Fable's ranked next steps.**
1. **rush3: attack walls on arrival and keep a guard home** (scripted, free; a new ladder policy, needs a
   declaration, no rated-scenario change). No stall wait when the keep is already known to be unreachable; 8-10
   swordsmen stay at the lord. Play vs hybrid, castle2 and assault, seeds 1-3 side-swapped (18 free games), refit the
   ladder. Check: "hybrid vs rush3 X/6", the hybrid's wall-tile count drops in at least one game, "rush3 vs assault
   X/6".
2. **Tiebreak at the cap, analysis only** (free). castle2's 24 draws, hybrid-castle2's 6 and Terra-Sol's 4: army, gold
   and lord hp at the 24,000-tick cap from existing telemetry. Check: one table and a recommendation (a tiebreak or a
   longer cap); rated scenario untouched until declared.
3. **std-v2: walls mentioned neutrally, interface v2 on, the tiebreak if step 2 supports it** (rated-play change,
   one declaration; Codex games). Free precheck: search the R5 Sol and Terra traces for wall reasoning. Then Sol vs
   assault and Sol vs rush3, seeds 1-3 side-swapped (12 Codex games); fold the same-turn wall-tile fix into v2 here.
   Check: enclosed Y/N per Sol seat at 4,800, W-D-L beside R5's, and one sentence on whether a walled Sol survives
   assault.
4. **Hybrid v2 defender** (scripted, free): towers manned and a bigger sortie, vs assault (6 games), and vs rush3 if
   rush3 breaches the ring. Check: "hybrid2 vs assault X/6" and the end-state enclosure column.
5. **Models vs rush2 to 5 pairs** (Codex, about 20 games). Low value until models wall: against an open keep rush2
   plays as rush, which R5 already measured. Only after step 3.

**Fable's order.** 1 first: it is free, fills the missing rush-vs-assault edge, and shows whether the hybrid wins
because it arrives first or because a ring beats any pure rush, which decides whether 4 is needed. 2 alongside, since
it is log analysis and a std-v2 declaration should settle the draw problem at the same time. Then 3 as one rated-play
declaration carrying walls in the task text, interface v2 and the tiebreak, so there is one new scenario version, not
three. 4 only if rush3 breaches the hybrid. 5 folds into 3.

**My recommendation.** Agree with 1 and 2 first, both free. Steps 3 and 5 change rated play or spend Codex games and
need your decision and a declaration.

## R8 brief: mvm-rush3-tiebreak (steps 1 and 2 of "Next steps after R7")

Adopted 2026-11-18: the user said yes to steps 1 and 2. Both are free (no model games) and change nothing in rated
play. Declarations are committed before the games they cover. At most 5 games on the droplet.

**A. rush3.** A new scripted policy (rush and rush2 stay as they are). It attacks walls as soon as it arrives when the
enemy keep is already known to be unreachable (no stall wait), and keeps 8-10 swordsmen at its own lord as a home
guard. Offline tests for the decision logic; a live smoke on a non-test seed showing it attacks a wall on arrival and
that the guard stays home. Declared before play: rush3 vs hybrid, castle2 and assault on `mvm-ltn-std-v1`, seeds 1-3,
side-swapped (18 games). Report "hybrid vs rush3 X/6", whether the hybrid's wall-tile count drops in at least one game,
"rush3 vs assault X/6", and refit the std-v1 ladder (castle2 = 1000).

**B. Tiebreak at the cap, analysis only.** From existing telemetry of every std-v1 game that reached the 24,000-tick
cap (castle2's draws, hybrid-castle2's 6, Terra-Sol's 4, and any others): army size, gold, buildings and lord health
for each side at the cap, and who was ahead on each. One table and a recommendation (a tiebreak rule, a longer cap,
or neither), with what each option would have changed in past results. The rated scenario stays untouched; adopting
anything is a later declaration and the user's call.

**C. Write-up.** R8 sections in `docs/mvm-ratings.md`, R8 status here, and a Fable consult (Agent model fable,
read-only, never secrets) recorded as "Next steps after R8", nothing started.

Not in this goal: model games, rated-scenario changes, OpenRouter spend.

### R8 status (2026-11-18): done, pending sign-off

Both parts done on crusader-bench-pml under [mvm-r8-declaration.md](mvm-r8-declaration.md), committed before the first
declared game. All 18 declared games and 2 smoke games were verified and replayed strictly (`REPLAY-SAME` 20,
`REPLAY-DIFF` 0). No model games, $0. Details: [mvm-ratings.md](mvm-ratings.md), section R8.

1. **rush3: hybrid vs rush3 3/6, rush3 vs assault 6/6, castle2 vs rush3 0/6.** rush3 is rush2 with two changes: it
   attacks a wall on arrival when the keep is unreachable, with no stall wait, and it keeps 8 swordsmen guarding its
   lord. The smoke (seed 4) passed with no fixes. Against the hybrid the result follows the seat in all three seeds.
   From seat 1, rush3's guard holds a sortie that arrives in groups of 8-9, and rush3 breaks the ring and wins at
   13,386-13,657. From seat 2, the sortie arrives as 23-25 units at once and kills rush3's lord at 10,879-11,050,
   before the wall falls. The hybrid's wall-tile count drops in 3 of 6 games (311 to 310, 292 and 301; ring open): Y.
   So a ring does not beat every rush; on this map and these seeds, arrival order decides.
   Ladder refit (118 games, castle2 = 1000): rush3 1409, hybrid 1248, rush 1195, assault 1151, rush2 1124, Sol 1122,
   Terra 1062, castle2 1000, Luna 818. rush3 is separated from castle2, Luna and Terra only. Its interval is too
   narrow because games repeated across seeds count as independent.
2. **Tiebreak at the cap: recommend a lord-health tiebreak for std-v2 (5% band, draws otherwise), no longer cap.**
   34 of the 100 ladder games reached the cap. Lord health decides 11 of them and leaves the 18 bot-vs-bot standoffs
   with castle2 as draws. The other rules are worse:
   - Military hp or lexicographic: castle2 loses all 24 of its cap games.
   - Gold: castle2 tops the ladder.
   - Buildings: rewards building, not fighting.

   A straight-line projection says a 36,000-tick cap would decide at most 5 games, all as lord health already does.
   The engine's skirmish score was not measured. std-v1 is unchanged.

## Next steps after R8 (2026-11-18): not started

Advisor consult: Fable (a subagent on the Agent model `fable`, read-only, no secrets) read "Next steps after R7", the
R8 brief, the R8 and R7 sections of the ratings doc, the R8 declaration, `Rush3Bot` and `tools/mvm_cap_report.py`.
It rebuilt the arithmetic, and all of it was consistent:
- ladder totals: 236 game-sides = 2 x 118 games, wins = losses = 84, 68 draw sides = 34 cap games;
- the per-rule decided counts: 11/34/32/26/34;
- castle2's W-D-L under each rule;
- the separations and the projection.

It flagged eight wording problems, all fixed in the R8 section:
- "24 bot rows" should be 18 bot-vs-bot rows.
- The 23 lord-health draws are not all standing states: 3 have hurt lords within the band.
- The longer cap costs time only on games that reach the cap.
- "Plausibly decide" overstated a straight-line guess.
- Three seeds per seat are nearer one observation, so rush3's interval is too narrow.
- Rush vs Sol s2 is unprojected though Sol's lord is at 0.02.
- NEAR and the band were undefined.
- The "X vs Y n/6" convention was not stated.

**Fable's read of R8.** Part A answers R7's question: the ring does not beat every rush, and arrival order decides.
In the seat-2 losses rush3 lost by one to two thousand ticks, because the wall it attacked near 9,000 needs about
3,000 ticks to fall. The guard and the breach-on-arrival were added together, so R8 cannot say which one won seat 1.
The tiebreak recommendation is sound as a minimal change, and "no longer cap" is right. Lord health does nothing for
the castle2 standoffs that motivated the analysis, which is acceptable now that rush3 beats castle2. Before std-v2
fixes a hand-made rule, measure the engine's own skirmish score, and state the band in absolute terms (5% of full
health).

**Fable's ranked next steps.**
1. **Engine skirmish score at the cap.** Replay the 34 cap games with a score readout. Free; no rated-play change.
   Check: "engine score agrees with lord_health in n/11 decided games, sides with castle2 in n/18 standoffs".
2. **rush3 ablation and guard sweep.** Play guard 0 and guard 16 against the hybrid, seeds 1-3 side-swapped. Free
   and scripted; needs a declaration only if the rows enter the ladder. Check: "hybrid vs rush3-g16 X/6 (the three
   hybrid-seat-1 games in particular)", "hybrid vs rush3-g0 X/6".
3. **rush3 vs rush and rush2** (12 games). Free; needs a declaration (ladder rows). Tests whether the 8-unit guard
   thins the army enough to lose an open-keep race. Check: "rush3 vs rush X/6", "rush3 vs rush2 X/6".
4. **std-v2 declaration.** Walls mentioned neutrally, interface v2, and the tiebreak from step 1 or lord health.
   About 12 Codex games; changes rated play. Check: "Sol vs rush3 X/6", "Sol vs assault X/6", enclosed Y/N per Sol
   seat at 4,800.
5. **Hybrid v2** (a bigger sortie, manned towers). Free; needs a declaration if it enters the ladder. Check: "hybrid2
   vs rush3 X/6".

**Fable's order.**
- Step 1 first, so the std-v2 declaration picks a tiebreak knowing what the game's own score says.
- Steps 2 and 3 alongside on the droplet: they are free and fix rush3's interval before it anchors anything.
- Then step 4, the single rated-play change and the project's actual goal.
- Step 5 only if the scripted ladder needs a defender that holds against rush3 from both seats.

**My recommendation.** Agree: steps 1-3 are free and can run as one goal. Step 4 changes rated play and spends Codex
games, so it needs your decision and a declaration.

## R9 brief: mvm-r8-followups (steps 1-3 of "Next steps after R8")

Adopted 2026-11-18: the user said yes to the three free steps. No model games, no rated-play change. Declarations are
committed before the games they cover. At most 5 games on the droplet.

1. **The game's own skirmish score at the cap.** Replay the 34 std-v1 games that reached the 24,000-tick cap with a
   readout of the game's skirmish score for both sides (find where the game keeps it; a replay-side read only, the
   determinism guard must still pass 24/24 if any bridge code changes). Add the score column to R8's cap table, and
   say how the skirmish-score tiebreak compares with the lord-health one game by game. If the score cannot be read,
   say why and stop that part.
2. **rush3 ablation and guard sweep.** rush3 with guard 0 and with guard 16 (a parameter, declared ladder rows)
   against the hybrid, seeds 1-3 side-swapped (12 games). Report hybrid vs each X/6 beside R8's guard-8 result, per
   seat, and whether the guard size changes the seat effect.
3. **rush3 vs rush and rush2** (12 games, seeds 1-3 side-swapped, declared ladder rows). Refit the std-v1 ladder
   (castle2 = 1000) with everything, and say plainly whether rush3's lead holds against its own family.
4. Write-up: R9 sections in `docs/mvm-ratings.md`, R9 status here, a Fable consult (Agent model fable, read-only, never
   secrets) recorded as "Next steps after R9", nothing started.

### R9 status (2026-11-18): done, pending sign-off

All three parts were done on crusader-bench-pml under [mvm-r9-declaration.md](mvm-r9-declaration.md), committed before
the first declared game. The 24 declared games and 2 smoke games were verified and strictly replayed (`REPLAY-SAME` 26,
`REPLAY-DIFF` 0), and so were the 34 cap replays with the score readout (`REPLAY-SAME` 34). No model games, $0, std-v1
unchanged. One undeclared debug re-play of a declared game (`r9-diag`, verified, not replayed, not in the ladder) was
used to diagnose part 3. Details: [mvm-ratings.md](mvm-ratings.md), section R9.

1. **The game's skirmish score at the cap is readable** (`REPLAY-SAME` on all 34; identical on the one game replayed twice).
   All 18 bot-vs-bot cap games score 0-0 (by the cap those bots have taxed, killed and razed nothing), so the score leaves them drawn, siding with castle2 in 0 of 18. The score
   decides 15 of 34 games, agrees with lord health in 8 of the 11 games lord health decides, and decides 4 games
   lord health leaves drawn. It rewards kills and taxed income, not damage to the lord, so in rush vs Sol s2 it gives
   the game to the side whose lord is at 0.02. Score-rule ladder: Sol 1326 at the top. R8's lord-health
   recommendation for std-v2 stands; which rule std-v2 uses is the user's call.
2. **Guard size decides rush3's seat effect: hybrid vs rush3_g0 6/6, vs rush3 (guard 8, R8) 3/6, vs rush3_g16
   0/6.** With no guard, rush3 loses from both seats. Sixteen guards hold the hybrid's 22-26-unit seat-2 sortie
   (the lowest lord hp is 147,600 of 150,000), and the smaller march still breaks the ring in all 6 games. So the
   guard is necessary; whether the breach on arrival also matters is untested.
3. **rush3's lead does not hold against its own family: rush3 vs rush 0/6, rush3 vs rush2 0/6.** When an enemy
   army reaches rush3's lord, the guard's home defence drops the marching army's lord attack. It also leaves the
   camera at home, so the march's search move heads for the enemy army at rush3's own base. rush3's army turns
   around and never reaches the enemy lord. This was seen in one debug re-play; that the other 11 games go the same way
   is inferred from their winners and ticks. Whether rush3 wins the mirrored race without this flaw is untested.
   Ladder refit (142 games, castle2 = 1000):

   | Bot | Rating |
   |---|---:|
   | rush3_g16 | 1666 |
   | rush2 | 1258 |
   | rush | 1256 |
   | hybrid | 1232 |
   | rush3 | 1173 |
   | Sol | 1139 |
   | assault | 1117 |
   | Terra | 1082 |
   | castle2 | 1000 |
   | Luna | 831 |
   | rush3_g0 | 769 |

   rush3_g16's rating rests on 6 games against one opponent. rush3 is now separated only from Luna, by 0.7 points.

## Next steps after R9 (2026-11-18): not started

Advisor consult: Fable (a subagent on the Agent model `fable`, read-only, no secrets) read "Next steps after R8", the
R9 brief and status, the R8 and R9 sections of the ratings doc, the R9 declaration, `Rush2Bot`/`Rush3Bot` and
`tools/mvm_score_report.py`. It rebuilt the arithmetic, and all of it held:
- ladder totals: 284 game-sides = 2 x 142 games, wins = losses = 108, 68 draw sides = 34 cap games;
- the score-rule counts against the per-game table: 15 decided = 8 agree + 3 flips + 4 extra; game_score's 3 flips;
- the score-rule W-D-L and ladder rows;
- the guard and family tables.

It found these errors and wording problems, all fixed in the R9 section and the status:
- Sol wins 3 of its cap games under lord health, not 2.
- g16 marched 11-13 from seat 2, not "about 13".
- The search move goes to a round-robin dot, not the nearest one.
- "attack lord every turn" was really 21 of 23 turns (checked in the debug log).
- "A flaw, not geometry" overclaimed: the flaw is enough to explain the losses, and the race without it is untested.
- "The guard, not the breach, won seat 1": the guard is necessary, and the breach is untested.
- The `r9-diag` re-play is now named in the status.
- Smaller fixes: the empty table columns, the score's replay evidence, where the score inputs live, scoping "bots
  never tax", and the 0.7-point separation of rush3 from Luna.

It also raised a doubt about R8. rush and assault share the open-keep march, yet rush3 beat assault 6/6 and loses to
rush 6/6. R7 found that assault's army can stay home, so R8's assault result may say less than it reads.

**Fable's read of R9.** Part 1 settles the tiebreak question. The game's score is readable and agrees with lord health
where both decide, but it rewards kills and tax rather than progress against the lord, so the lord-health
recommendation stands. Part 2 is the clean result: guard size alone flips the seat effect (6/6, 3/6, 0/6). Part 3 is
the important negative: rush3's home defence sabotages its own march through the one-camera rule. Its R8 lead was
partly an artefact of opponents that never came to its lord. The scripted ladder is in flux, and the engineered-bot
line has reached diminishing returns. The project goal (model vs model under std-v2) does not depend on it.

**Fable's ranked next steps.**
1. **Explain rush3 vs assault from R8's telemetry.** No games. Check: "assault units within 20 tiles of rush3's lord
   at 9,000 / 10,000: n, and the first tick assault's median leaves home". If assault parked, say so in the R8 and R9
   text.
2. **rush3b: keep home defence from re-ordering the march.** Smallest change: in a home-defence turn, skip the march
   logic so the last accepted order stands. An offline differential check, a smoke run, a declaration, then 12 games
   against rush and rush2, plus 6 against the hybrid as a regression. Free. Check: "rush3b vs rush n/6, rush3b vs rush2
   n/6, hybrid vs rush3b n/6 (3/6 or better)". Expect a mirror race decided by seat, not a sweep.
3. **The guard sweep against the family** (g16 vs rush and rush2, 12 games, declaration). Only after step 2, and only
   with the fix. Check: "rush3b_g16 vs rush n/6".
4. **std-v2 declaration.** It would bring in:
   - a lord-health tiebreak with an absolute 5% band;
   - walls mentioned neutrally;
   - interface v2;
   - rush, the hybrid and castle2 as the bot anchors, not rush3.

   About 12 Codex games (roughly $13 at R2b's cost per game). This changes rated play and needs your decision.
   Check: "Sol vs rush n/6, Sol vs hybrid n/6, enclosed Y/N per Sol seat at 4,800".
5. **Hybrid v2** (a bigger sortie, manned towers). Free; only if the ladder needs a defender that holds rush3b from
   both seats. Check: "hybrid2 vs rush3b n/6".

**Fable's order.**
- Step 1 first: hours of work, no games, and it may change the R8 and R9 text.
- Then step 2, with step 3 folded in only if step 2 wins from either seat.
- Step 4 does not depend on steps 1-3. It can be declared once you choose the tiebreak rule and the bot anchors.
- Step 5 last, if ever.

**My recommendation.** Agree. Steps 1-3 are free and fit one goal. Step 4 is the project's actual next milestone and
waits on your choice of tiebreak (lord health, as R8 and R9 recommend) and anchors.

## R10 brief: mvm-std-v2 (Astra's plan: integrity preflight, then a std-v2 model pilot)

Adopted 2026-11-20. The user chose the independent review by gpt-6-astra
([docs/reviews/2026-11-19-astra-next-steps.md](reviews/2026-11-19-astra-next-steps.md)) over the Fable consult's
two-arm design. Bot work is not a prerequisite; no bot repair in this goal. All model games through the Codex relay
($0 OpenRouter; relay token, timeouts, retries, caffeinate, 429 back-off as in R5-R7). At most 5 games on the droplet.

**A. Integrity preflight (free).**
1. Lord-health tiebreak in the result engine (`bridge/mvm_result_engine.py`), opt-in per scenario: a lord death decides
   first; otherwise at the cap the side with the higher remaining lord-health fraction wins only if the difference is
   more than 5% of full health (an absolute band); within the band it is a draw. Offline tests for the edges (equal,
   exactly 5%, just over, one lord missing). Old scenarios keep their rule; the determinism guard passes 24/24; old logs
   still verify and replay.
2. Recompute R8's cap table with the absolute band (the analysis used a relative band, `tools/mvm_cap_report.py`), and
   say which past results change.
3. Record per run: Codex CLI version, model and reasoning setting requested, the served-model identity where Codex
   reports it, and the relay's known limits (roles flattened into text, temperature not forwarded). Document the
   Codex-wrapper caveat on every results table ("models as Codex runs them").
4. Document the camera-based attack-target check (`bridge/server.py`: targets validated against the attacker's camera
   view) in the reference and the ratings doc as a known interface constraint on multi-front play. No behaviour change
   in this goal.

**B. std-v2 (new frozen scenario `mvm-ltn-std-v2`).** std-v1's 3,000 gold, 4,800 peace ticks and 24,000-tick cap;
the lord-health tiebreak from A1; wall interface v2; economy view 2. Task text gains exactly this neutral line: "You
may build an economy, fortifications including walls, and armies. Choose how to win under the stated rules." No build
order, no enclosure objective. The reference generated for it states the tiebreak. A scripted smoke shows the
tiebreak firing at the cap and peace refusals working.

**C. Model pilot on std-v2, declared before play.** Sol vs Luna and Sol vs Terra, seeds 1-3, side-swapped (12 Codex
games). Declared: outcomes reported separately as lord kills, lord-health decisions and draws; at ticks 4,800, 14,400
and the end, each side's economy, army, wall tiles and enclosure, refused orders, first attack and first damage. Verified
logs and strict replay for every game. Stop after the declared 12 regardless of winners or walling; pause for any
integrity failure or more than 5% lost turns in a seat. This is pilot evidence: no significance claim (the standing rule
needs 8 or more pairs) and no anchor-calibrated rating. rush2, the hybrid and castle2 stay frozen diagnostic opponents;
rush, assault and rush3 are not used for calibration because of their documented bugs.

**D. Write-up.** An R10 section in `docs/mvm-ratings.md` (with the Codex caveat and the camera constraint), R10 status
here, and "Next steps after R10" from a read-only consult of gpt-6-astra through Codex (`codex exec -m gpt-6-astra`,
read-only sandbox, anchored: every claim cites a file), nothing started.

Not in this goal: bot repair, OpenRouter spend, strategy advice, changes to older scenarios.

### R10 status (2026-11-21): done, pending sign-off

All four parts were done on crusader-bench-pml under [mvm-r10-declaration.md](mvm-r10-declaration.md), committed
(ff7d9ec) before the first pilot game. Code cc6b071, image `crusader-base:r9` (rollback `1.41-pre-r9` = r8). All model
games went through the Codex relay ($0 OpenRouter). Details: [mvm-ratings.md](mvm-ratings.md), section R10. Every model
result is the model as Codex runs it.

1. **Integrity preflight.** The lord-health tiebreak is in the result engine, opt-in per scenario, with an absolute 5%
   band (exactly 5 points is a draw); old scenarios keep their rule (offline equivalence with 44119c8), the guard
   passes 24/24 on r9, the R5 Codex logs verify (18) and one game from each of std-anchors, cdx-std and r9-guard replays
   the same on r9. A2: the absolute band decides the same 11 of R8's 34 cap games as the relative band; no past result
   changes. A3: every Codex call now records the CLI version and the requested and served model and reasoning (R10:
   codex-cli 0.160.0, served = requested, `medium`); the caveat heads `mvm-ratings.md`. A4: the camera check on attack
   targets is in std-v2's reference and the ratings doc.
2. **std-v2 frozen** (`mvm-ltn-std-v2`, plus `-smoke` with a 10,200 cap). Scripted smoke: castle_assault beats rush3_g0
   on lord health at the cap (100% vs 77.5%), castle2 vs rush is a draw at 24,000, and both rush bots get 22 peace-time
   refusals. Model smoke: Sol vs Luna, 0 lost turns. The smoke found one report bug (refusal counts), fixed in cc6b071
   before the declaration.
3. **Pilot, 12 games, all verified and replayed REPLAY-SAME, 0 lost turns.** 6 lord kills, 6 lord-health decisions,
   0 draws. Sol beats Luna 4-2 (Sol: 2 kills, 2 decisions; Luna: 2 decisions). Terra beats Sol 4-2, all four by killing
   Sol's lord; Sol's 2 wins are decisions. The winner sat in seat 2 in 8 of 12. No keep was enclosed at any checkpoint.
   Pilot evidence only: no significance claim and no rating.
4. **Next steps** come from a read-only gpt-6-astra consult, below; none started.

## Next steps after R10 (2026-11-21): not started

From a read-only consult of gpt-6-astra through Codex, given the R10 write-up and asked for at most 5 ranked steps,
each claim citing a file: [reviews/2026-11-21-astra-next-steps-r10.md](reviews/2026-11-21-astra-next-steps-r10.md)
(verbatim; links made relative). Six citations were spot-checked: five point where they say; the R8 "longer games"
citation (`mvm-ratings.md:1576`) lands two lines above R8's "A longer cap" paragraph. Its cost figures are its own
extrapolations from R10's 7,869 calls in 12 games. The review also caught an error in the R10 write-up ("6 pairs per
pairing"; R10 had 3), since fixed. Nothing below is started; the order and scope are the user's call.

1. **R11: does Terra's edge over Sol hold across both seats?** First audit R10's 12 games from their existing traces
   (winner seats, wall attempts and refusals, camera-check attack refusals; observed actions, not inferred intent). Then
   declare 16 new Terra-Sol games (8 new seeds, side-swapped) on frozen std-v2 with the same wrapper settings, as the
   primary analysis with R10 kept exploratory: one primary endpoint (pair score under the std-v2 rule) and an exact
   two-sided sign test, with kills, decisions, tied pairs and seat results reported separately. About 10,500 calls.
   Stop at exactly 8 pairs whatever the result; pause before play if the audit finds an integrity defect.
2. **Then one held-out map:** freeze a map before seeing model results, validate it with 2 scripted games, then 6
   Terra-Sol games (3 seeds, side-swapped). Stop at 6 even if the direction reverses.
3. **Then Sol and Terra against the frozen diagnostic bots** (rush2, hybrid, castle2), one side-swapped seed each:
   12 games, descriptive, kept out of ratings; no bot tuning.
4. **Only if scoring behaviour stays a priority:** a diagnostic twin of std-v2 with draw-at-cap (and its reference
   sentence) interleaved with std-v2 for Terra-Sol over 3 side-swapped seeds, 12 games, to see whether the tiebreak
   changes play rather than only rescoring it.

Not next, per the review: rush3 repair, a wider ladder, longer games, or enclosure instructions (each would change or
divert the confirmation question).

## R11 brief: mvm-terra-sol (step 1 of "Next steps after R10": audit the pilot, then a declared Terra-Sol test)

Adopted 2026-11-21. Scope is step 1 only; steps 2-4 of "Next steps after R10" are not in this goal. Frozen std-v2
(`mvm-ltn-std-v2`), image `crusader-base:r9`, no code change to the scenario, bots or result engine. All model games
through the Codex relay with R10's wrapper settings (codex-cli as recorded in R10, reasoning `medium`, served model
recorded per call); $0 OpenRouter. At most 5 games on the droplet.

**A. Audit R10's 12 pilot games (free, from existing logs and traces only).** Per game: winner, winner's seat, how it
was decided (kill or lord health), each side's wall orders sent, accepted and refused (with refusal reasons), and attack
orders refused by the camera check. Report observed actions, not inferred intent. Say whether the seat-2 skew (8 of 12)
has a visible mechanical cause (map position, camera, order timing) or not. If the audit finds an integrity defect
(a mis-scored game, a log that does not verify, a refusal that should not happen), stop and report before any new game.

**B. Declaration, committed before the first new game.** A file `docs/mvm-r11-declaration.md` fixes:
- Games: Terra vs Sol on std-v2, seeds 4-11 (new; R10 used 1-3), each seed played twice with seats swapped: 16 games,
  8 pairs.
- Primary endpoint: Terra's pair score per seed (win 1, draw 0.5, loss 0, summed over the seed's two games, 0-2).
  Pairs above 1 favour Terra, below 1 favour Sol, equal to 1 are ties and drop out. Exact two-sided sign test on the
  non-tied pairs at alpha 0.05. R10's games are exploratory and are not pooled into the test.
- Reported separately: lord kills, lord-health decisions, draws, wins by seat, and the R10 checkpoint measures
  (economy, army, wall tiles, enclosure, refusals, first attack and first damage at 4,800, 14,400 and the end).
- Stop rule: exactly 8 pairs, whatever the running result. Pause (not stop) for an integrity failure or more than 5%
  lost turns in a seat; a lost game is re-run on the same seed and seats, and the re-run is disclosed.
- Every game: verified signed log and strict replay (REPLAY-SAME).

**C. Write-up.** An R11 section in `docs/mvm-ratings.md` (audit findings, the declared test and its result, with the
Codex caveat), R11 status here, and "Next steps after R11" from a read-only gpt-6-astra consult through Codex
(anchored: every claim cites a file), nothing started. Any change to the declaration after the first game is a
deviation and is disclosed in the ratings doc.

Not in this goal: the held-out map, bot games, the draw-at-cap twin, bot repair, OpenRouter spend, strategy advice,
changes to std-v2 or older scenarios.

### R11 status (2026-11-22): done, pending sign-off

Done on crusader-bench-pml under [mvm-r11-declaration.md](mvm-r11-declaration.md), committed (262c428) before the
first game and not edited since. Code aad4cb9 (audit and report tools only), image `crusader-base:r9`, frozen
`mvm-ltn-std-v2`. All model games went through the Codex relay ($0 OpenRouter). Details:
[mvm-ratings.md](mvm-ratings.md), section R11. Every model result is the model as Codex runs it.

1. **Audit of R10's pilot.** 12 logs verify, all 12 results recompute the same from replay telemetry, no unknown
   refusal. The seat-2 skew (8 of 12) has no visible seat-tied cause beyond the fixed start positions, which the side
   swap balances; p 0.39 under chance.
2. **Declared test, 16 games (seeds 4-11, side-swapped), all verified and replayed REPLAY-SAME, 0 lost turns, no
   re-run.** Terra's pair scores 0, 0, 2, 1.5, 2, 0.5, 2, 2: Terra 5 pairs, Sol 3, two-sided sign test p 0.727,
   **not separated**. Separately: Terra won 9 games, Sol 5, 2 draws; 7 lord kills (Terra 6), 7 lord-health decisions
   (Sol 4), winner in seat 2 in 8 of 14. Sol sent wall orders in 15 games (69 of 274 accepted), Terra in 4; no keep
   was enclosed.
3. **Disclosures:** two pre-play commits of the declaration (2db370f draft, 262c428 final); a first launch that
   started nothing; the worker branch `prime/mvm-terra-sol` was pushed to origin unasked and then deleted.
4. **Next steps** come from a read-only gpt-6-astra consult, below; none started.

## Next steps after R11 (2026-11-22): not started

From a read-only consult of gpt-6-astra through Codex, given the R11 write-up and asked for at most 5 ranked steps,
each claim citing a file: [reviews/2026-11-22-astra-next-steps-r11.md](reviews/2026-11-22-astra-next-steps-r11.md)
(verbatim; links made relative). Twelve citations were spot-checked and all point where they say. Its call budgets are
its own extrapolations from R11's 10,735 calls in 16 games. The review caught two errors in the R11 write-up (the
wall-order seat medians attributed to the model alone; "6 of 6" where 8 non-tied pairs needed 8 of 8), both since
fixed. Nothing below is started; the order and scope are the user's call.

1. **Reconcile the reporting counters and look at the failed wall orders (no new games).** Make one table that
   reconciles results.jsonl's submission refusals, the trace's camera refusals and the two "first accepted attack"
   definitions (R10's report counts every attack kind, the audit only `attack` and `attack_building`), and review the
   main wall-refusal categories (stairs placement, units on the tile, "the game did not place it") as observed order
   sequences, not intent. Stop at one table and a bounded review; report missing evidence rather than play games.
2. **Then one held-out map:** freeze it before seeing model results, validate with 2 scripted games, then 6 Terra-Sol
   games (3 side-swapped seeds), about 4,000 calls. Reject the map on a validation failure; otherwise stop at exactly
   6 games and do not pick another map from model results.
3. **Then Sol and Terra against the frozen diagnostic bots** (rush2, the hybrid `castle_assault`, castle2), one
   side-swapped seed each: 12 games, about 4,000 calls, descriptive, no bot tuning, no extra seeds.
4. **Only if scoring behaviour stays a priority:** a draw-at-cap twin of std-v2 (with its reference sentence)
   interleaved with std-v2 for Terra-Sol over 3 side-swapped seeds, 12 games, about 8,100 calls, with one behavioural
   endpoint declared first. Stop at exactly 12, null result included.

Not next, per the review: extending R11 until it separates, pooling R10 into the primary test, promoting kill counts
to a replacement endpoint, more models, a wider ladder, rush3 repair, longer games, or enclosure coaching.
