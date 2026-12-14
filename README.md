# Stronghold-Bench

Stronghold-Bench is an unofficial multi-agent reinforcement-learning and model-versus-model evaluation environment for Stronghold Crusader. It is not affiliated with or endorsed by FireFly Studios. You must supply your own licensed game files; the game installation is supplied by the operator. The repository contains scenario save fixtures under `bridge/saves/`. Stronghold Crusader and other product names are their owners’ trademarks.

## Pilot results

The static site in [site/](site/) presents the four-model head-to-head pilot and includes a downloadable [match and usage summary](site/data/pilot.json). Serve only that directory when previewing or deploying the site:

```sh
python3 -m http.server --bind 127.0.0.1 --directory site 8000
```

Open `http://127.0.0.1:8000`. The site requires no build step. Its data comes from `pvp-4model-bench-v2` and includes five wall-clock cutoffs. The summary reports provider-recorded usage and charges for the whole run.

The site directory contains the generated illustration and a summary export. Raw referee logs, local work notes, and the private game image are outside that directory. Code in this repository is MIT-licensed (see [LICENSE](LICENSE)). The scenario saves under `bridge/saves/` are game save files, not code: the MIT license does not cover them. See [bridge/saves/README.md](bridge/saves/README.md) for where they come from and what they contain.

## Architecture

The private game image runs the game under Wine, with UCP3 and a unified lockstep referee. The referee exposes seat-scoped HTTP commands and writes HMAC-chained episode logs. `crusader-sdk` is the Python client. `env/` supplies PettingZoo and Prime Intellect `verifiers.v1` environments; `eval/` supplies scripted leagues, log verification, strict replay, ratings and live smoke checks. The old Harbor benchmark snapshot is preserved at git tag `archive/harbor-v1`.

## Setup

Use Python 3.12 and install `pettingzoo`, `gymnasium`, `verifiers` 0.4.1, and the SDK in your environment:

```sh
python -m pip install ./sdk pytest pettingzoo gymnasium 'verifiers==0.4.1'
python -m pytest tests/ -q
```

Build the private image only on a suitably configured host with your legally obtained game and UCP3 files. `scripts/build-real-image.sh` expects the paths described in that script and builds `crusader-base:rl-v2` by default; set `IMAGE_TAG` to change the tag. Never publish game files, the private image, or log keys without the necessary rights.

## SDK

```python
from crusader import Game

game = Game.connect()  # CRUSADER_URL and CRUSADER_TOKEN
print(game.state())
# In a match, both human seats must call end_turn concurrently.
game.close()
```

## PettingZoo

```python
from env.parallel_env import CrusaderParallelEnv

env = CrusaderParallelEnv(scenarios=['pvp-ltn-fast', 'pvp-inches-apart'],
                          swap_seats=True, shaping=True)
try:
    observations, infos = env.reset(seed=42)
    while env.agents:
        # Actions cover pass and tax levels. Use step_orders for other SDK orders.
        observations, rewards, terminations, truncations, infos = env.step(
            {agent: env.action_space(agent).sample() for agent in env.agents})
finally:
    env.close()
```

`step_orders` accepts a mapping from each active agent to a list of `{'cmd': name, 'args': {...}}` orders. CPU scenarios expose only `seat_1`; PvP exposes both seats. Containers are reused across resets and cleaned up on close. `BENCH_IMAGE` selects the image.

## Prime Intellect verifiers v1

The integration uses `import verifiers.v1 as vf`, not the top-level legacy API. `env.verifiers_env` provides `CrusaderTaskset`, `CrusaderSingleEnv` and `CrusaderMatchEnv` with their config classes. The taskset cycles through seeded CPU and PvP scenarios. Choose a CPU scenario for the `cpu` opponent, and a PvP scenario for scripted opponents or two-agent matches. A zero-cost local policy can exercise the single-agent rollout:

