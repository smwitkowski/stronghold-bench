# Changelog

All notable changes to this project are recorded here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/). The Python SDK (`sdk/`, package `crusader-sdk`) has been
version 0.1.0 since the first commit and has not been tagged or published; the bench itself is versioned by its frozen
task and scenario versions (`-v2`, `mvm-ltn-v4`, ...) and its game images (`crusader-base:r1` ... `r5`). Entries below
are grouped by date, newest first. Results live in [docs/mvm-ratings.md](docs/mvm-ratings.md); the plan in
[docs/mvm-roadmap.md](docs/mvm-roadmap.md).

## [Unreleased]

### Fixed

- `eval.skills.practice` names both sides in the end-of-match numbers it shows the notebook writer. It used to show only the player's own, unlabelled, and a model read its own lord's full health as the enemy's and wrote off three wins. A notebook over the limit now goes back to the model once to be shortened (one more paid request); before, it was cut wherever the limit fell. If it is still over, it is cut after a whole line, or mid-line when that would leave under half the limit. Practice results from before this change used the old text.
- `eval.fork` no longer aborts on a logged `look` at a point off the map. The match refused it as well but did not log the refusal; any other `look` failure is still fatal.

### Changed

- `eval/codex_relay.py` now runs LLM seats on a ChatGPT subscription through `codex app-server`, one isolated thread per game, in place of one `codex exec` per request. The model gets only the game's prompt, messages and tools, can send several orders in one reply and can answer in plain text (the practice notebook needs that). Threads keep the prompt cache; a dropped connection is retried in a new thread for as long as the client waits. `--stop-at` ends the run at a share of the account's allowance, and `GET /status` reports it. Give the model zero prices: `usage.cost` is 0 and the token counts are real. Runs made through the old relay used a different prompt and are not comparable.
- Skills variants can change the base scenario, stressor, starting conditions and brief. A different base can also supply a validated objective. The new private set replaces seed-only tests, and archived rows still verify against their original commitments.
- `pvp-oasis-balanced-v1` is no longer described as seat-balanced: an 18-seed `eval.seat_balance` screen fails (western keep wins rush 15–3, p 0.0075; economy 14–4, p 0.031). Use it only with paired seat swaps.

### Added

