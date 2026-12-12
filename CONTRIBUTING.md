# Developer setup and tests

## Setup

From the repository root, use `uv` to create an isolated Python 3.12 environment:

```sh
uv venv -p 3.12 .venv
uv pip install -p .venv/bin/python ./sdk pytest pettingzoo gymnasium 'verifiers==0.4.1'
source .venv/bin/activate
```

The project imports `verifiers.v1`; keep the `verifiers` pin in the install command.

## Offline checks

You don't need Docker, game files, provider credentials, or a live referee. Some tests start a loopback HTTP server, so run them where local sockets are allowed.

For one rollout batch with an in-memory game and fake policy:

```sh
python -m rl.dry_run
```

To run just the SDK and command contract tests while editing either layer:

```sh
python -m pytest tests/test_sdk.py tests/test_commands.py -q
```

To run the full offline suite:

```sh
python -m pytest tests/ -q
```

Start from the repository root so pytest uses the import paths in [pyproject.toml](pyproject.toml). To narrow a run further, pass `-k` with part of the test name.

## Where to start

| If you're changing… | Code | Start with these tests |
| --- | --- | --- |
| SDK requests or command validation | [sdk/crusader/](sdk/crusader/), [bridge/commands.py](bridge/commands.py) | [test_sdk.py](tests/test_sdk.py), [test_commands.py](tests/test_commands.py) |
| Referee or bridge behavior | [bridge/](bridge/) | [test_bridge.py](tests/test_bridge.py), [test_referee_summary.py](tests/test_referee_summary.py) |
| PettingZoo or `verifiers.v1` environments | [env/](env/) | [test_env.py](tests/test_env.py) |
| League, signed logs, or replay | [eval/](eval/) | [test_eval.py](tests/test_eval.py) |
| RL rollouts or advantages | [rl/](rl/) | [test_rl_dry_run.py](tests/test_rl_dry_run.py), [test_grpo.py](tests/test_grpo.py) |

For checks against the actual game, see [live setup](README.md#setup) and [evaluation](README.md#evaluation). Unlike the offline suite, these live checks require Docker and the private game image.