```python
import asyncio
from env.verifiers_env import run_local_rollout

trace = asyncio.run(run_local_rollout(scenario='cpu-rat', seed=1))
print(trace.rewards)
```

## Evaluation

Live checks require the private image and Docker. They use scripted policies, not paid model calls:

```sh
python -m eval.live_smoke --mode all
python -m eval.cpu_baseline  # full RushBot vs Rat SDK game, cpu-rat seed 1
python -m eval.league --players rush nop --seeds 1 2 --output ./league-results --jobs 1
```

On the droplet, `scripts/on-droplet.sh` syncs the repo and activates `crusader-bench/.venv` when it exists. Create it once with `uv venv -p 3.12 .venv && uv pip install -p .venv/bin/python -e sdk pettingzoo gymnasium numpy verifiers`, then run for example `BENCH_HOST=your-bench-host sh scripts/on-droplet.sh "BENCH_IMAGE=crusader-base:rl-v2 python3 -m eval.live_smoke --mode cpu"`.

The league schedules each seed twice with swapped seats. For LLM opponents use `llm:<model>` and provide `--prices` as JSON mapping each model to input and output USD per million tokens. The runner reserves a conservative charge before every request in `spend.jsonl`, including failed requests. Do not remove that ledger when resuming. The cap depends on accurate all-inclusive prices and a provider that respects the output-token limit and whose input tokenization and framing fit the documented byte-based bound in `env/opponents.py`; it is not a hard guarantee for arbitrary providers. `--budget` defaults to 25 USD. Standalone verifiers LLM opponents are not covered by this league budget. The audit and replay modules verify signed canonical logs and compare slice fingerprints, ticks and outcomes. Ratings use Bradley–Terry estimates and paired sign tests. Keep log keys private; a key is needed to verify its episode logs.

### Determinism and replay

Two stamped rules keep a match from depending on which seat's submit reached the referee first: `flush_order` fixes the order in which *accepted* orders reach the game, and `admission` fixes which orders are accepted in the two cases below. Some event-row orders still follow arrival; they are listed at the end.

Both seats' accepted orders wait in one effect buffer while the game is paused, and the referee flushes it into the game once, right before time moves. Which seat's orders go first used to be lock-arrival order: the two bots submit concurrently, so it was thread scheduling. On `pvp-ltn-fast` match 1 (`rush` vs `turtle`, seed 1) that put 7 of 26 identical runs on another trajectory, whenever Turtle's woodcutter and Rush's re-issued attack flipped order at slice 34 or 36. The flush order is now fixed by rule, `alternate-by-slice` (`bridge.referee.FLUSH_ORDER`, decided in `flush_seats`): seat 1's orders flush first on even slices, seat 2's on odd ones, and each seat's own orders keep their submission order. Effects that belong to no seat (match setup, which flushes before play) go first. Each `exec` row carries `flush_index`, the order's position in that slice's flush counted over the orders whose effects were actually dispatched or tried. It is `null` if the order made no game effect, or if an earlier effect failed and the flush stopped before reaching it. It records dispatch order, not that the game executed or settled the order. The rows themselves stay grouped seat 1 then seat 2.

Every start record stamps the rule as `flush_order`. A log without the stamp predates it and was flushed in `arrival` order. `eval.replay` reads the stamp (absent means `arrival`) and starts the bridge with `BENCH_FLUSH_ORDER` set to match (`BridgeContainer(flush_order=...)`), and `compare` treats a different rule as `REPLAY-DIFF: start flush_order`. The bridge reports the rule it actually runs in `/health` (`flush_order`; an image from before this change has no field and flushes in arrival order). `replay`, `replay_watch` and `replay_viewer.capture_frames` check it before the first input, and refuse with `REPLAY-DIFF: bridge flush_order ...` when it differs from the log's rule, so an older `BENCH_IMAGE` that ignores `BENCH_FLUSH_ORDER` never plays, shows or exports anything. An unknown `flush_order` value in a log or a health reply is refused too, and so is a health reply that is not a healthy object. Unstamped episodes keep arrival order, so a log that replayed before still replays the same way, with the same limits. Replay sends each seat's end of turn after its orders, so if an `arrival`-admission log has a client that ended its turn early with a small `max_ticks` hint and that lowered the other seat's order cap (see below), the refusal does not recur and replay reports `REPLAY-DIFF: expected refusal`. A new match on an image with this change can differ from an old one with the same inputs wherever the two seats' orders interact in the same slice.

