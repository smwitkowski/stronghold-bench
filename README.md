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

### League failures

When a match raises an exception, the league records an `error` row without a winner or outcome. It stops admitting new games once a worker's failure is flagged, saves the results of already submitted games, then raises the first exception. Use `--continue-on-error` to keep admitting matches after a match failure. Both modes preserve available usage counters and omit provider response bodies from error rows; exception classes outside Python's builtins are recorded as `ProviderError`, and a row that cannot be encoded falls back to a minimal `ProviderError` record. Keep exception output private.

The stop is a boundary, not an instant. A failed worker sets its flag under the same lock that admits matches, and the guarantee starts once that flag wins the lock. A match whose admission already holds the lock still starts. The exception raised is the first one the collector observed, which can differ from wall-clock order.

Resume with one owner per output directory. The runner holds an exclusive lock on `.league.lock` from preflight through result collection, so a second runner on the same directory fails at once. Recorded matches, including errors, are skipped. Only a recorded `budget_stopped` attempt can be retried automatically against the existing spend ledger. A temporary `.inflight` marker spans dispatch through result sync. An unresolved marker, an external `.started` file or orphaned episode evidence blocks the pending batch before dispatch. Preserve the directory and reconcile the attempt with its owner before any recovery. The runner also refuses to dispatch when a `budget_stopped` row has no `spend.jsonl`, when `spend.jsonl` or `usage.jsonl` names a match with no result row, when a budget-stopped match has a finished episode, when prior result costs exceed the spend ledger's net total, when a ledger, the lock or a retry destination is a symlink, hard link or non-regular file, or when any match's output files (episode, transcripts, error log, marker) would share a name, ignoring case, with another match's or with `results.jsonl`, `spend.jsonl`, `usage.jsonl` or `.league.lock`. The runner snapshots the schedule once after taking the lock. Match IDs must be plain `str` values. The spend check compares result-row costs only. Runs through 2f04a6a can overstate usage when a context retry is denied, so existing directories may hold usage above spend, and the check doesn't treat `usage.jsonl` as a lower bound on spend. A replacement reservation committed to spend but interrupted before its request is dispatched stays in spend with no usage row; that over-counts, the safe direction for the cap.

These checks assume a trusted directory with one writer, and they cannot prove a directory complete. Reconcile any interrupted, copied or restored directory by hand before paid use. Ownership lasts as long as any process holds the lock descriptor: a child forked during a run, and still alive without exec, keeps the directory locked after the parent exits. Not every write failure blocks the whole directory. A failure after a row is synced can leave only that match's marker behind, and later matches may still run on resume. Treat any match whose write failed as uncertain and reconcile it manually.

For a paired evaluation, require both verified finishes on the same seed with seats reversed. A saved finish remains available for inspection when the other game fails. Exclude that pair from the fit.