- `eval.skills.practice`: a model practises a challenge's public variants and carries one small notebook between attempts. `eval.skills run` takes `--notebook` and a shared `--ledger`.
- `eval.fork`: rewind a finished two-seat log to a slice and play on, with its own orders (the exactness control) or with a scripted player in both seats. See [Determinism and replay](README.md#determinism-and-replay).
- The PvP seat audit exposed mixed selections, unnoticed attack conversions and asymmetric refusals at a common rally point.
  Both camera reads now label the caller, armies and visible lord IDs across legacy grouping. Converted attacks report
  the actual instruction immediately and next turn. Own-half refusals suggest the closest point, also available via
  `nearest_legal_point(x, y)` as a free read. See [PvP observations and orders](README.md#pvp-observations-and-orders).
  ReAct renders each unit once in automatic and tool observations. The SDK keeps the full view and immediate
  queue envelope, with provisional move details under `conversion`. Both replay paths accept a successful read
  in place of a historical unknown-command refusal for this helper. Signed event schemas, admission, flush
  order and scoring are unchanged.

Rated cohorts must pin the new system prompt SHA-256 by scaffold and seat. These hashes use `pvp-ltn-fast`,
six rounds and the default metered REPL with `llm_query` enabled. Mock or custom configurations can differ.

| Scaffold | Seat | SHA-256 |
| --- | --- | --- |
| ReAct | P1 | `8e7e96789bbecbf592b3398044824775d367f50169e557e596c535e7817baed7` |
| ReAct | P2 | `cd7e4bd5c38d7c715b4b7f18c9f52a191cac09fcf6fd102bccaf683618d3241a` |
| REPL | P1 | `89e5f9921643623fa222c9f068c10c7c6f1ddc2caceae8d8fc1a508a51e4cb4f` |
| REPL | P2 | `6e9533b26506b8db4e24698c1ecd6830f14208df352cc907f970837a08aa7aaf` |

- REPL seats (`repl:<model>`) with a persistent Docker sandbox, validated turn submissions, metered subcalls and
  separate Arena ratings. `repl:mock-scripted` exercises the seat without a provider (#53).
- `eval.repl_analyze` reads public match and order tables and writes a failure report or playbook with run ID
  validation and atomic publication (#54).
- Highlight clips (`eval/clips.py`): replay a signed log with every frame drawn, aim the game camera at each top
  highlight (lord kill, breach, lord damage, siege deploy), record the real game with the host's ffmpeg, and write 5 s
  MP4 clips, PNG posters and a clip manifest, only when the filmed replay is REPLAY-SAME. Outputs are named from a
  public match stem (`*.clip.<ext>`, `*.clips.json`, ignored by git) and never written inside the repository; the key
  comes from a private file. `eval.replay.compare(key=None)` compares a log whose key was lost on its records and MAC
  shapes, needs the replayed log's key, and returns `REPLAY-SAME (unauthenticated original)`.
- Replay pages take an optional clip manifest (`--clips`) and link the footage from the highlight cards it matches
  (same match, scenario, seed, kind, slice and target); the dialog says when the original log was not authenticated.
  Without a manifest a page is unchanged.
- `CHANGELOG.md`; Google-style docstrings and type hints on every public `crusader-sdk` call (no behaviour change).
- `docs/security-review.md`: dependency, secret, static and manual review before publishing.
- `docs/promotion.md`: launch plan pointing at the public `crusader-sdk` repo (this repo is private).
- Spectator replays (`eval/replay_viewer.py`, replacing the old dot timeline): signed episode logs, and optional
  per-slice telemetry, convert to `*.replay.jsonl`. A deterministic analyzer bookmarks first blood, casualty spikes,
  siege engines, breaches, lord damage and kills, army and gold swings, and the match end. Each match renders to one
  self-contained page (canvas, pan/zoom, minimap, highlight reel, 0.5–50x, P1/P2 owner filter, HUD sparklines,
  event feed, orders panel), and an `index.html` lists them. Model reasoning from transcripts goes into a page only
  with `build --include-transcripts`. Exports carry only allow-listed public fields: a referee error becomes
  `{"status": "error"}` with no message, orders keep only schema-declared typed arguments, and a refusal shows a
  fixed category. `build` skips and reports a bad or unverifiable file by basename, then exits 1.
- Live replay capture (`bridge/replay_capture.py`): the referee builds a frame each slice from the `state()` snapshot
  it already fingerprints and the fort scan it already runs. A background writer appends it to an unsigned
  `replay-<episode>.jsonl` in `/var/lib/bench-replay`, and the league copies it to `<match_id>.replay.jsonl` after the
  signed episode. On by default; `STRONGHOLD_REPLAY_CAPTURE=0` turns it off. Prompts, replies, signed logs, results and
  ledgers are byte-identical either way. Capture fails open, keeps 256 MB free for signed output and never blocks a
  reply. Frames carry the slice fingerprint the referee signs; `build` validates a capture and merges only frames that
  match the verified episode. `render`, `index` and a keyless `build` validate every replay file and take public names
  and event codes only from this repository. Export never deletes a file. Match IDs ending in `.replay` are refused.

### Fixed
- `eval.repl_analyze` states the round budget in its prompt and reminds the model to call `FINAL` in the last three
  rounds. Before this, a model could explore until `--max-turns` ran out and never submit a report.
- `eval.repl_analyze` takes `--max-output-tokens` (default 16384, was a fixed 4096) so a reasoning model can finish its
  `FINAL` round, and writes rejected rounds to the trace with the reason.
- Which orders a seat may queue in a slice no longer depends on which seat's submit reached the referee first, in the
  two known cases. New start records stamp `admission: "by-slice"`. The order cap is fixed at slice open
  (`match_order_cap(slice_ticks)`), so an early `end_turn` with a small `max_ticks` hint shortens the slice but no
  longer lowers the other seat's cap. Placements (`build`, `build_siege`, `build_wall`) are checked at submit against
  the same seat's queued claims only. Before the flush, where the two seats' claims share a tile that would be new
  construction (a crenel line's existing wall tiles are not claims), the seat with priority that slice keeps its
  claims, and each overlapping order of the other seat is refused whole as `contested` (one signed `build_refused`
  event, kept even if the flush then faults). The losing seat's orders are decided in passes, each from its
  slice-opening stock, wall carry and toggles, carrying only the confirmed overlaps, so the survivors' costs, dispatch
  arguments, receipts and input order match a run without the lost orders. A pass that reaches a won tile adds that
  order and starts over; a refusal is final only on the pass that finds no new overlap, where a dependent order (a sale
  the lost wall's reservation made valid) can fail on recalculation with a null `flush_index` and no settlement. A placement's `queued` reply is provisional, and a contested one still used
  a cap slot. This covers post-peace siege tents beyond the bisector and midline claims. Logs without the stamp ran
  under `arrival` and replay under it (`BENCH_ADMISSION`, set by `eval.replay` from the stamp, reported by
  `/health`); `replay`, `replay_watch`, `capture_frames` and `compare` refuse a mismatched rule as they do for
  `flush_order`. End-of-turn results drop `input_seq` (a log position, so arrival order) and keep the seat-local
  `queue_order`; signed rows keep `input_seq`. The model reference (`GAME_REFERENCE`, part of every LLM opponent's
  system prompt) and the SDK placement and `end_turn` docstrings describe the provisional reply. SiegeBot frees a
  contested tent's crew and retries a contested building next turn, and the ring builder retries a contested ring.
  League play already ended both turns together, so its cap is unchanged; a rerun can still resolve a shared-tile slice
  differently. A report-only scan of 85 recorded arrival-rule episode logs found no candidate slice (it can't see
  search replies or partial-line segments, so it proves nothing about reruns). Trade/demolish refusal events,
  `build_refused`/`order_stalled` event rows for game refusals and submit-time probes still follow arrival; see README
  "Determinism and replay".
- The flush order of accepted orders in matches with two concurrent seats no longer depends on which seat's submit
  reached the referee first. The shared effect
  buffer used to flush in lock-arrival order, and on `pvp-ltn-fast` match 1 that sent 7 of 26 identical runs onto three
  other trajectories (a 26/26 join against the order at slices 34 and 36). The referee now tags each buffered effect
  with its seat and flushes by `alternate-by-slice`: seat 1 first on even slices, seat 2 on odd ones, each seat's own
  order kept. Start records stamp `flush_order`; logs without it replay in `arrival` order (`BENCH_FLUSH_ORDER`, set by
  `eval.replay` from the stamp), so a log that replayed before keeps that behaviour (an early `max_ticks` end that
  lowered the other seat's cap still replays as `REPLAY-DIFF: expected refusal`). `/health` reports the bridge's
  effective rule, and `replay`, `replay_watch` and `capture_frames` refuse a bridge on another rule before any input. `exec`
  rows gain `flush_index`, counted over dispatched (or attempted) orders only; orders a failed flush never reached
  get `null`. This change left acceptance at submit time dependent on arrival; the `admission` entry above fixes the
  order cap and placement-claim cases.
- Replay pages no longer draw a smaller map's off-playable border as water. Capture writes that band as `' '`, the
  off-map glyph, and `render`/`index` apply the same rule to older captures. The band is the constant per-row inset
  of the map's diamond (52 tiles on Love Thy Neighbour, 2 on full-size maps), so a river that reaches the map edge
  stays water.
- Replay pages draw each seat's stockpile block as the stockpile rather than as wall. The referee's fort scan lists those
  cells as wall tiles. The viewer now hides any wall tile inside a non-defence building's footprint; gatehouses and
  towers still draw as fortification. One stockpile placement is four records 3 tiles apart covering a 5x5 square, so
  only a record with all three partners marks a placement, and a leftover record covers its own 2x2: a wall right next
  to a block stays visible. This works on existing captures, and capture stays faithful to the fort scan.

### Changed
- Removed nine private game saves from the current tree. The [save guide](bridge/saves/README.md) explains setup and checksum verification. The image build now checks every scenario save, and syncing a clean clone preserves remote saves.
- Siege bot (`siege`), described under "Siege bot" in the README:
  - On a map with an enemy gatehouse, the ram attacks the gatehouse nearest to it.
  - The assault wave waits for that gate to fall. It leaves early only on the current target's fall, a targeted wall tile seen gone, or 4 usable gate readings after the last drop with none lower. A 48-turn cap applies. Missing, boolean, non-numeric, NaN, infinite or negative health data never counts. It used to leave 6-16 turns after the first engine attack.
  - A ram short of crew there gets its missing engineers recruited once, from gold above the reserve.
  - While the wave waits for a gate, it's ordered to a point on the gate-to-keep line instead of staying home: the nearest 5-tile step, up to 60 back, that is more than 25 tiles (a guess, not measured) from the gate and from the enemy towers and ranged units in view, grouped ones included. If none is clear, the step with the most room to the nearest threat, which can be inside 25 tiles. It's re-ordered only when that point changes or a unit stands still away from it, and a refused move waits too (at most every 4 turns). Release conditions and timing are unchanged, except that a NaN, infinite or negative gate health value no longer counts as a reading. Live on cpu-saladin-arnon: lord damage in 2 of 3 seeds, release still 1 slice after the gate falls; Wolf unchanged. See README "Siege bot".
  - Maps without a gatehouse play exactly as before, checked turn by turn against the previous bot in `tests/test_siege_bot.py`.
  - Gatehouse-map results from before this change aren't comparable.
- Replay pages and the replay index default to a dark theme that suits a `#08090A` page. A light theme is one button
  away; the choice is remembered in `localStorage` under `replay-theme`. Fonts are `'Inter', system-ui` and
  `'JetBrains Mono', ui-monospace`, with no font or network fetch. Match pages built by `index`/`build` link back to
  `index.html`, and `--home HREF --home-label TEXT` adds a link from the index to the page that hosts the library.
  `--home` takes a same-site path only: a scheme (`javascript:`, `data:`), host, `//`, backslash, whitespace or control
  character is a usage error.
- Match alerts keep their text only when the unit token is a unit name or a type number, as the referee writes it.
- Public projections keep a seat label that names one of this repository's bot policies (`rush`, `turtle`, `siege`,
  ...) as well as the CPU labels. Model names and other free text still become `seat N`.

### Security
- The Codex relay requires a bearer token (`CODEX_RELAY_TOKEN`, sent by the seat as `OPENROUTER_API_KEY`) and caps
  request bodies at 2 MB; before, any local process could use it to make Codex read and return the Mac's files.
- The bridge compares seat and finish tokens as bytes, so a non-ASCII header gets 401/403 instead of 500.

## 2026-11-15: R2c, Codex head-to-head and the peace scenario (image `crusader-base:r5`)

### Added
- Frozen scenario `mvm-ltn-peace-v4`: `mvm-ltn-peace-v3` plus draw at the tick cap (peace 4,800 ticks, cap 14,400,
  equal start, siege economy).
- Behaviour measure per seat at the end of peace (`docs/mvm-behaviour-measure.md`, `tools/mvm_behaviour.py`), declared
  before the first peace game; head-to-head analysis script `tools/mvm_h2h_analysis.py`.
- LLM seat retries transient model-request failures instead of losing the turn; settable seat and relay timeouts; a
  `LOST TURN` log line.

### Fixed
- Replay telemetry tile geometry on staggered rows, and enclosure flood sources on blocked map borders.

### Results
- gpt-6.1-sol beat gpt-6-luna 16 wins, 2 losses, 0 draws over 9 side-swapped pairs on `mvm-ltn-v4` (sign test
  p = 0.0039; Bradley-Terry Sol 1446 vs Luna 1000).
- On `mvm-ltn-peace-v4` the first 3 pairs were all draws (stop rule): not separated. Peace grew both economies, but no
  keep was enclosed under either rule.

## 2026-11-14: R2 and R2b, Haiku 5.5 vs GPT-6 Luna (images `crusader-base:r3`, `r4`)

### Added
- Predeclared R2 analysis (`tools/mvm_r2_analysis.py`), anchor ladder schedules, "why R2 drew" scripts
  (`tools/r2why/`), Codex head-to-head schedules.
- Scenario rules generated into the LLM seat's reference (the real cap rule per scenario), complete state and event
  views, goods at 0 shown, reply limit raised to 16,000 tokens.

### Fixed
- Food buys without a granary are refused at submission; every accepted trade is checked after the turn runs.
- Ranged units ordered to attack from beyond 54 tiles now walk into range (the UI's rule, model-vs-model only).
- Mercenary posts queued earlier in a turn now block the same footprint the game blocks (R2 step 0): a later build
  there is refused instead of being reported accepted and then dropped.

### Results
- R2: not separated (first 5 pairs all drawn at the cap; 46 games, $14.51). Anchors fit: Haiku 998, Luna 988,
  castle2 1000.
- R2b after the harness fixes: still not separated (9 pairs, one non-zero, sign test p = 1.0; $19.0052).

## 2026-11-13: R1 freeze and the anchor ladder (image `crusader-base:r1`)

### Added
- One snapshot per paused turn (deterministic refusal text), a determinism soak test (`tools/mvm_soak.py`),
  `mvm-ltn-v4` (draw at the cap), per-match model settings in the results rows, `scripts/offline-checks.sh`.
- Codex relay (`tools/codex_relay.py`): the LLM seat can run through a ChatGPT subscription.
- Anchor ladder on `mvm-ltn-v4`: 180 scripted games with a consistent order and a 75% seat-1 effect.

### Fixed
- Referee: the single-player "town abandoned" rule no longer ends two-player matches; when the game ends a match
  before the lord reads dead, the result comes from the game's winners record.

## 2026-11-09 to 2026-11-12: model-vs-model matches

### Added
- Lockstep referee for two-player matches (`end_turn()` in the SDK) with private per-player views, turn deadlines,
  signed logs and replays (`tools/mvm_replay.py`).
- League runner and ratings (`tools/mvm_league.py`, `tools/mvm_rating.py`), scripted anchors (rush, castle2,
  assault), LLM seat (`tools/mvm_llm_bot.py`) with a hard spend limit and traces.
- Identical-start scenario `mvm-rush-v2`, the Love Thy Neighbour map with a peace rule, castle and siege commands for
  both seats, match telemetry and report pages, filming per seat.

## 2026-11-05 to 2026-11-09: ladders, learning and human parity (SDK levels 2-6)

### Added
- Skirmish ladder (Pig, Rat, Snake, Saladin, Wolf) and the Crusader Trail ladder, each rung admitted only with a
  winning scripted bot.
- Learning experiment: an evolution strategy on a 10-parameter bot doubled held-out wins (9/20 to 18/20).
- SDK levels gating new calls per task: unit commands (2), siege engines (3), economy and upkeep (4), castle
  defences (5), allies, scribe reports and building info (6). The gated `-v2` tasks refuse what the game's own menus
  hide.

## 2026-10-28 to 2026-11-03: the benchmark

### Added
- Harbor tasks on the real game under Wine: econ-food-rate, crisis-recovery, econ-tax-floor, defense-siege,
  skirmish-ai; HMAC-chained logs and a separate verifier; scoring in the game's own units with hard gates.
- `crusader-sdk` 0.1.0 (standard library only) and the same commands over MCP.
- Red-team probe, egress allowlist, bring-your-own game-file check, film mode, fast ticks, human-parity tasks.