What each seat may queue is fixed by the `admission` rule, `by-slice` (`bridge.referee.ADMISSION`). It covers two cases that used to be decided at submit time by whichever submit came first:

- **Order cap.** The per-seat cap is fixed when the slice opens: `match_order_cap(slice_ticks)`, 12 orders for a 200-tick slice, and `state()["order_cap"]` reports that value. An `end_turn` `max_ticks` hint now only decides how far time moves. Before, the cap followed the smallest hint received so far, so if seat 1 ended with `max_ticks=1` before seat 2's third order arrived, the cap dropped from 12 to 2 and that order was refused, and if the end came after it, the order was accepted.
- **Placement claims.** `build` (buildings, not decorations or mounts), `build_siege` and `build_wall` lines claim their tiles until time moves. A submit now checks a placement only against the same seat's queued claims, and `find_sites` ignores the other seat's. Right before the flush, wherever the two seats' claims share a tile, the seat with flush priority for that slice (seat 1 on even slices, seat 2 on odd ones, as in `flush_seats`) keeps its claims. Each order of the other seat that claims one of those tiles is refused: its effects are dropped before dispatch, its `exec` row has `ok: false` with the error `contested: seat N has priority on slice S and claimed a tile of it`, and its seat gets a `build_refused` event with that reason. For a placement, a `queued` reply therefore means provisionally accepted. Before, the second of two same-slice claims on a tile was refused at submit. This covers post-peace `build_siege` tents, which may go anywhere once peace ends (Astra's case: both seats asking for a shield tent at (140,200), deep in seat 1's half), and the midline tiles exactly between the keeps, which belong to both halves. A seat's own claims still may not overlap each other.

Every start record stamps the rule as `admission`, and replay handles it exactly as it handles `flush_order`: a log without the stamp ran under `arrival` (the live-hint cap and first-come claims), `eval.replay` starts the bridge with `BENCH_ADMISSION` set to match (`BridgeContainer(admission=...)`), `/health` reports the bridge's `admission` (absent on older images, so `arrival`), `replay`, `replay_watch` and `capture_frames` refuse a mismatch with `REPLAY-DIFF: bridge admission ...` before the first input, `compare` reports `REPLAY-DIFF: start admission`, and unknown values are refused. Unstamped logs therefore replay exactly as before, with the same limits. A `by-slice` log with an early end replays without that limit, because the cap no longer depends on when the end arrived.

League play: `eval/league.py` steps both bots and only then ends both turns, so every league submit already saw the full-slice cap, and the cap change alters no league result. Claim resolution can. League bots submit concurrently, so in a slice where both seats queued placements on a shared tile, the later submit used to be refused at submit, and now the priority seat's claim wins whatever the arrival order. Because `find_sites` no longer avoids the other seat's queued claims, a bot can also be offered, and lose, a contested site it used to be steered away from. A rerun of a recorded league match can therefore differ from the original in a slice where both seats claimed a shared tile. Whether any recorded league log has such a slice has not been checked; it would show as a submission refused with `is taken by a queued ...` (or `a wall line queued this turn`) on a tile the other seat had claimed.

Still in arrival order (no protocol change; the cases above were the known cross-seat acceptance races):

