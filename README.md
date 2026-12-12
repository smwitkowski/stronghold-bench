# Stronghold-Bench

Stronghold-Bench is an unofficial multi-agent reinforcement-learning and model-versus-model evaluation environment for Stronghold Crusader. It is not affiliated with or endorsed by FireFly Studios. You must supply your own licensed game files; the game installation is supplied by the operator. The repository contains scenario save fixtures under `bridge/saves/`. Stronghold Crusader and other product names are their owners’ trademarks.

[Developer setup and offline tests](CONTRIBUTING.md) · [Live evaluation](#evaluation)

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

Follow the [developer setup](CONTRIBUTING.md#setup) for Python dependencies. The examples below are separate from the offline test suite: the SDK example connects to a running referee, and the PettingZoo and `verifiers.v1` rollouts use Docker and the private game image by default.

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

The integration uses `import verifiers.v1 as vf`, not the top-level legacy API. `env.verifiers_env` provides `CrusaderTaskset`, `CrusaderSingleEnv` and `CrusaderMatchEnv` with their config classes. The taskset cycles through seeded CPU and PvP scenarios. Choose a CPU scenario for the `cpu` opponent, and a PvP scenario for scripted opponents or two-agent matches. A local policy can exercise the single-agent rollout without paid model calls. This example still runs the game in Docker:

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
