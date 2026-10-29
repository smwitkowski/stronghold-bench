# Crusader-Bench

A Harbor dataset in which coding agents play Stronghold Crusader by writing Python against `crusader-sdk`
(or by calling the same commands through MCP). Game time moves only when the agent calls `advance(ticks)`.

**Status:** the benchmark task is `tasks/econ-food-rate-real`, played on the real Crusader 1.41 under
Wine + Xvfb through our UCP3 module (`bridge/ucp3/bench-bridge-0.1.0`) and `bridge/real_game.py`. It starts
from a save we authored with the game's own SAVE command (`bridge/saves/`), loaded by name through the
game's menus, and is calibrated against an oracle, a naive bot and an idle town
(`tasks/econ-food-rate-real/tests/calibration.json`).

The four simulator tasks moved to **`tasks-dev/`**: they run against the stand-in simulator
(`bridge/sim.py`) and are for development and CI only, not benchmark results.

| Path | What |
| --- | --- |
| `bridge/server.py` | bench-bridge: REST `/api/<cmd>`, MCP `/mcp` and `/health` on port 8000; HMAC-chained log in `/var/lib/bench` |
| `bridge/real_game.py`, `bridge/ucp3/` | real-game backend and the bench-bridge UCP3 module (tick hook, command mailbox, granary deposit counters) |
| `bridge/saves/` | authored start states (game saves) with their sha256 |
| `bridge/sim.py`, `bridge/scenarios/` | stand-in engine (dev only) and scenarios |
| `sdk/` | `crusader-sdk` (standard library only) |
| `docs/README.md` | agent-facing reference, installed at `/bench/docs` |
| `verifier/score.py` | checks the log chain and scenario hash, recomputes the metric, writes `reward.json` |
| `images/` | `crusader-bench/game` (sidecar + verifier base) and `crusader-bench/agent` |
| `tasks/` | benchmark tasks on the real game: econ-food-rate-real |
| `tasks-dev/` | simulator tasks for development and CI: econ-food-rate, econ-tax-floor, crisis-recovery, defense-siege |
| `tools/real_smoke.py` | live checks on the droplet: load, coldstart, months, complete, integrity, determinism, calibrate |
| `scripts/check_calibration.py` | checks a real task's calibration and writes its oracle and baseline |
| `scripts/calibrate.py` | runs a dev task's oracle locally over several seeds; `--write` sets the score that counts as 1.0 |

The agent container can reach the game only on port 8000. Harbor collects `/var/lib/bench` from the
game container after the agent container stops, and a separate verifier container scores it.
Reward is `(raw - baseline) / (oracle - baseline)`, capped at 1, times a hard gate (town survives,
lord survives, popularity floor held).

```sh
./scripts/build-images.sh && ./scripts/build-real-image.sh   # the real image needs your own game files
harbor run -p tasks/econ-food-rate-real -a oracle   # 1.0
harbor run -p tasks/econ-food-rate-real -a nop      # 0.0
harbor run -p tasks-dev -a oracle                   # dev track: 1.0 on every sim task
```

Real runs are complete by construction: after the agent stops, a `[[verifier.collect]]` hook plays the
game out to the horizon with no commands and signs an end entry; the verifier rejects logs without it,
and checks the start record's exe, UCP3, module, scenario and save hashes. The real task's log key is
generated fresh by every `build-real-image.sh` run (gitignored `log.key` files); the dev tasks still
carry fixed keys in their `tests/expected.json` and compose files.