- **Trade and demolish refusals.** They are settled after the flush and their `trade_refused` and `demolish_refused` events are emitted in the arrival order of their orders. No cross-seat acceptance dependence was found offline (trade settlement uses each seat's own counters), but their event-row order follows arrival.

Submit-time game probes (`game_refuses`, `find_sites`) also run in arrival order. After the flush, `build_refused` and `order_stalled` events are emitted in the arrival order of their orders, which changes the order of event rows in the signed log but not the slice fingerprint.

### Siege bot

`siege` (`env/bots/siege_bot.py`) is the scripted reference opponent for walled CPU lords. It builds a ram and a catapult, then sends a 26-assassin wave at the lord. When the wave leaves depends on the map:

- **No enemy gatehouse** (for example `cpu-wolf-height`): 6 turns after the first engine attack, or 16 while the wave is still being bought. A ram with no crew still gets its orders, which the bridge refuses. This is the same as the bot before 2026-12-14.
- **A gatehouse**: the ram attacks the gatehouse nearest to it, and the wave waits for it to fall. The wave leaves on the first of these:
  - the gate the ram is attacking now is seen fallen (missing from a complete building list while its tile is in view, or at health 0). A gate the ram attacked earlier doesn't count;
  - a targeted wall tile is seen gone;
  - after a drop, 4 more turns of usable health readings show no further drop;
  - 48 turns have passed since the first engine attack.

  When the ram switches gates, the 4-turn clock restarts and the 48-turn clock doesn't. A missing, boolean or non-numeric health value, a garbled building list (for showing a gate gone) or a garbled wall list counts as no information. So does a NaN, infinite or negative health value. A valid gate record in an otherwise garbled list still gives a reading. A record without an id gives no reading: it's never targeted, and it never shows a gate gone. If the data stays missing, only the 48-turn cap ends the wait.
- **Staging, gatehouse maps only.** While it waits for a gate, the wave is ordered to a point on the line from that gate to the keep. Candidates run in 5-tile steps up to 60 tiles back (or the keep, if nearer). The first one more than 25 tiles from the gate and from every enemy tower and ranged unit in view wins. Ranged units the bridge lists in `enemy.unit_groups` count at their group's centroid, with 10 more tiles of reach unless the group has one member. If no candidate is clear, the one with the most room to the nearest threat is used, which can still be inside 25 tiles. 25 tiles is a guess at archer reach, not a measured value. For the same gate, the search starts at the last distance used, so the point never moves closer. The whole wave is ordered when the point changes, including when the ram switches gates. Otherwise only units standing still away from the point are re-ordered, at most every 4 turns. A move the game refuses also waits 4 turns; a turn whose order cap is already spent sends nothing and tries again the next turn. A unit without a usable position is still in a whole-wave order but is never re-ordered as a stray. Coordinates that aren't finite numbers on the 400-tile map are ignored, and without a usable keep or gate position there is no staging. An order doesn't guarantee where the wave stands at release. The release conditions and their timing are as above, and on release the wave gets the same order as before when the turn's order budget allows it; it is sent from wherever the wave stands. Live on cpu-saladin-arnon (3 seeds, scripted, 2026-12-14): the wave staged 30 tiles back from the gate and stood about 2-3 tiles from that point at release. The lord took damage in 2 of 3 seeds (one win on lord health), with the wave leaving 1 slice after the observed gate fall. In the third seed the ram died at slice 52 with the gate at 15% and the stall rule released the wave, without lord damage. The first staging order sends the wave walking beside the ram, which shifted the ram's path and brought its first damage 1-2 slices earlier in all three seeds; the wave also lost 7 units on the way to the staging point. Wolf played identically to before.
- **Ram crew, gatehouse maps only.** A ram short of crew gets free engineers sent to it. If none are free, its whole shortfall is recruited once per ram, paid only from gold above the 250-gold reserve the assassins use. The shortfall is worked out from the current turn's crew and free engineers. A ram with no crew gets no orders.

Runs from before 2026-12-14 are directly comparable on gatehouse-free maps only. On gatehouse maps the wave now leaves later, after the gate falls. Staging changes gatehouse-map play again; gatehouse-free maps are unchanged.

### League failures

When a match raises an exception, the league records an `error` row without a winner or outcome. It stops admitting new games once a worker's failure is flagged, saves the results of already submitted games, then raises the first exception. Use `--continue-on-error` to keep admitting matches after a match failure. Both modes preserve available usage counters and omit provider response bodies from error rows; exception classes outside Python's builtins are recorded as `ProviderError`, and a row that cannot be encoded falls back to a minimal `ProviderError` record. Keep exception output private.

The stop is a boundary, not an instant. A failed worker sets its flag under the same lock that admits matches, and the guarantee starts once that flag wins the lock. A match whose admission already holds the lock still starts. The exception raised is the first one the collector observed, which can differ from wall-clock order.

Resume with one owner per output directory. The runner holds an exclusive lock on `.league.lock` from preflight through result collection, so a second runner on the same directory fails at once. Recorded matches, including errors, are skipped. Only a recorded `budget_stopped` attempt can be retried automatically against the existing spend ledger. A temporary `.inflight` marker spans dispatch through result sync. An unresolved marker, an external `.started` file or orphaned episode evidence blocks the pending batch before dispatch. Preserve the directory and reconcile the attempt with its owner before any recovery. The runner also refuses to dispatch when a `budget_stopped` row has no `spend.jsonl`, when `spend.jsonl` or `usage.jsonl` names a match with no result row, when a budget-stopped match has a finished episode, when prior result costs exceed the spend ledger's net total, when a ledger, the lock or a retry destination is a symlink, hard link or non-regular file, or when any match's output files (episode, transcripts, error log, marker) would share a name, ignoring case, with another match's or with `results.jsonl`, `spend.jsonl`, `usage.jsonl` or `.league.lock`. The runner snapshots the schedule once after taking the lock. Match IDs must be plain `str` values. The spend check compares result-row costs only. Runs through 2f04a6a can overstate usage when a context retry is denied, so existing directories may hold usage above spend, and the check doesn't treat `usage.jsonl` as a lower bound on spend. A replacement reservation committed to spend but interrupted before its request is dispatched stays in spend with no usage row; that over-counts, the safe direction for the cap.

These checks assume a trusted directory with one writer, and they cannot prove a directory complete. Reconcile any interrupted, copied or restored directory by hand before paid use. Ownership lasts as long as any process holds the lock descriptor: a child forked during a run, and still alive without exec, keeps the directory locked after the parent exits. Not every write failure blocks the whole directory. A failure after a row is synced can leave only that match's marker behind, and later matches may still run on resume. Treat any match whose write failed as uncertain and reconcile it manually.

Every league match also leaves `<match_id>.replay.jsonl` beside its episode: a live spectator replay of both seats' units, buildings, walls, engine crews and economy each slice, plus the ground and elevation layer once. The referee builds each frame from the state it already reads (about 1 ms) and hands the finished line to a background writer, so file I/O never delays a reply. Inside the container the captures live in `/var/lib/bench-replay`, apart from the signed logs in `/var/lib/bench`. `run_match` saves the signed episode first, then retrieves the replay as a separate best-effort step, waiting at most 3 seconds (a hard deadline) for the writer to reach the episode's last signed slice. That wait holds the match's worker job slot, not the admission lock or another match's clock. A replay is unsigned and holds no orders, events, error text or transcript text. Each frame carries the fingerprint the referee signs for its slice, and `python -m eval.replay_viewer build DIR -o OUT` merges only frames whose fingerprint and tick match the verified episode, so a stale capture from another attempt never shows. `build` also validates every field (row shapes, typed numbers, known unit and building names), and falls back to the episode alone if anything is malformed or no frame matches. `render` and `index` validate every replay file the same way, whatever it claims to be: scenario and map names are kept only if they are scenarios in this repository, event codes only if the bridge emits them, and gap labels, seat labels and sources are regenerated (a file can never mark itself verified). `build` without `--key` validates its own output the same way. Pages open in a dark theme with a remembered light toggle and fetch nothing from the network. A smaller map's off-playable border draws as background, not water, and stockpile cells (which the referee's fort scan lists as wall) draw as the stockpile. Each match page links back to its `index.html`, and `--home HREF --home-label TEXT` on `build` or `index` links the index back to the page that hosts it (a same-site path such as `../`; schemes and hosts are refused). Capture is on by default; `STRONGHOLD_REPLAY_CAPTURE=0` (also `false`, `off` or `no`, read when each episode starts and passed into the container) turns it off. It never changes play, replies, signed logs, results or ledgers. A clock, read or serialization error drops that slice's frame with a `dropped` marker. A writer that falls 8 frames behind loses frames rather than blocking, and marks each lost slice once it catches up. A writer error stops capture, as does a disk with less than 256 MB free, which is kept for signed output; the host export applies the same reserve. Frames over 512 KB are dropped with a marker, and a replay stops at 32 MB including its header. Limitation: capture shares the container's disk with the signed log. The free-space check cannot see a quota that refuses writes while reporting free space, so strict isolation needs separately limited replay storage. The replay is a by-product, not evidence of an attempt, so an earlier replay never blocks resume. Export never deletes anything. A new capture is written through a temporary file only over nothing, a link (replaced, never written through) or an earlier capture whose first row has exactly the capture header's fields. Anything else at the replay path is left untouched and that export skipped, with a fixed message on stderr. A stale capture left in place never shows, because its frames' fingerprints match none of the new episode's slices. Match IDs ending in `.replay` are refused, since `<id>.replay.jsonl` is `<id>`'s replay. Preflight also refuses a pending match whose replay path holds a signed episode, or whose `<id>.replay` is already recorded in `results.jsonl` by an older run. `python -m eval.cpu_baseline` exports only the episode, not a replay.

