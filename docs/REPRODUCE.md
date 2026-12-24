# Reproducing Stronghold Bench numbers

For every number Stronghold Bench publishes, this page gives four things: the command that produces it, its inputs (each marked **public** or **private**), whether it needs the licensed game, and what to compare the result against.

Commands run from the repository root with `PYTHONPATH=.:bridge:sdk` (pytest sets this itself). Upper-case words are placeholders. `tests/test_reproduce_doc.py` runs every command in this page's `sh` blocks through its module's real argument parser, with typed stand-ins for the placeholders, and stops right after parsing, so nothing runs. Each flag must be spelled exactly as the parser defines it (no abbreviations). The one non-Python line, the `cmp` check under Results, is matched as written. Flags named only in the prose, such as `--resamples`, must exist on one of these parsers.

**What "needs the game" means.** The engine only runs inside the private bridge image. You build that image from your own licensed copy of Stronghold Crusader and UCP3 plus the [private scenario saves](../bridge/saves/README.md) with `scripts/build-real-image.sh`, which tags it `crusader-base:rl-v2` by default. You also need Docker on a Linux host. The current checkout contains no game files (earlier commits held the scenario saves; see the saves README), and nothing here can replace them. A step marked **game: no** runs anywhere Python 3.12 does.

| published output | command | inputs | game | compare against |
|---|---|---|---|---|
| Arena / Campaign results (`results.json`, `summary.md`) | `eval.results` | private manifest; public pilot JSON | no | a byte-identical rebuild |
| Dataset (`matches.jsonl`, `orders.jsonl`, `skills.jsonl`, `replays/`, card) | `eval.dataset build` / `validate` | private manifest and signed logs | no | `validate` passes and `SHA256SUMS` match |
| Replay pages | `eval.replay_viewer render` | public `*.replay.jsonl` | no | the published page |
| Replay world snapshots (strict) | `eval.replay_viewer capture` | private original log; its key, if supplied | **yes** (the log's own image) | verdict `REPLAY-SAME` with the key, `REPLAY-SAME (unauthenticated original)` without it |
| Highlight clips | `eval.clips film` | private log and key file | **yes**, plus root and an X display | the film's own REPLAY-SAME check |
| Skills validation | `eval.skills run` / `verify` | public specs; private held-out file | **yes** for `run`, no for `verify` and `list` | the published value, pass and score per challenge |
| Arena and Campaign games | `eval.league` / `eval.cpu_ladder --run` | prereg configs; provider keys | **yes**, and paid | new runs, not the old numbers |

## Results (Arena and Campaign tables)

```sh
python -m eval.results MANIFEST -o OUT --pilot site/data/pilot.json --legacy-elo ELO
python -m eval.results MANIFEST -o OUT2 --pilot site/data/pilot.json --legacy-elo ELO
cmp OUT/results.json OUT2/results.json && cmp OUT/summary.md OUT2/summary.md
```

**Inputs.**

- `MANIFEST` (**private**): `{"runs": [...]}`, one entry per saved, verified run. The fields are in `python -m eval.results --help`. It's private because it points at private logs; only the fields it lists are read.
- `site/data/pilot.json` (**public**): the legacy four-model pilot, shown unchanged as "legacy pilot (unpaired)".
- `ELO` (**private until released**): `{"ratings": {player: elo}, "source": text}`, the pilot's published Elo.
- `--resamples` (default 2000) is the bootstrap size. The bootstrap seed is fixed.

**Game:** no.

**Compare against:** a rebuild. The build is deterministic (fixed bootstrap seed, no timestamps), so the same manifest gives byte-identical `results.json` and `summary.md`. Checked with a small fixture manifest: two builds, `cmp` silent. Neither file is written if any schema or label check fails.

## Dataset

```sh
python -m eval.dataset build MANIFEST --logs LOGS -o OUT --replays PUBLIC_REPLAYS
python -m eval.dataset validate OUT
```

**Inputs.**

- `MANIFEST` (**private**): the manifest `eval.results` reads.
- `LOGS` (**private**): the signed episode logs, at `LOGS/<run.dir>/<run.log.file>`. Each must match the manifest's SHA-256 and pass the keyless log checks.
- `PUBLIC_REPLAYS` (**public**): `*.replay.jsonl` projections from `eval.replay_viewer build`.

**Game:** no. But `build` can't be run without the private manifest and logs, so outside the release team the reproducible step is `validate`.

**Compare against:** `validate` exits 0. Every file must be listed in `SHA256SUMS` with a matching hash, and nothing else may be present. It also checks each row against its schema, the order counts against their match, the cohort pairing, that replays are public projections, and that `README.md` is byte-equal to the card the rows generate. A downloaded copy of the published dataset can be checked the same way.

## Replays

### Offline page from a public replay file

```sh
python -m eval.replay_viewer render REPLAY.replay.jsonl -o PAGE.html
python -m eval.replay_viewer index REPLAY_DIR --home ../
```

**Inputs:** `REPLAY.replay.jsonl` (**public**: the files the replay library publishes).

**Game:** no.

**Compare against:** the published page. `render` rebuilds every row from typed, allow-listed slots before drawing, so a page shows only what the public file holds. Each page carries a provenance line under its title. It comes from the replay verdict in a matching clip manifest (`--clips`): authenticated, unauthenticated original, or, with no matching manifest, the default notice that no checked verdict is attached. A page built from a keyed `convert` or `build` still shows the default notice unless a manifest is given.

### A replay file from a signed log

```sh
python -m eval.replay_viewer convert EPISODE.jsonl -o REPLAY.replay.jsonl
python -m eval.replay_viewer build EPISODE_DIR -o OUT_DIR --home ../
```

**Inputs:** `EPISODE.jsonl` (**private**: a signed referee log).

**Game:** no.

**Key:** with `--key`, `convert` and `build` first verify the log (its HMAC chain and record structure, `eval.verify`) and refuse one that fails. Without `--key` neither command authenticates the log, so a log with a broken chain or bad MACs still converts. Keyless `convert` writes the projected replay rows directly, without checking them; keyless `build` checks the shape of its public output before writing and refuses a malformed one. Check a converted file with `render` before relying on it: it refuses a malformed replay. The keyless chain, pin and MAC-shape checks belong to the strict comparison below (`eval.replay`). `--key` takes the key text itself, so it shows in the host's process list; use it only on a single-user machine.

### Strict comparison against the engine

```sh
python -m eval.replay_viewer capture EPISODE.jsonl -o CAPTURE.replay.jsonl --image IMAGE
```

**Inputs:**

- `EPISODE.jsonl` (**private**): the original signed log.
- `IMAGE`: the bridge image the log was recorded on.

**Game:** yes. `capture` replays the logged inputs in a fresh container, compares the new signed log with the original (`eval.replay.compare`), and writes rows only if they match. Pins (scenario SHA-256, game, UCP3 and module hashes), every slice's fingerprint, tick and `match_over`, and the outcome must all be equal. A different image can refuse an order the original accepted, which gives `REPLAY-DIFF`.

**Compare against:** the verdict.

- `REPLAY-SAME`: the original was authenticated with its key (`--key`), and the replay matched it.
- `REPLAY-SAME (unauthenticated original)`: no key was supplied for the original (lost, or just not given), so its HMACs weren't checked. Its chain, pins, records and MAC shapes were checked, and the replay matched it slice for slice. The replayed log's own key authenticates the new log. This says the log is internally consistent and reproduces on the engine. It does **not** prove who wrote the original.
- `REPLAY-DIFF: ...`: names the first field that differed.

## Highlight clips

```sh
python -m eval.clips plan EPISODE.jsonl --match STEM --key-file KEY_FILE
python -m eval.clips film EPISODE.jsonl --match STEM --out OUT --key-file KEY_FILE --image IMAGE
```

**Inputs.**

- `EPISODE.jsonl` (**private**): the signed log.
- `KEY_FILE` (**private**): its key, in a file of mode 0600 (or `/dev/fd/N`). The key never goes on the command line.
- `STEM` (**public**): the match's replay-page name.
- `--replay ROWS` is optional. If given, the rows must carry this episode's signed fingerprints (a live or `capture` replay, not a `convert` projection).

**Game:**

- `plan`: no. It prints which clips a film would take.
- `film`: yes, on the game host as root, with the bridge image. The film draws every frame on the container's Xvfb display and grabs it with the host's ffmpeg.

**Compare against:** the film itself. Every film replays the log and must end `REPLAY-SAME` against the original (`REPLAY-SAME (unauthenticated original)` when no key file is supplied; see the verdicts above), or no manifest is written and the exit code is 1. `film` refuses an output directory inside this repository. Publish only the media files and the manifest.

## Skills

```sh
python -m eval.skills list
python -m eval.skills run --challenge econ-1 --policy scripted:positive --output OUT --image IMAGE
python -m eval.skills run --challenge econ-1 --policy scripted:negative --output OUT --image IMAGE
python -m eval.skills run --challenge def-1 --policy scripted:positive --variant p2 --output OUT --image IMAGE
python -m eval.skills verify OUT
python -m eval.skills verify SAVED_RUNS --heldout HELDOUT_FILE --allow-legacy-count
```

**Inputs.**

- The challenge specs in `eval/skills/challenges/` (**public**).
- The positive and negative scripted policies, in `eval/skills/policies.py` (**public**).

**Game:**

- `run`: yes. It mounts the challenge's scenario file into the container read-only, and the start record carries the scenario's SHA-256.
- `list` and `verify`: no.

`run` reserves the run name with an exclusive lock file in `OUT` until its row is written, so a second launch of the same run is refused; a run whose episode or key already exists is refused too, so use a fresh `OUT` to repeat one.

**Compare against:** the published validation of each challenge. It lists the spec seed, and for each policy its value, pass flag and score.

- Run the positive and negative policies at the spec's seed, and for challenges with a fight also at the public `p2` variant, since fight outcomes depend on the seed.
- `verify OUT` re-checks every row from its signed log and key in `OUT/keys/` (0700/0600). It checks the HMAC chain, the episode SHA-256, the start record (scenario name, seed, `tick_budget`, scenario SHA-256), that the agent seat sent nothing but `end_turn` from the handoff slice on (the slice is found from the slice closing ticks, so a log cut short is checked too), that every turn advanced on the runner's schedule (each `end_turn` asks for the full `slice_ticks`, slices close in order at exactly the tick the referee would stop them: the full slice, capped at the tick budget, or sooner only if the match ended or on a signed `match_alert` for a non-CPU seat, at the later of the first such alert in the slice and `alert_min_ticks` into the slice; an alert must be stamped inside its slice, and a slice that ends the match must be the last and agree with the signed `match_end`, and seat 1's signed `end_turn` count equals the row's `agent_end_turns`), and that seat 2 matches the stressor (no rows but `end_turn` for `none` or `cpu`, at least one for a `bot:`). It recomputes value, pass, score, status, gates, scored tick, outcome, seed and scenario hash from the signed log and fails a row that disagrees with any of them, whatever its status says. A row with no signed summary must be `unfinished` or `error` with score 0. It exits 1 if any row has a problem.
- A row may carry `cleanup_error` (the container failed to tear down); the result stands. A post-handoff row makes the run `error` with `failure_class: integrity`.
- Which bot played seat 2 is runner provenance, not signed; `verify` only checks the log is consistent with it. So is `agent_end_turns`: a full-length extra `end_turn` looks the same in the log as the runner's. A row without it fails `verify`. The 92 saved validation runs were written before the runner recorded the count, so verifying them needs `--allow-legacy-count`: it skips only that check and marks each such row `(legacy: end_turn count not recorded, check skipped)`. On those rows the signed-log checks above (full-length `end_turn`s, slices on schedule) are the evidence that no turn was advanced early. The flag is the only switch, because a field deleted from a fresh row would look like a legacy row.
- Scripted economy games repeat exactly; scripted fights vary with the seed.

**LLM policies.** `--policy llm:MODEL` is a paid run, and `run` refuses it unless both `--budget USD` and `--prices JSON` are given.

### Held-out variants: commit, then reveal

Each spec lists its public variants. The held-out variants live in one private JSON file with a random salt. Every spec carries that file's SHA-256 as `variants.heldout_commitment`. The salt means the commitment can't be brute-forced from the small space of plausible seeds.

1. **Commit:** the specs are published with the commitment. The file stays private while the held-out variants are being scored.
2. **Run held-out** with `--variant VARIANT_ID --heldout FILE`. New runs require the current digest. To verify archived rows, supply the original file. Its digest must match both the row and either the current commitment or an entry in `variants.previous_commitments`. Even whitespace changes break the match.
3. **Reveal:** publishing the file lets anyone check `sha256sum FILE` against `variants.heldout_commitment` and re-run the held-out variants:

```sh
python -m eval.skills run --challenge econ-1 --policy scripted:positive --variant VARIANT_ID --heldout HELDOUT_FILE --output OUT --image IMAGE
python -m eval.skills verify OUT --heldout HELDOUT_FILE
```

The current set varies the base scenario, stressor or starting conditions on every variant. Verification reconstructs the effective scenario and checks its signed hash, checks the stressor against the row and seat activity, and scores the signed summary with the effective objective. A variant can replace the brief and, only with a different base, the complete objective. Historical seed-only variants can replay the same scripted economy.

## REPL seats ($0)

```sh
python -m eval.league --players repl:mock-scripted nop --seeds 1 --scenario pvp-ltn-fast --output logs/repl-league
python -m eval.verify logs/repl-league
python -m eval.skills run --challenge econ-1 --policy repl:mock-scripted --output logs/repl-skills
python -m eval.skills verify logs/repl-skills
```

**Inputs.** Use fresh output directories. The offline client deliberately submits an invalid order, then corrects it using a variable saved in the same session. It needs no provider credentials and makes no model calls.

**Game:** yes for both runs. Build the [REPL worker image](../README.md#repl-seats) as well as the private game image. Neither verification command needs the game.

**Compare against:** the league plays both seat orders against the scripted `nop` bot. Check both rows in `results.jsonl` for the `repl` seat and zero subcalls. `eval.verify` summarizes refusals and events without authenticating the logs. Skills `verify` checks the signed log and recomputes the result. The mock needn't pass the challenge.

## Arena and Campaign leagues (new games)

These produce new games. They don't reproduce old numbers.

```sh
python -m eval.league --players llm:MODEL_A llm:MODEL_B --seeds 1 2 3 --scenario pvp-ltn-fast --output OUT --budget USD --prices PRICES --max-seconds 3600
python -m eval.cpu_ladder --players llm:MODEL_A --lords rat snake pig --seeds 1 2 --run --output OUT --budget USD --prices PRICES --max-seconds 3600
```

**Inputs.**

- Provider credentials (**private**: in the environment, never on the command line).
- `PRICES` (**public**): JSON `{model: [input USD, output USD]}` per million tokens.
- The preregistered roster, seeds, swaps, budgets, prices, floors and prompt-hash pin (**public** at release). The prereg configs ship with the release: `arena-frontier.json`, `arena-open.json`, `campaign.json` and `skills.json`.

**Game:** yes, and these are paid runs.

**Rules.**

- **Seat swaps:** `eval.league` schedules each seed twice with seats swapped. `eval.cpu_ladder` plays fixed seats against each CPU lord, and prints its schedule without `--run`.
- **Prices are mandatory:** an `llm:` player with no entry in `--prices` is refused before any game starts.
- **Always pass `--budget`:** the CLI defaults to 0 for `llm:` seats. Paid `repl:` seats require an explicit budget and prices.
- **Never delete `spend.jsonl`:** every request first reserves a conservative charge there, failed requests included, and the cap is checked against it before dispatch. Keep the ledger when resuming, or the cap stops being a cap.
- **Keys:** each match saves its key before play to `OUT/keys/<match>.key` (0700/0600, never replaced), and the container gets it through its environment.

**Compare against:** the prereg. Results come from `eval.results` on the new runs' manifest.

## What can't be reproduced without the licensed game

- **Any game:** every live game, replay capture, clip film and Skills `run` needs the private bridge image built from your own licensed game files. The repository has the code, scenario definitions and [save checksums](../bridge/saves/README.md). It doesn't have the game, and nothing here substitutes for it.
- **The pilot's keys were never kept.** The four-model pilot (`site/data/pilot.json`, cohort `pvp-4model-bench-v2`) ran with throwaway log keys. Its logs can only be checked unauthenticated: the best possible engine check is `REPLAY-SAME (unauthenticated original)`, on an image that still matches the one it was recorded on. Its numbers are shown unchanged, labelled as the legacy pilot.
- **Paid-model games can't be replayed as fresh model calls.** A replay re-submits the logged orders; it doesn't call the model again. A model's choices reproduce only as recorded.
- **Images change.** A log replays only on the image it was recorded on. A later image can refuse an order the original accepted, which gives `REPLAY-DIFF`.