For a paired evaluation, require both verified finishes on the same seed with seats reversed. A saved finish remains available for inspection when the other game fails. Exclude that pair from the fit.

### Offline trace analyzers

These modules read saved private files offline. They need no key, game or network. Keep inputs and reports private. If an input file is missing, unreadable or rejected, each command prints a fixed one-line message without the path or contents and exits 1. A usage error prints only the usage line and a fixed message, never the arguments, and exits 2.

Run `python3 -m eval.trace_timing run/*.messages.jsonl` on one run at a time. It reads optional per-row `timing_spans` measured from the start of each round, each with `offset_ms` and `duration_ms` and a phase of `model`, `backoff` or `tool`. `tool` spans use the zero-based `call_index` in `tool_calls`; a span whose index is outside the batch, or whose call was a note, `end_turn` or a local parse refusal, is counted in `invalid_spans` and adds no time. A span with an absent result still counts, as a partial dispatch. The LLM runner writes these spans by default, into the private transcript rows only; prompts, tool schemas, HTTP replies, signed logs and spend/usage ledgers are unchanged. Set `STRONGHOLD_TIMING_CAPTURE=0` (read when each `LLMOpponent` is built) or pass `timing_clock=None` to turn them off. A failing clock or an unserializable span drops that turn's spans and never affects play. Transcripts without spans, including older ones and those written with capture off, are counted as `missing_spans` and contribute only request windows and site replies. The report emits aggregate counts and durations only. It keeps the first row for each match, turn, seat and round, flags duplicates and skips gaps across missing rounds. Rows without a usable key or UTC offset can contribute measured durations but cannot establish concurrency. In `windows_ms`, `_seat` sums seat time, `_union` counts simultaneous time once per match and turn, and `_simultaneous` counts only shared time. Request windows already include model and backoff time. A long gap exceeds 10 seconds. Batch groups describe requested tools, and `mixed_*` repeats the subset from seat-turns containing both site and other RPC batches. Only observed tool spans contribute to `observed_tool_ms`. Missing measurements do not establish zero latency.

For rounds with a following request, `site_batches` groups batches containing `find_sites`. Missing or inconsistent replies, including any site entry without integer `x` and `y` on the 400 by 400 map and any repeated coordinate pair, count as unknown, then errors take precedence, then any list shorter than the requested limit counts as short. The remaining batches filled every request. `single_site_calls` groups only single-call site batches by building. `single_site_by_reply` splits those same gaps by the linked reply, keeping empty lists separate from nonempty short lists. Counts describe gaps between requests. A long gap overlapping a peer's long site gap is counted once even if several peer intervals overlap. This overlap cannot establish lock contention or the number of probes.

Use `site_replies` to compare individual searches by seat and building, including final rounds and untimed transcripts. Analyze each scenario and harness version separately. A linked result can be filled, short with at least one site, empty, explicitly hidden by the mission menu, or another error. Missing call IDs and mismatched replies count as unknown. An empty list cannot establish that a building was unavailable, and a positive list cannot establish that construction succeeded.

Run `python3 -m eval.server_timing episode.jsonl match.p1.messages.jsonl match.p2.messages.jsonl --server server.jsonl` on already saved files, or call `eval.server_timing.analyze_episode(log_rows, transcript_rows, server_records)` in process. Omit the second transcript for CPU matches. Omit `--server` to check alignment without server measurements. Server records come only from an in-process app built with `create_app(referee, key, timings=bridge.rpc_timing.ServerTimings())`; write `list(timings.records)` as JSON lines after the workers finish. The recorder keeps at most `capacity` records (16384 by default, oldest dropped). `include_probes=True` adds per-candidate probe, enumeration and acknowledgement counters at extra clock cost. Server capture never changes HTTP replies, the signed log, prompts or tool schemas. It stays opt-in until it has a private sink outside the HTTP surface. `include_probes` also stays opt-in: it reads clocks under the bridge lock, and that overhead has not been measured. Supply one current-format, zero-based episode and its own transcripts. A server record names its `input_seq` and the SHA-256 `input_digest` of that input's `mac`. The digest checks record association without authenticating the log. The join requires matching ordered commands and normalized arguments after automatic state and event reads. Ambiguous seat-turns are skipped. Missing durations remain unknown. The join does not check a call's client timing against the next round's timestamp, so a pair can be reported even when `eval.trace_timing` flags a clock conflict for that round. Treat such pairs as uncertain: client wall clocks can move independently of elapsed-time measurements. The report sums paired calls by tool. Concurrent calls can overlap, so these totals cannot establish elapsed match time.

Run `python3 -m eval.market_trace run/match.jsonl` on one or more current referee files, one per match. It links submissions and executions to inputs using `input_seq`, requires a nonnegative integer `queue_order` on every accepted submission and execution, rejects a log whose build or trade slices go backwards, and counts the latest same-seat market submission visible when a trade was rejected for lacking a market. A queued market can still be pending even if it later succeeds. These are historical associations. They cannot establish building state or authenticate a log.

The market report also counts purchases rejected for insufficient gold when the quoted quantity, good, price and balance agree with the request and refusal. `trade_gold_below_one_lot` counts balances below the price of five units. `trade_gold_repeat` counts subsequent refusals for the same seat, slice, good and quantity. `trade_gold_repeat_unchanged` requires identical feedback to the last such refusal. Referee rows alone cannot show whether calls shared a model response.

For older bench-v2 logs without input references, run separately with `--legacy-adjacent`. Each build or trade submission must immediately follow an input with the same seat, slice and command. This mode reports submissions only. A queue in an earlier slice has unknown execution status. Mixed schemas and older command-only logs are unsupported.
